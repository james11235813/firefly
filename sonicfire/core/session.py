"""Saved test run (session.json + camera files) and helpers used by reports."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .schedule import Schedule

SESSION_FILE = "session.json"


def safe_name(s: str) -> str:
    s = re.sub(r"[^\w\-. ]+", "_", s.strip()) or "run"
    return re.sub(r"\s+", "_", s)[:60]


@dataclass
class ChannelData:
    name: str
    unit: str
    group: str
    source: str
    t: np.ndarray
    v: np.ndarray

    def value_at(self, times: np.ndarray, hold_s: float = 2.0) -> np.ndarray:
        """Sample-and-hold resample; NaN before first sample or after a gap > hold_s."""
        if self.t.size == 0:
            return np.full(times.shape, np.nan)
        idx = np.searchsorted(self.t, times, side="right") - 1
        out = np.where(idx >= 0, self.v[np.clip(idx, 0, None)], np.nan)
        age = times - self.t[np.clip(idx, 0, None)]
        out[(idx < 0) | (age > hold_s)] = np.nan
        return out

    def between(self, a: float, b: float) -> np.ndarray:
        m = (self.t >= a) & (self.t < b)
        return self.v[m]


@dataclass
class Session:
    run_dir: Path
    meta: dict
    setup: dict
    schedule: Schedule
    channels: dict[str, ChannelData]
    events: list[dict]
    cameras: dict = field(default_factory=dict)
    duration: float = 0.0
    serial_packets: list[dict] = field(default_factory=list)

    def group(self, g: str) -> list[ChannelData]:
        return [c for c in self.channels.values() if c.group == g]

    @property
    def title(self) -> str:
        return f"{self.setup.get('test_name', 'Test')} - {self.setup.get('nozzle', '')}"


def save_session(run_dir: Path, meta: dict, setup: dict, schedule: Schedule, store_export: dict,
                 cameras: dict, duration: float) -> Path:
    data = {
        "format": "sonicfire-session/1",
        "meta": meta,
        "setup": setup,
        "schedule": schedule.to_dict(),
        "duration": duration,
        "cameras": cameras,
        "channels": store_export["channels"],
        "events": store_export["events"],
        "serial_packets": store_export.get("serial_packets", []),
    }
    path = run_dir / SESSION_FILE
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    if data["serial_packets"]:
        (run_dir / "serial_packets.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in data["serial_packets"]), encoding="utf-8")
    return path


def load_session(run_dir: Path | str) -> Session:
    run_dir = Path(run_dir)
    if run_dir.is_file():
        run_dir = run_dir.parent
    data = json.loads((run_dir / SESSION_FILE).read_text(encoding="utf-8"))
    chans = {}
    for name, c in data["channels"].items():
        chans[name] = ChannelData(name, c.get("unit", ""), c.get("group", "other"), c.get("source", ""),
                                  np.asarray(c["t"], float), np.asarray(c["v"], float))
    sched = Schedule.from_dict(data["schedule"])
    if "peak_amplitude_pct" not in data["schedule"]:
        sched.peak_amplitude_pct = float(data.get("setup", {}).get("amplitude_pct", 80.0))
    return Session(run_dir, data.get("meta", {}), data.get("setup", {}), sched, chans,
                   data.get("events", []), data.get("cameras", {}),
                   float(data.get("duration") or sched.total), data.get("serial_packets", []))


def channel_label(c: ChannelData) -> str:
    if "unsigned current; calculated power" in c.source:
        return {"Current": "Current (unsigned)", "Power": "Power (calculated)"}.get(c.name, c.name)
    return c.name


def channel_order(s: Session) -> list[ChannelData]:
    order = {"temperature": 0, "sound": 1, "power": 2, "mcu": 3, "other": 4}
    pw = {"Voltage": 0, "Current": 1, "Power": 2}

    def key(c: ChannelData):
        m = re.match(r"([A-Z]+)(\d+)$", c.name)
        num = int(m.group(2)) if m else 0
        return order.get(c.group, 9), pw.get(c.name, 0), m.group(1) if m else c.name, num
    return sorted(s.channels.values(), key=key)
