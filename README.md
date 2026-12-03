# Linux mouse debounce

A lightweight Python script that stops worn mouse switches from double-clicking
or dropping drags on Linux. It intercepts raw mouse events through `evdev` and
re-emits clean clicks through `uinput`, so it works on both Wayland and X11.

## How it works

Linux's built-in `libinput` debouncer uses fixed 12 ms and 25 ms windows, which
are too short for heavily worn microswitches. `mouse-debounce.py` applies a
two-stage filter independently to every mouse button (`BTN_LEFT` through
`BTN_TASK`) while passing pointer movement and scroll events straight through.

- **Release debounce (`40 ms`):** Registers presses immediately with zero click
  latency, then waits 40 ms before emitting a release. Switch chatter during
  release cancels the pending release instead of firing a second click or
  dropping a drag.
- **Post-release lockout (`80 ms`):** Drops any second press on the same button
  that arrives within 80 ms of logical release (120 ms total after physical
  release), while letting intentional double clicks pass through.

## Requirements

You need Linux with `uinput` support, Python 3, and `python3-evdev`.

```bash
sudo apt update && sudo apt install -y python3-evdev
```

## Setup and usage

When a single USB or 2.4 GHz dongle mouse is connected, `mouse-debounce.py`
auto-detects it from `/dev/input/by-id/*-event-mouse` with no configuration
required.

1. Run the script in a terminal to test it live:

   ```bash
   sudo ./mouse-debounce.py
   ```

   When attached to a terminal (or run with `-v` / `--verbose`), the script logs
   every `CLICK`, `ABSORBED release chatter`, and `BLOCKED bounce` event. Press
   `Ctrl+C` to stop and immediately restore normal mouse input.

2. Optional: If multiple mice are connected (the script exits and lists all
   matches instead of guessing), or if you use a Bluetooth mouse (which does not
   create a `/dev/input/by-id/*-event-mouse` symlink), find your device path and
   set `MOUSE_PATH` in `mouse-debounce.conf`:

   ```bash
   ls -l /dev/input/by-id/*event-mouse
   ```

3. Optional: Install the `systemd` service so it starts automatically on boot
   and reconnects if you unplug the mouse:

   ```bash
   sudo cp mouse-debounce.py /usr/local/bin/mouse-debounce.py
   sudo cp mouse-debounce.conf /etc/mouse-debounce.conf
   sudo cp mouse-debounce.service /etc/systemd/system/mouse-debounce.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now mouse-debounce.service
   ```

   `/etc/mouse-debounce.conf` is optional (`mouse-debounce.py` reads it directly when present).
   Check the service status with `systemctl status mouse-debounce.service`.

## Configuration

`mouse-debounce.py` reads settings from a plain `KEY=VALUE` config file (checked
in order: `MOUSE_DEBOUNCE_CONF`, `/etc/mouse-debounce.conf`, or
`mouse-debounce.conf` next to the script). Process environment variables
override values in the config file.

| Variable | Default | Purpose |
| --- | --- | --- |
| `MOUSE_PATH` | *(empty)* | Explicit `/dev/input/...` path; empty auto-detects a single mouse |
| `RELEASE_DEBOUNCE_MS` | `40` | Absorbs release chatter and dropped drags (ms) |
| `LOCKOUT_MS` | `80` | Blocks bounced presses after logical release (ms) |

For one-off overrides under `sudo`, pass variables after `sudo` because `sudo`
resets user environment variables by default:

```bash
sudo LOCKOUT_MS=95 ./mouse-debounce.py
```

After editing `/etc/mouse-debounce.conf`, restart the service with
`sudo systemctl restart mouse-debounce.service`.

## Testing

Run the unit tests without root privileges or physical hardware:

```bash
python3 test_mouse_debounce.py
```

## Files

This repository contains the script, config template, service unit, tests, and
sample bounce data.

- `mouse-debounce.py`: Two-stage `evdev`/`uinput` debouncer for all mouse
  buttons.
- `mouse-debounce.conf`: Config template for device path and debounce timings.
- `mouse-debounce.service`: `systemd` unit for automatic startup.
- `test_mouse_debounce.py`: Unit tests for debouncing, config loading, and
  auto-detection.
- `mouse-double-click-check.json`: Sample click-interval log used to tune the
  default timings.
