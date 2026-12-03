#!/usr/bin/env python3
import asyncio
import glob
import math
import os
from pathlib import Path
import signal
import sys
from evdev import InputDevice, UInput, ecodes

# Absorbs chatter during release & prevents dropped drags (40 ms)
DEFAULT_RELEASE_DEBOUNCE_MS = 40
# Blocks a bounced second press within 80 ms of logical release
DEFAULT_LOCKOUT_MS = 80
RELEASE_DEBOUNCE_SEC = DEFAULT_RELEASE_DEBOUNCE_MS / 1000.0
LOCKOUT_SEC = DEFAULT_LOCKOUT_MS / 1000.0
DEFAULT_CONFIG_PATH = Path("/etc/mouse-debounce.conf")


def _parse_config_file(path):
    values = {}
    if path is None or not Path(path).is_file():
        return values
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def _parse_ms(key, raw, default_ms):
    if not raw:
        return default_ms / 1000.0
    try:
        ms = float(raw)
    except ValueError:
        raise SystemExit(f"Invalid {key}={raw!r}: must be a non-negative number")
    if not math.isfinite(ms) or ms < 0:
        raise SystemExit(f"Invalid {key}={raw!r}: must be a non-negative number")
    return ms / 1000.0


def load_config(env=None, config_path=None):
    env = os.environ if env is None else env
    if config_path is None:
        env_conf = env.get("MOUSE_DEBOUNCE_CONF", "").strip()
        if env_conf:
            config_path = Path(env_conf)
            if not config_path.is_file():
                raise SystemExit(f"Config file not found: {config_path}")
        elif DEFAULT_CONFIG_PATH.is_file():
            config_path = DEFAULT_CONFIG_PATH
        else:
            local_conf = Path(__file__).with_name("mouse-debounce.conf")
            if local_conf.is_file():
                config_path = local_conf

    file_vals = _parse_config_file(config_path)

    def get(key):
        val = env.get(key, "").strip()
        return val if val else file_vals.get(key, "").strip()

    mouse_path = get("MOUSE_PATH")
    release_sec = _parse_ms(
        "RELEASE_DEBOUNCE_MS", get("RELEASE_DEBOUNCE_MS"), DEFAULT_RELEASE_DEBOUNCE_MS
    )
    lockout_sec = _parse_ms(
        "LOCKOUT_MS", get("LOCKOUT_MS"), DEFAULT_LOCKOUT_MS
    )
    return mouse_path, release_sec, lockout_sec


def resolve_mouse_path(configured_path, pattern="/dev/input/by-id/*-event-mouse"):
    if configured_path:
        return configured_path
    candidates = sorted(glob.glob(pattern))
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise SystemExit(
            f"No mouse found matching {pattern}. "
            "Check your mouse connection or set MOUSE_PATH."
        )
    listing = "\n".join(f"  - {path}" for path in candidates)
    raise SystemExit(
        f"Multiple mice found matching {pattern}:\n{listing}\n"
        "Set MOUSE_PATH in mouse-debounce.conf or environment to pick one."
    )


def button_name(code):
    raw = ecodes.BTN.get(code, f"BTN_{code}")
    name = raw[0] if isinstance(raw, list) else raw
    return name.removeprefix("BTN_")


class ButtonDebouncer:
    def __init__(
        self,
        emit,
        schedule,
        clock,
        name="LEFT",
        release_sec=RELEASE_DEBOUNCE_SEC,
        lockout_sec=LOCKOUT_SEC,
        log=None,
    ):
        self._emit = emit
        self._schedule = schedule
        self._clock = clock
        self._name = name
        self._release_sec = release_sec
        self._lockout_sec = lockout_sec
        self._log = log or (lambda _msg: None)
        self.logical_down = False
        self._release_handle = None
        self._last_press = None
        self._last_release = None

    def _delayed_release(self):
        self.logical_down = False
        self._release_handle = None
        self._last_release = self._clock()
        self._emit(0)

    def handle(self, value):
        if value == 1:  # Physical press
            if self._release_handle is not None:
                self._release_handle.cancel()
                self._release_handle = None
                self._log(
                    f"{self._name} ABSORBED release chatter "
                    f"(<{int(self._release_sec * 1000)}ms)"
                )
            elif not self.logical_down:
                now = self._clock()
                since_release = (
                    None if self._last_release is None else now - self._last_release
                )
                if since_release is not None and since_release < self._lockout_sec:
                    self._log(
                        f"{self._name} BLOCKED bounce ({round(since_release * 1000)}ms < "
                        f"{round(self._lockout_sec * 1000)}ms)"
                    )
                else:
                    gap = None if self._last_press is None else now - self._last_press
                    self.logical_down = True
                    self._last_press = now
                    self._emit(1)
                    if gap is not None and gap < 10.0:
                        self._log(f"{self._name} CLICK ({int(gap * 1000)}ms)")
                    else:
                        self._log(f"{self._name} CLICK")
        elif value == 0:  # Physical release
            if self.logical_down and self._release_handle is None:
                self._release_handle = self._schedule(
                    self._release_sec, self._delayed_release
                )

    def close(self):
        if self._release_handle is not None:
            self._release_handle.cancel()
            self._release_handle = None
        if self.logical_down:
            self.logical_down = False
            self._emit(0)


async def main():
    dev = None
    ui = None
    grabbed = False
    debouncers = {}

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)

    def make_emit(code):
        def emit(value):
            ui.write(ecodes.EV_KEY, code, value)
            ui.syn()
        return emit

    try:
        configured_path, release_sec, lockout_sec = load_config()
        mouse_path = resolve_mouse_path(configured_path)
        dev = InputDevice(mouse_path)
        ui = UInput.from_device(dev, name="Debounced Mouse")
        dev.grab()
        grabbed = True

        verbose = "-v" in sys.argv or "--verbose" in sys.argv or sys.stdout.isatty()
        log = (lambda msg: print(msg, flush=True)) if verbose else None
        button_codes = [
            code
            for code in dev.capabilities().get(ecodes.EV_KEY, [])
            if ecodes.BTN_LEFT <= code <= ecodes.BTN_TASK
        ]
        debouncers = {
            code: ButtonDebouncer(
                make_emit(code),
                loop.call_later,
                loop.time,
                name=button_name(code),
                release_sec=release_sec,
                lockout_sec=lockout_sec,
                log=log,
            )
            for code in button_codes
        }
        names = ", ".join(button_name(c) for c in button_codes)
        print(
            f"Debouncing {dev.name} [{names}] "
            f"(release={round(release_sec * 1000)}ms, "
            f"lockout={round(lockout_sec * 1000)}ms)",
            flush=True,
        )

        async for event in dev.async_read_loop():
            if event.type == ecodes.EV_KEY and event.code in debouncers:
                debouncers[event.code].handle(event.value)
            else:
                ui.write_event(event)
    except asyncio.CancelledError:
        pass
    finally:
        for debouncer in debouncers.values():
            debouncer.close()
        if grabbed:
            try:
                dev.ungrab()
            except OSError:
                pass
        if ui is not None:
            ui.close()
        if dev is not None:
            dev.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
