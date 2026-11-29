"""Options of the 'Find extinguish volume' test type (shown inside the Signal program group)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QSpinBox, QWidget

from .widgets import NoWheelComboBox

SEARCH_HELP = ("For each frequency the volume ramps from 0 up to <b>Volume / peak</b> over the ramp time. "
               "When the flame-out detector fires (or you press <b>F</b>) the sound stops at once and you are "
               "asked to confirm. <b>Yes</b> saves the frequency and the volume it needed, then you relight and "
               "the next frequency starts from 0 % after a silent <b>pause</b> so the flame can settle "
               "(<b>Start now</b> skips it). <b>No</b> (false alarm) continues the ramp. If the peak is "
               "reached and the flame still burns, it is saved as <i>not extinguished</i> and the next "
               "frequency starts after the same pause. Results: thresholds.csv, Excel and PDF; compare "
               "designs with File → Compare designs.")


class SearchOptions(QWidget):
    changed = Signal()

    def __init__(self, setup, parent=None):
        super().__init__(parent)
        self.setup = setup
        f = QFormLayout(self)
        f.setContentsMargins(0, 0, 0, 0)
        f.setLabelAlignment(Qt.AlignRight)
        self.help = QLabel(SEARCH_HELP)
        self.help.setWordWrap(True)
        self.help.setObjectName("muted")
        f.addRow(self.help)
        self.ramp = QDoubleSpinBox()
        self.ramp.setRange(0.5, 3600)
        self.ramp.setDecimals(1)
        self.ramp.setSuffix(" s")
        self.ramp.setAlignment(Qt.AlignRight)
        self.ramp.setValue(setup.search_ramp_s)
        self.ramp.setToolTip("Time for one full 0 → peak volume ramp at each frequency.\n"
                             "Slower ramps give more accurate thresholds, because the thermocouples need a moment "
                             "to cool after the flame dies (the volume keeps rising until detection).")
        self.auto = QCheckBox("Continue automatically when the flame is back")
        self.auto.setChecked(setup.search_auto_continue)
        self.auto.setToolTip("After you confirm a flame-out, start the next frequency by itself once the detector\n"
                             "sees a burning flame again for the settle time. Off: press Continue yourself.")
        self.settle = QDoubleSpinBox()
        self.settle.setRange(0, 600)
        self.settle.setDecimals(1)
        self.settle.setSuffix(" s")
        self.settle.setAlignment(Qt.AlignRight)
        self.settle.setValue(setup.search_settle_s)
        self.settle.setToolTip("With automatic continue: how long the relit flame must burn before the next "
                               "frequency starts (lets it stabilise).")
        self.pause = QDoubleSpinBox()
        self.pause.setRange(0, 600)
        self.pause.setDecimals(1)
        self.pause.setSuffix(" s")
        self.pause.setAlignment(Qt.AlignRight)
        self.pause.setValue(setup.search_pause_s)
        self.pause.setToolTip("Silent wait before each next frequency so the flame can settle - also when it did "
                              "not go out.\nAfter a flame-out it starts when you press Continue. 0 = start the "
                              "next frequency at once.\nWith automatic continue, the flame settle time is used "
                              "after a flame-out instead.")
        self.peak_mode = NoWheelComboBox()
        for label, val in (("Hold peak", "hold"), ("Cut sound and watch", "watch"), ("Off", "off")):
            self.peak_mode.addItem(label, val)
        self.peak_s = self._spin(0.5, 20, 1, " s")
        tip = ("What happens when the ramp reaches its peak and the flame still burns.\n"
               "Hold peak: keep the peak volume for N s while watching for a flame-out.\n"
               "Cut sound and watch: silence the sound and watch for N s (a flame-out then may be caused by "
               "the cut).\nOff: record 'not extinguished' at once (old behaviour).")
        self.peak_mode.setToolTip(tip)
        self.peak_s.setToolTip("Seconds to hold or watch at the peak.\n" + tip)
        self.confirm = QCheckBox("Confirm flame-out automatically")
        self.confirm.setToolTip("After a detection, wait this long; if the flame comes back it is a false alarm "
                                "and the ramp continues, otherwise the flame-out is confirmed. No answer needed.")
        self.confirm_s = self._spin(0.5, 10, 1, " s")
        self.confirm_s.setToolTip("Seconds to wait after a detection before confirming.")
        self.relight = QCheckBox("Relight with igniter")
        self.relight.setToolTip("Lights the candle at the start if it is not burning, and after every confirmed "
                                "flame-out fires the igniter until the flame is back. "
                                "Implies automatic confirm and automatic continue.\nNeeds the Igniter device connected.")
        self.spark_s = self._spin(0.5, 10, 1, " s")
        self.spark_s.setToolTip("Spark time per try.")
        self.tries = QSpinBox()
        self.tries.setRange(1, 10)
        self.tries.setAlignment(Qt.AlignRight)
        self.tries.setToolTip("Relight tries before the search stops.")
        self.relight_wait = self._spin(0, 30, 1, " s")
        self.relight_wait.setToolTip("Wait after the flame-out before the first spark.")
        self.settle.setToolTip("With automatic continue: how long the relit flame must burn before the next "
                               "frequency starts - the real burn time before the next ramp (e.g. 30 s).")
        row = QHBoxLayout()
        row.addWidget(self.peak_mode, 1)
        row.addWidget(self.peak_s)
        f.addRow("At the peak, if still burning", row)
        row = QHBoxLayout()
        row.addWidget(self.confirm, 1)
        row.addWidget(self.confirm_s)
        f.addRow(row)
        row = QHBoxLayout()
        row.addWidget(self.relight, 1)
        row.addWidget(QLabel("spark"))
        row.addWidget(self.spark_s)
        row.addWidget(QLabel("tries"))
        row.addWidget(self.tries)
        f.addRow(row)
        f.addRow("Wait before first try", self.relight_wait)
        f.addRow("Ramp time", self.ramp)
        f.addRow("Pause before next frequency", self.pause)
        f.addRow(self.auto)
        f.addRow("Flame settle time", self.settle)
        self._load_extra()
        self.ramp.valueChanged.connect(self._sync)
        self.pause.valueChanged.connect(self._sync)
        self.settle.valueChanged.connect(self._sync)
        self.auto.toggled.connect(self._sync)
        self.peak_mode.currentIndexChanged.connect(self._sync)
        for w in self._extra_widgets()[1:]:
            (w.toggled if isinstance(w, QCheckBox) else w.valueChanged).connect(self._sync)
        self._sync()

    @staticmethod
    def _spin(lo, hi, dec, suffix):
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(dec)
        w.setSuffix(suffix)
        w.setAlignment(Qt.AlignRight)
        return w

    def _extra_widgets(self):
        return [self.peak_mode, self.peak_s, self.confirm, self.confirm_s, self.relight, self.spark_s,
                self.tries, self.relight_wait]

    def _load_extra(self):
        s = self.setup
        i = self.peak_mode.findData(s.search_peak_mode)
        self.peak_mode.setCurrentIndex(i if i >= 0 else 0)
        self.peak_s.setValue(s.search_peak_s)
        self.confirm.setChecked(bool(s.search_auto_confirm))
        self.confirm_s.setValue(s.search_confirm_s)
        self.relight.setChecked(bool(s.search_auto_relight))
        self.spark_s.setValue(s.search_spark_s)
        self.tries.setValue(int(s.search_relight_tries))
        self.relight_wait.setValue(s.search_relight_wait_s)

    def reload(self):
        """Show the values now in `setup` (settings changed outside the app)."""
        s = self.setup
        widgets = [self.ramp, self.pause, self.auto, self.settle] + self._extra_widgets()
        for w in widgets:
            w.blockSignals(True)
        self.ramp.setValue(s.search_ramp_s)
        self.pause.setValue(s.search_pause_s)
        self.auto.setChecked(bool(s.search_auto_continue))
        self.settle.setValue(s.search_settle_s)
        self._load_extra()
        for w in widgets:
            w.blockSignals(False)
        self._sync()

    def _sync(self, *_):
        s = self.setup
        relight = self.relight.isChecked()
        for w, forced in ((self.confirm, relight), (self.auto, relight)):
            if forced:
                w.blockSignals(True)
                w.setChecked(True)
                w.blockSignals(False)
            w.setEnabled(not forced)
        s.search_peak_mode = self.peak_mode.currentData()
        s.search_peak_s = self.peak_s.value()
        s.search_auto_confirm = self.confirm.isChecked()
        s.search_confirm_s = self.confirm_s.value()
        s.search_auto_relight = relight
        s.search_spark_s = self.spark_s.value()
        s.search_relight_tries = self.tries.value()
        s.search_relight_wait_s = self.relight_wait.value()
        s.search_ramp_s = self.ramp.value()
        s.search_pause_s = self.pause.value()
        s.search_auto_continue = self.auto.isChecked()
        s.search_settle_s = self.settle.value()
        self.settle.setEnabled(s.search_auto_continue)
        self.changed.emit()
