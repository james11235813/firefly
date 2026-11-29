"""PDF report: cover/summary, time-series plots, per-frequency comparison."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402

from ..core.session import Session, channel_label  # noqa: E402
from .analysis import setup_rows, step_summary  # noqa: E402

INK = "#1f2a36"
ACCENT = "#e8590c"
PALETTE = ["#e8590c", "#1971c2", "#2f9e44", "#9c36b5", "#f08c00", "#0c8599", "#c2255c", "#5c940d"]
A4 = (8.27, 11.69)
A4L = (11.69, 8.27)


def _style():
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": "#8a96a3",
        "axes.labelcolor": INK, "axes.titleweight": "bold", "axes.titlesize": 10,
        "axes.grid": True, "grid.color": "#e3e7ec", "grid.linewidth": 0.6,
        "xtick.color": "#4a5866", "ytick.color": "#4a5866", "axes.spines.top": False,
        "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 8,
    })


def _header(fig, s: Session, subtitle: str):
    fig.patches.append(matplotlib.patches.Rectangle((0, 0.955), 1, 0.045, transform=fig.transFigure,
                                                    color=INK, zorder=-1))
    fig.text(0.04, 0.972, "SonicFire Test Bench", color="white", fontsize=11, weight="bold", va="center")
    fig.text(0.96, 0.972, f"{s.title}  |  Trial {s.setup.get('trial', '')}", color="#c9d3dd",
             fontsize=9, ha="right", va="center")
    fig.text(0.04, 0.925, subtitle, color=INK, fontsize=15, weight="bold")


def _shade_steps(ax, s: Session, label=False):
    sch = s.schedule
    if sch.pre_roll > 0:
        ax.axvspan(0, sch.tone_start, color="#adb5bd", alpha=0.12, lw=0)
    for st in sch.steps:
        ax.axvspan(st.t_start, st.t_end, color=ACCENT if st.index % 2 == 0 else "#f6a96b",
                   alpha=0.07 if st.index % 2 == 0 else 0.13, lw=0)
    if label and sch.mode == "stepped" and len(sch.steps) <= 30:
        ymax = ax.get_ylim()[1]
        for st in sch.steps:
            ax.text((st.t_start + st.t_end) / 2, ymax, f"{st.f_start:g}", ha="center", va="bottom",
                    fontsize=6.5, color=ACCENT)
    for e in s.events:
        if e["kind"] in ("flameout", "mark"):
            ax.axvline(e["t"], color="#c92a2a" if e["kind"] == "flameout" else "#495057", lw=1, ls="--")
        elif e["kind"] == "sync":
            ax.axvline(e["t"], color="#2f9e44", lw=0.8, ls=":")


def _page_summary(pdf, s: Session):
    fig = plt.figure(figsize=A4)
    _header(fig, s, "Test report")
    rows = setup_rows(s)
    y = 0.885
    for k, v in rows:
        fig.text(0.06, y, k, fontsize=9, color="#4a5866")
        fig.text(0.38, y, str(v)[:80], fontsize=9, color=INK, weight="bold")
        y -= 0.022

    h, r = step_summary(s)
    keep = [i for i, name in enumerate(h) if name in ("Segment", "Frequency [Hz]", "Tmax mean [°C]", "Energy [J]", "Events")
            or name.startswith("SPL mean") or name.startswith("Power ") or name.endswith("change [°C]")]
    keep = keep[:9]
    max_rows = 22
    cells = [[str(row[i])[:22] for i in keep] for row in r[:max_rows]]
    if cells:
        fig.text(0.06, y - 0.01, "Results per frequency step", fontsize=11, weight="bold", color=INK)
        top = y - 0.025
        height = min(0.025 * (len(cells) + 1), top - 0.04)
        ax = fig.add_axes([0.05, top - height, 0.9, height])
        ax.axis("off")
        tbl = ax.table(cellText=cells, colLabels=[h[i].replace(" [", "\n[") for i in keep],
                       loc="upper center", cellLoc="center")
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(7)
        tbl.scale(1, 1.25)
        for (ri, ci), cell in tbl.get_celld().items():
            cell.set_edgecolor("#d0d7de")
            if ri == 0:
                cell.set_facecolor(INK)
                cell.set_text_props(color="white", weight="bold")
                cell.set_height(cell.get_height() * 1.6)
            elif ri % 2 == 0:
                cell.set_facecolor("#f4f6f8")
        if len(r) > max_rows:
            fig.text(0.06, 0.02, f"{len(r) - max_rows} more rows in report.xlsx / summary_by_frequency.csv",
                     fontsize=7, color="#868e96")
    pdf.savefig(fig)
    plt.close(fig)


def _page_timeseries(pdf, s: Session):
    groups = []
    temps = s.group("temperature")
    if temps:
        groups.append(("Temperature", "°C", temps))
    if "SPL" in s.channels:
        groups.append(("Sound pressure level", s.channels["SPL"].unit, [s.channels["SPL"]]))
    pw = [s.channels[k] for k in ("Voltage", "Current") if k in s.channels]
    if pw:
        groups.append(("Supply voltage / current", "", pw))
    if "Power" in s.channels:
        groups.append((channel_label(s.channels["Power"]), "W", [s.channels["Power"]]))
    other = s.group("mcu")
    if other:
        groups.append(("Other MCU channels", "", other))
    groups.append(("Frequency", "Hz", None))
    if "Volume" in s.channels:
        groups.append(("Commanded output volume", "%", [s.channels["Volume"]]))

    fig = plt.figure(figsize=A4)
    _header(fig, s, "Measurements over time")
    n = len(groups)
    axes = fig.subplots(n, 1, sharex=True, gridspec_kw={"hspace": 0.35, "top": 0.88, "bottom": 0.06,
                                                         "left": 0.1, "right": 0.95})
    axes = np.atleast_1d(axes)
    sch = s.schedule
    for ax, (title, unit, chans) in zip(axes, groups):
        if chans is None:
            t = np.linspace(0, s.duration, 2000)
            ax.plot(t, [sch.frequency_at(x) for x in t], color=ACCENT, lw=1.4, drawstyle="steps-post")
        else:
            for i, c in enumerate(chans):
                ax.plot(c.t, c.v, lw=1.1, color=PALETTE[i % len(PALETTE)], label=f"{channel_label(c)} [{c.unit}]")
            if len(chans) > 1:
                ax.legend(loc="upper right", ncol=min(4, len(chans)))
        ax.set_title(title, loc="left")
        ax.set_ylabel(unit)
        ax.set_xlim(0, s.duration)
        _shade_steps(ax, s, label=chans is None)
    axes[-1].set_xlabel("Time since recording start [s]")
    pdf.savefig(fig)
    plt.close(fig)


def _page_comparison(pdf, s: Session):
    sch = s.schedule
    if sch.mode != "stepped" or len(sch.steps) < 2:
        return
    h, rows = step_summary(s)
    steps = [r for r in rows if str(r[0]).startswith("Step")]
    freqs = np.array([float(r[1]) for r in steps])
    panels = []

    def col(name):
        if name not in h:
            return None
        i = h.index(name)
        vals = [r[i] for r in steps]
        return np.array([float(v) if v != "" else np.nan for v in vals])

    tm = col("Tmax mean [°C]")
    if tm is not None:
        panels.append(("Mean of hottest thermocouple per step", "°C", tm))
    changes = [(n, col(n)) for n in h if n.endswith("change [°C]")]
    if changes:
        panels.append(("Temperature change during step (negative = cooling)", "°C", changes))
    spl = next((n for n in h if n.startswith("SPL mean")), None)
    if spl:
        panels.append(("Mean sound level per step", h[h.index(spl)].split("[")[1].rstrip("]"), col(spl)))
    power_column = next((n for n in h if n.startswith("Power ") and "mean [W]" in n), None)
    if power_column:
        panels.append((power_column.replace(" [W]", "") + " per step", "W", col(power_column)))
    if not panels:
        return
    fig = plt.figure(figsize=A4)
    _header(fig, s, "Comparison by frequency")
    axes = np.atleast_1d(fig.subplots(len(panels), 1, gridspec_kw={"hspace": 0.5, "top": 0.88, "bottom": 0.06,
                                                                    "left": 0.1, "right": 0.95}))
    x = np.arange(len(freqs))
    labels = [f"{f:g}" for f in freqs]
    for ax, (title, unit, data) in zip(axes, panels):
        if isinstance(data, list):
            w = 0.8 / len(data)
            for i, (n, v) in enumerate(data):
                ax.bar(x - 0.4 + w * (i + 0.5), v, w, color=PALETTE[i % len(PALETTE)], label=n.split(" ")[0])
            ax.axhline(0, color="#495057", lw=0.8)
            ax.legend(ncol=min(6, len(data)), loc="lower right")
        else:
            colors = [ACCENT] * len(x)
            if "hottest" in title and np.isfinite(data).any():
                colors[int(np.nanargmin(data))] = "#2f9e44"
            ax.bar(x, data, 0.65, color=colors)
        ax.set_xticks(x, labels, rotation=0 if len(x) <= 20 else 90, fontsize=7)
        ax.set_title(title, loc="left")
        ax.set_ylabel(unit)
        ax.set_xlabel("Frequency [Hz]")
    pdf.savefig(fig)
    plt.close(fig)


def _page_events(pdf, s: Session):
    if not s.events:
        return
    fig = plt.figure(figsize=A4)
    _header(fig, s, "Event log")
    y = 0.885
    for e in s.events[:60]:
        color = {"flameout": "#c92a2a", "mark": INK, "sync": "#2f9e44", "warning": "#e67700"}.get(e["kind"], "#4a5866")
        fig.text(0.06, y, f"{e['t']:8.2f} s", fontsize=8, family="monospace", color="#4a5866")
        fig.text(0.18, y, e["kind"].upper(), fontsize=8, color=color, weight="bold")
        fig.text(0.30, y, e["text"][:95], fontsize=8, color=INK)
        y -= 0.0138
    pdf.savefig(fig)
    plt.close(fig)


def write_pdf(s: Session) -> Path:
    _style()
    path = s.run_dir / "report.pdf"
    with PdfPages(path) as pdf:
        _page_summary(pdf, s)
        from .thresholds import pdf_page
        pdf_page(pdf, s, _header)
        _page_timeseries(pdf, s)
        _page_comparison(pdf, s)
        _page_events(pdf, s)
        info = pdf.infodict()
        info["Title"] = f"SonicFire report - {s.title}"
        info["Creator"] = "SonicFire Test Bench"
    return path
