"""Igniter controller (ESP32, line based ASCII protocol, 115200 baud).

Host -> MCU:   "ON\n", "ON <ms>\n" (firmware clamps to 10000), "OFF\n", "PING\n"
MCU -> Host:   "OK ON <ms>", "OK OFF", "PONG", "ERR <text>", "OFF timeout",
               and "# igniter ready ..." on boot.  Every line is logged as an event.
"""
from __future__ import annotations

import time

from .base import DeviceBase, serial


class Igniter(DeviceBase):
    name = "Igniter"

    def __init__(self, store, settings):
        super().__init__(store)
        self.settings = settings
        self._on = False
        self._on_until = 0.0        # perf_counter deadline of the host-side belief

    # -- state ---------------------------------------------------------------------
    @property
    def available(self) -> bool:
        return self.simulated or self.status == "connected"

    @property
    def is_on(self) -> bool:
        if self._on and time.perf_counter() >= self._on_until:
            self._on = False        # requested time elapsed; a lost reply must not stick
        return self._on

    def health(self) -> tuple[str, str]:
        # The igniter is silent most of the time; connected means fine.
        if self.status == "connected":
            return "ok", self.status_text
        return self.status, self.status_text

    # -- serial --------------------------------------------------------------------
    def open_serial(self, port):
        ser = serial.Serial()
        ser.port, ser.baudrate, ser.timeout = port, int(self.settings.baud), 0.2
        # Keep DTR/RTS released so ESP32 auto-reset circuits don't reboot the board.
        ser.dtr = False
        ser.rts = False
        ser.open()
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        return ser

    def run_serial(self, ser):
        self.ping()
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

    def run_simulated(self):
        while not self._stop.is_set():
            self._stop.wait(0.1)

    def _handle(self, line: str, t: float | None = None):
        if not line:
            return
        self.mark_rx()
        low = line.lower()
        if low.startswith("err"):
            self.store.add_event("warning", f"Igniter: {line[:80]}", t)
            return
        if low.startswith("off timeout") or low.startswith("ok off"):
            self._on = False
        self.store.add_event("info", f"Igniter: {line[:80]}", t)

    def _send(self, text: str) -> bool:
        try:
            return bool(self.write(text.encode("ascii") + b"\n"))
        except Exception as e:  # noqa: BLE001
            self.store.add_event("warning", f"Igniter write failed: {e}")
            return False

    # -- commands ------------------------------------------------------------------
    def fire(self, ms: int) -> bool:
        ms = max(1, int(ms))
        ok = True if self.simulated else self._send(f"ON {ms}")
        if ok:
            self._on = True
            self._on_until = time.perf_counter() + ms / 1000.0
            self.store.add_event("info", f"Igniter ON {ms} ms")
        else:
            self.store.add_event("warning", "Igniter ON failed (not connected?)")
        return ok

    def off(self) -> bool:
        was_on = self.is_on
        self._on = False
        ok = True if self.simulated else self._send("OFF")    # always sent: the safe default
        if ok and was_on:
            self.store.add_event("info", "Igniter OFF")       # logged only when it was on
        return ok

    def ping(self) -> bool:
        if self.simulated:
            return True
        return self._send("PING")

    def on_test_stop(self):
        self.off()

    def disconnect(self):
        try:
            self.off()
        except Exception:  # noqa: BLE001
            pass
        super().disconnect()

    def readout(self) -> str:
        return "ON" if self.is_on else "off"
