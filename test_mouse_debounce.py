import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "mouse_debounce", Path(__file__).with_name("mouse-debounce.py")
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeTimer:
    def __init__(self):
        self.now = 0.0
        self._pending = []

    def clock(self):
        return self.now

    def schedule(self, delay, fn):
        handle = _Handle(self.now + delay, fn)
        self._pending.append(handle)
        return handle

    def advance(self, dt):
        target = self.now + dt
        while True:
            due = [h for h in self._pending if not h.cancelled and h.when <= target]
            if not due:
                break
            due.sort(key=lambda h: h.when)
            h = due[0]
            self._pending.remove(h)
            self.now = h.when
            h.fn()
        self.now = target


class _Handle:
    def __init__(self, when, fn):
        self.when = when
        self.fn = fn
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


def make_debouncer(name="LEFT"):
    timer = FakeTimer()
    emitted = []
    logs = []
    debouncer = mod.ButtonDebouncer(
        lambda v: emitted.append((round(timer.now, 4), v)),
        timer.schedule,
        timer.clock,
        name=name,
        log=logs.append,
    )
    return timer, emitted, logs, debouncer


def test_single_click_and_release_delay():
    t, out, logs, d = make_debouncer()
    d.handle(1)
    assert out == [(0.0, 1)]
    assert logs == ["LEFT CLICK"]
    t.advance(0.05)
    d.handle(0)
    t.advance(0.039)
    assert out == [(0.0, 1)]
    t.advance(0.002)
    assert out == [(0.0, 1), (0.09, 0)]


def test_release_chatter_preserves_drag():
    t, out, logs, d = make_debouncer("RIGHT")
    d.handle(1)
    t.advance(0.05)
    d.handle(0)
    t.advance(0.02)
    d.handle(1)  # bounce back down within 40 ms
    t.advance(0.05)
    assert out == [(0.0, 1)]
    assert "RIGHT ABSORBED release chatter (<40ms)" in logs
    d.handle(0)
    t.advance(0.05)
    assert out == [(0.0, 1), (0.16, 0)]


def test_bounce_within_120ms_lockout_suppressed():
    t, out, logs, d = make_debouncer()
    d.handle(1)
    t.advance(0.02)
    d.handle(0)
    t.advance(0.05)  # released at t=0.06
    assert out == [(0.0, 1), (0.06, 0)]
    t.advance(0.021)  # t=0.091 (matches 91 ms bounce spike in log)
    d.handle(1)
    t.advance(0.01)
    d.handle(0)
    t.advance(0.05)
    assert out == [(0.0, 1), (0.06, 0)]
    assert "LEFT BLOCKED bounce (31ms < 80ms)" in logs


def test_bounce_after_drag_suppressed():
    t, out, logs, d = make_debouncer()
    d.handle(1)
    t.advance(0.1)  # hold 100 ms (drag)
    d.handle(0)
    t.advance(0.04)  # logical release at t=0.14
    assert out == [(0.0, 1), (0.14, 0)]
    t.advance(0.02)  # bounce at t=0.16 (20 ms after logical release)
    d.handle(1)
    t.advance(0.01)
    d.handle(0)
    t.advance(0.05)
    assert out == [(0.0, 1), (0.14, 0)]
    assert "LEFT BLOCKED bounce (20ms < 80ms)" in logs


def test_intentional_double_click_passes():
    t, out, logs, d = make_debouncer()
    d.handle(1)
    t.advance(0.03)
    d.handle(0)
    t.advance(0.13)  # t=0.16 (> 120 ms lockout)
    d.handle(1)
    t.advance(0.03)
    d.handle(0)
    t.advance(0.05)
    assert out == [(0.0, 1), (0.07, 0), (0.16, 1), (0.23, 0)]
    assert logs == ["LEFT CLICK", "LEFT CLICK (160ms)"]


def test_button_names():
    from evdev import ecodes

    assert mod.button_name(ecodes.BTN_LEFT) == "LEFT"
    assert mod.button_name(ecodes.BTN_MIDDLE) == "MIDDLE"
    assert mod.button_name(ecodes.BTN_SIDE) == "SIDE"


def test_close_cancels_pending_release_and_emits_once():
    t, out, _logs, d = make_debouncer()
    d.handle(1)
    t.advance(0.02)
    d.handle(0)  # schedules delayed release at t=0.06
    t.advance(0.01)
    d.close()
    assert not d.logical_down
    assert out == [(0.0, 1), (0.03, 0)]
    t.advance(0.1)  # pending timer must not fire after close
    assert out == [(0.0, 1), (0.03, 0)]


if __name__ == "__main__":
    test_single_click_and_release_delay()
    test_release_chatter_preserves_drag()
    test_bounce_within_120ms_lockout_suppressed()
    test_bounce_after_drag_suppressed()
    test_intentional_double_click_passes()
    test_button_names()
    test_close_cancels_pending_release_and_emits_once()
    print("OK")
