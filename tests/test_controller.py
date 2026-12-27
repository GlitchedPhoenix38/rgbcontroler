"""Fake sysfs regressions. Never read or write a real LED or kernel module."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from controller import AsusKeyboardController


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rgb-controller-fake-sysfs-")
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        for patcher in (
            patch.object(AsusKeyboardController, "SYSFS_LEDS", self.root),
            patch.object(AsusKeyboardController, "_module_loaded", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def led(self, name, *, max_brightness="3", brightness="1", **extra):
        path = self.root / name
        path.mkdir()
        values = {"max_brightness": max_brightness, "brightness": brightness, **extra}
        for attr, value in values.items():
            if value is not None:
                (path / attr).write_text(str(value) + "\n", encoding="utf-8")
        return path

    def test_never_falls_back_to_unrelated_indicators(self):
        caps = self.led("input3::capslock")
        power = self.led("asus::power", trigger="none [timer]")
        controller = AsusKeyboardController()
        self.assertIsNone(controller.device)
        self.assertFalse(controller.set_brightness(3))
        self.assertFalse(controller.set_rgb(255, 0, 0))
        self.assertFalse(controller.set_mode("none"))
        self.assertEqual((caps / "brightness").read_text().strip(), "1")
        self.assertEqual((power / "brightness").read_text().strip(), "1")
        self.assertEqual((power / "trigger").read_text().strip(), "none [timer]")

    def test_vendor_only_indicator_cannot_hide_keyboard_backlight(self):
        indicator = self.led("asus::aura_status", multi_intensity="1 2 3",
                             multi_index="red green blue")
        keyboard = self.led("input7::kbd_backlight")
        controller = AsusKeyboardController()
        self.assertEqual(controller.device.path, keyboard)
        self.assertTrue(controller.set_brightness(99))
        self.assertEqual((keyboard / "brightness").read_text().strip(), "3")
        self.assertEqual((indicator / "brightness").read_text().strip(), "1")

    def test_prefers_rgb_among_same_vendor_full_keyboard_devices(self):
        self.led("asus::kbd_backlight")
        rgb = self.led("asus::kbd_backlight-1", max_brightness="255",
                       multi_intensity="0 0 0", multi_index="red green blue")
        controller = AsusKeyboardController()
        self.assertEqual(controller.device.path, rgb)
        self.assertTrue(controller.capabilities.supports_rgb)

    def test_prefers_identifiable_asus_keyboard_over_generic_hardware(self):
        asus = self.led("asus::kbd_backlight")
        generic = self.led("aaa::kbd_backlight", max_brightness="255",
                           multi_intensity="0 0 0", multi_index="red green blue")
        controller = AsusKeyboardController()
        self.assertEqual(controller.device.path, asus)
        self.assertFalse(controller.set_rgb(255, 0, 0))
        self.assertEqual((generic / "multi_intensity").read_text().strip(), "0 0 0")

    def test_reordered_multicolor_mapping_and_explicit_limits(self):
        keyboard = self.led("asus::kbd_backlight", max_brightness="100",
                            multi_index="blue red green", multi_intensity="0 0 0",
                            multi_max_intensity="1000 100 255")
        controller = AsusKeyboardController()
        self.assertTrue(controller.set_rgb(255, 128, 0))
        self.assertEqual((keyboard / "multi_intensity").read_text().strip(), "0 100 128")

    def test_global_brightness_range_used_when_channel_limits_not_exposed(self):
        keyboard = self.led("asus::kbd_backlight", max_brightness="100",
                            multi_index="green blue red", multi_intensity="0 0 0")
        controller = AsusKeyboardController()
        self.assertTrue(controller.set_rgb(255, 128, 0))
        self.assertEqual((keyboard / "multi_intensity").read_text().strip(), "50 0 100")

    def test_unknown_or_ambiguous_multicolor_layout_disables_rgb(self):
        for index, order in enumerate((None, "red red blue", "red green blue white", "red blue amber")):
            with self.subTest(order=order):
                path = self.led(f"asus::kbd_backlight-{index}", multi_index=order,
                                multi_intensity="3 2 1")
                controller = AsusKeyboardController()
                self.assertFalse(controller.capabilities.supports_rgb)
                self.assertFalse(controller.set_rgb(255, 128, 0))
                self.assertEqual((path / "multi_intensity").read_text().strip(), "3 2 1")
                # Remove only this synthetic directory, never a real sysfs path.
                for child in path.iterdir():
                    child.unlink()
                path.rmdir()

    def test_bad_multicolor_metadata_falls_back_to_explicit_rgb_channels(self):
        keyboard = self.led("asus::kbd_backlight", multi_index="green white",
                            multi_intensity="3 2", red="0", green="0", blue="0")
        controller = AsusKeyboardController()
        self.assertTrue(controller.capabilities.supports_rgb)
        self.assertTrue(controller.set_rgb(300, 42, -5))
        self.assertEqual((keyboard / "multi_intensity").read_text().strip(), "3 2")
        self.assertEqual([(keyboard / x).read_text().strip() for x in ("red","green","blue")],
                         ["255","42","0"])

    def test_invalid_brightness_limit_does_not_enable_unsafe_guess(self):
        path = self.led("asus::kbd_backlight", max_brightness="invalid")
        controller = AsusKeyboardController()
        self.assertFalse(controller.capabilities.supports_brightness)
        self.assertFalse(controller.set_brightness(3))
        self.assertEqual((path / "brightness").read_text().strip(), "1")

    def test_trigger_must_be_advertised(self):
        keyboard = self.led("asus::kbd_backlight", trigger="")
        controller = AsusKeyboardController()
        self.assertFalse(controller.capabilities.supports_modes)
        self.assertFalse(controller.set_mode("timer"))
        self.assertEqual((keyboard / "trigger").read_text().strip(), "")

    def test_zoned_keyboard_name_is_supported(self):
        zone = self.led("asus:rgb:kbd_zoned_backlight-left", max_brightness="255",
                        multi_index="red green blue", multi_intensity="0 0 0")
        controller = AsusKeyboardController()
        self.assertEqual(controller.device.path, zone)
        self.assertTrue(controller.capabilities.supports_rgb)

    def test_invalid_per_channel_limits_disable_ambiguous_multicolor(self):
        keyboard = self.led("asus::kbd_backlight", max_brightness="255",
                            multi_index="red green blue", multi_intensity="0 0 0",
                            multi_max_intensity="255 broken 255")
        controller = AsusKeyboardController()
        self.assertFalse(controller.capabilities.supports_rgb)
        self.assertFalse(controller.set_rgb(255, 128, 0))
        self.assertEqual((keyboard / "multi_intensity").read_text().strip(), "0 0 0")

    def test_changed_trigger_list_is_checked_before_write(self):
        keyboard = self.led("asus::kbd_backlight", trigger="none [timer]")
        controller = AsusKeyboardController()
        (keyboard / "trigger").write_text("[none]\n", encoding="utf-8")
        self.assertFalse(controller.set_mode("timer"))
        self.assertEqual((keyboard / "trigger").read_text().strip(), "[none]")

    def test_full_keyboard_preferred_to_single_zone_for_same_vendor(self):
        full = self.led("asus::kbd_backlight")
        zone = self.led("asus:rgb:kbd_zoned_backlight-left", max_brightness="255",
                        multi_index="red green blue", multi_intensity="0 0 0")
        controller = AsusKeyboardController()
        self.assertEqual(controller.device.path, full)
        self.assertFalse(controller.set_rgb(255, 0, 0))
        self.assertEqual((zone / "multi_intensity").read_text().strip(), "0 0 0")

    def test_missing_sysfs_directory_disables_all_control(self):
        with patch.object(AsusKeyboardController, "SYSFS_LEDS", self.root / "missing"):
            controller = AsusKeyboardController()
            self.assertIsNone(controller.device)
            self.assertFalse(controller.capabilities.supports_brightness)
            self.assertFalse(controller.capabilities.supports_rgb)

    def test_removed_brightness_attribute_is_never_recreated(self):
        keyboard = self.led("asus::kbd_backlight")
        controller = AsusKeyboardController()
        (keyboard / "brightness").unlink()
        self.assertFalse(controller.set_brightness(2))
        self.assertFalse((keyboard / "brightness").exists())

    def test_known_keyboard_brightness_mode_and_refresh(self):
        keyboard = self.led("asus::kbd_backlight", max_brightness="3", trigger="none [timer]")
        unrelated = self.led("input4::numlock")
        controller = AsusKeyboardController()
        self.assertTrue(controller.capabilities.supports_brightness)
        self.assertFalse(controller.capabilities.supports_rgb)
        self.assertTrue(controller.set_brightness(-4))
        self.assertEqual((keyboard / "brightness").read_text().strip(), "0")
        self.assertFalse(controller.set_mode("unlisted"))
        self.assertTrue(controller.set_mode("none"))
        self.assertEqual((keyboard / "trigger").read_text().strip(), "none")
        # Simulate removal of the fake keyboard. Never select an unrelated LED.
        for child in keyboard.iterdir():
            child.unlink()
        keyboard.rmdir()
        controller.refresh()
        self.assertIsNone(controller.device)
        self.assertFalse(controller.set_brightness(2))
        self.assertEqual((unrelated / "brightness").read_text().strip(), "1")


if __name__ == "__main__":
    unittest.main()
