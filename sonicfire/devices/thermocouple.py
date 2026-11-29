"""Thermocouple microcontroller (line based ASCII protocol).

Host -> MCU:   "startmeasurement\\n"   (MCU flashes the sync LED and starts streaming)
               "stopmeasurement\\n"
MCU -> Host:   either format is accepted:
  * "t1: 230.5, t2: 241.0"  any number of "name: value" pairs per line,
    separated by spaces, commas, semicolons or tabs.
  * CSV with a header, e.g. firmware/esp32_max6675:
        ms,t1,t2,t3,t4,t5
        0,231.25,240.00,nan,198.50,25.75
    A time column (ms / time / t_ms / millis) is skipped; the host clock is used.
    Rows that arrive before any header are read as "ms,t1,t2,...".
  Lines without data (e.g. "LED", "OK", "sync", "# ready") are logged as events.
"""
from __future__ import annotations

import math
import random
import re
import time

from .base import DeviceBase, serial

NUM = re.compile(r"-?\d+(?:\.\d+)?|nan", re.IGNORECASE)
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
TIME_COLS = {"MS", "TIME", "T_MS", "MILLIS", "TIME_MS", "TIMESTAMP"}
PAIR = re.compile(r"([A-Za-z][A-Za-z0-9_]*)\s*[:=]\s*(-?\d+(?:\.\d+)?|nan)", re.IGNORECASE)


def parse_line(line: str) -> list[tuple[str, float]]:
    out = []
    for key, val in PAIR.findall(line):
        try:
            v = float(val)
        except ValueError:
            continue
        if math.isnan(v):
            continue
        out.append((key.upper(), v))
    return out


class CsvParser:
    """Stateful parser for header + numeric CSV rows."""

    def __init__(self):
        self.header: list[str] | None = None

    def feed(self, line: str) -> list[tuple[str, float]] | None:
        """Pairs for a data row, [] for a header line, None if not CSV."""
        if "," not in line:
            return None
        cells = [c.strip() for c in line.split(",")]
        if all(NAME.fullmatch(c) for c in cells) and not all(c.lower() == "nan" for c in cells):
            self.header = [c.upper() for c in cells]
            return []
        if not all(NUM.fullmatch(c) for c in cells):
            return None
        header = self.header
        if header is None or len(header) != len(cells):
            header = ["MS"] + [f"T{i}" for i in range(1, len(cells))]
        out = []
        for key, cell in zip(header, cells):
            if key in TIME_COLS:
                continue
            v = float(cell)
            if not math.isnan(v):
                out.append((key, v))
        return out


def channel_meta(key: str) -> tuple[str, str]:
    """(unit, group) for an MCU key."""
    if re.fullmatch(r"T\d+|TC\d*|TEMP\d*", key):
        return "°C", "temperature"
    return "", "mcu"


class ThermocoupleMCU(DeviceBase):
    name = "Thermocouples"

    def __init__(self, store, settings):
        super().__init__(store)
        self.settings = settings
        self.sim_frequency = lambda: 0.0      # set by the app so the simulation reacts to sound
        self._sim_streaming = True
        self._csv = CsvParser()

    def _eol(self) -> bytes:
        return self.settings.line_ending.encode().decode("unicode_escape").encode()

    def open_serial(self, port):
        ser = serial.Serial()
        ser.port, ser.baudrate, ser.timeout = port, int(self.settings.baud), 0.2
        # Keep DTR/RTS released so ESP32 auto-reset circuits don't reboot the board.
        ser.dtr = False
        ser.rts = False
        ser.open()
        self._csv = CsvParser()
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        return ser

    def run_serial(self, ser):
        buf = b""
        while not self._stop.is_set():
            chunk = ser.read(ser.in_waiting or 1)
            if not chunk:
                continue
            t = self.store.now()
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                self._handle(raw.decode("ascii", "replace").strip(), t)
            if len(buf) > 4096:
                buf = b""

    def _handle(self, line: str, t: float):
        if not line:
            return
        pairs = self._csv.feed(line)
        if pairs is not None:           # CSV header ([]) or data row
            if pairs or not self._is_header(line):
                self.mark_rx()          # a row of all-'nan' still proves the link works
        else:
            pairs = parse_line(line)
            if not pairs:
                self.store.add_event("info", f"MCU: {line[:80]}", t)
                return
            self.mark_rx()
        for key, v in pairs:
            unit, group = channel_meta(key)
            self.store.add(key, v, unit, group, self.name, t)

    def _is_header(self, line: str) -> bool:
        return self._csv.header is not None and \
            [c.strip().upper() for c in line.split(",")] == self._csv.header

    def send_command(self, cmd: str) -> bool:
        if not cmd:
            return False
        if self.simulated:
            return True
        try:
            return self.write(cmd.encode() + self._eol())
        except Exception as e:  # noqa: BLE001
            self.store.add_event("warning", f"MCU write failed: {e}")
            return False

    def on_test_start(self):
        t = self.store.now()
        ok = self.send_command(self.settings.start_cmd)
        if self.status == "connected":
            self.store.add_event("sync", f"Sent '{self.settings.start_cmd}' (LED sync)" if ok else
                                 "Sync command FAILED", t)

    def on_test_stop(self):
        if self.status == "connected":
            self.send_command(self.settings.stop_cmd)
            self.store.add_event("info", f"Sent '{self.settings.stop_cmd}'")

    def readout(self):
        vals = []
        for n in self.store.names("temperature"):
            if n.startswith(("cam_a ", "cam_b ")):    # thermal camera IR max, not a thermocouple
                continue
            last = self.store.latest(n)
            if last:
                vals.append(f"{n} {last[1]:.0f}°C")
        return "  ".join(vals[:4])

    # -- simulation ------------------------------------------------------------
    def run_simulated(self):
        """Three thermocouples over a flame; the flame weakens near ~25 Hz."""
        temps = [420.0, 380.0, 300.0]
        flame = 1.0
        while not self._stop.is_set():
            f = self.sim_frequency()
            if f > 0:
                effect = math.exp(-((f - 26.0) / 4.0) ** 2)
                flame = max(0.0, flame - 0.06 * effect - 0.002)
            else:
                flame = min(1.0, flame + 0.004)
            out = []
            for i, base in enumerate(temps):
                target = 25 + (base - 25) * flame
                prev = getattr(self, "_simT", [base] * 3)[i]
                val = prev + (target - prev) * 0.15 + random.gauss(0, 3.0 * flame + 0.3)
                out.append(val)
            self._simT = out
            self._handle(", ".join(f"t{i+1}: {v:.1f}" for i, v in enumerate(out)), self.store.now())
            time.sleep(0.1)
