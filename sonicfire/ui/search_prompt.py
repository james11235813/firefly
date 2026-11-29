"""Small always-on-top window that asks the operator during a 'Find extinguish volume' run.

It does not block the main window: cameras, graphs and recording keep running while it waits.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..core.flameout import FLAME, NO_DATA, OUT
from . import theme
from .flameout_panel import beep


class SearchPrompt(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint | Qt.CustomizeWindowHint)
        self.setWindowTitle("Find extinguish volume")
        self.setModal(False)
        self.setMinimumWidth(460)
        self.search = None
        self._prompt_id = None
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-size: 15pt; font-weight: 700;")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.detector = QLabel()
        self.detector.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.text)
        lay.addWidget(self.detector)
        row = QHBoxLayout()
        self.b_yes = QPushButton("&Yes, it went out")
        self.b_no = QPushButton("&No – false alarm, continue ramp")
        self.b_continue = QPushButton("&Continue")
        self.b_stop = QPushButton("Stop test")
        self.b_yes.setObjectName("start")
        self.b_stop.setObjectName("stop")
        for b in (self.b_yes, self.b_no, self.b_continue, self.b_stop):
            b.setMinimumHeight(36)
            row.addWidget(b)
        lay.addLayout(row)
        self.b_yes.clicked.connect(lambda: self._send("yes"))
        self.b_no.clicked.connect(lambda: self._send("no"))
        self.b_continue.clicked.connect(lambda: self._send("continue"))
        self.b_stop.clicked.connect(lambda: self._send("stop"))
        for key, action in (("Y", "yes"), ("N", "no"), ("C", "continue")):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(lambda a=action: self._send(a))

    def _send(self, action: str):
        p = self.search.prompt if self.search else None
        if p is None:
            return
        if action in ("yes", "no") and p["kind"] != "confirm":
            return
        if action == "continue" and p["kind"] not in ("relight", "pause"):
            return
        self.search.respond(action)
        for b in (self.b_yes, self.b_no, self.b_continue):
            b.setEnabled(False)        # until the runner has handled it

    def closeEvent(self, e):
        e.ignore()      # answer with the buttons; the prompt must not get lost

    def sync(self, search):
        """Call from the UI timer. Shows/hides/updates the prompt for the running search."""
        self.search = search
        prompt = search.prompt if search is not None else None
        if prompt is None:
            if self.isVisible():
                self.hide()
            self._prompt_id = None
            return
        if search.prompt_id != self._prompt_id:
            self._prompt_id = search.prompt_id
            self._show(prompt)
        self._update_detector(search, prompt)

    def _show(self, p):
        kind = p["kind"]
        confirm = kind == "confirm"
        if confirm:
            who = "You pressed FLAME OUT" if p.get("by") == "manual" else "The detector reports a flame-out"
            v_det = p.get("detected_volume", p["volume"])
            if v_det - p["volume"] >= 0.05:
                who += (f" (the temperature started falling at {p['volume']:.1f} %; "
                        f"the detector confirmed it at {v_det:.1f} %)")
            self.title.setText(f"Flame out at {p['frequency']:g} Hz, {p['volume']:.0f} % — did it go out?")
            self.text.setText(f"{who}. The sound has been stopped; sensors and cameras keep recording.\n"
                              f"Yes saves {p['frequency']:g} Hz → {p['volume']:.1f} %. No continues the ramp from "
                              f"{v_det:.0f} %.")
            self.title.setStyleSheet(f"font-size: 15pt; font-weight: 700; color: {theme.ERR};")
            if not p.get("refined"):        # same flame-out, onset moved back: no second beep
                beep()
        elif kind == "pause":
            self.title.setText(f"Flame settling — next: {p['frequency']:g} Hz")
            self.text.setText(f"Silent pause of {p['pause_s']:g} s before the next frequency starts from 0 %. "
                              "Start now skips it.")
            self.title.setStyleSheet(f"font-size: 15pt; font-weight: 700; color: {theme.WARN};")
            self.b_continue.setText("&Start now")
        else:
            auto = (f"\nIt continues automatically {p['settle_s']:g} s after the detector sees the flame again."
                    if p.get("auto") else "")
            if p.get("start"):
                self.title.setText(f"Lighting the candle  (first: {p['frequency']:g} Hz)")
                self.text.setText("No flame at the start, so the igniter lights the candle. The first ramp "
                                  "starts from 0 % once it burns. Continue starts it now." + auto)
            else:
                self.title.setText(f"Relight the flame, then Continue  (next: {p['frequency']:g} Hz)")
                self.text.setText("The next frequency starts again from 0 %." + auto)
            self.title.setStyleSheet(f"font-size: 15pt; font-weight: 700; color: {theme.WARN};")
            self.b_continue.setText("&Continue")
        self.b_yes.setVisible(confirm)
        self.b_no.setVisible(confirm)
        self.b_continue.setVisible(not confirm)
        for b in (self.b_yes, self.b_no, self.b_continue):
            b.setEnabled(True)
        if not self.isVisible():
            parent = self.parentWidget()
            self.adjustSize()
            if parent is not None:
                g = parent.geometry()
                self.move(g.center().x() - self.width() // 2, g.top() + 120)
            self.show()
        self.raise_()
        self.activateWindow()
        (self.b_yes if confirm else self.b_continue).setFocus()

    def _update_detector(self, search, p):
        det = search.detector
        label = {FLAME: ("FLAME", theme.OK), OUT: ("OUT", theme.ERR), NO_DATA: ("NO DATA", theme.MUTED)}
        name, color = label.get(det.state, ("?", theme.MUTED))
        text = f"Detector: <b style='color:{color}'>{name}</b> &nbsp; {det.status_text()}"
        store = getattr(search, "store", None)
        if p.get("kind") == "pause" and hasattr(store, "now"):
            left = max(0.0, p["end"] - store.now())
            text = f"Starts in <b>{left:.0f} s</b> &nbsp; · &nbsp; " + text
        self.detector.setText(text)
