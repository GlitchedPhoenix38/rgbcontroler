"""Hardware detection and control for ASUS laptop keyboard LEDs."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import subprocess

from utils import clamp, read_text, write_text


LOGGER = logging.getLogger(__name__)


@dataclass
class LedDevice:
    name: str
    path: Path
    brightness_path: Path | None = None
    max_brightness: int = 3
    color_paths: dict[str, Path] = field(default_factory=dict)
    multi_intensity_path: Path | None = None
    multi_index: tuple[str, ...] = ()
    multi_limits: tuple[int, ...] = ()
    trigger_path: Path | None = None

    @property
    def supports_brightness(self) -> bool:
        return self.brightness_path is not None

    @property
    def supports_multi_rgb(self) -> bool:
        return (self.multi_intensity_path is not None and len(self.multi_index) == 3
                and set(self.multi_index) == {"red", "green", "blue"}
                and len(self.multi_limits) == 3 and all(limit > 0 for limit in self.multi_limits))

    @property
    def supports_rgb(self) -> bool:
        channels = {"red", "green", "blue"}
        return channels.issubset(self.color_paths) or self.supports_multi_rgb

    @property
    def supports_modes(self) -> bool:
        return self.trigger_path is not None


@dataclass
class Capabilities:
    device_name: str = "No keyboard LED device detected"
    supports_brightness: bool = False
    supports_rgb: bool = False
    supports_modes: bool = False
    max_brightness: int = 3
    available_modes: list[str] = field(default_factory=list)
    module_loaded: bool = False
    limited_message: str = ""


class AsusKeyboardController:
    """Controls keyboard LEDs through Linux sysfs LED interfaces."""

    SYSFS_LEDS = Path("/sys/class/leds")
    # Linux LED class names identify their purpose in the final function
    # component. A vendor name alone does not identify keyboard illumination.
    KEYBOARD_FUNCTION = re.compile(
        r"(?:(?:kbd|keyboard)[_-]backlight(?:-\d+|[_-]rgb)?"
        r"|kbd_zoned_backlight-[a-z0-9][a-z0-9_-]*)"
    )

    def __init__(self) -> None:
        self.device = self._detect_device()
        self.capabilities = self._build_capabilities()

    def refresh(self) -> Capabilities:
        self.device = self._detect_device()
        self.capabilities = self._build_capabilities()
        return self.capabilities

    @staticmethod
    def _led_function(name: str) -> str:
        return name.casefold().rsplit(":", 1)[-1]

    @classmethod
    def _keyboard_led(cls, path: Path) -> bool:
        return cls.KEYBOARD_FUNCTION.fullmatch(cls._led_function(path.name)) is not None

    @classmethod
    def _device_priority(cls, device: LedDevice) -> tuple[bool, bool, bool, bool]:
        vendor = device.name.casefold().split(":", 1)[0]
        is_asus = any(term in vendor for term in ("asus", "tuf", "aura"))
        full_keyboard = not cls._led_function(device.name).startswith("kbd_zoned_backlight-")
        return (is_asus, full_keyboard, device.supports_rgb, device.supports_brightness)

    def _detect_device(self) -> LedDevice | None:
        try:
            devices = sorted(path for path in self.SYSFS_LEDS.iterdir() if path.is_dir())
        except OSError as exc:
            LOGGER.warning("Cannot list %s: %s", self.SYSFS_LEDS, exc)
            return None

        candidates = []
        for path in devices:
            if not self._keyboard_led(path):
                continue
            device = self._inspect_led_device(path)
            if device.supports_rgb or device.supports_brightness:
                candidates.append(device)

        if candidates:
            # Prefer a clearly named ASUS keyboard, then a full-keyboard
            # device, then RGB where offered. Never fall back to another LED.
            device = max(candidates, key=self._device_priority)
            LOGGER.info("Using keyboard LED device %s", device.name)
            return device

        LOGGER.warning("No supported keyboard backlight LED device found")
        return None

    @staticmethod
    def _positive_int(value: str | None) -> int | None:
        try:
            number = int(value) if value is not None else 0
            return number if number > 0 else None
        except (TypeError, ValueError):
            return None

    def _inspect_led_device(self, path: Path) -> LedDevice:
        brightness_path = path / "brightness"
        max_value = self._positive_int(read_text(path / "max_brightness"))
        color_paths = {
            name: path / name
            for name in ("red", "green", "blue")
            if (path / name).is_file()
        }

        # A multicolor class may have any channel order. Only enable RGB for
        # an explicitly advertised three-channel red/green/blue layout.
        multi_path = path / "multi_intensity"
        index = tuple((read_text(path / "multi_index") or "").casefold().split())
        limits: tuple[int, ...] = ()
        if multi_path.is_file() and len(index) == 3 and set(index) == {"red", "green", "blue"}:
            max_path = path / "multi_max_intensity"
            if max_path.exists():
                advertised = [self._positive_int(token) for token in (read_text(max_path) or "").split()]
                if len(advertised) == 3 and all(n is not None for n in advertised):
                    limits = tuple(n for n in advertised if n is not None)
            elif max_value is not None:
                # Earlier kernels use global max_brightness for all elements.
                limits = (max_value,) * 3

        multi_valid = len(limits) == 3
        return LedDevice(
            name=path.name,
            path=path,
            brightness_path=brightness_path if max_value is not None and brightness_path.is_file() else None,
            max_brightness=max_value or 3,
            color_paths=color_paths,
            multi_intensity_path=multi_path if multi_valid else None,
            multi_index=index if multi_valid else (),
            multi_limits=limits,
            trigger_path=(path / "trigger") if (path / "trigger").is_file() else None,
        )

    def _build_capabilities(self) -> Capabilities:
        module_loaded = self._module_loaded("asus_nb_wmi") or self._module_loaded("asus_wmi")
        if self.device is None:
            return Capabilities(module_loaded=module_loaded)

        modes = self._read_triggers(self.device.trigger_path)
        limited = ""
        if not self.device.supports_rgb:
            limited = "Only brightness or limited modes supported on this device"

        return Capabilities(
            device_name=self.device.name,
            supports_brightness=self.device.supports_brightness,
            supports_rgb=self.device.supports_rgb,
            supports_modes=bool(modes),
            max_brightness=self.device.max_brightness,
            available_modes=modes,
            module_loaded=module_loaded,
            limited_message=limited,
        )

    def _module_loaded(self, module_name: str) -> bool:
        try:
            result = subprocess.run(
                ["lsmod"],
                check=False,
                capture_output=True,
                text=True,
            )
            return module_name in result.stdout.replace("-", "_")
        except OSError as exc:
            LOGGER.debug("Could not check kernel modules: %s", exc)
            return False

    def _read_triggers(self, trigger_path: Path | None) -> list[str]:
        if trigger_path is None:
            return []
        text = read_text(trigger_path)
        if not text:
            return []
        return [mode for item in text.split() if (mode := item.strip("[]"))]

    def set_brightness(self, value: int) -> bool:
        device = self.device
        if device is None or device.brightness_path is None:
            LOGGER.warning("Brightness requested but no brightness path is available")
            return False
        value = clamp(int(value), 0, device.max_brightness)
        return write_text(device.brightness_path, value)

    def set_rgb(self, red: int, green: int, blue: int) -> bool:
        device = self.device
        if device is None or not device.supports_rgb:
            LOGGER.warning("RGB requested but RGB control is unavailable")
            return False

        red = clamp(int(red), 0, 255)
        green = clamp(int(green), 0, 255)
        blue = clamp(int(blue), 0, 255)

        if device.supports_multi_rgb and device.multi_intensity_path is not None:
            colors = {"red": red, "green": green, "blue": blue}
            values = [
                (colors[channel] * limit + 127) // 255
                for channel, limit in zip(device.multi_index, device.multi_limits)
            ]
            return write_text(device.multi_intensity_path, " ".join(map(str, values)))

        results = [
            write_text(device.color_paths["red"], red),
            write_text(device.color_paths["green"], green),
            write_text(device.color_paths["blue"], blue),
        ]
        return all(results)

    def set_mode(self, mode: str) -> bool:
        device = self.device
        if device is None or device.trigger_path is None:
            LOGGER.warning("Mode requested but trigger path is unavailable")
            return False
        if mode not in self._read_triggers(device.trigger_path):
            LOGGER.warning("Unsupported mode requested: %s", mode)
            return False
        return write_text(device.trigger_path, mode)
