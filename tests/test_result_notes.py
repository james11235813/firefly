"""Per-result notes and the 'not valid' flag (e.g. flame out because of wax) in the threshold reports."""
import csv

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from sonicfire.reports import compare
from sonicfire.reports.thresholds import best_row, plot_thresholds, threshold_rows, write_thresholds_csv

SETUP = {"nozzle": "Cone A", "trial": 3, "test_name": "t", "amplitude_pct": 100}


def results():
    return [
        {"frequency_hz": 50.0, "volume_pct": 40.0, "t_s": 10.0, "extinguished": True, "confirmed": True,
         "peak_pct": 100.0},
        {"frequency_hz": 55.0, "volume_pct": 20.0, "t_s": 20.0, "extinguished": True, "confirmed": True,
         "peak_pct": 100.0, "valid": False, "note": "wax"},
        {"frequency_hz": 45.0, "volume_pct": None, "t_s": 30.0, "extinguished": False, "confirmed": False,
         "peak_pct": 100.0},
    ]


def test_rows_carry_valid_and_note():
    rows = threshold_rows(results(), SETUP)
    assert (rows[0]["valid"], rows[0]["note"]) == ("yes", "")
    assert (rows[1]["valid"], rows[1]["note"]) == ("no", "wax")


def test_best_skips_not_valid_even_when_lowest():
    best = best_row(threshold_rows(results(), SETUP))
    assert best["frequency_hz"] == 50.0 and best["volume_pct"] == 40.0


def test_csv_has_valid_and_note_columns(tmp_path):
    path = write_thresholds_csv(tmp_path, results(), SETUP)
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [r["valid"] for r in rows] == ["yes", "no", "yes"]
    assert rows[1]["note"] == "wax"


def test_compare_leaves_out_not_valid_and_reads_old_files(tmp_path):
    (tmp_path / "new").mkdir()
    new = write_thresholds_csv(tmp_path / "new", results(), SETUP)
    rows = compare.read_thresholds([new])
    assert sorted(r["frequency_hz"] for r in rows) == [45.0, 50.0]
    old = tmp_path / "old.csv"
    old.write_text("frequency_hz,volume_pct,confirmed,design,peak_pct,run\n"
                   "50,40,yes,Cone A,100,r1\n55,20,yes,Cone A,100,r1\n", encoding="utf-8-sig")
    assert len(compare.read_thresholds([old])) == 2


def test_plot_marks_not_valid():
    fig, ax = plt.subplots()
    plot_thresholds(ax, threshold_rows(results(), SETUP))
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    plt.close(fig)
    assert "Not valid (see notes)" in labels
    assert any(lbl.startswith("Best: 50 Hz") for lbl in labels)
