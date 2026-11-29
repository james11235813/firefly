"""Derived tables shared by CSV / Excel / PDF reports."""
from __future__ import annotations

import numpy as np

from ..core.session import ChannelData, Session, channel_label, channel_order


def resample_times(s: Session, rate_hz: float = 10.0) -> np.ndarray:
    return np.round(np.arange(0.0, s.duration + 1e-9, 1.0 / rate_hz), 4)


def wide_table(s: Session, rate_hz: float = 10.0):
    """(header, rows) - one row per 1/rate s, every sensor as a column."""
    times = resample_times(s, rate_hz)
    chans = [c for c in channel_order(s) if c.name != "Frequency"]
    header = ["time_s", "phase", "step", "frequency_hz"] + [f"{channel_label(c)} [{c.unit}]" if c.unit else channel_label(c) for c in chans]
    cols = [c.value_at(times) for c in chans]
    rows = []
    for i, t in enumerate(times):
        st = s.schedule.step_at(t)
        rows.append([float(t), s.schedule.phase_at(t), (st.index + 1) if st else "",
                     round(s.schedule.frequency_at(t), 3)] + [_num(col[i]) for col in cols])
    return header, rows


def raw_rows(s: Session):
    header = ["time_s", "source", "channel", "value", "unit", "frequency_hz"]
    rows = []
    for c in channel_order(s):
        for t, v in zip(c.t, c.v):
            rows.append([round(float(t), 4), c.source, c.name, float(v), c.unit, round(s.schedule.frequency_at(t), 3)])
    rows.sort(key=lambda r: r[0])
    return header, rows


def _num(x):
    return "" if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 4)


def _stats(v: np.ndarray):
    if v.size == 0:
        return None
    return float(np.mean(v)), float(np.min(v)), float(np.max(v))


def step_summary(s: Session):
    """Per-step statistics. Returns (header, rows). First row is the baseline."""
    temps = s.group("temperature")
    spl = s.channels.get("SPL")
    pw = {k: s.channels.get(k) for k in ("Voltage", "Current", "Power", "Volume")}
    header = ["Segment", "Frequency [Hz]", "Start [s]", "End [s]"]
    for c in temps:
        header += [f"{c.name} mean [°C]", f"{c.name} change [°C]"]
    if temps:
        header += ["Tmax mean [°C]"]
    if spl is not None:
        header += [f"SPL mean [{spl.unit}]", f"SPL max [{spl.unit}]"]
    for k, c in pw.items():
        if c is not None:
            header += [f"{channel_label(c)} mean [{c.unit}]"]
    if pw.get("Power") is not None:
        header += ["Energy [J]"]
    header += ["Events"]

    segs = []
    if s.schedule.pre_roll > 0:
        segs.append(("Baseline", "-", 0.0, s.schedule.tone_start))
    for st in s.schedule.steps:
        segs.append((f"Step {st.index + 1}", st.label.replace(" Hz", ""), st.t_start, st.t_end))
    if s.schedule.post_roll > 0:
        segs.append(("Post", "-", s.schedule.tone_end, s.duration))

    rows = []
    for name, freq, a, b in segs:
        row = [name, freq, round(a, 3), round(b, 3)]
        for c in temps:
            v = c.between(a, b)
            if v.size:
                row += [round(float(v.mean()), 2), round(float(v[-1] - v[0]), 2)]
            else:
                row += ["", ""]
        if temps:
            row.append(_tmax_mean(temps, a, b))
        if spl is not None:
            st = _stats(spl.between(a, b))
            row += [round(st[0], 2), round(st[2], 2)] if st else ["", ""]
        for k, c in pw.items():
            if c is not None:
                st = _stats(c.between(a, b))
                row.append(round(st[0], 4) if st else "")
        if pw.get("Power") is not None:
            row.append(round(_energy(pw["Power"], a, b), 3))
        evs = [e["text"] for e in s.events if a <= e["t"] < b and e["kind"] in ("mark", "flameout")]
        row.append("; ".join(evs))
        rows.append(row)
    return header, rows


def _tmax_mean(temps: list[ChannelData], a: float, b: float):
    grid = np.arange(a, b, 0.1)
    if grid.size == 0:
        return ""
    vals = np.vstack([c.value_at(grid) for c in temps])
    cols = ~np.all(np.isnan(vals), axis=0)
    if not cols.any():
        return ""
    return round(float(np.mean(np.nanmax(vals[:, cols], axis=0))), 2)


def _energy(c: ChannelData, a: float, b: float) -> float:
    grid = np.arange(a, b, 0.05)
    if grid.size < 2:
        return 0.0
    p = np.nan_to_num(c.value_at(grid))
    return float(np.trapezoid(p, grid)) if hasattr(np, "trapezoid") else float(np.trapz(p, grid))


def setup_rows(s: Session):
    st = s.setup
    sch = s.schedule
    rows = [
        ("Test name", st.get("test_name", "")),
        ("Nozzle / configuration", st.get("nozzle", "")),
        ("Trial", st.get("trial", "")),
        ("Distance to flame [mm]", st.get("distance_mm", "")),
        ("Fuel", st.get("fuel", "")),
        ("Notes", st.get("notes", "")),
        ("Started", s.meta.get("started", "")),
        ("Frequencies", st.get("freq_spec", "")),
        ("Mode", sch.mode),
        ("Program", sch.summary()),
        ("Baseline / tone / post [s]", f"{sch.pre_roll:g} / {sch.tone_duration:g} / {sch.post_roll:g}"),
        ("Volume / peak [%]", s.schedule.peak_amplitude_pct),
        ("Volume pattern", s.schedule.volume_summary()),
        ("Waveform", st.get("waveform", "")),
        ("Recorded duration [s]", round(s.duration, 2)),
        ("Aborted", "YES" if s.meta.get("aborted") else "no"),
    ]
    for name, d in s.meta.get("devices", {}).items():
        rows.append((f"Device: {name}", f"{d.get('port') or '-'} ({d.get('status')})"))
    if s.meta.get("test_type") == "extinguish_search":
        from .thresholds import best_row, session_rows
        best = best_row(session_rows(s))
        rows.append(("Test type", "Find extinguish volume"))
        rows.append(("Best frequency", f"{best['frequency_hz']:g} Hz at {best['volume_pct']:.1f} % volume"
                     if best else "no confirmed flame-out"))
        if s.meta.get("flameout_detection"):
            rows.append(("Flame-out detection", s.meta["flameout_detection"]))
    fo = [e for e in s.events if e["kind"] == "flameout"]
    if fo:
        rows.append(("First flame-out", f"t = {fo[0]['t']:.2f} s, {fo[0]['text']}"))
    return rows
