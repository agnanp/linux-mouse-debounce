#!/usr/bin/env python3
import asyncio
import signal
import sys
from evdev import InputDevice, UInput, ecodes

MOUSE_PATH = "/dev/input/by-id/usb-Logitech_G203_LIGHTSYNC_Gaming_Mouse_204B34624243-event-mouse"

# Absorbs chatter during release & prevents dropped drags (40 ms)
RELEASE_DEBOUNCE_SEC = 0.04
# Blocks a bounced second press within 80 ms of logical release
LOCKOUT_SEC = 0.08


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
        dev = InputDevice(MOUSE_PATH)
        ui = UInput.from_device(dev, name="Debounced Logitech Mouse")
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
                log=log,
            )
            for code in button_codes
        }
        names = ", ".join(button_name(c) for c in button_codes)
        print(
            f"Debouncing {dev.name} [{names}] "
            f"(release={int(RELEASE_DEBOUNCE_SEC * 1000)}ms, "
            f"lockout={int(LOCKOUT_SEC * 1000)}ms)",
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
