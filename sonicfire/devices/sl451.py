"""Voltcraft SL-451 sound level meter.

The SL-451 is a re-badged CEM DT-8852 (also sold as Trotec SL400, ATP SL-8852).
Inside is a Silicon Labs CP2102 USB-UART, so it appears as a normal COM port.
9600 baud 8N1. The meter streams packets on its own at ~20 Hz once the SETUP
key has been pressed on the meter (this also disables auto power-off):

    0xA5 <token> [data...]
    token 0x0D + 2 bytes  current SPL x10 in BCD  (e.g. 0x07 0x18 -> 71.8 dB)
    token 0x0B + 1 byte   previous 0x0D was the main display reading
    token 0x0C            previous 0x0D was the bar-graph reading
    token 0x1B / 0x1C + 1 dBA / dBC weighting
    token 0x02 / 0x03     Fast / Slow time weighting
    token 0x07 / 0x08     over / under range
    token 0x06 + 3 bytes  clock (BCD)

Reference: https://sigrok.org/wiki/CEM_DT-8852
"""
from __future__ import annotations

import math
import random
import time

from .base import DeviceBase, serial

DATA_LEN = {0x06: 3, 0x0B: 1, 0x0D: 2, 0x1B: 1, 0x1C: 1}
KNOWN = set(DATA_LEN) | {0x02, 0x03, 0x04, 0x05, 0x07, 0x08, 0x09, 0x0A, 0x0C, 0x0E,
                         0x0F, 0x11, 0x19, 0x1A, 0x1F, 0x30, 0x40, 0x4B, 0x4C}


def bcd(b: int) -> int:
    return (b >> 4) * 10 + (b & 0x0F)


class SL451Parser:
    """Byte-stream state machine; yields ('spl', value) and ('state', text)."""

    def __init__(self):
        self.buf = bytearray()
        self.pending: float | None = None
        self.seen_marker = False
        self.first_spl_time = None
        self.weighting = "dB"  # weighting is unknown until the meter reports it
        self.time_weighting = ""
        self.range_flag = ""

    def feed(self, data: bytes):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(0xA5)
            if i < 0:
                self.buf.clear()
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < 2:
                break
            tok = self.buf[1]
            if tok not in KNOWN:
                del self.buf[:1]
                continue
            n = DATA_LEN.get(tok, 0)
            if len(self.buf) < 2 + n:
                break
            data_b = bytes(self.buf[2:2 + n])
            del self.buf[:2 + n]
            out.extend(self._token(tok, data_b))
        return out

    def _token(self, tok: int, d: bytes):
        if tok == 0x0D:
            if any((b >> 4) > 9 or (b & 15) > 9 for b in d):
                self.pending = None
                return []
            value = (bcd(d[0]) * 100 + bcd(d[1])) / 10.0
            if not 0 <= value <= 199.9:
                self.pending = None
                return []
            if self.seen_marker:
                self.pending = value
                return []
            # Fallback for firmware that never sends 0x0B/0x0C markers.
            if self.first_spl_time is None:
                self.first_spl_time = time.perf_counter()
            if time.perf_counter() - self.first_spl_time > 2.0:
                self.pending = None
                return [("spl", value)]
            self.pending = value
            return []
        if tok == 0x0B:
            self.seen_marker = True
            v, self.pending = self.pending, None
            return [("spl", v)] if v is not None else []
        if tok == 0x0C:
            self.seen_marker = True
            self.pending = None
            return []
        if tok in (0x1B, 0x1C):
            w = "dB(A)" if tok == 0x1B else "dB(C)"
            if w != self.weighting:
                self.weighting = w
                return [("state", f"weighting {w}")]
        elif tok in (0x02, 0x03):
            tw = "Fast" if tok == 0x02 else "Slow"
            if tw != self.time_weighting:
                self.time_weighting = tw
                return [("state", f"time weighting {tw}")]
        elif tok in (0x07, 0x08, 0x11):
            flag = {0x07: "OVER range", 0x08: "UNDER range", 0x11: ""}[tok]
            if flag != self.range_flag:
                self.range_flag = flag
                if flag:
                    return [("state", flag)]
        elif tok in (0x04, 0x05, 0x0E, 0x0F, 0x1F):
            state = {0x04: "MAX hold", 0x05: "MIN hold", 0x0E: "live mode",
                     0x0F: "battery low", 0x1F: "battery OK"}[tok]
            key = "battery" if tok in (0x0F, 0x1F) else "mode"
            if getattr(self, key, None) != state:
                setattr(self, key, state)
                return [("state", state)]
        return []


class SL451(DeviceBase):
    name = "SL-451"

    def __init__(self, store, settings):
        super().__init__(store)
        self.settings = settings
        self.parser = SL451Parser()
        self.sim_frequency = lambda: 0.0
        self.sim_amplitude = lambda: 0.0

    def open_serial(self, port):
        ser = serial.Serial(port, 9600, bytesize=8, parity="N", stopbits=1, timeout=0.2)
        try:
            ser.reset_input_buffer()     # drop stale bytes the driver kept while the port was closed
        except Exception:
            pass
        return ser

    def run_serial(self, ser):
        self.parser = SL451Parser()
        self.status_text = f"{self.port} - press SETUP on meter if no data"
        while not self._stop.is_set():
            chunk = ser.read(ser.in_waiting or 1)
            if not chunk:
                continue
            t = self.store.now()
            for kind, val in self.parser.feed(chunk):
                self._emit(kind, val, t)

    def _emit(self, kind, val, t):
        if kind == "spl":
            self.mark_rx()
            self.status_text = f"Connected {self.port} ({self.parser.weighting} {self.parser.time_weighting})".strip()
            if self.parser.range_flag:
                self.status_text += f" - {self.parser.range_flag}"
            self.store.add("SPL", val, self.parser.weighting, "sound", self.name, t)
        elif kind == "state":
            self.store.add_event("info", f"SL-451 {val}", t)

    def readout(self):
        if self.health()[0] != "ok":
            return ""
        last = self.store.latest("SPL")
        if not last:
            return ""
        flag = f" ({self.parser.range_flag})" if self.parser.range_flag else ""
        return f"{last[1]:.1f} {self.parser.weighting}{flag}"

    def run_simulated(self):
        level = 45.0
        while not self._stop.is_set():
            f = self.sim_frequency()
            amp = self.sim_amplitude()
            target = 45.0
            if f > 0 and amp > 0:
                # crude A-weighting: low frequencies read much lower in dB(A)
                target = 105 + 20 * math.log10(amp) - 50.0 / (1 + (f / 40.0) ** 2)
            level += (target - level) * 0.3
            self._emit("spl", round(level + random.gauss(0, 0.4), 1), self.store.now())
            time.sleep(0.05)
