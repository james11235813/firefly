"""Flame-out onset: walking a detection back to the start of the steady temperature fall."""
import json
from pathlib import Path

import numpy as np
import pytest

from sonicfire.core.flameout_onset import find_onset

CASES = json.loads(
    (Path(__file__).with_name("data") / "flameout_onset_cases.json").read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["label"] for c in CASES])
def test_real_case_onset(case):
    t = np.asarray(case["t"], dtype=float)
    v = np.asarray(case["v"], dtype=float)
    i = find_onset(t, v, case["t_det"], case["t_from"])
    assert i is not None
    assert float(t[i]) == pytest.approx(case["expected_onset_t"], abs=1e-6)


def test_small_fall_returns_none():
    t = np.arange(0.0, 2.0, 0.05)
    v = np.linspace(200.0, 190.0, len(t))
    assert find_onset(t, v, t[-1], t[0]) is None


def test_plain_lists_are_accepted():
    t = [0, 1, 2, 3, 4, 5]
    v = [100, 100, 100, 100, 60, 55]
    assert find_onset(t, v, 5, 0) == 3


def test_detection_before_all_samples_returns_none():
    assert find_onset([1.0, 2.0, 3.0], [100.0, 90.0, 80.0], 0.5, 0.0) is None
