"""Flicker rule of the flame-out detector and the false-alarm "flame still burns" confirmation.

Synthetic traces only: no audio devices, cameras or Qt event loop.
"""
import pytest

from sonicfire.core.flameout import FLAME, OUT, DetectorSettings, FlameoutDetector


def feed(det, trace, dt=0.1, t0=0.0, stale=None):
    """Feed one reading per dt; returns [(t, event)] for state changes."""
    events = []
    for i, v in enumerate(trace):
        t = t0 + i * dt
        ev = det.update(t, [] if v is None else [(t if stale is None else stale, v)])
        if ev:
            events.append((round(t, 3), ev))
    return events


def detector(**kw):
    settings = dict(method="drop", drop_c=80, peak_window_s=10, hold_s=0.5, min_flame_c=80)
    settings.update(kw)
    return FlameoutDetector(DetectorSettings(**settings))


def first_at_or_below(trace, dt, limit):
    return next(i for i, v in enumerate(trace) if v <= limit) * dt


# ------------------------------------------------------------------------- flicker
def test_flickering_low_flame_is_not_a_flameout():
    det = detector()
    trace = [200.0] * 40 + [110.0, 118.0] * 30     # 2 s at 200, then 3 s of flicker
    ev = feed(det, trace, dt=0.05)
    assert [e for _, e in ev] == ["flame"]
    assert det.state == FLAME


def test_smooth_fall_is_a_flameout_within_hold():
    det = detector()
    trace = [200.0] * 40 + [200.0 - k for k in range(1, 141)]     # -20 °C/s down to 60
    ev = feed(det, trace, dt=0.05)
    outs = [t for t, e in ev if e == "out"]
    assert len(outs) == 1
    low = first_at_or_below(trace, 0.05, 120)
    assert low + 0.5 <= outs[0] <= low + 0.5 + 0.1


def test_flicker_rule_can_be_turned_off():
    det = detector(flicker_c=0)
    trace = [200.0] * 40 + [110.0, 118.0] * 30
    ev = feed(det, trace, dt=0.05)
    assert [e for _, e in ev] == ["flame", "out"]
    assert ev[-1][0] == pytest.approx(2.5)


def test_small_noise_does_not_restart_the_hold():
    det = detector()
    trace = [200.0] * 40 + [200.0 - k + (0.4 if k % 2 else 0.0) for k in range(1, 141)]
    ev = feed(det, trace, dt=0.05)
    outs = [t for t, e in ev if e == "out"]
    assert len(outs) == 1
    low = first_at_or_below(trace, 0.05, 120)
    assert low + 0.5 <= outs[0] <= low + 0.5 + 0.1


def test_confirm_flame_arms_at_once_and_keeps_peak():
    det = detector()
    ev = feed(det, [200.0] * 40 + [200.0 - k for k in range(1, 91)], dt=0.05)  # fall to 110
    assert [e for _, e in ev] == ["flame", "out"]
    assert det.state == OUT
    det.confirm_flame()
    assert det.state == FLAME and det.armed
    t = ev[-1][0] + 0.05
    flicker = [125.0, 133.0] * 10                  # 1 s, still above the 120 limit
    assert feed(det, flicker, dt=0.05, t0=t) == []
    t += len(flicker) * 0.05
    fall = [125.0 - k for k in range(1, 66)]       # smooth fall from 125 to 60
    assert [e for _, e in feed(det, fall, dt=0.05, t0=t)] == ["out"]


def test_from_setup_reads_fo_flicker_c():
    assert DetectorSettings.from_setup({"fo_flicker_c": 2.5}).flicker_c == 2.5
    assert DetectorSettings().flicker_c == 1.0
