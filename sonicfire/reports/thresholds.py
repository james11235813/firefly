"""Results of a "Find extinguish volume" run: thresholds.csv, Excel sheet, PDF page."""
from __future__ import annotations

import csv
from pathlib import Path

THRESHOLDS_FILE = "thresholds.csv"
COLUMNS = ["frequency_hz", "volume_pct", "result", "time_s", "confirmed", "design", "trial",
           "test_name", "peak_pct", "false_alarms", "detected_by", "run", "valid", "note"]
BEST = "#2f9e44"
LINE = "#e8590c"
GREY = "#868e96"


def _num(v):
    return "" if v is None else v


def _cut(text, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n - 1] + "…"


def threshold_rows(results: list[dict], setup: dict, run_name: str = "") -> list[dict]:
    """One flat row per tested frequency (results = ThresholdResult.to_dict() list)."""
    rows = []
    for r in results:
        extinguished = bool(r.get("extinguished"))
        confirmed = bool(r.get("confirmed"))
        peak = r.get("peak_pct", setup.get("amplitude_pct", ""))
        if extinguished:
            text = "extinguished" if confirmed else "extinguished (unconfirmed)"
        else:
            text = f"not extinguished (<= {peak:g} %)" if isinstance(peak, (int, float)) else "not extinguished"
        rows.append({
            "frequency_hz": r.get("frequency_hz"),
            "volume_pct": r.get("volume_pct") if extinguished else None,
            "result": text,
            "time_s": r.get("t_s"),
            "confirmed": "yes" if confirmed else "no",
            "design": setup.get("nozzle", ""),
            "trial": setup.get("trial", ""),
            "test_name": setup.get("test_name", ""),
            "peak_pct": peak,
            "false_alarms": r.get("false_alarms", 0),
            "detected_by": r.get("detected_by", ""),
            "run": run_name,
            "valid": "yes" if r.get("valid", True) else "no",   # no = e.g. wax, other flame size: not compared
            "note": r.get("note", ""),
        })
    return rows


def write_thresholds_csv(run_dir: Path, results: list[dict], setup: dict) -> Path:
    run_dir = Path(run_dir)
    path = run_dir / THRESHOLDS_FILE
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for row in threshold_rows(results, setup, run_dir.name):
            w.writerow({k: _num(v) for k, v in row.items()})
    return path


def session_rows(s) -> list[dict]:
    """Threshold rows of a loaded Session ([] for normal programs)."""
    results = s.meta.get("thresholds")
    if not results:
        return []
    return threshold_rows(results, s.setup, Path(s.run_dir).name)


def best_row(rows: list[dict]) -> dict | None:
    ok = [r for r in rows if r["volume_pct"] is not None and r["confirmed"] == "yes" and r.get("valid") != "no"]
    return min(ok, key=lambda r: (r["volume_pct"], r["frequency_hz"])) if ok else None


def plot_thresholds(ax, rows: list[dict], title: str = "Volume needed to put the flame out"):
    """Volume needed vs frequency; not-extinguished frequencies drawn as ▲ at the peak, not valid ones as ×."""
    invalid = [r for r in rows if r.get("valid") == "no"]
    rows = [r for r in rows if r.get("valid") != "no"]
    ok = sorted((r for r in rows if r["volume_pct"] is not None and r["confirmed"] == "yes"),
                key=lambda r: r["frequency_hz"])
    unconf = [r for r in rows if r["volume_pct"] is not None and r["confirmed"] != "yes"]
    never = [r for r in rows if r["volume_pct"] is None]
    if ok:
        ax.plot([r["frequency_hz"] for r in ok], [r["volume_pct"] for r in ok], "-o", color=LINE, lw=1.6,
                ms=5, label="Flame out (confirmed)")
    if unconf:
        ax.plot([r["frequency_hz"] for r in unconf], [r["volume_pct"] for r in unconf], "o", mfc="none",
                color=LINE, ms=6, label="Unconfirmed")
    if never:
        ax.plot([r["frequency_hz"] for r in never], [r["peak_pct"] for r in never], "^", color=GREY, ms=7,
                label="Not extinguished up to the peak")
    if invalid:
        ax.plot([r["frequency_hz"] for r in invalid],
                [r["volume_pct"] if r["volume_pct"] is not None else r["peak_pct"] for r in invalid], "x",
                color=GREY, ms=8, mew=1.6, label="Not valid (see notes)")
    best = best_row(rows)
    if best:
        ax.plot([best["frequency_hz"]], [best["volume_pct"]], "o", color=BEST, ms=12, zorder=5,
                label=f"Best: {best['frequency_hz']:g} Hz at {best['volume_pct']:.0f} %")
        ax.annotate(f"{best['frequency_hz']:g} Hz\n{best['volume_pct']:.0f} %",
                    (best["frequency_hz"], best["volume_pct"]), textcoords="offset points", xytext=(0, -26),
                    ha="center", color=BEST, fontsize=8, weight="bold")
    ax.set_title(title, loc="left")
    ax.set_xlabel("Frequency [Hz]")
    ax.set_ylabel("Volume needed [% output]")
    ax.set_ylim(0, 105)
    if ok or unconf or never or invalid:
        ax.legend(loc="upper right")


def pdf_page(pdf, s, header):
    """Plot + table page for the PDF report (no-op for normal programs)."""
    import matplotlib.pyplot as plt
    rows = session_rows(s)
    if not rows:
        return
    fig = plt.figure(figsize=(8.27, 11.69))
    header(fig, s, "Volume needed to extinguish")
    ax = fig.add_axes([0.1, 0.52, 0.85, 0.36])
    plot_thresholds(ax, rows, "Lower is better: less volume needed to put the flame out")
    best = best_row(rows)
    fig.text(0.1, 0.47, (f"Best frequency: {best['frequency_hz']:g} Hz - {best['volume_pct']:.1f} % volume"
                         if best else "No confirmed flame-out in this run"),
             fontsize=11, weight="bold", color=BEST if best else GREY)
    note = s.meta.get("flameout_detection", "")
    if note:
        fig.text(0.1, 0.45, note, fontsize=8, color="#4a5866")
    notes = [n for n in s.meta.get("analysis_notes", []) if n][:6]
    for i, n in enumerate(notes):
        fig.text(0.1, 0.435 - 0.016 * i, "• " + _cut(n, 130), fontsize=7.5, color="#4a5866")
    has_notes = any(r.get("note") for r in rows)
    cells = [[f"{r['frequency_hz']:g}", "" if r["volume_pct"] is None else f"{r['volume_pct']:.1f}",
              r["result"], f"{r['time_s']:.1f}", r["confirmed"], str(r["false_alarms"])]
             + ([_cut(r.get("note", ""), 70)] if has_notes else []) for r in rows[:30]]
    labels = ["Frequency\n[Hz]", "Volume\n[%]", "Result", "Time\n[s]", "Confirmed", "False\nalarms"]
    widths = [0.12, 0.12, 0.4, 0.1, 0.13, 0.13]
    if has_notes:
        labels.append("Note")
        widths = [0.08, 0.07, 0.19, 0.06, 0.08, 0.06, 0.46]
    tax = fig.add_axes([0.04 if has_notes else 0.08, 0.04, 0.92 if has_notes else 0.84,
                        0.39 - 0.016 * len(notes)])
    tax.axis("off")
    tbl = tax.table(cellText=cells, colLabels=labels, loc="upper center", cellLoc="center", colWidths=widths)
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(7 if not has_notes else 6)
    for (ri, ci), cell in tbl.get_celld().items():
        cell.set_edgecolor("#d0d7de")
        if ri == 0:
            cell.set_facecolor("#1f2a36")
            cell.set_text_props(color="white", weight="bold")
            cell.set_height(cell.get_height() * 1.6)
        elif best is not None and rows[ri - 1] is best:
            cell.set_facecolor("#d3f9d8")
        elif rows[ri - 1].get("valid") == "no":
            cell.set_facecolor("#f1f3f5")
        if ri > 0 and ci == 6:
            cell.set_text_props(ha="left")
            cell._loc = "left"
    pdf.savefig(fig)
    plt.close(fig)


def xlsx_sheet(wb, s, header_row, autosize):
    """'Thresholds' sheet with a volume-vs-frequency chart (no-op for normal programs)."""
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.styles import Font, PatternFill
    rows = session_rows(s)
    if not rows:
        return
    ws = wb.create_sheet("Thresholds", 1)
    header_row(ws, 1, COLUMNS)
    best = best_row(rows)
    fill = PatternFill("solid", fgColor="D3F9D8")
    for i, r in enumerate(rows, 2):
        for j, k in enumerate(COLUMNS, 1):
            c = ws.cell(row=i, column=j, value=_num(r[k]))
            if r is best:
                c.fill = fill
                c.font = Font(bold=True)
    autosize(ws, 9, 34)
    n = len(rows) + 1
    note_row = n + 2
    ws.cell(row=note_row, column=1, value=(f"Best: {best['frequency_hz']:g} Hz needed {best['volume_pct']:.1f} %"
                                           if best else "No confirmed flame-out")).font = Font(bold=True)
    for text in s.meta.get("analysis_notes", []):
        note_row += 1
        ws.cell(row=note_row, column=1, value=f"Note: {text}")
    if n > 1:
        ch = ScatterChart()
        ch.title = "Volume needed vs frequency"
        ch.style = 13
        ch.x_axis.title = "Frequency [Hz]"
        ch.y_axis.title = "Volume [%]"
        ch.y_axis.scaling.min = 0
        ch.y_axis.scaling.max = 100
        ch.height, ch.width = 9, 18
        ser = Series(Reference(ws, min_col=2, min_row=1, max_row=n), Reference(ws, min_col=1, min_row=2, max_row=n),
                     title_from_data=True)
        ser.marker.symbol = "circle"
        ch.series.append(ser)
        ws.add_chart(ch, f"A{note_row + 2}")
