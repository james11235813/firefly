"""Flame-out detector, extinguish-volume search, saved variable-length schedule and design comparison.

No audio devices, cameras or Qt event loop: tone generator, clock and store are fakes.
"""
import csv
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from sonicfire.core.config import AppConfig
from sonicfire.core.datastore import DataStore
from sonicfire.core.flameout import FLAME, NO_DATA, OUT, DetectorSettings, FlameoutDetector, collect_readings
from sonicfire.core.schedule import SEARCH_VOLUME, Schedule
from sonicfire.core.session import load_session, save_session
from sonicfire.core.threshold_search import ThresholdSearch
from sonicfire.devices.tone import render_program


def feed(det, trace, dt=0.1, t0=0.0, stale=None):
    """Feed one reading per dt; returns [(t, event)] for state changes."""
    events = []
    for i, v in enumerate(trace):
        t = t0 + i * dt
        ev = det.update(t, [] if v is None else [(t if stale is None else stale, v)])
        if ev:
            events.append((round(t, 3), ev))
    return events


# ----------------------------------------------------------------------------- detector
def test_absolute_threshold_with_hold():
    det = FlameoutDetector(DetectorSettings(method="absolute", threshold_c=200, hold_s=0.5, min_flame_c=80))
    trace = [400] * 10 + [150] * 10 + [400] * 10
    ev = feed(det, trace)
    # flame seen after 0.5 s hold, out 0.5 s after the drop, back after relight + hold
    assert [e for _, e in ev] == ["flame", "out", "flame"]
    assert ev[1][0] == pytest.approx(1.5)
    assert det.state == FLAME and det.limit == 200


def test_debounce_ignores_short_dips():
    det = FlameoutDetector(DetectorSettings(method="absolute", threshold_c=200, hold_s=0.5))
    trace = [400] * 10 + [150, 150, 150, 400] * 5 + [400] * 5
    assert [e for _, e in feed(det, trace)] == ["flame"]


def test_relative_drop_from_recent_peak():
    det = FlameoutDetector(DetectorSettings(method="drop", drop_c=80, peak_window_s=5, hold_s=0.2,
                                            min_flame_c=80, rearm_rise_c=30))
    flame = list(np.linspace(300, 320, 20))
    ev = feed(det, flame + [290] * 10 + [230] * 10)
    assert [e for _, e in ev] == ["flame", "out"]
    assert det.peak == pytest.approx(320)     # the peak of the last 5 s is still remembered
    assert det.state == OUT


def test_slow_drift_outside_window_does_not_fire():
    det = FlameoutDetector(DetectorSettings(method="drop", drop_c=80, peak_window_s=3, hold_s=0.2))
    trace = list(np.linspace(400, 250, 300))      # 150 °C over 30 s = 15 °C per 3 s window
    assert [e for _, e in feed(det, trace)] == ["flame"]


def test_percent_of_peak():
    det = FlameoutDetector(DetectorSettings(method="percent", percent=60, peak_window_s=10, hold_s=0.0))
    ev = feed(det, [500] * 5 + [310] * 3 + [290] * 3)
    assert [e for _, e in ev] == ["flame", "out"]
    assert ev[-1][0] == pytest.approx(0.8)


def test_stale_and_missing_data_report_no_data_and_never_fire():
    det = FlameoutDetector(DetectorSettings(method="absolute", threshold_c=200, hold_s=0.3, stale_s=1.0))
    feed(det, [400] * 10)
    assert det.state == FLAME
    # readings stuck at an old timestamp: they become stale, nothing fires
    assert det.update(5.0, [(0.5, 50.0)]) is None and det.state == NO_DATA
    assert det.update(5.1, []) is None and det.state == NO_DATA and det.value is None
    assert det.update(5.2, [(5.2, float("nan"))]) is None
    # fresh low data again: the hold starts over
    assert det.update(6.0, [(6.0, 50.0)]) is None
    assert det.update(6.4, [(6.4, 50.0)]) == "out"


def test_cold_start_must_see_flame_first_and_rearm_after_false_alarm():
    det = FlameoutDetector(DetectorSettings(method="drop", drop_c=50, hold_s=0.0, min_flame_c=100,
                                            rearm_rise_c=30))
    assert feed(det, [25] * 10) == []           # cold candle: never "goes out"
    assert det.state == OUT and not det.flame_seen
    feed(det, [300] * 5, t0=1.0)
    assert det.state == FLAME
    det.rearm()                                  # false alarm: wait for flame again
    assert det.state == OUT
    assert det.update(2.0, [(2.0, 310.0)]) is None   # not 30 °C above the lowest (300) yet
    assert det.update(2.1, [(2.1, 335.0)]) == "flame"


def test_hottest_of_selected_sources():
    store = DataStore()
    store.add("T1", 300, "°C", "temperature")
    store.add("T2", 420, "°C", "temperature")
    store.add("cam_b IR max temp", 510, "°C", "temperature")
    store.add("cam_b IR min temp", 20, "°C", "thermal_camera")
    vals = lambda src: sorted(v for _, v in collect_readings(store, src))  # noqa: E731
    assert vals("both") == [300, 420, 510]
    assert vals("thermocouples") == [300, 420]
    assert vals("thermal") == [510]


def test_settings_from_setup_and_legacy_config(tmp_path):
    cfg = AppConfig()
    cfg.setup.fo_method, cfg.setup.fo_drop_c = "percent", 55
    s = DetectorSettings.from_setup(cfg.setup)
    assert s.method == "percent" and s.drop_c == 55
    assert DetectorSettings.from_setup(asdict(cfg.setup)) == s
    old = tmp_path / "settings.json"
    old.write_text(json.dumps({"setup": {"flame_out_temp_c": 120}}), encoding="utf-8")
    loaded = AppConfig.load(old).setup
    assert loaded.fo_auto_mark and loaded.fo_method == "absolute" and loaded.fo_threshold_c == 120
    assert loaded.fo_min_flame_c <= 120
    old.write_text(json.dumps({"setup": {"flame_out_temp_c": 0}}), encoding="utf-8")
    assert not AppConfig.load(old).setup.fo_auto_mark


# ------------------------------------------------------------------------- search
class FakeTone:
    def __init__(self):
        self.program = None
        self.calls = []

    def set_program(self, schedule, epoch):
        self.program = schedule
        self.calls.append(("program", schedule.steps[0].f_start, schedule.steps[0].v_start))

    def silence(self):
        self.program = None
        self.calls.append(("silence",))


class FakeStore:
    t0 = 0.0

    def __init__(self):
        self.events = []

    def add_event(self, kind, text, t=None):
        self.events.append((kind, text))


class Bench:
    """Fake clock + a flame whose temperature the test controls."""

    def __init__(self, freqs=(39, 40, 41), peak=100, ramp=10, **kw):
        self.t = 0.0
        self.temp = 400.0
        self.tone, self.store = FakeTone(), FakeStore()
        det = FlameoutDetector(DetectorSettings(method="absolute", threshold_c=200, hold_s=0.0, min_flame_c=80))
        self.search = ThresholdSearch(list(freqs), peak, ramp, self.tone, self.store, det,
                                      lambda: [(self.t, self.temp)], pre_roll=1.0, post_roll=2.0, **kw)

    def run(self, until, dt=0.05):
        while self.t < until - 1e-9 and self.search.phase != "done":
            self.search.tick(self.t)
            self.t = round(self.t + dt, 6)
        self.search.tick(self.t)


def test_search_records_volume_and_asks_to_confirm_then_relight():
    b = Bench()
    s = b.search
    b.run(1.0)
    assert s.phase == "ramp" and b.tone.calls[-1] == ("program", 39, 0.0)
    b.run(6.8)                                      # 5.8 s into a 10 s ramp to 100 %
    b.temp = 50.0
    b.run(6.85)
    assert s.phase == "confirm" and b.tone.calls[-1] == ("silence",)
    assert s.prompt["kind"] == "confirm" and s.prompt["frequency"] == 39
    # the flame-out is recorded where the temperature started to fall (last hot tick, 6.75 s),
    # not at the detection (6.8 s, 58 %)
    assert s.prompt["volume"] == pytest.approx(57.5, abs=0.3)
    assert s.prompt["detected_volume"] == pytest.approx(58.0, abs=0.3)
    b.run(9.0)                                      # nobody answered: stays silent and waiting
    assert s.phase == "confirm"
    s.respond("yes")
    b.run(9.05)
    assert s.phase == "relight" and s.prompt["kind"] == "relight" and s.frequency == 40
    r = s.results[0]
    assert r.confirmed and r.volume_pct == pytest.approx(57.5, abs=0.3)
    assert r.t_s == pytest.approx(6.75) and r.detected_t_s == pytest.approx(6.8)
    assert r.detected_volume_pct == pytest.approx(58.0, abs=0.3)
    assert r.detected_by == "auto (start of temperature fall)"
    assert s.steps[0].t_end == pytest.approx(6.8)    # the saved sound still ends at the real cut
    b.temp = 400
    b.run(12.0)
    assert s.phase == "relight"                     # manual continue by default
    s.respond("continue")
    b.run(12.05)
    assert s.phase == "ramp" and b.tone.calls[-1] == ("program", 40, 0.0)


def test_false_alarm_continues_ramp_from_same_volume():
    b = Bench()
    s = b.search
    b.run(4.0)
    b.temp = 150                                    # sensor glitch: looks like a flame-out at ~30 %
    b.run(4.05)
    v = s.prompt["volume"]
    assert v == pytest.approx(29.5, abs=0.3)        # start of the fall
    v_det = s.prompt["detected_volume"]
    assert v_det == pytest.approx(30.0, abs=0.3)
    s.respond("no")
    b.run(4.1)
    # the ramp resumes from the volume really reached before the cut
    assert s.phase == "ramp" and b.tone.calls[-1] == ("program", 39, pytest.approx(v_det))
    b.run(5.0)
    assert s.phase == "ramp"                         # does not re-fire until flame seen again
    b.temp = 400
    b.run(5.5)
    b.temp = 100
    b.run(5.6)
    assert s.phase == "confirm" and s.prompt["volume"] > v
    s.respond("yes")
    b.run(5.65)
    assert s.results[0].false_alarms == 1


def test_false_alarm_rearms_and_finds_the_real_flameout():
    """Trial 21: the flame straightened while the operator answered No; the real flame-out came
    later in the same ramp and was missed because the detector waited for a 'relight' rise."""
    b = Bench()
    s = b.search
    b.run(4.0)
    b.temp = 150                                    # flame bent by the sound: looks like a flame-out
    b.run(4.05)
    assert s.phase == "confirm"
    b.temp = 400                                    # sound off: the flame stands up again
    b.run(6.0)
    s.respond("no")
    b.run(6.1)
    assert s.phase == "ramp"
    b.run(7.0)
    b.temp = 100                                    # now it really goes out
    b.run(7.1)
    assert s.phase == "confirm"
    s.respond("yes")
    b.run(7.15)
    r = s.results[0]
    assert r.extinguished and r.confirmed and r.false_alarms == 1


def _fake_onset(found_after, onset):
    """onset_time() replacement: nothing found until t_det > found_after, then `onset`."""
    return lambda t_from, t_det=None: onset if t_det is not None and t_det > found_after else None


def test_onset_refined_after_the_cut():
    b = Bench()
    s = b.search
    b.search.detector.onset_time = _fake_onset(6.9, 6.3)     # too little fall at the cut, found later
    b.run(6.8)
    b.temp = 50
    b.run(6.85)
    assert s.phase == "confirm"
    v_det = s.prompt["detected_volume"]
    assert s.prompt["volume"] == pytest.approx(v_det)     # not moved yet
    pid = s.prompt_id
    b.run(s._detect["detected_t"] + 1.9)
    assert s.prompt_id == pid
    b.run(s._detect["detected_t"] + 2.1)
    assert s.prompt_id > pid and s.prompt["refined"]
    assert s.prompt["volume"] == pytest.approx(53.0, abs=0.3)    # (6.3 s - 1 s) * 10 %/s
    assert any(kind == "info" and "moved to the start" in text for kind, text in b.store.events)
    s.respond("yes")
    b.run(b.t + 0.05)
    r = s.results[0]
    assert r.volume_pct == pytest.approx(53.0, abs=0.3) and r.t_s == pytest.approx(6.3)
    assert r.detected_by == "auto (start of temperature fall)"
    assert r.detected_volume_pct == pytest.approx(v_det, abs=0.01)


def test_quick_yes_still_refines_the_onset():
    b = Bench()
    s = b.search
    b.search.detector.onset_time = _fake_onset(6.9, 6.3)
    b.run(6.8)
    b.temp = 50
    b.run(6.85)
    b.run(7.5)                                      # answered within 2 s
    s.respond("yes")
    b.run(7.55)
    assert s.results[0].t_s == pytest.approx(6.3)


def test_refine_ignores_onset_after_the_cut_and_manual_flameouts():
    b = Bench()
    s = b.search
    b.search.detector.onset_time = _fake_onset(6.9, 7.5)     # "onset" after the cut: impossible
    b.run(6.8)
    b.temp = 50
    b.run(6.85)
    pid, v = s.prompt_id, s.prompt["volume"]
    b.run(10.0)
    assert s.prompt_id == pid and s.prompt["volume"] == v

    b = Bench()
    s = b.search
    b.search.detector.onset_time = lambda t_from, t_det=None: 2.0
    b.run(3.0)
    s.respond("manual")                             # operator pressed F: never moved
    b.run(3.05)
    pid = s.prompt_id
    b.run(6.0)
    assert s.prompt_id == pid
    s.respond("yes")
    b.run(6.05)
    assert s.results[0].detected_by == "manual" and s.results[0].t_s == pytest.approx(3.0, abs=0.06)


def test_not_extinguished_moves_on_without_relight_and_auto_continue():
    b = Bench(freqs=(20, 21), ramp=4, auto_continue=True, settle_s=1.0)
    s = b.search
    b.run(5.2)                                      # 20 Hz ramp ends at 5 s with the flame burning
    assert s.results[0].volume_pct is None and not s.results[0].extinguished
    assert s.phase == "ramp" and s.frequency == 21 and s.prompt is None
    b.temp = 50
    b.run(6.0)
    s.respond("yes")                                # 21 Hz is the last one: no relight, post-roll
    b.run(6.1)
    assert s.phase == "post"
    b.run(9.0)
    assert s.phase == "done" and not s.stopped
    assert [r.frequency_hz for r in s.results] == [20, 21]


def test_auto_continue_waits_for_flame_to_settle():
    b = Bench(auto_continue=True, settle_s=1.0)
    s = b.search
    b.run(3.0)
    b.temp = 50
    b.run(3.05)
    s.respond("yes")
    b.run(5.0)
    assert s.phase == "relight"                     # still out
    b.temp = 400
    b.run(5.5)
    assert s.phase == "relight"                     # burning, but not yet for 1 s
    b.run(6.2)
    assert s.phase == "ramp" and s.frequency == 40


def test_manual_flameout_and_stop_keep_unconfirmed_result():
    b = Bench()
    s = b.search
    b.run(3.0)
    s.respond("manual")
    b.run(3.05)
    assert s.phase == "confirm" and s.prompt["by"] == "manual"
    s.respond("stop")
    b.run(3.1)
    assert s.phase == "done" and s.stopped
    assert len(s.results) == 1 and not s.results[0].confirmed and s.results[0].detected_by == "manual"


def test_onset_below_10_percent_keeps_detection():
    b = Bench()
    s = b.search
    b.run(1.5)                                      # ramp started at 1.0 s: about 5 % now
    b.temp = 50
    b.run(1.55)
    assert s.phase == "confirm" and s.prompt["volume"] == pytest.approx(5.0, abs=0.3)
    s.respond("yes")
    b.run(1.6)
    r = s.results[0]
    assert r.detected_by == "auto" and r.t_s == pytest.approx(1.5)
    assert r.volume_pct == pytest.approx(r.detected_volume_pct)


def test_manual_flameout_has_no_onset_shift():
    b = Bench()
    s = b.search
    b.run(3.0)
    s.respond("manual")
    b.run(3.05)
    s.respond("yes")
    b.run(3.1)
    r = s.results[0]
    assert r.detected_by == "manual" and r.t_s == pytest.approx(3.0)
    assert r.volume_pct == pytest.approx(20.0, abs=0.6)


def test_saved_schedule_matches_what_was_played():
    b = Bench(freqs=(39, 40))
    s = b.search
    b.run(4.0)
    b.temp = 150
    b.run(4.05)
    s.respond("no")
    b.run(5.0)
    b.temp = 400
    b.run(5.5)
    b.temp = 50
    b.run(6.0)
    s.respond("yes")
    b.run(6.1)
    b.temp = 400
    b.run(8.0)
    s.respond("continue")
    b.run(30.0)
    sch = s.build_schedule(b.t)
    assert sch.volume_mode == SEARCH_VOLUME
    assert [st.f_start for st in sch.steps] == [39, 39, 40]
    st0, st1, st2 = sch.steps
    assert st0.v_start == 0 and st1.v_start == pytest.approx(st0.v_end)
    assert st2.v_end == 100 and st2.t_end - st2.t_start == pytest.approx(10, abs=0.06)
    # volume follows the ramp (rate 10 %/s), silence in the pauses
    mid = (st0.t_start + st0.t_end) / 2
    assert sch.amplitude_at(mid) == pytest.approx((mid - st0.t_start) * 0.1, abs=1e-6)
    pause = (st1.t_end + st2.t_start) / 2
    assert sch.amplitude_at(pause) == 0 and sch.frequency_at(pause) == 0 and sch.phase_at(pause) == "pause"
    times = np.linspace(0, b.t, 3001)
    f, g = sch.signal_at(times)
    assert f == pytest.approx([sch.frequency_at(t) for t in times])
    assert g == pytest.approx([sch.amplitude_at(t) for t in times])
    restored = Schedule.from_dict(json.loads(json.dumps(sch.to_dict())))
    assert restored.amplitude_at(mid) == pytest.approx(sch.amplitude_at(mid))
    assert restored.ramp_s == 10 and "Extinguish search" in restored.summary()
    audio, _, gain = render_program(restored, np.arange(0, b.t, 1 / 8000), rate=8000)
    assert np.abs(audio).max() <= 1.0 and gain.max() == pytest.approx(1.0, abs=0.01)


def test_empty_search_schedule_is_silent():
    b = Bench()
    sch = b.search.build_schedule(0.5)
    f, g = sch.signal_at(np.array([0.0, 0.2]))
    assert not f.any() and not g.any() and sch.amplitude_at(0.2) == 0


def test_pause_after_peak_without_flameout():
    b = Bench(freqs=(20, 21), ramp=4, pause_s=3)
    s = b.search
    b.run(5.2)                                      # 20 Hz ramp ends at 5 s with the flame burning
    assert s.phase == "pause" and s.prompt["kind"] == "pause" and s.prompt["frequency"] == 21
    assert b.tone.calls[-1] == ("silence",)
    assert any(kind == "step" and text.startswith("Pause 3 s") for kind, text in b.store.events)
    assert "pause - flame settling" in s.status(b.t)
    b.run(7.9)
    assert s.phase == "pause"
    b.run(8.2)
    assert s.phase == "ramp" and s.frequency == 21 and b.tone.calls[-1] == ("program", 21, 0.0)
    assert s._seg.t_start == pytest.approx(8.0)
    r = s.results[0]
    assert not r.extinguished and r.detected_by == "ramp end"


def test_pause_after_confirmed_flameout_and_continue():
    b = Bench(pause_s=2)
    s = b.search
    b.run(3.0)
    b.temp = 50
    b.run(3.05)
    assert s.phase == "confirm"
    s.respond("yes")
    b.run(3.1)
    assert s.phase == "relight" and s.frequency == 40
    b.temp = 400
    b.run(4.0)
    assert s.phase == "relight"                     # manual continue by default
    s.respond("continue")
    b.run(4.05)
    assert s.phase == "pause" and s.prompt["kind"] == "pause" and s.prompt["frequency"] == 40
    b.run(5.9)
    assert s.phase == "pause"
    b.run(6.1)
    assert s.phase == "ramp" and b.tone.calls[-1] == ("program", 40, 0.0)


def test_pause_can_be_skipped_and_ignores_detector():
    b = Bench(freqs=(20, 21), ramp=4, pause_s=5)
    s = b.search
    b.run(5.2)
    assert s.phase == "pause" and len(s.results) == 1
    b.temp = 50                                     # the detector would fire, but the pause ignores it
    b.run(6.0)
    assert s.phase == "pause" and len(s.results) == 1
    s.respond("continue")
    b.run(6.05)
    assert s.phase == "ramp" and s.frequency == 21 and b.tone.calls[-1] == ("program", 21, 0.0)


def test_auto_continue_does_not_pause_twice():
    b = Bench(auto_continue=True, settle_s=1.0, pause_s=5)
    s = b.search
    b.run(3.0)
    b.temp = 50
    b.run(3.05)
    s.respond("yes")
    b.run(3.1)
    assert s.phase == "relight"
    b.temp = 400
    b.run(4.0)
    assert s.phase == "relight"                     # burning, but not yet for 1 s
    b.run(4.2)
    assert s.phase == "ramp" and s.frequency == 40 and b.tone.calls[-1] == ("program", 40, 0.0)
    assert not any(text.startswith("Pause") for _, text in b.store.events)


def test_stop_during_pause():
    b = Bench(freqs=(20, 21), ramp=4, pause_s=3)
    s = b.search
    b.run(5.2)
    assert s.phase == "pause"
    s.respond("stop")
    b.run(5.25)
    assert s.phase == "done" and s.prompt is None and s.stopped


# ----------------------------------------------------- reports from a synthetic session
def synthetic_run(run_dir: Path, nozzle="Cone A", trial=1, needed=None):
    needed = needed or {39: 58.0, 40: 56.0, 41: None}
    b = Bench(freqs=tuple(needed))
    s = b.search
    rate = 10.0     # %/s with peak 100, ramp 10
    t = 1.0
    store = DataStore()
    store.reset(t0=0.0, recording=True)
    for f, vol in needed.items():
        b.run(t + (vol / rate if vol else 10.2))
        if vol is not None:
            b.temp = 50
            b.run(b.t + 0.05)
            s.respond("yes")
            b.run(b.t + 0.05)
            b.temp = 400
            b.run(b.t + 1)
            s.respond("continue")
            b.run(b.t + 0.05)
        t = b.t
    b.run(b.t + 3)
    duration = b.t
    sch = s.build_schedule(duration)
    times = np.arange(0, duration, 0.1)
    for x in times:
        store.add("T1", 400.0, "°C", "temperature", "MCU", t=float(x))
        store.add("Volume", sch.amplitude_at(x) * 100, "%", "signal", "Generator", t=float(x))
        store.add("Frequency", sch.frequency_at(x), "Hz", "signal", "Generator", t=float(x))
    for kind, text in b.store.events:
        store.add_event(kind, text, t=1.0)
    cfg = AppConfig()
    cfg.setup.nozzle, cfg.setup.trial, cfg.setup.test_type = nozzle, trial, "extinguish_search"
    cfg.setup.report_video = False
    meta = {"started": "2026-11-09T10:00:00", "aborted": False, "test_type": "extinguish_search",
            "flameout_detection": "test", "thresholds": [r.to_dict() for r in s.results]}
    run_dir.mkdir(parents=True)
    save_session(run_dir, meta, asdict(cfg.setup), sch, store.export(), {}, duration)
    from sonicfire.reports.thresholds import write_thresholds_csv
    write_thresholds_csv(run_dir, meta["thresholds"], asdict(cfg.setup))
    return run_dir


def test_variable_length_session_regenerates_reports(tmp_path):
    from sonicfire.reports import generate_all
    from sonicfire.reports.video_report import _tone_wav
    run = synthetic_run(tmp_path / "run1")
    files = generate_all(run)
    names = {Path(f).name for f in files}
    assert {"data.csv", "thresholds.csv", "report.xlsx", "report.pdf"} <= names
    assert not (run / "report_errors.txt").exists()
    with open(run / "thresholds.csv", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [r["frequency_hz"] for r in rows] == ["39", "40", "41"]
    assert rows[1]["design"] == "Cone A" and rows[2]["volume_pct"] == "" and "not extinguished" in rows[2]["result"]
    from openpyxl import load_workbook
    wb = load_workbook(run / "report.xlsx")
    assert "Thresholds" in wb.sheetnames
    s = load_session(run)
    assert s.schedule.volume_mode == SEARCH_VOLUME and len(s.schedule.steps) == 3
    vol = s.channels["Volume"]
    expect = np.array([s.schedule.amplitude_at(t) * 100 for t in vol.t])
    assert np.allclose(vol.v, expect)
    # the report soundtrack renders from the saved schedule (variable length, pauses silent)
    _tone_wav(s, tmp_path / "tone.wav", rate=8000)
    import wave
    with wave.open(str(tmp_path / "tone.wav")) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32767
    assert len(pcm) == int(s.duration * 8000)
    st0, st1 = s.schedule.steps[:2]
    pause = pcm[int((st0.t_end + 0.05) * 8000):int((st1.t_start - 0.05) * 8000)]
    assert pause.size and np.abs(pause).max() < 1e-3
    loud = pcm[int((st0.t_end - 0.5) * 8000):int((st0.t_end - 0.1) * 8000)]
    assert np.abs(loud).max() > 0.4


def test_compare_designs_aggregation(tmp_path):
    from sonicfire.reports import compare
    synthetic_run(tmp_path / "runs" / "a1", "Cone A", 1, {39: 58.0, 40: 56.0, 41: None})
    synthetic_run(tmp_path / "runs" / "a2", "Cone A", 2, {39: 62.0, 40: 50.0, 41: 70.0})
    synthetic_run(tmp_path / "runs" / "b1", "Flat B", 1, {39: 40.0, 40: 45.0})
    files = compare.find_threshold_files([tmp_path / "runs"])
    assert len(files) == 3
    assert len(compare.find_threshold_files([tmp_path / "runs" / "a1", tmp_path / "runs"])) == 3  # no duplicates
    designs = compare.aggregate(compare.read_thresholds(files))
    assert list(designs) == ["Cone A", "Flat B"]
    a = designs["Cone A"]
    assert a.freqs[40].mean == pytest.approx(53, abs=1) and a.freqs[40].lo == pytest.approx(50, abs=1)
    assert a.freqs[41].volumes == [pytest.approx(70, abs=1)] and a.freqs[41].not_extinguished == 1
    assert a.best().frequency_hz == 40 and designs["Flat B"].best().frequency_hz == 39
    header, rows = compare.summary_rows(designs)
    assert rows[0][:2] == ["Cone A", "40"] and rows[0][3] == 2
    png = compare.write_png(designs, tmp_path / "cmp.png")
    out_csv = compare.write_csv(designs, tmp_path / "cmp.csv")
    assert png.stat().st_size > 1000
    detail = list(csv.reader(open(out_csv, encoding="utf-8-sig")))
    assert detail[0][0] == "design" and sum(1 for r in detail if r[-1] == "yes") == 2


def test_runner_saves_variable_length_search_session(tmp_path, monkeypatch):
    """Whole TestRunner path in search mode; no audio device is opened, reports are stubbed."""
    import time
    from sonicfire.core import runner as runner_mod
    from sonicfire.devices.tone import ToneGenerator
    monkeypatch.setattr(runner_mod, "generate_reports", lambda run_dir, progress: [])
    tone = ToneGenerator()
    tone.start = lambda device="": True
    store = DataStore()
    cfg = AppConfig()
    s = cfg.setup
    s.test_type, s.freq_spec, s.search_ramp_s, s.amplitude_pct = "extinguish_search", "40, 41", 0.4, 50
    s.pre_roll_s, s.post_roll_s, s.output_dir = 0.1, 0.1, str(tmp_path)
    s.search_pause_s = 0.2                      # short settle pause between the two frequencies
    s.search_peak_mode = "off"                  # one saved Step per ramp (hold mode adds a hold Step)
    r = runner_mod.TestRunner(store, tone, None, [], [])
    r.start(cfg)
    deadline = time.time() + 10
    while r.state not in ("done", "error") and time.time() < deadline:
        time.sleep(0.05)
    assert r.state == "done", r.error
    sess = load_session(r.run_dir)
    assert sess.schedule.volume_mode == SEARCH_VOLUME and [st.f_start for st in sess.schedule.steps] == [40, 41]
    first, second = sess.schedule.steps
    assert second.t_start - first.t_end >= 0.19      # silent settle pause between the frequencies
    assert sess.meta["test_type"] == "extinguish_search"
    assert [t["extinguished"] for t in sess.meta["thresholds"]] == [False, False]   # no sensors: never fires
    assert (r.run_dir / "thresholds.csv").exists()
    vol = sess.channels["Volume"]
    assert 40 < vol.v.max() <= 50.01 and vol.v[-1] == 0
