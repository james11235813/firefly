"""File → Compare designs…: volume needed vs frequency, one line per design (Nozzle / config)."""
from __future__ import annotations

import io
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..reports import compare

HELP = ("Every <b>Find extinguish volume</b> run saves a thresholds.csv. Tick the runs to compare: they are "
        "grouped by <b>Nozzle / config</b> (design). The graph shows the volume each design needed at each "
        "frequency - lower is better. Several trials of a design are averaged (band = min–max), ★ marks each "
        "design's best frequency and △ frequencies where the flame was not put out. Only confirmed "
        "flame-outs count unless you include unconfirmed ones.")


class CompareDialog(QDialog):
    def __init__(self, parent=None, root: str | Path = ""):
        super().__init__(parent)
        self.setWindowTitle("Compare designs")
        self.resize(1250, 780)
        self.designs = {}
        self._png = b""
        lay = QVBoxLayout(self)
        hint = QLabel(HELP)
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        lay.addWidget(hint)
        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("Runs with results"))
        self.runs = QListWidget()
        self.runs.itemChanged.connect(lambda _i: self.refresh())
        ll.addWidget(self.runs, 1)
        row = QHBoxLayout()
        b = QPushButton("Add folder…")
        b.setToolTip("A runs root folder (all runs below it are found) or a single run folder")
        b.clicked.connect(self._add_folder)
        row.addWidget(b)
        b = QPushButton("All")
        b.clicked.connect(lambda: self._check_all(True))
        row.addWidget(b)
        b = QPushButton("None")
        b.clicked.connect(lambda: self._check_all(False))
        row.addWidget(b)
        ll.addLayout(row)
        self.unconfirmed = QCheckBox("Include unconfirmed flame-outs")
        self.unconfirmed.toggled.connect(lambda _b: self.refresh())
        ll.addWidget(self.unconfirmed)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.plot = QLabel("No results yet")
        self.plot.setAlignment(Qt.AlignCenter)
        self.plot.setMinimumSize(600, 360)
        self.plot.setStyleSheet("background: white; color: #4a5866;")
        rl.addWidget(self.plot, 3)
        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        rl.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addStretch()
        self.b_png = QPushButton("Export PNG…")
        self.b_png.clicked.connect(self._export_png)
        self.b_csv = QPushButton("Export CSV…")
        self.b_csv.clicked.connect(self._export_csv)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for w in (self.b_png, self.b_csv, close):
            row.addWidget(w)
        rl.addLayout(row)
        split.addWidget(right)
        split.setSizes([330, 920])
        self.root = Path(root) if root else None
        if self.root and self.root.is_dir():
            self.add_paths([self.root])
        self.refresh()

    # ------------------------------------------------------------------ runs
    def add_paths(self, paths):
        known = {self.runs.item(i).data(Qt.UserRole) for i in range(self.runs.count())}
        self.runs.blockSignals(True)
        for f in compare.find_threshold_files(paths):
            key = str(f.resolve())
            if key in known:
                continue
            known.add(key)
            rows = compare.read_thresholds([f])
            design = rows[0]["design"] if rows else "?"
            item = QListWidgetItem(f"{design}  ·  {f.parent.name}")
            item.setData(Qt.UserRole, key)
            item.setToolTip(str(f.parent))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.runs.addItem(item)
        self.runs.blockSignals(False)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Runs folder or run folder", str(self.root or ""))
        if d:
            self.add_paths([Path(d)])
            self.refresh()

    def _check_all(self, on: bool):
        self.runs.blockSignals(True)
        for i in range(self.runs.count()):
            self.runs.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.runs.blockSignals(False)
        self.refresh()

    def selected_files(self) -> list[Path]:
        return [Path(self.runs.item(i).data(Qt.UserRole)) for i in range(self.runs.count())
                if self.runs.item(i).checkState() == Qt.Checked]

    # ---------------------------------------------------------------- output
    def refresh(self):
        rows = compare.read_thresholds(self.selected_files())
        self.designs = compare.aggregate(rows, self.unconfirmed.isChecked())
        has = bool(self.designs)
        self.b_png.setEnabled(has)
        self.b_csv.setEnabled(has)
        header, srows = compare.summary_rows(self.designs)
        self.table.clear()
        self.table.setColumnCount(len(header))
        self.table.setHorizontalHeaderLabels(header)
        self.table.setRowCount(len(srows))
        for r, row in enumerate(srows):
            for c, v in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
        self.table.resizeColumnsToContents()
        if not has:
            self._png = b""
            self.plot.setPixmap(QPixmap())
            self.plot.setText("No thresholds.csv selected.\nRun 'Find extinguish volume' tests, or add a runs folder.")
            return
        buf = io.BytesIO()
        compare.figure(self.designs, size=(10, 5.6), dpi=110).savefig(buf, format="png")
        self._png = buf.getvalue()
        self._show_png()

    def _show_png(self):
        if not self._png:
            return
        pm = QPixmap()
        pm.loadFromData(self._png, "PNG")
        self.plot.setPixmap(pm.scaled(self.plot.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._show_png()

    def _export_png(self):
        p, _ = QFileDialog.getSaveFileName(self, "Export graph", str((self.root or Path.home()) /
                                                                     "design_comparison.png"), "PNG (*.png)")
        if p:
            compare.write_png(self.designs, Path(p))
            QMessageBox.information(self, "Exported", f"Saved {p}")

    def _export_csv(self):
        p, _ = QFileDialog.getSaveFileName(self, "Export table", str((self.root or Path.home()) /
                                                                     "design_comparison.csv"), "CSV (*.csv)")
        if p:
            compare.write_csv(self.designs, Path(p))
            QMessageBox.information(self, "Exported", f"Saved {p}")
