"""Left panel: test identification, signal program, outputs."""
from __future__ import annotations

import html

import numpy as np

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSlider, QSpinBox, QVBoxLayout, QWidget)

from ..core.config import AppConfig
from ..core.schedule import DURATION_MODES, MODE_LABELS, VOLUME_LABELS, ScheduleError, build_schedule, program_duration
from ..core.schedule import parse_frequencies
from ..core.threshold_search import TEST_TYPES
from ..devices.tone import output_devices
from .flameout_panel import FlameoutGroup
from .search_options import SearchOptions
from .widgets import NoWheelComboBox as QComboBox


def _dspin(lo, hi, dec=1, suffix="", step=1.0):
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setSingleStep(step)
    if suffix:
        w.setSuffix(suffix)
    w.setAlignment(Qt.AlignRight)
    return w


class SignalPreview(QWidget):
    """Compact, silent preview of frequency and linear output volume over time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.schedule = None
        self._values = None
        self._paths = None
        self._path_width = None
        self.setFixedHeight(112)
        self.setMinimumWidth(180)

    def set_schedule(self, schedule):
        self.schedule = schedule
        self._paths = None
        self._path_width = None
        if schedule is None:
            self._values = None
        else:
            times = np.linspace(schedule.tone_start, schedule.tone_end, 241)
            times[-1] = np.nextafter(schedule.tone_end, schedule.tone_start)
            frequency, volume = schedule.signal_at(times)
            fmin, fmax = min(schedule.frequencies), max(schedule.frequencies)
            frequency = (frequency - fmin) / (fmax - fmin) if fmax > fmin else np.full_like(frequency, 0.5)
            self._values = (frequency, volume)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.schedule is None:
            return
        width = max(1, self.width() - 12)
        if self._paths is None or self._path_width != width:
            self._paths = []
            for row, values in enumerate(self._values):
                path = QPainterPath()
                for i, value in enumerate(values):
                    x, y = 6 + width * i / 240, row * 54 + 45 - value * 26
                    path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
                self._paths.append(path)
            self._path_width = width
        for row, label, color in ((0, "Frequency", "#51b8d9"), (1, "Volume", "#ff6b1a")):
            top = row * 54 + 16
            p.setPen(QColor("#8e9aa8"))
            p.drawText(6, top - 4, label)
            p.setPen(QPen(QColor("#33404d"), 1))
            p.drawLine(6, top + 29, 6 + width, top + 29)
            p.setPen(QPen(QColor(color), 2))
            p.drawPath(self._paths[row])


class SetupPanel(QScrollArea):
    changed = Signal()
    test_tone = Signal(bool)

    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.schedule = None
        self._schedule_key = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(8, 4, 8, 8)
        lay.setSpacing(4)
        self.setWidget(root)
        s = cfg.setup

        # --- identification -------------------------------------------------------
        g = QGroupBox("Test identification")
        f = QFormLayout(g)
        f.setLabelAlignment(Qt.AlignRight)
        hint = QLabel("Give each run a name and describe the setup so you can compare results later.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        f.addRow(hint)
        self.name = QLineEdit(s.test_name)
        self.nozzle = QComboBox()
        self.nozzle.setEditable(True)
        self.nozzle.addItems(cfg.nozzle_history or [])
        self.nozzle.setCurrentText(s.nozzle)
        self.nozzle.setToolTip("Nozzle / physical configuration under test")
        self.trial = QSpinBox()
        self.trial.setRange(1, 9999)
        self.trial.setValue(int(s.trial))
        self.distance = _dspin(0, 10000, 0, " mm", 5)
        self.distance.setValue(s.distance_mm)
        self.fuel = QLineEdit(s.fuel)
        self.fuel.setPlaceholderText("e.g. tealight, ethanol 5 ml")
        self.notes = QPlainTextEdit(s.notes)
        self.notes.setFixedHeight(54)
        self.notes.setPlaceholderText("Notes...")
        f.addRow("Test name", self.name)
        f.addRow("Nozzle / config", self.nozzle)
        f.addRow("Trial #", self.trial)
        f.addRow("Distance", self.distance)
        f.addRow("Fuel", self.fuel)
        f.addRow("Notes", self.notes)
        lay.addWidget(g)

        # --- signal program -------------------------------------------------------------
        g = QGroupBox("Signal program")
        f = QFormLayout(g)
        f.setLabelAlignment(Qt.AlignRight)
        self.freq = QLineEdit(s.freq_spec)
        self.freq.setToolTip("Examples:\n  20-30        every 1 Hz (see Step)\n  20-30:2      every 2 Hz\n"
                             "  40, 60, 120  discrete list\n  20-30, 50, 100-200:50  mixed")
        self.step = _dspin(0.01, 10000, 2, " Hz", 1)
        self.step.setValue(s.step_hz)
        self.mode = QComboBox()
        for k, v in MODE_LABELS.items():
            self.mode.addItem(v, k)
        self.mode.setCurrentIndex(max(0, self.mode.findData(s.mode)))
        self.volume_mode = QComboBox()
        for key, label in VOLUME_LABELS.items():
            self.volume_mode.addItem(label, key)
        self.volume_mode.setCurrentIndex(max(0, self.volume_mode.findData(s.volume_mode)))
        self.volume_mode.setToolTip("Constant volume, one 0→peak→0 ramp, or a ramp repeated at each stepped frequency "
                                    "(up and down, or up then cut).")
        self.mode.setToolTip("Stepped holds one frequency at a time. Linear changes by equal Hz per second. "
                             "Logarithmic changes by equal frequency ratios per second.")
        self.dur_mode = QComboBox()
        for key, label in DURATION_MODES.items():
            self.dur_mode.addItem(label, key)
        self.dur_mode.setCurrentIndex(max(0, self.dur_mode.findData(s.duration_mode)))
        self.dur_mode.setToolTip("Total: one time for the whole program, split equally between frequencies.\n"
                                 "Per frequency: time for each stepped frequency (sweeps: seconds per Hz swept);\n"
                                 "the total grows with the number of frequencies.")
        self.duration = _dspin(0.1, 36000, 1, " s", 1)
        self.duration.setValue(s.per_frequency_s if s.duration_mode == "per_frequency" else s.duration_s)
        self.duration.setToolTip("Baseline and post-roll are added separately.")
        self.pre = _dspin(0, 600, 1, " s", 1)
        self.pre.setValue(s.pre_roll_s)
        self.pre.setToolTip("Baseline recording with no sound before the program starts")
        self.post = _dspin(0, 600, 1, " s", 1)
        self.post.setValue(s.post_roll_s)
        self.post.setToolTip("Keep recording after the sound stops")
        amp_row = QHBoxLayout()
        self.amp = QSlider(Qt.Horizontal)
        self.amp.setRange(0, 100)
        self.amp.setToolTip("Digital output amplitude; peak level for a volume ramp. Not a measured dB or power setting.")
        self.amp.setValue(int(s.amplitude_pct))
        self.amp_lbl = QLabel(f"{int(s.amplitude_pct)} %")
        self.amp_lbl.setFixedWidth(40)
        amp_row.addWidget(self.amp)
        amp_row.addWidget(self.amp_lbl)
        self.wave = QComboBox()
        for w in ("sine", "square", "triangle"):
            self.wave.addItem(w.capitalize(), w)
        self.wave.setCurrentIndex(max(0, self.wave.findData(s.waveform)))
        audio_row = QHBoxLayout()
        self.audio = QComboBox()
        self.audio.setMinimumWidth(100)
        self._fill_audio(s.audio_device)
        rb = QPushButton("⟳")
        rb.setObjectName("tool")
        rb.setFixedWidth(30)
        rb.clicked.connect(lambda: self._fill_audio(self.audio.currentData()))
        audio_row.addWidget(self.audio, 1)
        audio_row.addWidget(rb)
        self.tone_btn = QPushButton("Test tone")
        self.tone_btn.setCheckable(True)
        self.tone_btn.setToolTip("Play a steady tone at the first frequency and selected volume/peak level.")
        self.tone_btn.toggled.connect(self.test_tone.emit)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setObjectName("muted")
        self.mode_help = QLabel()
        self.mode_help.setObjectName("muted")
        self.mode_help.setWordWrap(True)
        self.signal_preview = SignalPreview()
        self.test_type = QComboBox()
        for key, label in TEST_TYPES.items():
            self.test_type.addItem(label, key)
        self.test_type.setCurrentIndex(max(0, self.test_type.findData(s.test_type)))
        self.test_type.setToolTip("Fixed program: plays the frequency / volume pattern below for a set time.\n"
                                  "Find extinguish volume: at each frequency ramps the volume up until the flame\n"
                                  "goes out, asks you to confirm, and saves the volume that was needed.")
        self.search_opts = SearchOptions(s)
        self._signal_form = f
        f.addRow("Test type", self.test_type)
        f.addRow(self.search_opts)
        f.addRow("Frequencies", self.freq)
        f.addRow("Step", self.step)
        f.addRow("Frequency mode", self.mode)
        f.addRow("Volume mode", self.volume_mode)
        f.addRow(self.mode_help)
        f.addRow("Duration", self.dur_mode)
        f.addRow("Sound duration", self.duration)
        self._dur_label = f.labelForField(self.duration)
        f.addRow("Baseline (pre)", self.pre)
        f.addRow("Post-roll", self.post)
        f.addRow("Volume / peak", amp_row)
        f.addRow("Waveform", self.wave)
        f.addRow("Audio output", audio_row)
        f.addRow("", self.tone_btn)
        f.addRow(self.preview)
        f.addRow(self.signal_preview)
        lay.addWidget(g)

        # --- outputs --------------------------------------------------------------------
        g = QGroupBox("Outputs")
        f = QFormLayout(g)
        f.setLabelAlignment(Qt.AlignRight)
        hint = QLabel("A new folder is created for every run. Choose which reports to generate after recording.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        f.addRow(hint)
        out_row = QHBoxLayout()
        self.out = QLineEdit(s.output_dir)
        b = QPushButton("…")
        b.setObjectName("tool")
        b.setFixedWidth(30)
        b.clicked.connect(self._browse)
        out_row.addWidget(self.out, 1)
        out_row.addWidget(b)
        f.addRow("Folder", out_row)
        chk = QGridLayout()
        chk.setHorizontalSpacing(12)
        self.c_csv = QCheckBox("CSV")
        self.c_xlsx = QCheckBox("Excel")
        self.c_pdf = QCheckBox("PDF")
        self.c_vid = QCheckBox("Video")
        for i, (w, v) in enumerate(((self.c_csv, s.report_csv), (self.c_xlsx, s.report_xlsx),
                                    (self.c_pdf, s.report_pdf), (self.c_vid, s.report_video))):
            w.setChecked(v)
            chk.addWidget(w, i // 2, i % 2)
        f.addRow("Reports", chk)
        self.vwin = _dspin(2, 120, 0, " s", 1)
        self.vwin.setValue(s.video_window_s)
        self.vwin.setToolTip("Width of the rolling graph window in the report video")
        f.addRow("Video graph window", self.vwin)
        lay.addWidget(g)
        self.flameout = FlameoutGroup(s)
        self.flameout.changed.connect(self.changed.emit)
        lay.insertWidget(lay.indexOf(g), self.flameout)    # right after the signal program
        lay.addStretch()

        for c in (self.nozzle, self.mode, self.volume_mode, self.dur_mode, self.wave, self.audio, self.test_type,
                  self.flameout.source, self.flameout.method):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(8)
        for w in (self.name, self.freq, self.fuel, self.out):
            w.textChanged.connect(self._sync)
        self.nozzle.currentTextChanged.connect(self._sync)
        self.notes.textChanged.connect(self._sync)
        for w in (self.trial, self.distance, self.step, self.duration, self.pre, self.post, self.vwin):
            w.valueChanged.connect(self._sync)
        for w in (self.mode, self.volume_mode, self.wave, self.audio, self.test_type):
            w.currentIndexChanged.connect(self._sync)
        self.search_opts.changed.connect(self._sync)
        for w in (self.c_csv, self.c_xlsx, self.c_pdf, self.c_vid):
            w.toggled.connect(self._sync)
        self.amp.valueChanged.connect(self._sync)
        self.dur_mode.currentIndexChanged.connect(self._duration_mode_changed)
        self._sync()
        self.setMinimumWidth(root.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width() + 4)

    def _fill_audio(self, current):
        self.audio.blockSignals(True)
        self.audio.clear()
        for ident, label in output_devices():
            self.audio.addItem(label, ident)
        i = self.audio.findData(current or "")
        self.audio.setCurrentIndex(max(0, i))
        self.audio.blockSignals(False)

    def _duration_mode_changed(self, *_):
        """Show the value stored for the newly chosen mode; each mode keeps its own number."""
        s = self.cfg.setup
        s.duration_mode = self.dur_mode.currentData()
        self.duration.blockSignals(True)
        self.duration.setValue(s.per_frequency_s if s.duration_mode == "per_frequency" else s.duration_s)
        self.duration.blockSignals(False)
        self._sync()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out.text())
        if d:
            self.out.setText(d)

    def _sync(self, *_):
        s = self.cfg.setup
        s.test_name = self.name.text().strip() or "Test"
        s.nozzle = self.nozzle.currentText().strip() or "-"
        s.trial = self.trial.value()
        s.distance_mm = self.distance.value()
        s.fuel = self.fuel.text()
        s.notes = self.notes.toPlainText()
        s.freq_spec = self.freq.text()
        s.step_hz = self.step.value()
        s.mode = self.mode.currentData()
        s.volume_mode = self.volume_mode.currentData()
        s.duration_mode = self.dur_mode.currentData()
        per_freq = s.duration_mode == "per_frequency"
        if per_freq:
            s.per_frequency_s = self.duration.value()
        else:
            s.duration_s = self.duration.value()
        sweep = s.mode != "stepped"
        self._dur_label.setText(("Seconds per Hz" if sweep else "Per frequency") if per_freq else "Sound duration")
        self.duration.setSuffix(" s/Hz" if per_freq and sweep else " s")
        s.pre_roll_s = self.pre.value()
        s.post_roll_s = self.post.value()
        s.amplitude_pct = float(self.amp.value())
        self.amp_lbl.setText(f"{self.amp.value()} %")
        s.waveform = self.wave.currentData()
        s.audio_device = self.audio.currentData() or ""
        s.output_dir = self.out.text()
        s.report_csv, s.report_xlsx = self.c_csv.isChecked(), self.c_xlsx.isChecked()
        s.report_pdf, s.report_video = self.c_pdf.isChecked(), self.c_vid.isChecked()
        s.video_window_s = self.vwin.value()
        s.test_type = self.test_type.currentData()
        search = s.test_type == "extinguish_search"
        for w in (self.mode, self.volume_mode, self.mode_help, self.dur_mode, self.duration):
            self._signal_form.setRowVisible(w, not search)
        self._signal_form.setRowVisible(self.search_opts, search)
        self.step.setEnabled(s.mode == "stepped" or search)
        key = (s.freq_spec, s.step_hz, s.duration_s, s.duration_mode, s.per_frequency_s, s.mode, s.pre_roll_s, s.post_roll_s,
               s.volume_mode, s.amplitude_pct, s.test_type, s.search_ramp_s, s.search_pause_s)
        if key == self._schedule_key:
            self.changed.emit()
            return
        self._schedule_key = key
        descriptions = {
            "constant": "Volume stays at the slider level while frequency follows the selected mode.",
            "triangle": "Volume rises from zero to the slider peak halfway through the sound program, then falls to zero.",
            "triangle_each_step": "Each frequency stays fixed while volume rises from zero to the slider peak and falls to zero. Then the next frequency starts.",
            "ramp_each_step": "Each frequency stays fixed while volume rises from zero to the slider peak, then cuts to zero (10 ms). The next frequency starts again from zero.",
        }
        timing = (" Each frequency gets the time set below; the total grows with the number of frequencies."
                  if per_freq and not sweep else
                  " The sweep takes the time below for every Hz it covers." if per_freq else
                  " Sound duration is the total for all frequencies.")
        self.mode_help.setText(descriptions[s.volume_mode] + timing)
        was_invalid = bool(self.freq.property("invalid"))
        try:
            if search:      # preview = the longest case: no frequency puts the flame out
                if s.amplitude_pct <= 0:
                    raise ScheduleError("Find extinguish volume needs Volume / peak above 0 %")
                n_freq = len(parse_frequencies(s.freq_spec, s.step_hz))
                self.schedule = build_schedule(s.freq_spec, s.step_hz, s.search_ramp_s * n_freq, "stepped",
                                               s.pre_roll_s, s.post_roll_s, "ramp_each_step", s.amplitude_pct)
            else:
                duration = program_duration(s.freq_spec, s.step_hz, s.mode, s.duration_mode, s.duration_s, s.per_frequency_s)
                self.schedule = build_schedule(s.freq_spec, s.step_hz, duration, s.mode, s.pre_roll_s, s.post_roll_s,
                                               s.volume_mode, s.amplitude_pct)
            fr = self.schedule.frequencies
            lst = ", ".join(f"{x:g}" for x in fr) if len(fr) <= 12 else \
                ", ".join(f"{x:g}" for x in fr[:5]) + " … " + ", ".join(f"{x:g}" for x in fr[-3:])
            self.preview.setText(f"<b style='color:#d9dfe6'>{self.schedule.summary()}</b> &nbsp;·&nbsp; "
                                 f"sound {self.schedule.tone_duration:g} s, total {self.schedule.total:g} s<br>{lst} Hz<br>{self.schedule.volume_summary()}")
            if search:
                self.preview.setText(
                    f"<b style='color:#d9dfe6'>Find extinguish volume: {len(fr)} frequenc{'ies' if len(fr) != 1 else 'y'}"
                    f"</b><br>{lst} Hz<br>Volume 0 → {s.amplitude_pct:g} % over {s.search_ramp_s:g} s at each "
                    f"frequency, stopped when the flame goes out. Total time depends on the results and on "
                    f"relighting (at most {self.schedule.tone_duration:g} s of sound"
                    + (f", plus a {s.search_pause_s:g} s pause before each next frequency" if s.search_pause_s > 0
                       and len(fr) > 1 else "") + ").")
            self.freq.setProperty("invalid", False)
        except ScheduleError as e:
            self.schedule = None
            self.preview.setText(f"<span style='color:#e03131'>{html.escape(str(e))}</span>")
            self.freq.setProperty("invalid", True)
        if was_invalid != bool(self.freq.property("invalid")):
            self.freq.style().unpolish(self.freq)
            self.freq.style().polish(self.freq)
        self.signal_preview.set_schedule(self.schedule)
        self.changed.emit()

    def reload(self):
        """Show the values now in cfg.setup (settings changed outside the app, e.g. by the MCP server)."""
        s = self.cfg.setup
        combos = ((self.mode, s.mode), (self.volume_mode, s.volume_mode), (self.dur_mode, s.duration_mode),
                  (self.wave, s.waveform), (self.test_type, s.test_type))
        checks = ((self.c_csv, s.report_csv), (self.c_xlsx, s.report_xlsx), (self.c_pdf, s.report_pdf),
                  (self.c_vid, s.report_video))
        widgets = [self.name, self.nozzle, self.trial, self.distance, self.fuel, self.notes, self.freq, self.step,
                   self.duration, self.pre, self.post, self.amp, self.audio, self.out, self.vwin]
        widgets += [c for c, _ in combos] + [c for c, _ in checks]
        for w in widgets:
            w.blockSignals(True)
        try:
            self.name.setText(s.test_name)
            self.nozzle.setCurrentText(s.nozzle)
            self.trial.setValue(int(s.trial))
            self.distance.setValue(s.distance_mm)
            self.fuel.setText(s.fuel)
            self.notes.setPlainText(s.notes)
            self.freq.setText(s.freq_spec)
            self.step.setValue(s.step_hz)
            for combo, val in combos:
                combo.setCurrentIndex(max(0, combo.findData(val)))
            self.audio.setCurrentIndex(max(0, self.audio.findData(s.audio_device or "")))
            self.duration.setValue(s.per_frequency_s if s.duration_mode == "per_frequency" else s.duration_s)
            self.pre.setValue(s.pre_roll_s)
            self.post.setValue(s.post_roll_s)
            self.amp.setValue(int(round(s.amplitude_pct)))
            self.out.setText(s.output_dir)
            for c, val in checks:
                c.setChecked(bool(val))
            self.vwin.setValue(s.video_window_s)
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.search_opts.reload()
        self.flameout.reload()
        self._schedule_key = None      # rebuild the program preview
        self._sync()

    def set_trial(self, n: int):
        self.trial.setValue(n)

    def remember_nozzle(self):
        n = self.cfg.setup.nozzle
        hist = [x for x in (self.cfg.nozzle_history or []) if x != n]
        self.cfg.nozzle_history = [n] + hist[:29]
        self.nozzle.blockSignals(True)
        self.nozzle.clear()
        self.nozzle.addItems(self.cfg.nozzle_history)
        self.nozzle.setCurrentText(n)
        self.nozzle.blockSignals(False)

    def set_locked(self, locked: bool):
        self.widget().setEnabled(not locked)
