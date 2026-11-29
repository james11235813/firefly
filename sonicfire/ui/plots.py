"""Rolling-window live plots (pyqtgraph)."""
from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

from ..core.datastore import DataStore
from . import theme

pg.setConfigOptions(antialias=False, background=theme.PANEL, foreground=theme.MUTED)

# Sensible axes while a plot has no data yet (so it never shows a meaningless 0-1 scale)
EMPTY_Y = {"temperature": (0, 100), "sound": (30, 100), "power": (0, 5), "signal": (0, 1000)}

PLOTS = [
    # key, title, unit, channel selector
    ("temperature", "Temperature", "°C", lambda s: s.names("temperature")),
    ("sound", "Sound level", "dB", lambda s: s.names("sound")),
    ("power", "Calculated electrical power", "W", lambda s: [n for n in ("Power",) if s.meta(n)]),
    ("signal", "Frequency", "Hz", lambda s: [n for n in ("Frequency",) if s.meta(n)]),
]


class LivePlots(pg.GraphicsLayoutWidget):
    def __init__(self, store: DataStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.window = 20.0
        self.ci.setContentsMargins(4, 4, 4, 4)
        self.ci.setSpacing(6)
        self.plots = {}
        self.curves: dict[str, dict[str, pg.PlotDataItem]] = {}
        self.legends = {}
        self.event_lines = []
        self.shading = []
        self._signatures = {}
        self._window_sizes = {}
        self.empty_notes = {}
        self._auto_y = {}
        for i, (key, title, unit, _) in enumerate(PLOTS):
            p = self.addPlot(row=i // 2, col=i % 2)
            p.setTitle(f"<span style='color:{theme.TEXT};font-weight:bold'>{title.upper()}</span>"
                       f"<span style='color:{theme.MUTED}'>&nbsp;&nbsp;[{unit}]</span>", size="9pt")
            p.showGrid(x=True, y=True, alpha=0.18)
            p.setMenuEnabled(False)
            p.setMouseEnabled(x=False, y=True)
            p.hideButtons()
            for ax in ("left", "bottom"):
                a = p.getAxis(ax)
                a.setPen(pg.mkPen(theme.BORDER))
                a.setTextPen(pg.mkPen(theme.MUTED))
                a.setStyle(tickFont=QFont("Segoe UI", 8), tickTextOffset=6)
            p.getAxis("left").setWidth(52)
            p.getAxis("bottom").setLabel("time [s]", color=theme.MUTED, **{"font-size": "8pt"})
            leg = p.addLegend(offset=(50, 1), labelTextColor=theme.TEXT, labelTextSize="8pt",
                              brush=pg.mkBrush(None), pen=pg.mkPen(None), colCount=6,
                              horSpacing=14, verSpacing=-6)
            note = pg.TextItem("Waiting for data…", color=theme.MUTED, anchor=(0.5, 0.5))
            note.setFont(QFont("Segoe UI", 10))
            p.addItem(note, ignoreBounds=True)
            self.empty_notes[key] = note
            self._auto_y[key] = None
            self.plots[key] = p
            self.curves[key] = {}
            self.legends[key] = leg
        for key, p in self.plots.items():      # empty-state axes until the first data arrives (no store reads here)
            p.setXRange(-self.window, 0, padding=0)
            p.setYRange(*EMPTY_Y[key], padding=0)
            self._auto_y[key] = False
            self.empty_notes[key].setPos(-self.window / 2, sum(EMPTY_Y[key]) / 2)

    def _curve(self, key: str, name: str):
        cs = self.curves[key]
        if name not in cs:
            color = theme.PLOT_COLORS[len(cs) % len(theme.PLOT_COLORS)]
            if key == "signal":
                color = theme.ACCENT
            unit = self.store.meta(name).unit if self.store.meta(name) else ""
            label = f"{name} [{unit}]" if key == "sound" and unit else name
            cs[name] = self.plots[key].plot(pen=pg.mkPen(color, width=2), name=label)
            cs[name].setClipToView(True)
            cs[name].setDownsampling(auto=True, method="peak")
        return cs[name]

    def reset(self):
        self._signatures.clear()
        self._window_sizes.clear()
        for key, cs in self.curves.items():
            for c in cs.values():
                c.setData([], [])
        for p, line in self.event_lines:
            p.removeItem(line)
        self.event_lines.clear()
        self.clear_schedule()

    def clear_schedule(self):
        for p, item in self.shading:
            p.removeItem(item)
        self.shading.clear()

    def show_schedule(self, schedule):
        """Shade frequency steps on the frequency plot."""
        self.clear_schedule()
        p = self.plots["signal"]
        for st in schedule.steps[:400]:
            brush = pg.mkBrush(232, 89, 12, 28 if st.index % 2 == 0 else 55)
            r = pg.LinearRegionItem((st.t_start, st.t_end), movable=False, brush=brush, pen=pg.mkPen(None))
            r.setZValue(-10)
            p.addItem(r)
            self.shading.append((p, r))

    def add_event(self, t: float, kind: str, text: str):
        color = {"flameout": theme.ERR, "mark": theme.TEXT, "sync": theme.OK}.get(kind)
        if not color:
            return
        for p in self.plots.values():
            line = pg.InfiniteLine(pos=t, angle=90, pen=pg.mkPen(color, width=1.2, style=Qt.DashLine))
            p.addItem(line)
            self.event_lines.append((p, line))
        lab = pg.InfiniteLine(pos=t, angle=90, pen=pg.mkPen(None),
                              label={"flameout": "FLAME OUT", "mark": "MARK", "sync": "SYNC"}[kind],
                              labelOpts={"position": 0.92, "color": color, "fill": (17, 21, 26, 200)})
        self.plots["temperature"].addItem(lab)
        self.event_lines.append((self.plots["temperature"], lab))

    def refresh(self):
        now = self.store.now()
        t_from = now - self.window
        for key, _title, _unit, sel in PLOTS:
            has_data = False
            for name in sel(self.store):
                signature = self.store.signature(name)
                has_data |= bool(signature[0])
                if self._signatures.get(name) != signature or self._window_sizes.get(name) != self.window:
                    t, v = self.store.window(name, t_from - 1)
                    self._curve(key, name).setData(t, v)
                    self._signatures[name] = signature
                    self._window_sizes[name] = self.window
            p = self.plots[key]
            p.setXRange(t_from, now, padding=0)
            note = self.empty_notes[key]
            note.setVisible(not has_data)
            if has_data:
                if self._auto_y[key] is not True:
                    p.enableAutoRange(axis="y", enable=True)
                    self._auto_y[key] = True
            else:
                if self._auto_y[key] is not False:
                    p.setYRange(*EMPTY_Y[key], padding=0)
                    self._auto_y[key] = False
                (x0, x1), (y0, y1) = p.viewRange()
                note.setPos((x0 + x1) / 2, (y0 + y1) / 2)
