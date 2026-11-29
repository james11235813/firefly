"""Detector reading history and walking a flame-out back to the fall's onset."""
import json
from pathlib import Path

import pytest

from sonicfire.core.flameout import DetectorSettings, FlameoutDetector

CASES = json.loads(
    (Path(__file__).with_name("data") / "flameout_onset_cases.json").read_text(encoding="utf-8")
)["cases"]


def make_detector():
    return FlameoutDetector(DetectorSettings(method="drop", drop_c=80.0, hold_s=0.5,
                                             peak_window_s=10.0, min_flame_c=80.0, stale_s=1.5))


@pytest.mark.parametrize("case", CASES, ids=[c["label"] for c in CASES])
def test_real_case_onset(case):
    det = make_detector()
    t_fire = None
    for t, v in zip(case["t"], case["v"]):
        if det.update(t, [(t, v)]) == "out" and t_fire is None:
            t_fire = t
    t_det = case["t_det"] if t_fire is None else t_fire
    assert det.onset_time(case["t_from"], t_det) == pytest.approx(case["expected_onset_t"], abs=0.05)


def test_repeated_sample_is_stored_once():
    det = make_detector()
    det.update(10.0, [(10.0, 100.0)])
    det.update(10.05, [(10.0, 100.0)])
    assert len(det._samples) == 1


def test_onset_time_none_before_any_flame_out():
    det = make_detector()
    assert det.onset_time(0.0) is None


def test_rearm_keeps_samples_reset_clears_them():
    det = make_detector()
    det.update(10.0, [(10.0, 100.0)])
    det.rearm()
    assert len(det._samples) == 1
    det.reset()
    assert not det._samples


def test_samples_older_than_history_window_are_dropped():
    det = make_detector()
    det.update(0.0, [(0.0, 100.0)])
    det.update(25.0, [(25.0, 100.0)])
    assert list(det._samples) == [(25.0, 100.0)]
    det.update(46.0, [])
    assert not det._samples
