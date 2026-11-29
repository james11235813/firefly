"""Find-extinguish-volume search: peak hold/watch, auto-confirm, auto-relight with an igniter.

Fake clock, tone, store and igniter; the flame temperature is driven by the test.
"""
import pytest

from sonicfire.core.threshold_search import ThresholdResult
from tests.test_flameout import Bench


class FakeIgniter:
    def __init__(self, bench, available=True):
        self.b = bench
        self.available = available
        self.log = []                   # (time, "fire"/"off", ms)

    def fire(self, ms):
        self.log.append((self.b.t, "fire", ms))
        return True

    def off(self):
        self.log.append((self.b.t, "off", None))
        return True

    def fires(self):
        return [e for e in self.log if e[1] == "fire"]


def _ramp_end(b):
    return b.search._seg.t_end


# ---------------------------------------------------------------- peak modes
def test_default_is_off_and_result_has_phase_field():
    b = Bench(freqs=(39, 40))
    s = b.search
    b.run(11.2)                                  # ramp 1 s .. 11 s, nothing fired
    assert s.phase == "pause" or s.index == 1
    r = s.results[0]
    assert not r.extinguished and r.detected_by == "ramp end" and r.phase == "ramp"
    assert "phase" in r.to_dict()
    assert ThresholdResult(39, 1.0, 1.0, True, True, 100).phase == "ramp"   # old constructor still works


def test_hold_catches_fall_after_planned_ramp_end():
    b = Bench(peak_mode="hold", peak_s=3.0)
    s = b.search
    b.run(11.5)                                  # ramp ended at 11 s, now holding
    assert s.phase == "ramp" and s._hold_end == pytest.approx(14.0)
    assert s.volume_at(11.5) == pytest.approx(100.0)
    prog = b.tone.program
    assert prog is not None and prog.steps[0].v_start == 100 and prog.steps[0].v_end == 100
    assert prog.amplitude_at(12.0) == pytest.approx(1.0) and prog.amplitude_at(13.5) == pytest.approx(1.0)
    assert "holding" in s.status(11.5)
    b.run(12.4)
    b.temp = 50.0                                # flame dies during the hold
    b.run(12.5)
    assert s.phase == "confirm"
    assert s._detect["phase"] == "hold"
    s.respond("yes")
    b.run(12.55)
    r = s.results[0]
    assert r.extinguished and r.confirmed and r.phase == "hold"
    assert r.volume_pct == pytest.approx(100.0)
    ramp, hold = s.steps                         # two Steps: the ramp, then the constant peak
    assert ramp.t_end == pytest.approx(11.0) and ramp.v_start == 0 and ramp.v_end == 100
    assert hold.t_start == pytest.approx(11.0) and hold.t_end == pytest.approx(12.5, abs=0.1)
    assert hold.v_start == 100 and hold.v_end == 100
    # re-rendering the saved session plays the ramp, then the constant peak
    sched = s.build_schedule(12.6)
    assert sched.amplitude_at(6.0) == pytest.approx(0.5, abs=0.01)
    assert sched.amplitude_at(11.5) == pytest.approx(1.0) and sched.amplitude_at(12.2) == pytest.approx(1.0)


def test_hold_nothing_fires_is_not_extinguished():
    b = Bench(freqs=(39, 40), peak_mode="hold", peak_s=3.0)
    s = b.search
    b.run(14.2)
    r = s.results[0]
    assert not r.extinguished and r.detected_by == "ramp end" and r.phase == "ramp"
    ramp, hold = s.steps
    assert ramp.t_end == pytest.approx(11.0) and hold.t_end == pytest.approx(14.0)
    assert hold.v_start == hold.v_end == 100
    assert r.t_s == pytest.approx(11.0)          # one result for the ramp, at the peak
    assert len(s.results) == 1 or s.index == 1


def test_hold_onset_inside_ramp_uses_ramp_volume():
    b = Bench(peak_mode="hold", peak_s=3.0)
    b.search.detector.onset_time = lambda t_from, t_det=None: 10.0
    s = b.search
    b.run(11.5)
    b.temp = 50.0
    b.run(12.0)
    assert s.phase == "confirm" and s._detect["phase"] == "hold"
    assert s.prompt["volume"] == pytest.approx(90.0, abs=0.5)


def test_watch_cuts_at_peak_and_catches_later_fall():
    b = Bench(peak_mode="watch", peak_s=3.0)
    s = b.search
    b.run(11.3)
    assert s.phase == "ramp" and b.tone.calls[-1] == ("silence",)
    assert s.steps[0].t_end == pytest.approx(11.0) and s.steps[0].v_end == 100
    assert "watching" in s.status(11.3)
    b.temp = 50.0
    b.run(12.5)
    assert s.phase == "confirm" and s._detect["phase"] == "after_cut"
    s.respond("yes")
    b.run(12.55)
    r = s.results[0]
    assert r.extinguished and r.phase == "after_cut"
    assert r.volume_pct == pytest.approx(100.0)          # the fall began after the ramp: the peak
    assert s.steps[0].t_end == pytest.approx(11.0)       # the sound ended at the peak


def test_watch_onset_inside_ramp_uses_volume_then():
    b = Bench(peak_mode="watch", peak_s=3.0)
    b.search.detector.onset_time = lambda t_from, t_det=None: 10.0
    s = b.search
    b.run(11.3)
    b.temp = 50.0
    b.run(12.0)
    assert s.phase == "confirm"
    assert s.prompt["volume"] == pytest.approx(90.0, abs=0.5)    # 9 s into a 10 s ramp
    assert s._detect["t"] == pytest.approx(10.0)


def test_watch_nothing_fires():
    b = Bench(freqs=(39, 40), peak_mode="watch", peak_s=2.0)
    s = b.search
    b.run(13.3)
    r = s.results[0]
    assert not r.extinguished and r.detected_by == "ramp end" and r.phase == "ramp"


# ----------------------------------------------------------------- auto confirm
def test_auto_confirm_yes():
    b = Bench(auto_confirm=True, confirm_s=2.0)
    s = b.search
    b.run(6.8)
    b.temp = 50.0
    b.run(7.5)
    assert s.phase == "confirm"
    b.run(8.7)
    assert s.phase == "confirm"                  # still waiting
    b.run(9.0)
    assert s.phase == "relight"
    r = s.results[0]
    assert r.extinguished and r.confirmed
    assert ("info", "Auto-confirmed flame-out") in b.store.events


def test_auto_confirm_false_alarm_resumes_ramp():
    b = Bench(auto_confirm=True, confirm_s=2.0)
    s = b.search
    b.run(4.0)
    b.temp = 150.0
    b.run(4.5)
    assert s.phase == "confirm"
    v_det = s._detect["detected_volume"]
    b.temp = 400.0                               # flame stands up again
    b.run(5.0)
    assert s.phase == "ramp" and not s.results
    assert b.tone.calls[-1] == ("program", 39, pytest.approx(v_det))
    assert ("info", "Auto false alarm: flame back") in b.store.events
    assert s._false_alarms == 1


def test_manual_answer_wins_during_auto_wait():
    b = Bench(auto_confirm=True, confirm_s=5.0)
    s = b.search
    b.run(4.0)
    b.temp = 50.0
    b.run(4.5)
    s.respond("no")
    b.run(4.55)
    assert s.phase == "ramp"


# ----------------------------------------------------------------- ignition at the start
def test_cold_candle_is_ignited_before_the_first_ramp():
    b = Bench(auto_relight=True, relight_wait_s=2.0, spark_s=3.0, relight_tries=3, settle_s=3.0)
    ign = FakeIgniter(b)
    b.search.igniter = ign
    s = b.search
    b.temp = 25.0                                # candle not burning when the test starts
    b.run(1.2)                                   # baseline (1 s) is over
    assert s.phase == "relight" and s.index == 0 and not b.tone.calls[-1:] == [("program", 39, 0.0)]
    assert ign.fires() and ign.fires()[0][0] == pytest.approx(1.0, abs=0.06)   # no wait before the first spark
    assert s.prompt["kind"] == "relight" and s.prompt.get("start")
    assert "ignition try 1/3" in s.status(b.t)
    b.temp = 400.0                               # it caught
    b.run(1.5)
    b.run(1.5 + 2.2 + 3.2)                       # verify 2 s, then 3 s of steady flame
    assert s.phase == "ramp" and s.frequency == 39 and b.tone.calls[-1] == ("program", 39, 0.0)
    assert len(ign.fires()) == 1 and ign.log[-1][1] == "off"
    assert not s.results                         # the ignition is not a frequency result


def test_burning_candle_is_not_sparked_at_the_start():
    b = Bench(auto_relight=True)
    ign = FakeIgniter(b)
    b.search.igniter = ign
    b.run(1.2)
    assert b.search.phase == "ramp" and not ign.fires()


def test_start_ignition_fails_stops_the_test():
    b = Bench(auto_relight=True, relight_wait_s=1.0, spark_s=1.0, relight_tries=2)
    ign = FakeIgniter(b)
    b.search.igniter = ign
    b.temp = 25.0
    b.run(30.0)
    assert b.search.phase == "done" and b.search.stopped and len(ign.fires()) == 2
    assert not b.search.steps                    # no sound was played


# ----------------------------------------------------------------- auto relight
def _relight_bench(**kw):
    b = Bench(auto_relight=True, relight_wait_s=2.0, spark_s=3.0, relight_tries=3, settle_s=3.0, **kw)
    ign = FakeIgniter(b)
    b.search.igniter = ign
    s = b.search
    b.run(6.8)
    b.temp = 50.0
    b.run(7.0)
    s.respond("yes")
    b.run(7.05)
    assert s.phase == "relight" and s.prompt["auto_relight"]
    return b, s, ign


def test_relight_success_then_next_ramp():
    b, s, ign = _relight_bench()
    t0 = b.t
    b.run(t0 + 1.9)
    assert not ign.fires()
    b.run(t0 + 2.2)
    assert ign.fires() == [(pytest.approx(t0 + 2.05, abs=0.2), "fire", 3000)]
    assert "relight try 1/3" in s.status(b.t)
    b.run(t0 + 3.0)
    b.temp = 400.0                               # flame (or arc) seen
    b.run(t0 + 3.2)
    offs = [e for e in ign.log if e[1] == "off" and e[0] > t0]
    assert offs and s.phase == "relight"
    t_off = offs[0][0]
    b.run(t_off + 1.5)
    assert s.phase == "relight"                  # still verifying
    b.run(t_off + 2.3)
    assert s._rl["state"] == "lit"
    b.run(t_off + 6.5)                           # settle 3 s of real flame
    assert s.phase == "ramp" and s.frequency == 40 and b.tone.calls[-1] == ("program", 40, 0.0)
    assert len(ign.fires()) == 1
    # the igniter was off when the ramp began
    assert ign.log[-1][1] == "off"


def test_relight_arc_only_flame_vanishes_then_retry():
    b, s, ign = _relight_bench()
    t0 = b.t
    b.run(t0 + 3.0)
    b.temp = 400.0                               # arc reads as a flame
    b.run(t0 + 3.3)
    assert any(e[1] == "off" and e[0] > t0 for e in ign.log)
    b.temp = 50.0                                # arc gone after off: nothing burns
    b.run(t0 + 6.0)
    assert s.phase == "relight"
    assert "relight try 2/3" in s.status(b.t)
    b.run(t0 + 9.0)
    assert len(ign.fires()) == 2 and s.phase == "relight"


def test_relight_flame_dies_while_settling_sparks_again():
    b, s, ign = _relight_bench(pause_s=0.0)
    t0 = b.t
    b.run(t0 + 3.0)
    b.temp = 400.0
    b.run(t0 + 3.3)
    t_off = [e for e in ign.log if e[1] == "off" and e[0] > t0][0][0]
    b.run(t_off + 2.3)                           # flame survived the 2 s check
    assert s._rl["state"] == "lit"
    b.temp = 50.0                                # dies before the 3 s settle is over
    b.run(t_off + 8.0)
    assert s.phase == "relight" and len(ign.fires()) == 2


def test_relight_all_tries_fail_stops_and_switches_off():
    b, s, ign = _relight_bench()
    b.run(b.t + 40.0)
    assert len(ign.fires()) == 3
    assert s.phase == "done" and s.stopped
    assert ign.log[-1][1] == "off"
    assert ("warning", "Relight failed after 3 tries") in b.store.events
    assert b.tone.calls[-1] == ("silence",)


def test_stop_switches_igniter_off():
    b, s, ign = _relight_bench()
    b.run(b.t + 2.5)                             # sparking
    assert ign.fires()
    n = len(ign.log)
    s.stop(b.t)
    assert len(ign.log) > n and ign.log[-1][1] == "off"


def test_relight_without_igniter_falls_back_to_manual():
    b = Bench(auto_relight=True)                 # igniter=None
    s = b.search
    b.run(6.8)
    b.temp = 50.0
    b.run(7.0)
    s.respond("yes")
    b.run(7.05)
    assert s.phase == "relight" and s.prompt["kind"] == "relight" and not s.prompt["auto_relight"]
    assert any(k == "warning" and "no igniter" in t for k, t in b.store.events)
    b.temp = 400.0
    b.run(20.0)
    assert s.phase == "relight"                  # manual: waits for Continue
    s.respond("continue")
    b.run(20.05)
    assert s.phase in ("ramp", "pause")


def test_relight_igniter_not_available_falls_back():
    b = Bench(auto_relight=True)
    b.search.igniter = FakeIgniter(b, available=False)
    s = b.search
    b.run(6.8)
    b.temp = 50.0
    b.run(7.0)
    s.respond("yes")
    b.run(7.05)
    assert s._rl is None and not s.prompt["auto_relight"]
    assert not b.search.igniter.fires()
