"""Frequency schedule parsing and timing.

Frequency spec syntax (comma separated items, units optional):
    "20-30"          -> 20, 21, ... 30 Hz using the default step
    "20-30:2"        -> 20, 22, ... 30 Hz
    "40, 60, 120"    -> discrete frequencies
    "20-30, 50, 100-200:50"  -> mixed
"""
from __future__ import annotations

import math
import re
from functools import cached_property
from dataclasses import dataclass, field

import numpy as np

MODES = ("stepped", "sweep_linear", "sweep_log")
MODE_LABELS = {
    "stepped": "Stepped (dwell per frequency)",
    "sweep_linear": "Continuous sweep (linear)",
    "sweep_log": "Continuous sweep (logarithmic)",
}
VOLUME_LABELS = {
    "constant": "Constant volume",
    "triangle": "0 → peak → 0 (whole program)",
    "triangle_each_step": "0 → peak → 0 (each frequency)",
    "ramp_each_step": "0 → peak, then cut (each frequency)",
}
PER_STEP_VOLUME = ("triangle_each_step", "ramp_each_step")
# "Find extinguish volume" runs: each step stores the volume actually commanded at its start and
# end (v_start/v_end, %); volume is linear in between and cut (CUT_S fade) at the step end.
# Not offered as a normal volume pattern - the threshold search builds these schedules itself.
SEARCH_VOLUME = "ramp_until_out"
DURATION_MODES = {
    "total": "Total for all frequencies",
    "per_frequency": "Per frequency",
}
# The "cut" at the end of each ramp is a 10 ms linear fade instead of an instant drop:
# still a cut to the ear, but no full-scale click (broadband transient) hitting the flame/speaker.
CUT_S = 0.010


def ramp_gain(x, duration):
    """0..1 rising ramp over one step, with a CUT_S fade to zero at its end (x = 0..1)."""
    x = np.clip(x, 0.0, 1.0)
    duration = np.asarray(duration, dtype=float)       # step durations are always > 0
    cut = np.minimum(CUT_S, 0.05 * duration)
    return x * np.clip((1.0 - x) * duration / cut, 0.0, 1.0)


class ScheduleError(ValueError):
    pass


_ITEM = re.compile(
    r"^\s*(?P<a>\d+(?:\.\d+)?)\s*(?:k?hz)?\s*"
    r"(?:-\s*(?P<b>\d+(?:\.\d+)?)\s*(?:k?hz)?\s*(?::\s*(?P<s>\d+(?:\.\d+)?))?)?\s*$",
    re.IGNORECASE,
)


def parse_frequencies(spec: str, default_step: float = 1.0) -> list[float]:
    spec = (spec or "").strip()
    if not spec:
        raise ScheduleError("Frequency field is empty")
    freqs: list[float] = []
    for raw in re.split(r"[;,]", spec):
        if not raw.strip():
            continue
        m = _ITEM.match(raw)
        if not m:
            raise ScheduleError(f"Cannot understand '{raw.strip()}'. Use e.g. 20-30, 20-30:2 or 40,60")
        a = float(m["a"])
        if m["b"] is None:
            freqs.append(a)
            continue
        b = float(m["b"])
        step = float(m["s"]) if m["s"] else float(default_step)
        if step <= 0:
            raise ScheduleError("Step must be > 0")
        n = int(math.floor(abs(b - a) / step + 1e-9))
        if len(freqs) + n + 1 > 5000:
            raise ScheduleError("Too many frequency steps (max 5000)")
        direction = 1 if b >= a else -1
        seq = [round(a + direction * i * step, 6) for i in range(n + 1)]
        if abs(seq[-1] - b) > 1e-6:
            seq.append(b)
        freqs.extend(seq)
    if not freqs:
        raise ScheduleError("No frequencies given")
    for f in freqs:
        if f <= 0 or f > 24000:
            raise ScheduleError(f"Frequency {f:g} Hz is outside 0-24000 Hz")
    if len(freqs) > 5000:
        raise ScheduleError("Too many frequency steps (max 5000)")
    return freqs


@dataclass
class Step:
    index: int
    t_start: float      # seconds relative to recording start
    t_end: float
    f_start: float
    f_end: float        # equals f_start for stepped mode
    v_start: float | None = None    # SEARCH_VOLUME only: commanded volume % at t_start / t_end
    v_end: float | None = None

    @property
    def label(self) -> str:
        if abs(self.f_end - self.f_start) < 1e-9:
            return f"{self.f_start:g} Hz"
        return f"{self.f_start:g}-{self.f_end:g} Hz"

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class Schedule:
    mode: str
    steps: list[Step]
    pre_roll: float
    tone_duration: float
    post_roll: float
    frequencies: list[float] = field(default_factory=list)
    volume_mode: str = "constant"
    peak_amplitude_pct: float = 80.0
    ramp_s: float = 0.0         # SEARCH_VOLUME: time of a full 0 -> peak ramp

    @property
    def tone_start(self) -> float:
        return self.pre_roll

    @property
    def tone_end(self) -> float:
        return self.pre_roll + self.tone_duration

    @property
    def total(self) -> float:
        return self.pre_roll + self.tone_duration + self.post_roll

    @property
    def dwell(self) -> float:
        return self.tone_duration / max(1, len(self.steps))

    def step_at(self, t: float) -> Step | None:
        for s in self.steps:
            if s.t_start <= t < s.t_end:
                return s
        return None

    def frequency_at(self, t: float) -> float:
        """Commanded frequency at time t (0 when no tone is playing)."""
        s = self.step_at(t)
        if s is None:
            return 0.0
        if self.mode == "stepped" or s.t_end <= s.t_start:
            return s.f_start
        x = (t - s.t_start) / (s.t_end - s.t_start)
        if self.mode == "sweep_log" and s.f_start > 0 and s.f_end > 0:
            return s.f_start * (s.f_end / s.f_start) ** x
        return s.f_start + (s.f_end - s.f_start) * x

    def phase_at(self, t: float) -> str:
        if t < self.tone_start:
            return "baseline"
        if t < self.tone_end:
            if self.volume_mode == SEARCH_VOLUME and self.step_at(t) is None:
                return "pause"
            return "tone"
        return "post"

    def amplitude_at(self, t: float) -> float:
        """Commanded linear output amplitude, 0..1; not measured SPL or power."""
        step = self.step_at(t)
        if step is None:
            return 0.0
        peak = self.peak_amplitude_pct / 100.0
        if self.volume_mode == "constant":
            return peak
        if self.volume_mode == SEARCH_VOLUME:
            return float(_search_gain(t, step.t_start, step.t_end, step.v_start, step.v_end))
        start, duration = (step.t_start, step.t_end - step.t_start) if self.volume_mode in PER_STEP_VOLUME else (self.tone_start, self.tone_duration)
        x = (t - start) / duration
        if self.volume_mode == "ramp_each_step":
            return peak * float(ramp_gain(x, duration))
        return peak * max(0.0, 1.0 - abs(2.0 * x - 1.0))

    @cached_property
    def _lookup(self):
        return tuple(np.array(values, dtype=float) for values in (
            [s.t_start for s in self.steps], [s.t_end for s in self.steps],
            [s.f_start for s in self.steps], [s.f_end for s in self.steps]))

    def signal_at(self, times):
        """Vectorized frequency and commanded gain, shared by live/report audio."""
        times = np.asarray(times, dtype=float)
        flat = times.reshape(-1)
        if not self.steps:
            return np.zeros(times.shape), np.zeros(times.shape)
        starts, ends, f0, f1 = self._lookup
        index = np.clip(np.searchsorted(starts, flat, side="right") - 1, 0, len(starts) - 1)
        active = (flat >= starts[index]) & (flat < ends[index])
        x = np.clip((flat - starts[index]) / (ends[index] - starts[index]), 0, 1)
        if self.mode == "stepped":
            frequency = f0[index]
        elif self.mode == "sweep_log":
            frequency = f0[index] * (f1[index] / f0[index]) ** x
        else:
            frequency = f0[index] + (f1[index] - f0[index]) * x
        gain = np.full(flat.shape, self.peak_amplitude_pct / 100.0)
        if self.volume_mode == SEARCH_VOLUME:
            v0 = np.array([s.v_start or 0.0 for s in self.steps])[index]
            v1 = np.array([s.v_end or 0.0 for s in self.steps])[index]
            gain = _search_gain(flat, starts[index], ends[index], v0, v1)
        elif self.volume_mode != "constant":
            position = x if self.volume_mode in PER_STEP_VOLUME else (flat - self.tone_start) / self.tone_duration
            if self.volume_mode == "ramp_each_step":
                gain *= ramp_gain(position, ends[index] - starts[index])
            else:
                gain *= np.clip(1 - np.abs(2 * position - 1), 0, 1)
        return np.where(active, frequency, 0).reshape(times.shape), np.where(active, gain, 0).reshape(times.shape)

    def volume_summary(self) -> str:
        peak = f"{self.peak_amplitude_pct:g}%"
        if self.volume_mode == SEARCH_VOLUME:
            return (f"Volume 0 → {peak} over {self.ramp_s:g} s at each frequency, "
                    "cut when the flame goes out")
        if self.volume_mode == "constant":
            return f"Volume {peak} constant"
        if self.volume_mode == "ramp_each_step":
            return f"Volume 0 → {peak}, then cut, at each frequency"
        suffix = " at each frequency" if self.volume_mode == "triangle_each_step" else " over the program"
        return f"Volume 0 → {peak} → 0{suffix}"

    def summary(self) -> str:
        n = len(self.frequencies)
        if self.volume_mode == SEARCH_VOLUME:
            return f"Extinguish search: {n} frequenc{'ies' if n != 1 else 'y'}, ramp {self.ramp_s:g} s each"
        if self.mode == "stepped":
            return f"{n} step{'s' if n != 1 else ''} x {self.dwell:.2f} s"
        return f"Sweep {self.frequencies[0]:g} -> {self.frequencies[-1]:g} Hz over {self.tone_duration:g} s"

    def to_dict(self) -> dict:
        extra = {"ramp_s": self.ramp_s} if self.volume_mode == SEARCH_VOLUME else {}
        return extra | {
            "mode": self.mode,
            "pre_roll": self.pre_roll,
            "tone_duration": self.tone_duration,
            "post_roll": self.post_roll,
            "frequencies": self.frequencies,
            "steps": [s.to_dict() for s in self.steps],
            "volume_mode": self.volume_mode,
            "peak_amplitude_pct": self.peak_amplitude_pct,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Schedule":
        return cls(
            mode=d["mode"],
            steps=[Step(**s) for s in d["steps"]],
            pre_roll=d["pre_roll"],
            tone_duration=d["tone_duration"],
            post_roll=d["post_roll"],
            frequencies=d.get("frequencies", []),
            volume_mode=d.get("volume_mode", "constant"),
            peak_amplitude_pct=d.get("peak_amplitude_pct", 80.0),
            ramp_s=d.get("ramp_s", 0.0),
        )


def _search_gain(t, t_start, t_end, v_start, v_end):
    """Linear v_start -> v_end % over the step, cut (CUT_S fade) at t_end. Works on arrays."""
    t, t_start, t_end = (np.asarray(x, dtype=float) for x in (t, t_start, t_end))
    v_start = np.asarray(0.0 if v_start is None else v_start, dtype=float)
    v_end = np.asarray(0.0 if v_end is None else v_end, dtype=float)
    duration = np.maximum(t_end - t_start, 1e-9)
    x = np.clip((t - t_start) / duration, 0.0, 1.0)
    cut = np.clip((t_end - t) / np.minimum(CUT_S, 0.05 * duration), 0.0, 1.0)
    return (v_start + (v_end - v_start) * x) / 100.0 * cut


def program_duration(spec: str, step_hz: float, mode: str, duration_mode: str,
                     total_s: float, per_frequency_s: float) -> float:
    """Sound duration in seconds from the chosen duration mode.

    per_frequency: stepped -> seconds for each frequency; sweeps -> seconds per Hz swept.
    """
    if duration_mode == "total":
        return total_s
    if duration_mode != "per_frequency":
        raise ScheduleError(f"Unknown duration mode {duration_mode}")
    if not math.isfinite(per_frequency_s) or per_frequency_s <= 0:
        raise ScheduleError("Time per frequency must be > 0 s")
    if mode == "stepped":
        return per_frequency_s * len(parse_frequencies(spec, step_hz))
    points = parse_frequencies(spec, 1e9)
    span = sum(abs(b - a) for a, b in zip(points, points[1:]))
    if span <= 0:
        raise ScheduleError("A sweep needs a range, e.g. 20-300")
    return per_frequency_s * span


def build_schedule(spec: str, step_hz: float, duration: float, mode: str = "stepped",
                   pre_roll: float = 0.0, post_roll: float = 0.0,
                   volume_mode: str = "constant", amplitude_pct: float = 80.0) -> Schedule:
    if mode not in MODES:
        raise ScheduleError(f"Unknown mode {mode}")
    if duration <= 0:
        raise ScheduleError("Test duration must be > 0 s")
    if volume_mode not in VOLUME_LABELS:
        raise ScheduleError(f"Unknown volume pattern {volume_mode}")
    if not math.isfinite(amplitude_pct) or not 0 <= amplitude_pct <= 100:
        raise ScheduleError("Volume must be between 0 and 100%")
    if volume_mode in PER_STEP_VOLUME and mode != "stepped":
        raise ScheduleError("Volume ramp at each frequency needs Stepped frequency mode")
    # For sweeps only the range end points matter, so a huge step keeps just a and b.
    freqs = parse_frequencies(spec, step_hz if mode == "stepped" else 1e9)
    steps: list[Step] = []
    if mode == "stepped":
        dwell = duration / len(freqs)
        for i, f in enumerate(freqs):
            t0 = pre_roll + i * dwell
            steps.append(Step(i, t0, t0 + dwell, f, f))
    else:
        if len(freqs) < 2:
            raise ScheduleError("A sweep needs a range, e.g. 20-300")
        # Sweep between consecutive listed points; time split by share of the sweep
        # (linear: by Hz distance, log: by octave distance).
        def dist(a: float, b: float) -> float:
            return abs(math.log2(b / a)) if mode == "sweep_log" else abs(b - a)
        anchors = [freqs[0]]
        for f in freqs[1:]:
            if f != anchors[-1]:
                anchors.append(f)
        if len(anchors) < 2:
            raise ScheduleError("A sweep needs two different frequencies")
        segs = list(zip(anchors[:-1], anchors[1:]))
        total = sum(dist(a, b) for a, b in segs) or 1.0
        t = pre_roll
        for i, (a, b) in enumerate(segs):
            dt = duration * dist(a, b) / total
            steps.append(Step(i, t, t + dt, a, b))
            t += dt
        freqs = anchors
    return Schedule(mode, steps, float(pre_roll), float(duration), float(post_roll), freqs,
                    volume_mode, float(amplitude_pct))
