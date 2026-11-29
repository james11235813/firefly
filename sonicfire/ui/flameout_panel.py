"""'Flame-out detection' settings group with a live "Test flame-out" button."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QPushButton)

from ..core.flameout import (FLAME, METHODS, NO_DATA, OUT, SOURCES, DetectorSettings, FlameoutDetector,
                             collect_readings)
from . import theme
from .widgets import NoWheelComboBox as QComboBox

STATE_STYLE = {FLAME: ("FLAME", theme.OK), OUT: ("OUT", theme.ERR), NO_DATA: ("NO DATA", theme.MUTED)}

HELP = ("Decides automatically when the flame has gone out, from the hottest temperature reading. "
        "Used by <b>Find extinguish volume</b>, by <b>Test flame-out</b> and, if ticked, to mark "
        "flame-outs during normal tests. It must first see a burning flame; after a flame-out it waits "
        "until the flame is seen again (relit) before it can trigger again.")

TIPS = {
    "source": "Which temperatures are watched. The hottest fresh reading of the chosen sensors is compared.\n"
              "Thermocouples: the MCU channels (T1, T2 ...). Thermal camera: the TOPDON TC001 'IR max' value.",
    "method": "Drop from recent peak: out when the reading falls a set number of °C below the highest value of "
              "the last few seconds.\n  Good default - works whatever the absolute flame temperature is.\n"
              "Below % of recent peak: out when the reading falls below a share of that peak "
              "(e.g. 60 % of 400 °C = 240 °C).\n"
              "Below a fixed temperature: out when the reading is below a set °C. Simple, but the right value "
              "depends on sensor position.",
    "threshold": "Fixed temperature: the flame counts as out below this.",
    "drop": "How many °C below the recent peak counts as out. The drop must happen within the peak window.",
    "percent": "Out when the reading is below this percentage of the recent peak (in °C).",
    "window": "How far back 'recent peak' looks. A slow drift that takes longer than this is ignored;\n"
              "a real flame-out is usually much faster.",
    "hold": "The condition must stay true this long before it counts (filters flicker and single bad readings).\n"
            "Also used before the flame counts as relit.",
    "stale": "Readings older than this are ignored. If no sensor has a fresh reading the state is NO DATA and "
             "nothing triggers.",
    "min_flame": "The flame only counts as burning (armed) when the hottest reading is at least this hot.\n"
                 "Prevents a cold candle or a warm room from 'going out'.",
    "rearm": "After a flame-out (or a false alarm) the reading must rise this much above its lowest point "
             "before the flame counts as relit.",
    "flicker": "A burning flame bent by the sound flickers; a dead wick only cools.\n"
               "If the reading climbs back by this much during the hold time, the hold starts again.\n"
               "0 = off (old behaviour).",
    "auto": "During normal (fixed program) tests, insert an 'Auto flame-out' marker each time the flame goes out.\n"
            "Find extinguish volume always uses the detector.",
    "test": "Runs the detector live without sound and without recording: light a candle, then put it out\n"
            "(blow / snuff) to see when the detector reacts. It beeps and logs each flame-out and re-arms\n"
            "automatically when you relight.",
}


def _dspin(lo, hi, dec, suffix, step):
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setSingleStep(step)
    w.setSuffix(suffix)
    w.setAlignment(Qt.AlignRight)
    return w


def beep():
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:  # noqa: BLE001 - not Windows / no sound
        QApplication.beep()


class FlameoutGroup(QGroupBox):
    changed = Signal()

    def __init__(self, setup, parent=None):
        super().__init__("Flame-out detection", parent)
        self.setup = setup
        self.store = None
        self._busy = lambda: False
        self.detector: FlameoutDetector | None = None
        f = QFormLayout(self)
        f.setLabelAlignment(Qt.AlignRight)
        self.form = f
        hint = QLabel(HELP)
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        f.addRow(hint)

        self.source = QComboBox()
        for k, v in SOURCES.items():
            self.source.addItem(v, k)
        self.method = QComboBox()
        for k, v in METHODS.items():
            self.method.addItem(v, k)
        self.threshold = _dspin(0, 2000, 0, " °C", 10)
        self.drop = _dspin(1, 2000, 0, " °C", 5)
        self.percent = _dspin(1, 99, 0, " %", 5)
        self.window = _dspin(1, 600, 1, " s", 1)
        self.hold = _dspin(0, 30, 2, " s", 0.1)
        self.stale = _dspin(0.2, 30, 1, " s", 0.5)
        self.min_flame = _dspin(0, 2000, 0, " °C", 10)
        self.rearm = _dspin(0, 2000, 0, " °C", 5)
        self.flicker = _dspin(0, 50, 1, " °C", 0.5)
        self.auto = QCheckBox("Mark flame-outs during normal tests")
        s = setup
        for w, v in ((self.threshold, s.fo_threshold_c), (self.drop, s.fo_drop_c), (self.percent, s.fo_percent),
                     (self.window, s.fo_peak_window_s), (self.hold, s.fo_hold_s), (self.stale, s.fo_stale_s),
                     (self.min_flame, s.fo_min_flame_c), (self.rearm, s.fo_rearm_rise_c),
                     (self.flicker, s.fo_flicker_c)):
            w.setValue(v)
        self.source.setCurrentIndex(max(0, self.source.findData(s.fo_source)))
        self.method.setCurrentIndex(max(0, self.method.findData(s.fo_method)))
        self.auto.setChecked(s.fo_auto_mark)
        for w, key in ((self.source, "source"), (self.method, "method"), (self.threshold, "threshold"),
                       (self.drop, "drop"), (self.percent, "percent"), (self.window, "window"),
                       (self.hold, "hold"), (self.stale, "stale"), (self.min_flame, "min_flame"),
                       (self.rearm, "rearm"), (self.flicker, "flicker"), (self.auto, "auto")):
            w.setToolTip(TIPS[key])
        f.addRow("Sensors", self.source)
        f.addRow("Method", self.method)
        f.addRow("Out below", self.threshold)
        f.addRow("Drop", self.drop)
        f.addRow("Out below", self.percent)
        f.addRow("Peak window", self.window)
        f.addRow("Hold time", self.hold)
        f.addRow("Flicker restarts hold", self.flicker)
        f.addRow("Ignore older than", self.stale)
        f.addRow("Flame at least", self.min_flame)
        f.addRow("Relit after rise", self.rearm)
        f.addRow(self.auto)
        for lbl_w in (self.threshold, self.drop, self.percent, self.window, self.hold, self.flicker,
                      self.stale, self.min_flame, self.rearm):
            lbl = f.labelForField(lbl_w)
            if lbl is not None:
                lbl.setToolTip(lbl_w.toolTip())
        self.rule = QLabel()
        self.rule.setWordWrap(True)
        self.rule.setObjectName("muted")
        f.addRow(self.rule)

        row = QHBoxLayout()
        self.test_btn = QPushButton("Test flame-out")
        self.test_btn.setCheckable(True)
        self.test_btn.setToolTip(TIPS["test"])
        self.test_btn.toggled.connect(self._toggle_test)
        self.state_lbl = QLabel("—")
        self.state_lbl.setAlignment(Qt.AlignCenter)
        self.state_lbl.setMinimumWidth(80)
        self.state_lbl.setToolTip("Live detector state: FLAME (armed), OUT, or NO DATA (no fresh readings)")
        row.addWidget(self.test_btn)
        row.addWidget(self.state_lbl, 1)
        f.addRow(row)
        self.value_lbl = QLabel("Press Test flame-out, light the candle, then put it out.")
        self.value_lbl.setWordWrap(True)
        self.value_lbl.setObjectName("muted")
        f.addRow(self.value_lbl)
        self._set_state(None)

        for w in (self.source, self.method):
            w.currentIndexChanged.connect(self._sync)
        for w in (self.threshold, self.drop, self.percent, self.window, self.hold, self.stale, self.min_flame,
                  self.rearm, self.flicker):
            w.valueChanged.connect(self._sync)
        self.auto.toggled.connect(self._sync)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self._sync()

    # ---------------------------------------------------------------- settings
    def reload(self):
        """Show the values now in `setup` (settings changed outside the app)."""
        s = self.setup
        spins = ((self.threshold, s.fo_threshold_c), (self.drop, s.fo_drop_c), (self.percent, s.fo_percent),
                 (self.window, s.fo_peak_window_s), (self.hold, s.fo_hold_s), (self.stale, s.fo_stale_s),
                 (self.min_flame, s.fo_min_flame_c), (self.rearm, s.fo_rearm_rise_c),
                 (self.flicker, s.fo_flicker_c))
        widgets = [w for w, _ in spins] + [self.source, self.method, self.auto]
        for w in widgets:
            w.blockSignals(True)
        for w, v in spins:
            w.setValue(v)
        self.source.setCurrentIndex(max(0, self.source.findData(s.fo_source)))
        self.method.setCurrentIndex(max(0, self.method.findData(s.fo_method)))
        self.auto.setChecked(bool(s.fo_auto_mark))
        for w in widgets:
            w.blockSignals(False)
        self._sync()

    def _sync(self, *_):
        s = self.setup
        s.fo_source = self.source.currentData()
        s.fo_method = self.method.currentData()
        s.fo_threshold_c = self.threshold.value()
        s.fo_drop_c = self.drop.value()
        s.fo_percent = self.percent.value()
        s.fo_peak_window_s = self.window.value()
        s.fo_hold_s = self.hold.value()
        s.fo_stale_s = self.stale.value()
        s.fo_min_flame_c = self.min_flame.value()
        s.fo_rearm_rise_c = self.rearm.value()
        s.fo_flicker_c = self.flicker.value()
        s.fo_auto_mark = self.auto.isChecked()
        m = s.fo_method
        self.form.setRowVisible(self.threshold, m == "absolute")
        self.form.setRowVisible(self.drop, m == "drop")
        self.form.setRowVisible(self.percent, m == "percent")
        self.form.setRowVisible(self.window, m != "absolute")
        settings = self.settings()
        self.rule.setText(settings.describe() + ".")
        if self.detector is not None:       # live test picks up changes immediately
            self.detector.settings = settings
        self.changed.emit()

    def settings(self) -> DetectorSettings:
        return DetectorSettings.from_setup(self.setup)

    # --------------------------------------------------------------- live test
    def attach(self, store, busy=lambda: False):
        self.store = store
        self._busy = busy

    def stop_test(self):
        self.test_btn.setChecked(False)

    def _toggle_test(self, on: bool):
        if on and (self.store is None or self._busy()):
            self.test_btn.setChecked(False)
            return
        if on:
            self.detector = FlameoutDetector(self.settings())
            self.store.add_event("info", "Flame-out test started - " + self.detector.settings.describe())
            self.timer.start()
            self._poll()
        else:
            self.timer.stop()
            if self.detector is not None and self.store is not None:
                self.store.add_event("info", "Flame-out test stopped")
            self.detector = None
            self._set_state(None)
            self.value_lbl.setText("Press Test flame-out, light the candle, then put it out.")

    def _poll(self):
        if self.detector is None:
            return
        if self._busy():
            self.stop_test()
            return
        det = self.detector
        event = det.update(self.store.now(), collect_readings(self.store, det.settings.source))
        if event == "out":
            beep()
            self.store.add_event("flameout", f"Flame-out test: flame OUT ({det.value:.0f} °C)")
        elif event == "flame":
            self.store.add_event("info", f"Flame-out test: flame detected ({det.value:.0f} °C) - armed")
        self.show_detector(det)

    def show_detector(self, det: FlameoutDetector | None):
        """Show any detector's live state (also used for the runner's detector)."""
        if det is None:
            self._set_state(None)
            return
        self._set_state(det.state, det)
        text = det.status_text()
        if det.state == OUT and not det.flame_seen:
            text += " (no flame seen yet - light the candle)"
        elif det.pending > 0:
            text += f" · condition met for {det.pending:.1f} / {det.settings.hold_s:g} s"
        self.value_lbl.setText(text)

    def _set_state(self, state, det=None):
        if state is None:
            label, color = "—", theme.MUTED
        else:
            label, color = STATE_STYLE[state]
            if state == OUT and det is not None and not det.flame_seen:
                label = "NO FLAME"
        key = (label, color)
        if getattr(self, "_state_key", None) != key:
            self._state_key = key
            self.state_lbl.setText(label)
            fg = "#fff" if state is not None else theme.MUTED
            bg = color if state is not None else "transparent"
            self.state_lbl.setStyleSheet(f"background:{bg}; color:{fg}; font-weight:700; border-radius:4px; "
                                         f"padding:4px 8px;")
