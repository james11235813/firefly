"""Reusable widgets: status LED, camera view, readout tile, instrument card, settings dialog."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QFontMetrics
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox,
                               QVBoxLayout, QWidget)

from . import theme


class NoWheelComboBox(QComboBox):
    """A closed selector never changes while the user scrolls the surrounding panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class ElidedLabel(QLabel):
    """Single-line label that shortens long text with an ellipsis instead of forcing the window wider."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str):
        if text != self._full:
            self._full = text
            self.setToolTip(text)
            self.update()

    def text(self) -> str:
        return self._full

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(QFontMetrics(self.font()).horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        fm = p.fontMetrics()
        p.drawText(self.rect(), int(self.alignment()) | Qt.AlignVCenter,
                   fm.elidedText(self._full, Qt.ElideRight, self.width()))


class StatusLed(QWidget):
    def __init__(self, parent=None, size=11):
        super().__init__(parent)
        self._color = QColor(theme.STATE_COLORS["disconnected"])
        self.setToolTip("Gray: disconnected. Amber: opening or waiting for data. Green: receiving data. Red: connection error.")
        self.setFixedSize(size + 6, size + 6)

    def set_state(self, state: str):
        c = QColor(theme.STATE_COLORS.get(state, theme.STATE_COLORS["disconnected"]))
        if c != self._color:
            self._color = c
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(3, 3, self.width() - 6, self.height() - 6)
        glow = QColor(self._color)
        glow.setAlpha(70)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(r.adjusted(-3, -3, 3, 3))
        p.setBrush(self._color)
        p.drawEllipse(r)


class CameraView(QWidget):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.seq = -1
        self._img: QImage | None = None
        self._arr = None
        self.recording = False
        self.info = ""
        self.setMinimumSize(200, 120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_frame(self, frame: np.ndarray | None, seq: int):
        self.seq = seq
        if frame is None:
            self._img = None
        else:
            f = np.ascontiguousarray(frame)
            self._arr = f
            h, w = f.shape[:2]
            self._img = QImage(f.data, w, h, f.strides[0], QImage.Format_BGR888)
        self.update()

    def clear(self):
        self._img, self._arr, self.seq = None, None, -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#07090b"))
        if self._img is not None:
            iw, ih = self._img.width(), self._img.height()
            s = min(self.width() / iw, self.height() / ih)
            w, h = iw * s, ih * s
            target = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
            p.drawImage(target, self._img)
        else:
            p.setPen(QColor(theme.MUTED))
            f = QFont("Segoe UI", 12, QFont.DemiBold)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, "NO SIGNAL")
        # title chip
        f = QFont("Segoe UI", 8, QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(self.title.upper()) + 16
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(QRectF(8, 8, tw, 22), 3, 3)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(8, 8, tw, 22), Qt.AlignCenter, self.title.upper())
        if self.info:
            p.setFont(QFont("Consolas", 8))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(10, self.height() - 22, self.width() - 20, 18), Qt.AlignLeft | Qt.AlignVCenter, self.info)
        if self.recording:
            on = int(time.monotonic() * 2) % 2 == 0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(QRectF(self.width() - 66, 8, 58, 22), 3, 3)
            p.setBrush(QColor(theme.ERR) if on else QColor("#5a1a1a"))
            p.drawEllipse(QRectF(self.width() - 60, 14, 10, 10))
            p.setPen(QColor(theme.TEXT))
            p.setFont(QFont("Segoe UI", 8, QFont.Bold))
            p.drawText(QRectF(self.width() - 46, 8, 36, 22), Qt.AlignVCenter, "REC")
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Tile(QFrame):
    def __init__(self, title: str, unit: str = "", color: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(0)
        t = QLabel(title.upper())
        t.setObjectName("tileTitle")
        row = QHBoxLayout()
        row.setSpacing(4)
        self.value = QLabel("--")
        self.value.setObjectName("tileValue")
        if color:
            self.value.setStyleSheet(f"color: {color};")
        self.unit = QLabel(unit)
        self.unit.setObjectName("tileUnit")
        row.addWidget(self.value)
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch()
        lay.addWidget(t)
        lay.addLayout(row)

    def set(self, text: str, unit: str | None = None):
        self.value.setText(text)
        if unit is not None:
            self.unit.setText(unit)


class DeviceCard(QFrame):
    """Port selector + connect button + status for one instrument."""

    def __init__(self, title: str, subtitle: str, list_fn: Callable[[], list[tuple[str, str]]],
                 on_connect: Callable[[str], None], on_disconnect: Callable[[], None],
                 settings_fn: Callable[[], None] | None = None, extra: tuple[str, Callable] | None = None,
                 parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.list_fn, self.on_connect, self.on_disconnect = list_fn, on_connect, on_disconnect
        self.connected = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        head = QHBoxLayout()
        self.led = StatusLed()
        head.addWidget(self.led)
        name = QLabel(title)
        name.setObjectName("cardTitle")
        head.addWidget(name)
        sub = QLabel(subtitle)
        sub.setObjectName("muted")
        head.addWidget(sub)
        head.addStretch()
        if settings_fn:
            b = QPushButton("⚙")
            b.setObjectName("tool")
            b.setToolTip("Device settings and connection instructions")
            b.setFixedWidth(30)
            b.clicked.connect(settings_fn)
            head.addWidget(b)
        lay.addLayout(head)
        row = QHBoxLayout()
        self.combo = NoWheelComboBox()
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(10)
        self.combo.setToolTip("Choose the connected device, then click Connect. Rescan after plugging it in. "
                              "Simulated devices are for trying the app without hardware.")
        row.addWidget(self.combo, 1)
        self.refresh_btn = QPushButton("⟳")
        self.refresh_btn.setObjectName("tool")
        self.refresh_btn.setToolTip("Refresh the available ports or cameras after connecting a device")
        self.refresh_btn.setFixedWidth(30)
        self.refresh_btn.clicked.connect(self.refresh)
        row.addWidget(self.refresh_btn)
        self.btn = QPushButton("Connect")
        self.btn.setFixedWidth(104)
        self.btn.clicked.connect(self._toggle)
        row.addWidget(self.btn)
        lay.addLayout(row)
        bottom = QHBoxLayout()
        self.status = QLabel("Not connected")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        if extra:
            eb = QPushButton(extra[0])
            eb.setObjectName("tool")
            eb.clicked.connect(extra[1])
            bottom.addWidget(eb)
        lay.addLayout(bottom)
        self.readout = QLabel("")
        self.readout.setObjectName("readout")
        lay.addWidget(self.readout)

    def refresh(self, select: str | None = None):
        cur = select if isinstance(select, str) else self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        items = self.list_fn()
        for ident, label in items:
            self.combo.addItem(label, ident)
            self.combo.setItemData(self.combo.count() - 1, label, Qt.ToolTipRole)
        if cur:
            i = self.combo.findData(cur)
            if i < 0 and ":" in cur:        # camera 'index:name' whose index moved (device plugged in/out)
                name = cur.partition(":")[2]
                i = next((j for j in range(self.combo.count())
                          if str(self.combo.itemData(j) or "").partition(":")[2] == name), -1)
            if i < 0:
                self.combo.addItem(f"{cur} (not found)", cur)
                i = self.combo.count() - 1
            self.combo.setCurrentIndex(i)
        self.combo.blockSignals(False)

    def _toggle(self):
        if self.connected:
            self.on_disconnect()
        else:
            ident = self.combo.currentData()
            if ident:
                self.on_connect(ident)

    def update_health(self, state: str, text: str, readout: str = "", connected: bool = False):
        self.led.set_state(state)
        self.status.setText(text)
        explanation = {"ok": "Valid readings are arriving.",
                       "stale": "The device is open, but new valid readings are not arriving. Check its power, mode and cable.",
                       "connecting": "Opening the device. Wait for readings before starting a test.",
                       "error": "The connection failed. Check the selected device and close other apps using it.",
                       "disconnected": "Select a device and click Connect. Choose Simulated only for a demonstration."}.get(state, text)
        if self.status.toolTip() != explanation:
            self.status.setToolTip(explanation)
        self.readout.setText(readout)
        self.connected = connected
        self.btn.setText("Disconnect" if connected else "Connect")
        self.combo.setEnabled(not connected)

    def set_locked(self, locked: bool):
        self.btn.setEnabled(not locked)
        self.refresh_btn.setEnabled(not locked)


@dataclass
class FieldSpec:
    name: str
    label: str
    kind: str = "str"           # str | int | float | bool | choice
    options: list | None = None
    minimum: float = 0
    maximum: float = 1e9
    tip: str = ""


def edit_dataclass(parent, title: str, obj, specs: list[FieldSpec], note: str = "") -> bool:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setMinimumWidth(380)
    lay = QVBoxLayout(dlg)
    if note:
        n = QLabel(note)
        n.setWordWrap(True)
        n.setObjectName("muted")
        lay.addWidget(n)
    form = QFormLayout()
    form.setLabelAlignment(Qt.AlignRight)
    widgets = {}
    for s in specs:
        val = getattr(obj, s.name)
        if s.kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(val))
        elif s.kind == "int":
            w = QSpinBox()
            w.setRange(int(s.minimum), int(min(s.maximum, 2**31 - 1)))
            w.setValue(int(val))
        elif s.kind == "float":
            w = QDoubleSpinBox()
            w.setRange(s.minimum, s.maximum)
            w.setValue(float(val))
        elif s.kind == "choice":
            w = NoWheelComboBox()
            w.setEditable(False)
            for o in s.options:
                value, label = o if isinstance(o, tuple) else (o, str(o))
                w.addItem(label, value)
            i = w.findData(val)
            w.setCurrentIndex(max(0, i))
        else:
            w = QLineEdit(str(val))
        if s.tip:
            w.setToolTip(s.tip)
        widgets[s.name] = w
        form.addRow(s.label, w)
    lay.addLayout(form)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != QDialog.Accepted:
        return False
    for s in specs:
        w = widgets[s.name]
        if s.kind == "bool":
            v = w.isChecked()
        elif s.kind in ("int", "float"):
            v = w.value()
        elif s.kind == "choice":
            v = w.currentData()
        else:
            v = w.text()
        setattr(obj, s.name, v)
    return True
