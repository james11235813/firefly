"""Thread-safe time series store shared by all instrument drivers.

All timestamps are seconds on the host monotonic clock (time.perf_counter)
relative to `t0`. When a test starts the store is reset so t=0 is the moment
recording begins; every device and both cameras use that same reference.
"""
from __future__ import annotations

import bisect
import threading
import time
from dataclasses import dataclass, field

import numpy as np

LIVE_BUFFER_S = 180.0   # history kept while idle (not recording)


@dataclass
class Channel:
    name: str
    unit: str
    group: str          # temperature | sound | power | signal | other
    source: str
    t: list = field(default_factory=list)
    v: list = field(default_factory=list)


@dataclass
class Event:
    t: float
    kind: str           # sync | step | mark | flameout | info | warning
    text: str

    def to_dict(self) -> dict:
        return {"t": self.t, "kind": self.kind, "text": self.text}


class DataStore:
    def __init__(self):
        self._lock = threading.RLock()
        self.channels: dict[str, Channel] = {}
        self.events: list[Event] = []
        self.serial_packets: list[dict] = []
        self.t0 = time.perf_counter()
        self.recording = False
        self._last_trim = 0.0
        self.listeners = []     # callables(event) for UI log

    # -- time ---------------------------------------------------------------
    def now(self) -> float:
        return time.perf_counter() - self.t0

    def to_rel(self, perf_t: float) -> float:
        return perf_t - self.t0

    def reset(self, t0: float | None = None, recording: bool = True):
        with self._lock:
            self.t0 = time.perf_counter() if t0 is None else t0
            for ch in self.channels.values():
                ch.t.clear()
                ch.v.clear()
            self.events.clear()
            self.serial_packets.clear()
            self._last_trim = 0.0
            self.recording = recording

    # -- writes -------------------------------------------------------------
    def add(self, name: str, value: float, unit: str = "", group: str = "other",
            source: str = "", t: float | None = None):
        if t is None:
            t = self.now()
        with self._lock:
            ch = self.channels.get(name)
            if ch is None:
                ch = Channel(name, unit, group, source)
                self.channels[name] = ch
            if ch.t and t < ch.t[-1]:
                t = ch.t[-1]
            ch.t.append(t)
            ch.v.append(float(value))
            if not self.recording and t - self._last_trim > 5.0:
                self._trim(t)

    def add_serial_packet(self, record: dict):
        with self._lock:
            self.serial_packets.append(record)
            if not self.recording:
                cutoff = record["t"] - LIVE_BUFFER_S
                self.serial_packets[:] = [r for r in self.serial_packets if r["t"] >= cutoff]

    def add_event(self, kind: str, text: str, t: float | None = None) -> Event:
        ev = Event(self.now() if t is None else t, kind, text)
        with self._lock:
            if self.recording or kind in ("warning", "info"):
                self.events.append(ev)
        for cb in list(self.listeners):
            try:
                cb(ev)
            except Exception:
                pass
        return ev

    def _trim(self, now: float):
        self._last_trim = now
        cutoff = now - LIVE_BUFFER_S
        for ch in self.channels.values():
            i = bisect.bisect_left(ch.t, cutoff)
            if i > 0:
                del ch.t[:i]
                del ch.v[:i]

    # -- reads --------------------------------------------------------------
    def latest(self, name: str):
        with self._lock:
            ch = self.channels.get(name)
            if not ch or not ch.t:
                return None
            return ch.t[-1], ch.v[-1]

    def window(self, name: str, t_from: float, t_to: float | None = None):
        with self._lock:
            ch = self.channels.get(name)
            if not ch or not ch.t:
                return np.empty(0), np.empty(0)
            i = max(0, bisect.bisect_left(ch.t, t_from) - 1)
            j = len(ch.t) if t_to is None else bisect.bisect_right(ch.t, t_to)
            return np.asarray(ch.t[i:j]), np.asarray(ch.v[i:j])

    def signature(self, name: str):
        """Cheap atomic change token for live displays."""
        with self._lock:
            ch = self.channels.get(name)
            return (len(ch.t), ch.t[-1], ch.v[-1]) if ch and ch.t else (0, None, None)

    def names(self, group: str | None = None) -> list[str]:
        with self._lock:
            return sorted(n for n, c in self.channels.items() if group is None or c.group == group)

    def meta(self, name: str) -> Channel | None:
        return self.channels.get(name)

    def export(self) -> dict:
        with self._lock:
            return {
                "channels": {
                    n: {"unit": c.unit, "group": c.group, "source": c.source,
                        "t": list(c.t), "v": list(c.v)}
                    for n, c in self.channels.items() if c.t
                },
                "events": [e.to_dict() for e in self.events],
                "serial_packets": list(self.serial_packets),
            }
