"""Main application window."""
from __future__ import annotations

import threading
from dataclasses import fields, is_dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFont, QFontMetrics, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION
from ..core import settings_api
from ..core.config import SIM, AppConfig
from ..core.datastore import DataStore
from ..core.runner import TestRunner
from ..devices.base import available_ports
from ..devices.camera import Camera, list_cameras
from ..devices.igniter import Igniter
from ..devices.sl451 import SL451
from ..devices.thermocouple import ThermocoupleMCU
from ..devices.tone import ToneGenerator
from ..devices.vax1030 import VAX1030
from . import geometry, theme
from .plots import LivePlots
from .search_prompt import SearchPrompt
from .setup_panel import SetupPanel
from .widgets import CameraView, DeviceCard, ElidedLabel, FieldSpec, Tile, edit_dataclass

README = Path(__file__).resolve().parents[2] / "README.md"


class EventBridge(QObject):
    event = Signal(object)


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:04.1f}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}  v{APP_VERSION}")
        self.setWindowIcon(theme.app_icon())
        self.cfg = AppConfig.load()
        self.store = DataStore()
        self.tone = ToneGenerator()
        self.mcu = ThermocoupleMCU(self.store, self.cfg.mcu)
        self.sl = SL451(self.store, self.cfg.sl451)
        self.vax = VAX1030(self.store, self.cfg.vax)
        self.cam_a = Camera("cam_a", "Camera", self.store, self.cfg.cam_a)
        self.cam_b = Camera("cam_b", "Thermal camera", self.store, self.cfg.cam_b)
        self.igniter = Igniter(self.store, self.cfg.igniter)
        self.devices = [self.mcu, self.sl, self.vax, self.igniter]
        self.runner = TestRunner(self.store, self.tone, self.mcu, self.devices, [self.cam_a, self.cam_b],
                                 igniter=self.igniter)
        self._wire_simulation()
        self._prev_state = "idle"
        self._tick_n = 0
        self._last_run_dir: Path | None = None

        self.bridge = EventBridge()
        self.bridge.event.connect(self._on_event)
        self.store.listeners.append(self.bridge.event.emit)

        self._build_ui()
        self._build_menu()
        self._shortcuts()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)
        # settings changed outside the app (tools/sonicfire_mcp.py) are picked up about once a second
        self._cfg_seen = self._settings_signature()
        self.settings_timer = QTimer(self)
        self.settings_timer.timeout.connect(self._watch_settings)
        self.settings_timer.start(1000)
        self._layout_for_small_screens()
        geometry.restore(self, (self.minimumSizeHint().width(), self.minimumSizeHint().height()))
        QTimer.singleShot(200, self._autoconnect)

    def _layout_for_small_screens(self):
        """Never let content dictate a window bigger than a laptop screen: panels scroll/wrap instead."""
        self.setup_panel.setMinimumWidth(300)
        self.setup_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

    # ------------------------------------------------------------------ setup
    def _wire_simulation(self):
        freq = lambda: self.tone.frequency  # noqa: E731
        amp = lambda: self.tone.amplitude if self.tone.playing else 0.0  # noqa: E731
        for d in self.devices:
            d.sim_frequency = freq
        self.sl.sim_amplitude = amp
        self.vax.sim_amplitude = amp

        def flame():
            vals = [self.store.latest(n) for n in self.store.names("temperature")]
            vals = [v for _, v in filter(None, vals)]
            return (max(vals) - 25) / 380 if vals else 1.0
        self.cam_a.sim_flame = flame
        self.cam_b.sim_flame = flame

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._build_header())

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(6)
        v.addWidget(split, 1)

        # left: setup
        self.setup_panel = SetupPanel(self.cfg)
        self.setup_panel.test_tone.connect(self._test_tone)
        self.setup_panel.flameout.attach(self.store, lambda: self.runner.busy)
        self.search_prompt = SearchPrompt(self)
        split.addWidget(self.setup_panel)

        # centre: cameras + plots + log
        centre = QSplitter(Qt.Vertical)
        centre.setHandleWidth(6)
        cams = QWidget()
        ch = QHBoxLayout(cams)
        ch.setContentsMargins(0, 6, 0, 0)
        ch.setSpacing(6)
        self.view_a = CameraView("Camera")
        self.view_b = CameraView("Thermal camera")
        ch.addWidget(self.view_a)
        ch.addWidget(self.view_b)
        centre.addWidget(cams)
        self.plots = LivePlots(self.store)
        self.plots.window = self.cfg.plot_window_s
        centre.addWidget(self.plots)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        centre.addWidget(self.log)
        centre.setStretchFactor(0, 4)
        centre.setStretchFactor(1, 6)
        centre.setStretchFactor(2, 1)
        centre.setSizes([380, 470, 90])
        split.addWidget(centre)

        # right: instruments + live values
        right = QScrollArea()
        right.setWidgetResizable(True)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rw = QWidget()
        rl = QVBoxLayout(rw)
        rl.setContentsMargins(4, 8, 8, 8)
        rl.setSpacing(6)
        right.setWidget(rw)
        right.setMinimumWidth(290)
        lbl = QLabel("LIVE VALUES")
        lbl.setObjectName("section")
        rl.addWidget(lbl)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.t_tmax = Tile("Hottest TC", "°C", "#ff6b1a")
        self.t_spl = Tile("Sound level", "dB")
        self.t_volt = Tile("Voltage", "V")
        self.t_curr = Tile("Current (unsigned)", "A")
        self.t_pow = Tile("Calculated power", "W")
        self.t_freq = Tile("Frequency", "Hz", theme.ACCENT)
        for i, t in enumerate((self.t_tmax, self.t_spl, self.t_volt, self.t_curr, self.t_pow, self.t_freq)):
            grid.addWidget(t, i // 2, i % 2)
        rl.addLayout(grid)
        lbl = QLabel("INSTRUMENTS")
        lbl.setObjectName("section")
        rl.addSpacing(6)
        rl.addWidget(lbl)
        hint = QLabel("Choose a device, then Connect. Green means readings are arriving; amber means waiting.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        rl.addWidget(hint)
        self.cards = {}
        serial_list = lambda: [("", "Select a serial port...")] + [(p, f"{p}  {d}") for p, d in available_ports()] + [(SIM, "Simulated device")]  # noqa: E731
        cam_list = lambda: [("", "Select a camera...")] + list_cameras() + [(SIM, "Simulated camera")]  # noqa: E731
        self.cards["mcu"] = DeviceCard("Thermocouples", "MCU · serial", serial_list,
                                       lambda p: self._connect(self.mcu, p, self.cfg.mcu),
                                       self.mcu.disconnect, self._mcu_settings,
                                       extra=("Send start", self._mcu_test_sync))
        self.cards["igniter"] = DeviceCard("Igniter", "ESP32 · serial", serial_list,
                                           lambda p: self._connect(self.igniter, p, self.cfg.igniter),
                                           self._igniter_disconnect, self._igniter_settings,
                                           extra=("Test spark", self._igniter_test))
        self.cards["sl"] = DeviceCard("SL-451", "sound level meter", serial_list,
                                      lambda p: self._connect(self.sl, p, self.cfg.sl451),
                                      self.sl.disconnect, self._sl_help)
        self.cards["vax"] = DeviceCard("VAX-1030", "UART / RS-485", serial_list,
                                       lambda p: self._connect(self.vax, p, self.cfg.vax),
                                       self.vax.disconnect, self._vax_settings)
        self.cards["vax"].readout.setWordWrap(True)
        self.cards["cam_a"] = DeviceCard("Camera", "video", cam_list,
                                         lambda d: self._connect_cam(self.cam_a, d), self.cam_a.disconnect,
                                         lambda: self._cam_settings(self.cam_a))
        self.cards["cam_b"] = DeviceCard("Thermal camera", "video", cam_list,
                                         lambda d: self._connect_cam(self.cam_b, d), self.cam_b.disconnect,
                                         lambda: self._cam_settings(self.cam_b))
        sel = {"mcu": self.cfg.mcu.port, "sl": self.cfg.sl451.port, "vax": self.cfg.vax.port, "igniter": self.cfg.igniter.port,
               "cam_a": self.cfg.cam_a.device, "cam_b": self.cfg.cam_b.device}
        for k, c in self.cards.items():
            c.refresh(sel[k] or None)
            rl.addWidget(c)
        rl.addStretch()
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([400, 1000, 340])
        split.setCollapsible(0, False)
        split.setCollapsible(2, False)
        self.body_split = split

        self.status_lbl = QLabel("")
        self.statusBar().addWidget(self.status_lbl, 1)
        self.statusBar().addPermanentWidget(QLabel(f"{APP_NAME} {APP_VERSION}"))

    def _build_header(self):
        h = QFrame()
        h.setObjectName("header")
        self.header = h
        lay = QHBoxLayout(h)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(16)
        brand = QVBoxLayout()
        brand.setSpacing(1)
        b = QLabel("SONICFIRE")
        b.setObjectName("brand")
        self.brand_sub = QLabel("ACOUSTIC SUPPRESSION TEST BENCH")
        self.brand_sub.setObjectName("brandSub")
        self.badge = QLabel("IDLE")
        self.badge.setObjectName("badge")
        self.badge.setMinimumWidth(96)
        brand.addWidget(b)
        brand.addWidget(self.brand_sub)
        brand.addWidget(self.badge, 0, Qt.AlignLeft)
        lay.addLayout(brand)

        sep = QFrame()
        sep.setObjectName("headerSep")
        sep.setFixedWidth(1)
        lay.addWidget(sep)

        fbox = QVBoxLayout()
        fbox.setSpacing(0)
        cap = QLabel("OUTPUT FREQUENCY")
        cap.setObjectName("section")
        self.big_freq = QLabel("— Hz")
        self.big_freq.setObjectName("bigFreq")
        self.big_freq.setFixedWidth(self._mono_width("00,000.0 Hz", 22) + 24)
        fbox.addWidget(cap)
        fbox.addWidget(self.big_freq)
        self.volume_lbl = QLabel("Volume: 0%")
        self.volume_lbl.setObjectName("muted")
        fbox.addWidget(self.volume_lbl)
        lay.addLayout(fbox)

        pbox = QVBoxLayout()
        pbox.setSpacing(3)
        cap = QLabel("PROGRAM")
        cap.setObjectName("section")
        self.step_lbl = ElidedLabel("Ready")
        self.step_lbl.setObjectName("programText")
        self.time_lbl = QLabel("00:00.0 / 00:00.0")
        self.time_lbl.setObjectName("bigTime")
        self.time_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.time_lbl.setFixedWidth(self._mono_width("000:00.0 / 000:00.0", 15) + 6)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setRange(0, 1000)
        pbox.addWidget(cap)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.step_lbl, 1)
        row.addWidget(self.time_lbl)
        pbox.addLayout(row)
        pbox.addWidget(self.progress)
        lay.addLayout(pbox, 1)

        self.btn_flame = QPushButton("🔥 FLAME OUT  [F]")
        self.btn_flame.setObjectName("flame")
        self.btn_flame.setToolTip("Mark the moment the flame went out (key F)")
        self.btn_flame.clicked.connect(lambda: self.runner.mark("flameout"))
        self.btn_mark = QPushButton("MARK  [M]")
        self.btn_mark.setToolTip("Insert a marker into the log (key M)")
        self.btn_mark.clicked.connect(lambda: self.runner.mark("mark"))
        self.btn_start = QPushButton("▶  START")
        self.btn_start.setObjectName("start")
        self.btn_start.setToolTip("Start the test (F5)")
        self.btn_start.clicked.connect(self.start_test)
        self.btn_stop = QPushButton("■  STOP")
        self.btn_stop.setObjectName("stop")
        self.btn_stop.setToolTip("Stop sound immediately and save (Esc)")
        self.btn_stop.clicked.connect(self.stop_test)
        self.btn_open = QPushButton("Open results")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(self._open_last)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        for w in (self.btn_flame, self.btn_mark, self.btn_start, self.btn_stop, self.btn_open):
            w.setMinimumHeight(40)
            btns.addWidget(w)
        lay.addLayout(btns)
        self._header_compact = None
        self._set_header_compact(True)     # starts compact; resizeEvent expands it on wide windows
        return h

    @staticmethod
    def _mono_width(text: str, pt: float) -> int:
        f = QFont("Consolas")
        f.setPointSizeF(pt)
        f.setBold(True)
        return QFontMetrics(f).horizontalAdvance(text)

    def _set_header_compact(self, compact: bool):
        """Narrow windows: drop decorative text so nothing in the header overlaps or widens the window."""
        if compact == self._header_compact:
            return
        self._header_compact = compact
        self.brand_sub.setVisible(not compact)
        self.btn_flame.setText("🔥 FLAME OUT" if compact else "🔥 FLAME OUT  [F]")
        self.btn_mark.setText("MARK" if compact else "MARK  [M]")
        self.btn_start.setText("▶ START" if compact else "▶  START")
        self.btn_stop.setText("■ STOP" if compact else "■  STOP")
        self.btn_open.setText("Results" if compact else "Open results")
        self.header.layout().setSpacing(10 if compact else 16)
        self.header.layout().setContentsMargins(*((12, 8, 12, 8) if compact else (16, 8, 16, 8)))
        t_pt, f_pt = (13, 20) if compact else (15, 22)
        self.time_lbl.setStyleSheet(f"font-size: {t_pt}pt;")
        self.big_freq.setStyleSheet(f"font-size: {f_pt}pt;")
        self.time_lbl.setFixedWidth(self._mono_width("000:00.0 / 000:00.0", t_pt) + 6)
        self.big_freq.setFixedWidth(self._mono_width("00,000.0 Hz", f_pt) + 20)
        for b in (self.btn_start, self.btn_stop, self.btn_flame):
            b.setStyleSheet("padding-left: 10px; padding-right: 10px;" if compact else "")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._set_header_compact(self.width() < 1500)

    def _build_menu(self):
        m = self.menuBar().addMenu("&File")
        a = QAction("Regenerate reports for a run…", self)
        a.triggered.connect(self._regen_reports)
        m.addAction(a)
        a = QAction("Compare designs…", self)
        a.setToolTip("Volume needed vs frequency for each design, from Find extinguish volume runs")
        a.triggered.connect(self._compare_designs)
        m.addAction(a)
        a = QAction("Open output folder", self)
        a.triggered.connect(lambda: self._open_path(Path(self.cfg.setup.output_dir)))
        m.addAction(a)
        m.addSeparator()
        a = QAction("Exit", self)
        a.triggered.connect(self.close)
        m.addAction(a)
        m = self.menuBar().addMenu("&View")
        for secs in (10, 20, 30, 60, 120):
            a = QAction(f"Live graph window {secs} s", self)
            a.triggered.connect(lambda _=False, s=secs: self._set_window(s))
            m.addAction(a)
        m = self.menuBar().addMenu("&Help")
        a = QAction("Hardware && protocol guide", self)
        a.triggered.connect(self._show_help)
        m.addAction(a)
        a = QAction("About", self)
        a.triggered.connect(lambda: QMessageBox.about(
            self, "About", f"<b>{APP_NAME}</b> {APP_VERSION}<br>Acoustic fire suppression test & logging tool."))
        m.addAction(a)

    def _shortcuts(self):
        for key, fn in (("F", lambda: self.runner.mark("flameout")), ("M", lambda: self.runner.mark("mark")),
                        ("F5", self.start_test), ("Escape", self.stop_test)):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(fn)

    # ------------------------------------------------------------- devices
    def _autoconnect(self):
        ports = {p for p, _ in available_ports()}
        for dev, port, settings in ((self.mcu, self.cfg.mcu.port, self.cfg.mcu),
                                    (self.sl, self.cfg.sl451.port, self.cfg.sl451),
                                    (self.vax, self.cfg.vax.port, self.cfg.vax),
                                    (self.igniter, self.cfg.igniter.port, self.cfg.igniter)):
            if port and (port == SIM or port in ports):
                self._connect(dev, port, settings)
        for cam in (self.cam_a, self.cam_b):
            if cam.settings.device:
                threading.Thread(target=cam.connect, daemon=True).start()

    def _connect(self, dev, port, settings):
        if port != SIM:
            owner = next((d for d in self.devices if d is not dev and d.active and d.port == port), None)
            if owner:
                QMessageBox.warning(self, "Port already in use", f"{port} is already used by {owner.name}. "
                                    "Choose the port for this instrument.")
                return
        settings.port = port
        dev.connect(port)
        self._save_cfg()

    def _connect_cam(self, cam: Camera, device: str):
        if self.runner.busy:
            return
        cam.settings.device = device
        self._save_cfg()
        threading.Thread(target=cam.connect, args=(device,), daemon=True).start()

    def _mcu_settings(self):
        if edit_dataclass(self, "Thermocouple MCU", self.cfg.mcu, [
            FieldSpec("baud", "Baud rate", "choice", [9600, 19200, 38400, 57600, 115200, 230400, 250000, 500000, 1000000]),
            FieldSpec("start_cmd", "Start command", tip="Sent at test start; the MCU should flash the sync LED"),
            FieldSpec("stop_cmd", "Stop command"),
            FieldSpec("line_ending", "Line ending", "choice", ["\\n", "\\r\\n", "\\r"]),
        ], note="The MCU should print lines like  t1: 230.5, t2: 241  (any number of name: value pairs)."):
            self._save_cfg()
            if self.mcu.active and not self.mcu.simulated:
                self.mcu.connect(self.mcu.port)

    def _mcu_test_sync(self):
        if self.runner.busy:
            return
        ok = self.mcu.send_command(self.cfg.mcu.start_cmd)
        self.store.add_event("info", f"Manual '{self.cfg.mcu.start_cmd}' " + ("sent" if ok else "NOT sent (not connected)"))

    def _igniter_disconnect(self):
        try:
            self.igniter.off()
        except Exception:
            pass
        self.igniter.disconnect()

    def _igniter_settings(self):
        if edit_dataclass(self, "Igniter", self.cfg.igniter, [
            FieldSpec("baud", "Baud rate", "choice", [9600, 19200, 38400, 57600, 115200, 230400]),
        ], note="ESP32 igniter: commands ON <ms>, OFF, PING at 115200 baud. The firmware limits one spark to 10 s."):
            self._save_cfg()
            if self.igniter.active and not self.igniter.simulated:
                self.igniter.connect(self.igniter.port)

    def _igniter_test(self):
        if self.runner.busy:
            return
        ok = self.igniter.fire(1000)
        self.store.add_event("info", "Igniter test spark 1000 ms " + ("sent" if ok is not False else "NOT sent"))

    def _vax_settings(self):
        QMessageBox.information(self, "VAX-1030 passive reader",
                                "57600 baud, 8N1; receive-only, no flow control.\n\n"
                                "Keep the original display connected and polling. Select the adapter COM port "
                                "on the VAX card. Close other serial readers first.\n\n"
                                "UART tap: adapter RX to MCU pin 42 / transceiver DI pin 4, and common GND. "
                                "Leave TX, VCC, RTS and DTR disconnected. Use an RX-compatible voltage level.\n\n"
                                "The external USB-shaped socket carries RS-485 and needs an RS-485 adapter.\n\n"
                                "Current is unsigned; power is calculated V x I. Unknown fields remain raw. "
                                "See Help → Hardware & protocol guide.")

    def _sl_help(self):
        QMessageBox.information(self, "SL-451", "The SL-451 (CEM DT-8852 inside) appears as a Silicon Labs CP210x "
                                "COM port.\n\nAfter connecting, press the SETUP key on the meter once - only then "
                                "does it start streaming readings (about 20 per second).\n\nWeighting (A/C) and "
                                 "Fast/Slow are set on the meter and logged automatically.\n\n"
                                 "No COM port? Run check_devices.bat in the app folder. A descriptor failure "
                                 "means Windows cannot identify the USB device; try another data cable and USB port.")

    def _cam_settings(self, cam: Camera):
        if self.runner.busy:
            QMessageBox.information(self, "Camera settings", "Stop the test before changing camera settings.")
            return
        if edit_dataclass(self, cam.title, cam.settings, [
            FieldSpec("profile", "Camera type", "choice", [("auto", "Detect automatically"),
                      ("generic", "Standard camera"), ("topdon_tc001", "TOPDON TC001 — temperature data"),
                      ("hikmicro_mini2_v2", "HIKMICRO Mini2 V2 — raw data")],
                      tip="Thermal modes read the camera's sensor data directly and save it losslessly. "
                          "Windows names the TC001 just \"USB Camera\", so choose it here."),
            FieldSpec("backend", "Video driver", "choice", [("auto", "Automatic (recommended)"),
                      ("msmf", "Windows Media Foundation"), ("dshow", "DirectShow")],
                      tip="Try another driver if the device opens but gives no image."),
            FieldSpec("thermal_palette", "Thermal colours", "choice", [("inferno", "Inferno"),
                      ("gray", "Grayscale"), ("turbo", "Turbo")]),
            FieldSpec("width", "Width", "int", minimum=0, maximum=7680),
            FieldSpec("height", "Height", "int", minimum=0, maximum=4320),
            FieldSpec("fps", "Frame rate", "int", minimum=1, maximum=240),
            FieldSpec("record_quality", "Recording quality", "choice", [("standard", "Standard (H.264, recommended)"),
                      ("high", "High (H.264, larger files)"), ("mjpeg", "Legacy MJPG (very large files)")],
                      tip="Video is compressed live while recording. Thermal temperature data is always lossless."),
            FieldSpec("rotate", "Rotate", "choice", [0, 90, 180, 270]),
            FieldSpec("false_color", "False colour (gray → inferno)", "bool"),
            FieldSpec("crop_top_half", "Crop top half", "bool",
                      tip="Only for Standard camera mode; the thermal modes split the frame themselves."),
        ], note="TC001 mode captures 256×384 at 25 fps: the bottom half is decoded to °C "
                "(min/max/mean/centre). Mini2 V2 mode captures 256×344 and shows raw counts, not °C. "
                "Both override width/height/fps, crop and false-colour; rotation still applies. "
                "Full raw frames and metadata are saved with each test."):
            self._save_cfg()
            if cam.active:
                self._connect_cam(cam, cam.settings.device)

    # ---------------------------------------------------------------- test
    def _set_window(self, s):
        self.cfg.plot_window_s = s
        self.plots.window = s

    def _test_tone(self, on: bool):
        if on:
            sch = self.setup_panel.schedule
            f = sch.frequencies[0] if sch else 440.0
            if not self.tone.start(self.cfg.setup.audio_device):
                QMessageBox.warning(self, "Audio", f"Cannot open audio output:\n{self.tone.error}")
                self.setup_panel.tone_btn.setChecked(False)
                return
            self.tone.amplitude = self.cfg.setup.amplitude_pct / 100
            self.tone.waveform = self.cfg.setup.waveform
            self.tone.set_frequency(f)
            self.store.add_event("info", f"Test tone {f:g} Hz")
        else:
            self.tone.silence()

    def start_test(self):
        if self.runner.busy:
            return
        if self.setup_panel.schedule is None:
            QMessageBox.warning(self, "Cannot start", "The frequency program is invalid - check the Frequencies field.")
            return
        missing = []
        for name, d in (("Thermocouples", self.mcu), ("SL-451", self.sl), ("VAX-1030", self.vax),
                        ("Camera", self.cam_a), ("Thermal camera", self.cam_b)):
            if d.status != "connected":
                missing.append(name)
            elif d in self.devices and d.health()[0] == "stale":
                missing.append(f"{name} (no data)")
        if self.cfg.setup.test_type == "extinguish_search" and self.cfg.setup.search_auto_relight                 and self.igniter.status != "connected":
            missing.append("Igniter (automatic relight is on)")
        if missing:
            r = QMessageBox.question(self, "Start test",
                                     "These sources are not ready and will not be recorded:\n\n  • " +
                                     "\n  • ".join(missing) + "\n\nStart anyway?")
            if r != QMessageBox.Yes:
                return
        self.setup_panel.tone_btn.setChecked(False)
        self.setup_panel.flameout.stop_test()
        self.setup_panel.remember_nozzle()
        self._save_cfg()
        self.plots.reset()
        try:
            self.runner.start(self.cfg)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Cannot start", str(e))
            return
        self.plots.show_schedule(self.runner.schedule)
        self.log.appendPlainText("─" * 70)
        self._last_run_dir = self.runner.run_dir

    def stop_test(self):
        if self.runner.state == "running":
            self.runner.abort()
        else:
            self.tone.silence()
            self.setup_panel.tone_btn.setChecked(False)

    def _on_run_finished(self):
        st = self.runner.state
        self.btn_open.setEnabled(self._last_run_dir is not None)
        if st == "done":
            self.setup_panel.set_trial(self.cfg.setup.trial + 1)
            self._save_cfg()
            files = "\n".join(f"  • {p.name}" for p in self.runner.report_files) or "  (no reports selected)"
            box = QMessageBox(self)
            box.setWindowTitle("Test complete")
            box.setText(f"Run saved to:\n{self.runner.run_dir}\n\n{files}")
            open_btn = box.addButton("Open folder", QMessageBox.AcceptRole)
            box.addButton("Close", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is open_btn:
                self._open_last()
        elif st == "error":
            QMessageBox.critical(self, "Run failed", self.runner.error)

    def _open_last(self):
        if self._last_run_dir:
            self._open_path(self._last_run_dir)

    def _open_path(self, p: Path):
        p.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _regen_reports(self):
        if self.runner.busy:
            return
        d = QFileDialog.getExistingDirectory(self, "Select run folder", self.cfg.setup.output_dir)
        if not d:
            return
        if not (Path(d) / "session.json").exists():
            QMessageBox.warning(self, "Not a run folder", "session.json not found in that folder.")
            return
        from ..reports import generate_all
        self._last_run_dir = Path(d)
        self.runner.state = "reports"
        self.runner.report_progress = (0.0, "Starting...")

        def work():
            try:
                self.runner.report_files = generate_all(Path(d), self.cfg.setup, self.runner._progress)
                self.runner.state = "done"
            except Exception as e:  # noqa: BLE001
                self.runner.error = str(e)
                self.runner.state = "error"
        self.runner.run_dir = Path(d)
        threading.Thread(target=work, daemon=True).start()

    def _compare_designs(self):
        from .compare_dialog import CompareDialog
        CompareDialog(self, self.cfg.setup.output_dir).exec()

    def _show_help(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Hardware & protocol guide")
        dlg.resize(820, 760)
        lay = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        try:
            tb.setMarkdown(README.read_text(encoding="utf-8"))
        except OSError:
            tb.setPlainText("README.md not found")
        lay.addWidget(tb)
        dlg.exec()

    # ----------------------------------------------------------------- loop
    def _on_event(self, ev):
        color = {"warning": theme.WARN, "flameout": theme.ERR, "sync": theme.OK, "step": theme.ACCENT,
                 "mark": theme.TEXT}.get(ev.kind, theme.MUTED)
        t = f"{ev.t:8.2f}s" if self.store.recording else "   live "
        self.log.appendHtml(f"<span style='color:{theme.MUTED}'>{t}</span>&nbsp;&nbsp;"
                            f"<span style='color:{color};font-weight:600'>{ev.kind.upper():<8}</span>&nbsp;"
                            f"<span style='color:{theme.TEXT}'>{ev.text}</span>")
        self.log.moveCursor(QTextCursor.End)
        if self.store.recording:
            self.plots.add_event(ev.t, ev.kind, ev.text)

    def _tick(self):
        self._tick_n += 1
        running = self.runner.state == "running"
        for view, cam in ((self.view_a, self.cam_a), (self.view_b, self.cam_b)):
            if cam.status == "connected":
                if cam.latest_seq != view.seq:
                    view.set_frame(cam.latest, cam.latest_seq)
                view.info = f"{cam.status_text}  {cam.fps_measured:.0f} fps"
            elif view.seq != -1:
                view.clear()
                view.info = ""
            view.title = cam.title if cam.status == "connected" else f"{cam.title} - offline"
            rec = running and cam.status == "connected"
            if rec or view.recording:
                view.recording = rec
                view.update()
        if self._tick_n % 3 == 0 and not self.isMinimized():
            self.plots.refresh()
        if self._tick_n % 3 == 0:
            self.search_prompt.sync(self.runner.search if running else None)
            if running and (self.runner.search is not None or self.cfg.setup.fo_auto_mark):
                self.setup_panel.flameout.show_detector(self.runner.detector)
        if self._tick_n % 6 == 0:
            self._update_header()
        if self._tick_n % 6 == 0:
            self._update_readouts()
            self._update_devices()
        st = self.runner.state
        if st != self._prev_state:
            locked = self.runner.busy
            self.setup_panel.set_locked(locked)
            for c in self.cards.values():
                c.set_locked(locked)
            self.btn_start.setEnabled(not locked)
            if self._prev_state in ("running", "saving", "reports") and st in ("done", "error"):
                self._prev_state = st
                self._update_header()
                self._on_run_finished()
            self._prev_state = st

    def _update_header(self):
        r = self.runner
        st = r.state
        colors = {"idle": ("#2a333d", theme.MUTED), "running": (theme.ERR, "#fff"), "saving": (theme.WARN, "#000"),
                  "reports": (theme.INFO, "#fff"), "done": (theme.OK, "#fff"), "error": (theme.ERR, "#fff")}
        bg, fg = colors.get(st, colors["idle"])
        label = {"running": "● RECORDING", "reports": "GENERATING REPORTS"}.get(st, st.upper())
        if self.tone.playing and st != "running":
            label, bg, fg = "TEST TONE", theme.WARN, "#000"
        self.badge.setText(label)
        badge_style = (bg, fg)
        if getattr(self, "_badge_style", None) != badge_style:
            self.badge.setStyleSheet(f"background:{bg}; color:{fg};")
            self._badge_style = badge_style
        f = self.tone.frequency
        self.big_freq.setText(f"{f:,.1f} Hz" if f > 0 else "— Hz")
        self.volume_lbl.setText(f"Volume: {self.tone.amplitude * 100 if self.tone.playing else 0:.0f}%")
        sch = r.schedule if st == "running" else self.setup_panel.schedule
        if st == "running" and r.search is not None:     # variable length: no total time
            t = self.store.now()
            self.time_lbl.setText(fmt_time(t))
            self.progress.setRange(0, 1000)
            done = r.search.index + (r.search.phase in ("relight", "post", "done"))
            self.progress.setValue(int(1000 * done / len(r.search.frequencies)))
            self.step_lbl.setText(r.search.status(t))
        elif st == "running" and sch:
            t = self.store.now()
            self.time_lbl.setText(f"{fmt_time(t)} / {fmt_time(sch.total)}")
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(1000 * min(1.0, t / max(sch.total, 1e-6))))
            step = sch.step_at(t)
            if step:
                self.step_lbl.setText(f"Step {step.index + 1} / {len(sch.steps)}  ·  {step.label}  ·  "
                                      f"next in {step.t_end - t:4.1f} s")
            else:
                self.step_lbl.setText("Baseline - no sound" if t < sch.tone_start else "Post-roll - sound off")
        elif st in ("saving", "reports"):
            frac, text = r.report_progress if st == "reports" else (0, "Saving data...")
            self.step_lbl.setText(text)
            self.progress.setValue(int(frac * 1000))
        else:
            self.progress.setValue(0)
            if sch:
                self.step_lbl.setText(f"Ready  ·  {sch.summary()}")
                self.time_lbl.setText(f"00:00.0 / {fmt_time(sch.total)}")
            else:
                self.step_lbl.setText("Invalid frequency program")
        self.btn_stop.setEnabled(st == "running" or self.tone.playing)
        self.btn_flame.setEnabled(st == "running")
        self.btn_mark.setEnabled(st == "running")

    def _update_readouts(self):
        temps = [self.store.latest(n) for n in self.store.names("temperature")]
        temps = [v for _, v in filter(None, temps)]
        self.t_tmax.set(f"{max(temps):.0f}" if temps else "--")
        spl = self.store.latest("SPL")
        self.t_spl.set(f"{spl[1]:.1f}" if spl else "--", self.sl.parser.weighting)
        for tile, name, fmt in ((self.t_volt, "Voltage", "{:.2f}"), (self.t_curr, "Current", "{:.2f}"),
                                (self.t_pow, "Power", "{:.3f}")):
            v = self.store.latest(name)
            tile.set(fmt.format(v[1]) if v and self.vax.health()[0] == "ok" else "--")
        f = self.tone.frequency
        self.t_freq.set(f"{f:.1f}" if f > 0 else "--")
        rd = self.runner.run_dir if self.runner.state != "idle" else None
        self.status_lbl.setText(f"Run folder: {rd}" if rd else f"Output: {self.cfg.setup.output_dir}")

    def _update_devices(self):
        for key, dev in (("mcu", self.mcu), ("sl", self.sl), ("vax", self.vax), ("igniter", self.igniter)):
            state, text = dev.health()
            self.cards[key].update_health(state, text, dev.readout(), dev.active)
        for key, cam in (("cam_a", self.cam_a), ("cam_b", self.cam_b)):
            state, text = cam.health()
            self.cards[key].update_health(state, text, "", cam.active)

    # ---------------------------------------------------------------- settings
    def _save_cfg(self):
        self.cfg.save()
        self._cfg_seen = self._settings_signature()

    @staticmethod
    def _settings_signature():
        try:
            st = settings_api.settings_path().stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def _watch_settings(self):
        """Tell outside tools whether the app is busy, and load settings.json if they changed it."""
        busy = self.runner.busy
        try:
            settings_api.write_app_status(busy, self.runner.state)
        except OSError:
            pass
        sig = self._settings_signature()
        if sig is None or sig == self._cfg_seen or busy:
            return                      # while busy: picked up after the test (tools refuse to write then)
        self._cfg_seen = sig
        try:
            new = AppConfig.load()
        except Exception:               # noqa: BLE001 - a half-written file: try again next second
            self._cfg_seen = None
            return
        changes = settings_api.diff(settings_api.flatten(self.cfg), settings_api.flatten(new))
        if not changes:
            return
        for f in fields(self.cfg):      # copy into the existing objects: panels and devices keep references
            cur, val = getattr(self.cfg, f.name), getattr(new, f.name)
            if is_dataclass(cur):
                for k in cur.__dataclass_fields__:
                    setattr(cur, k, getattr(val, k))
            else:
                setattr(self.cfg, f.name, val)
        self.setup_panel.reload()
        self.store.add_event("info", "Settings changed outside the app: " + "; ".join(changes))
        moved = [c.split(":")[0] for c in changes
                 if c.split(":")[0] in ("mcu.port", "sl451.port", "vax.port", "cam_a.device", "cam_b.device")]
        if moved:
            self.store.add_event("warning", "Reconnect to use the new " + ", ".join(moved))
        self._save_cfg()                # keep the file identical to what the app shows (e.g. clamped values)

    # ---------------------------------------------------------------- close
    def closeEvent(self, e):
        if self.runner.busy:
            r = QMessageBox.question(self, "Quit", "A test or report is in progress. Quit anyway?")
            if r != QMessageBox.Yes:
                e.ignore()
                return
            self.runner.abort(skip_reports=True)
        self.tone.stop()
        try:
            self.igniter.off()
        except Exception:
            pass
        self._save_cfg()
        geometry.remember(self)
        for d in self.devices + [self.cam_a, self.cam_b]:
            try:
                d.disconnect()
            except Exception:
                pass
        e.accept()
