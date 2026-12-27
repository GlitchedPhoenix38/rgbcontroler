# ASUS TUF Keyboard RGB Controller

A lightweight Python 3 Tkinter app for controlling keyboard lighting on ASUS TUF laptops on Linux, including Zorin OS and Ubuntu-based distributions.

The app uses Linux sysfs LED interfaces under `/sys/class/leds/` and detects exposed keyboard backlights by their LED function name, not vendor name alone. It never selects unrelated status indicators as a fallback. Many ASUS laptops expose only keyboard brightness through `asus-nb-wmi` or `asus-wmi`; in that case the app keeps brightness control enabled and disables RGB controls.

## Files

- `main.py` - entry point
- `ui.py` - Tkinter dark-theme GUI
- `controller.py` - hardware discovery and sysfs writes
- `effects.py` - threaded non-blocking animations
- `utils.py` - logging and helper functions
- `setup.sh` - dependency check helper

## Features

- Static RGB color selection
- Rainbow animation
- Breathing/fade animation
- Color cycle, pulse, and wave animations
- Brightness slider
- Dynamic capability detection
- Error logging to `rgb_controller.log`

## Install

```bash
chmod +x setup.sh
./setup.sh
```

Tkinter is included with many Python installations. If it is missing on Ubuntu/Zorin:

```bash
sudo apt update
sudo apt install python3 python3-tk
```

## Run

Try normal user mode first:

```bash
python3 main.py
```

If brightness or color writes fail due to permissions, run with sudo:

```bash
sudo python3 main.py
```

## Hardware Notes

Linux support varies by ASUS model and kernel version.

- If complete RGB color paths are exposed, static color and software animations are enabled. For a multicolor LED, the app validates the three advertised RGB channels, their order in `multi_index`, and their intensity limits before writing. A device with missing or ambiguous metadata stays brightness-only.
- If only brightness is exposed, the app shows: `Only brightness or limited modes supported on this device`.
- If kernel LED triggers are exposed through a `trigger` file, the controller can detect available modes, though most ASUS TUF laptops expose brightness only through standard sysfs.

Useful checks:

```bash
ls /sys/class/leds/
lsmod | grep -E 'asus_nb_wmi|asus_wmi'
```

A typical keyboard backlight is `asus::kbd_backlight`. Entries such as `input*::capslock` are indicators, not keyboard backlights, and are deliberately ignored.

## Test without any keyboard hardware

```bash
python -m unittest discover -s tests -v
```

The controller tests use disposable synthetic LED directories and mock kernel
module discovery. They never access real sysfs devices or change your hardware.
The application first prefers clearly named ASUS keyboard backlights, then
full-keyboard over zoned devices, and then RGB-capable hardware among otherwise
equivalent candidates. A missing or unrecognized keyboard function disables control.

References: [Linux LED class naming](https://docs.kernel.org/leds/leds-class.html)
and [multicolor LED class channel metadata](https://docs.kernel.org/leds/leds-class-multicolor.html).

## Safety

This project writes only to sysfs files discovered under `/sys/class/leds/`. It does not install kernel modules or change boot configuration.
