"""CSV and Excel exports."""
from __future__ import annotations

import csv
from pathlib import Path

from ..core.session import Session
from .analysis import raw_rows, setup_rows, step_summary, wide_table


def _write_csv(path: Path, header, rows):
    # utf-8-sig so Excel opens the degree sign correctly
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def write_csv(s: Session, rate_hz: float = 10.0) -> list[Path]:
    out = []
    h, r = wide_table(s, rate_hz)
    p = s.run_dir / "data.csv"
    _write_csv(p, h, r)
    out.append(p)
    h, r = raw_rows(s)
    p = s.run_dir / "data_raw.csv"
    _write_csv(p, h, r)
    out.append(p)
    h, r = step_summary(s)
    p = s.run_dir / "summary_by_frequency.csv"
    _write_csv(p, h, r)
    out.append(p)
    p = s.run_dir / "events.csv"
    _write_csv(p, ["time_s", "kind", "text"], [[round(e["t"], 3), e["kind"], e["text"]] for e in s.events])
    out.append(p)
    if s.meta.get("thresholds"):
        from .thresholds import write_thresholds_csv
        out.append(write_thresholds_csv(s.run_dir, s.meta["thresholds"], s.setup))
    return out


def write_xlsx(s: Session, rate_hz: float = 10.0) -> Path:
    from openpyxl import Workbook
    from openpyxl.chart import LineChart, Reference, ScatterChart, Series
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1F2A36")
    title_font = Font(bold=True, size=16, color="1F2A36")

    def header_row(ws, row, values):
        for i, v in enumerate(values, 1):
            c = ws.cell(row=row, column=i, value=v)
            c.font, c.fill = head_font, head_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def autosize(ws, min_w=8, max_w=40):
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None), default=0)
            ws.column_dimensions[get_column_letter(col[0].column)].width = max(min_w, min(max_w, width + 2))

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "Acoustic Fire Suppression Test"
    ws["A1"].font = title_font
    r = 3
    for k, v in setup_rows(s):
        ws.cell(row=r, column=1, value=k).font = Font(bold=True)
        ws.cell(row=r, column=2, value=v)
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="Results per frequency step").font = Font(bold=True, size=13)
    r += 1
    sh, sr = step_summary(s)
    header_row(ws, r, sh)
    table_top = r + 1
    for row in sr:
        r += 1
        for i, v in enumerate(row, 1):
            ws.cell(row=r, column=i, value=v)
    autosize(ws)
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 34

    tcols = [i for i, h in enumerate(sh, 1) if h.endswith("mean [°C]") and not h.startswith("Tmax")]
    first_step = table_top + (1 if s.schedule.pre_roll > 0 else 0)
    last_step = first_step + len(s.schedule.steps) - 1
    if tcols and s.schedule.mode == "stepped" and len(s.schedule.steps) > 1:
        ch = LineChart()
        ch.title = "Mean temperature per frequency"
        ch.y_axis.title = "°C"
        ch.x_axis.title = "Frequency [Hz]"
        ch.height, ch.width = 9, 18
        for c in tcols:
            ser = Series(Reference(ws, min_col=c, min_row=first_step, max_row=last_step), title=sh[c - 1].split(" ")[0])
            ch.series.append(ser)
        ch.set_categories(Reference(ws, min_col=2, min_row=first_step, max_row=last_step))
        ws.add_chart(ch, "D3")

    # Data sheet
    wd = wb.create_sheet("Data")
    h, rows = wide_table(s, rate_hz)
    header_row(wd, 1, h)
    for row in rows:
        wd.append(row)
    wd.freeze_panes = "B2"
    autosize(wd, 9, 18)
    n = len(rows) + 1
    temp_cols = [i for i, x in enumerate(h, 1) if "[°C]" in x]
    if temp_cols and n > 2:
        sc = ScatterChart()
        sc.title = "Temperature vs time"
        sc.style = 13
        sc.x_axis.title = "Time [s]"
        sc.y_axis.title = "°C"
        sc.height, sc.width = 10, 22
        xref = Reference(wd, min_col=1, min_row=2, max_row=n)
        for c in temp_cols:
            ser = Series(Reference(wd, min_col=c, min_row=1, max_row=n), xref, title_from_data=True)
            ser.marker.symbol = "none"
            ser.smooth = False
            sc.series.append(ser)
        wd.add_chart(sc, f"{get_column_letter(len(h) + 2)}2")

    wr = wb.create_sheet("Raw")
    h, rows = raw_rows(s)
    header_row(wr, 1, h)
    for row in rows:
        wr.append(row)
    wr.freeze_panes = "A2"
    autosize(wr, 9, 18)

    we = wb.create_sheet("Events")
    header_row(we, 1, ["time_s", "kind", "text"])
    for e in s.events:
        we.append([round(e["t"], 3), e["kind"], e["text"]])
    autosize(we, 9, 70)

    from .thresholds import xlsx_sheet
    xlsx_sheet(wb, s, header_row, autosize)

    p = s.run_dir / "report.xlsx"
    wb.save(p)
    return p
