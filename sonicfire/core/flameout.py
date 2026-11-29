"""Flame-out detection from temperature readings.

Pure logic - no Qt, no devices, no clock of its own - so it can be unit-tested with
synthetic temperature traces and reused by the live "Test flame-out" button, the normal
test program (auto-marking) and the "Find extinguish volume" search.

How it works, in plain words
----------------------------
* Every update takes the newest reading of each selected sensor (thermocouples and/or the
  thermal camera's IR max) and keeps only readings younger than ``stale_s``. The hottest of
  them is the *value* that is compared. No fresh reading at all -> state NO DATA; nothing
  fires and the hold timer starts again.
* The detector has two states: FLAME (armed - a flame is burning) and OUT. It starts in OUT
  ("no flame seen yet") and must see a flame before it can report a flame-out.
* FLAME -> OUT ("flame-out", reported once) when the *out condition* stays true for ``hold_s``:
    - absolute: value < threshold_c
    - drop:     value <= (highest value of the last peak_window_s seconds) - drop_c
    - percent:  value <= percent % of that recent peak (°C)
  and the value falls steadily: if it climbs back ``flicker_c`` or more above its lowest point
  since the hold began, the hold starts again. Sound can bend a burning flame away from the hottest
  spot (a big drop) but it keeps flickering; a dead wick only cools smoothly.
* After a false alarm, confirm_flame() arms the detector again at once (the flame never went out);
  it fires again only after a sign of a live flame - the value back above the limit, or flicker.
* OUT -> FLAME (re-armed, e.g. after relighting) when, for ``hold_s``, the value is at least
  min_flame_c (absolute: also at least threshold_c) and has risen rearm_rise_c above the
  lowest value seen since the flame-out. The recent-peak memory restarts from the new flame.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from .flameout_onset import find_onset

FLAME, OUT, NO_DATA = "flame", "out", "no_data"
STATE_LABELS = {FLAME: "FLAME", OUT: "OUT", NO_DATA: "NO DATA"}

SOURCES = {
    "both": "Thermocouples + thermal camera",
    "thermocouples": "Thermocouples only",
    "thermal": "Thermal camera (IR max) only",
}
METHODS = {
    "drop": "Drop from recent peak (°C)",
    "percent": "Below % of recent peak",
    "absolute": "Below a fixed temperature",
}
THERMAL_PREFIXES = ("cam_a ", "cam_b ")
ONSET_HISTORY_S = 20.0


@dataclass
class DetectorSettings:
    source: str = "both"
    method: str = "drop"
    threshold_c: float = 150.0
    drop_c: float = 80.0
    percent: float = 60.0
    peak_window_s: float = 10.0
    hold_s: float = 0.5
    stale_s: float = 1.5
    min_flame_c: float = 80.0
    rearm_rise_c: float = 30.0
    flicker_c: float = 1.0      # a burning flame flickers: climbing back this much restarts the hold (0 = off)

    @classmethod
    def from_setup(cls, setup) -> "DetectorSettings":
        """Read the fo_* fields of a TestSetup (object or the dict saved in session.json)."""
        get = setup.get if isinstance(setup, dict) else lambda k, d: getattr(setup, k, d)
        d = cls()
        return cls(**{k: type(v)(get(f"fo_{k}", v)) for k, v in d.__dict__.items()})

    def describe(self) -> str:
        src = {"both": "thermocouples + IR max", "thermocouples": "thermocouples",
               "thermal": "thermal camera IR max"}.get(self.source, self.source)
        if self.method == "absolute":
            rule = f"falls below {self.threshold_c:g} °C"
        elif self.method == "percent":
            rule = f"falls below {self.percent:g} % of its peak of the last {self.peak_window_s:g} s"
        else:
            rule = f"falls {self.drop_c:g} °C below its peak of the last {self.peak_window_s:g} s"
        return f"Flame out when the hottest reading ({src}) {rule} for {self.hold_s:g} s"


def is_thermal(name: str) -> bool:
    return name.startswith(THERMAL_PREFIXES)


def collect_readings(store, source: str = "both") -> list[tuple[float, float]]:
    """Latest (t, value) of each temperature channel chosen by `source`."""
    out = []
    for name in store.names("temperature"):
        thermal = is_thermal(name)
        if (source == "thermocouples" and thermal) or (source == "thermal" and not thermal):
            continue
        last = store.latest(name)
        if last is not None:
            out.append(last)
    return out


class FlameoutDetector:
    """Feed it with update(now, readings); it returns "out" / "flame" on a state change."""

    def __init__(self, settings: DetectorSettings | None = None):
        self.settings = settings or DetectorSettings()
        self.reset()

    def reset(self):
        """Forget everything: back to OUT / no flame seen yet."""
        self._armed = OUT
        self._history: deque[tuple[float, float]] = deque()
        self._samples: deque[tuple[float, float]] = deque()
        self._pending_since: float | None = None
        self._pending_min = 0.0              # lowest value since the hold started
        self._need_life = False              # after confirm_flame(): wait for a sign of a live flame
        self._life_min: float | None = None
        self._min_since_out: float | None = None
        self.state = NO_DATA
        self.value: float | None = None     # hottest fresh reading
        self.limit: float | None = None     # what `value` is compared with right now
        self.peak: float | None = None      # recent peak (relative methods)
        self.flame_seen = False             # a flame was detected at least once
        self.flame_since: float | None = None   # time the current FLAME state began
        self.last_out_t: float | None = None

    def rearm(self):
        """After a false alarm: wait until the flame is seen again before firing again."""
        self._armed = OUT
        self._pending_since = None
        self._need_life = False
        self._min_since_out = self.value
        self._history.clear()
        if self.state != NO_DATA:
            self.state = OUT

    def confirm_flame(self):
        """The operator says the flame still burns (false alarm): arm again at once.

        The recent-peak memory is kept, so a later real flame-out is still measured from the
        burning flame's peak. (rearm() would wait for a 'relight' rise that never comes when the
        flame never went out.)"""
        self._pending_since = None
        self._min_since_out = None
        self._armed = FLAME
        self._need_life = True      # fire only after a sign of a live flame (above the limit, or flicker)
        self._life_min = self.value
        self.flame_seen = True
        self.flame_since = self._history[-1][0] if self._history else None
        if self.peak is not None:
            self.limit = self._limit(self.peak)
        if self.state != NO_DATA:
            self.state = FLAME

    @property
    def armed(self) -> bool:
        return self._armed == FLAME

    @property
    def pending(self) -> float:
        """Seconds the next transition's condition has been true (0 = none)."""
        return 0.0 if self._pending_since is None or not self._history else \
            max(0.0, self._history[-1][0] - self._pending_since)

    def _limit(self, peak: float) -> float:
        s = self.settings
        if s.method == "absolute":
            return s.threshold_c
        if s.method == "percent":
            return peak * s.percent / 100.0
        return peak - s.drop_c

    def _flame_limit(self) -> float:
        s = self.settings
        lim = s.min_flame_c
        if s.method == "absolute":
            lim = max(lim, s.threshold_c)
        if self._min_since_out is not None:
            lim = max(lim, self._min_since_out + s.rearm_rise_c)
        return lim

    def update(self, now: float, readings) -> str | None:
        s = self.settings
        fresh = [(t, v) for t, v in readings
                 if v is not None and math.isfinite(v) and now - t <= s.stale_s]
        if not fresh:
            while self._samples and self._samples[0][0] < now - ONSET_HISTORY_S:
                self._samples.popleft()
            self.state = NO_DATA
            self.value = None
            self._pending_since = None
            return None
        t_hot, value = max(fresh, key=lambda tv: tv[1])
        self.value = value
        self._history.append((now, value))
        while self._history and self._history[0][0] < now - s.peak_window_s:
            self._history.popleft()
        self.peak = max(v for _, v in self._history)
        if not self._samples or t_hot > self._samples[-1][0]:
            self._samples.append((t_hot, value))
        elif t_hot == self._samples[-1][0] and value != self._samples[-1][1]:
            self._samples[-1] = (t_hot, value)      # same moment, newer value: keep the latest
        while self._samples and self._samples[0][0] < now - ONSET_HISTORY_S:
            self._samples.popleft()

        if self._armed == FLAME:
            self.limit = self._limit(self.peak)
            condition = value < self.limit if s.method == "absolute" else value <= self.limit
            if self._need_life:
                # After a false alarm: a steady low reading (sensor glitch) must not fire again at once.
                lo = value if self._life_min is None else min(self._life_min, value)
                if not condition or (s.flicker_c > 0 and value >= lo + s.flicker_c):
                    self._need_life = False
                else:
                    self._life_min = lo
                    condition = False
        else:
            if self._min_since_out is not None:     # None = cold start: no rise needed
                self._min_since_out = min(self._min_since_out, value)
            self.limit = self._flame_limit()
            condition = value >= self.limit

        event = None
        if condition:
            if self._pending_since is None:
                self._pending_since = now
                self._pending_min = value
            elif self._armed == FLAME and s.flicker_c > 0 and value >= self._pending_min + s.flicker_c:
                # The reading climbed back up: a flame bent by the sound flickers, a dead wick only
                # cools. Still burning - the hold starts again.
                self._pending_since = now
                self._pending_min = value
            else:
                self._pending_min = min(self._pending_min, value)
            if now - self._pending_since >= s.hold_s:
                event = self._switch(now, value)
        else:
            self._pending_since = None
        self.state = self._armed
        return event

    def onset_time(self, t_from: float, t_det: float | None = None) -> float | None:
        """Time the final temperature fall began, or None if it cannot be found.

        Uses the hottest reading of each sensor sample kept for the last ``ONSET_HISTORY_S``
        seconds. ``t_det`` defaults to the last reported flame-out time.
        """
        if t_det is None:
            t_det = self.last_out_t
            if t_det is None:
                return None
        samples = [(t, v) for t, v in self._samples if t_from - 1e-9 <= t <= t_det + 1e-9]
        if len(samples) < 4:
            return None
        ts = [t for t, _ in samples]
        vs = [v for _, v in samples]
        i = find_onset(ts, vs, t_det, t_from)
        return None if i is None else float(ts[i])

    def _switch(self, now: float, value: float) -> str:
        self._pending_since = None
        if self._armed == FLAME:
            self._armed = OUT
            self._min_since_out = value
            self.flame_since = None
            self.last_out_t = now
            self.limit = self._flame_limit()
            return "out"
        self._armed = FLAME
        self.flame_seen = True
        self.flame_since = now
        self._history.clear()
        self._history.append((now, value))
        self.peak = value
        self.limit = self._limit(value)
        return "flame"

    def status_text(self, unit: str = "°C") -> str:
        """Short live description: value vs the limit it is compared with."""
        if self.state == NO_DATA or self.value is None:
            return "No fresh temperature readings"
        lim = self.limit if self.limit is not None else float("nan")
        if self.state == FLAME:
            return f"{self.value:.0f} {unit} - flame-out below {lim:.0f} {unit}"
        what = "flame back at" if self.flame_seen else "flame seen at"
        return f"{self.value:.0f} {unit} - {what} ≥ {lim:.0f} {unit}"
