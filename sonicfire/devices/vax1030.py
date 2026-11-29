"""Passive VAX-1030 reader, based on the user's 31 October 2026 captures.

See docs/VAX1030-protocol-guide.md. The external socket carries RS-485;
logic UART monitoring uses the verified MCU TX tap. Never transmit here.
"""
from __future__ import annotations

from datetime import datetime, timezone
import random
import time

from .base import DeviceBase, serial

MEASUREMENT_SIZE = 29


def decode_measurement(packet: bytes) -> dict:
    """Decode a complete checked frame; preserve unverified fields without units."""
    if len(packet) != MEASUREMENT_SIZE or packet[:2] != b"\xaa\x1c":
        raise ValueError("Expected a 29-byte VAX measurement frame")
    if sum(packet[:-1]) & 0xff != packet[-1]:
        raise ValueError("Bad VAX checksum")
    def u16(offset):
        return int.from_bytes(packet[offset:offset + 2], "big")
    def u32(offset):
        return int.from_bytes(packet[offset:offset + 4], "big")
    volts, amps = u16(4) / 100.0, u16(6) / 100.0
    temperature = u16(24)
    return {
        "volts": volts, "amps": amps, "watts": volts * amps,
        "voltage_raw": u16(4), "current_raw": u16(6),
        "packet_power_raw": u32(8), "packet_power_w_inferred": u32(8) / 1000.0,
        "capacity_raw": u32(12), "energy_raw": u32(16), "timer_raw": u32(20),
        "temperature_raw": temperature,
        "temperature_c_candidate": temperature if temperature <= 120 else None,
        "status_raw": u16(26), "identifiers_raw": packet[2:4].hex(" "),
        "packet_hex": packet.hex(" "),
    }


class VAX1030Parser:
    """Stream framing with additive checksum and recovery after noise/truncation."""

    def __init__(self):
        self.buf = bytearray()
        self.last_input = None
        self.counters = dict(bytes=0, measurements=0, polls=0, bad_lengths=0,
                             bad_checksums=0, expired_partials=0, discarded_bytes=0)

    def feed(self, data: bytes, now: float | None = None) -> list[dict]:
        now = time.monotonic() if now is None else now
        if self.buf and self.last_input is not None and now - self.last_input >= 1.0:
            self.counters["expired_partials"] += 1
            self.counters["discarded_bytes"] += len(self.buf)
            self.buf.clear()
        if data:
            self.last_input = now
            self.counters["bytes"] += len(data)
            self.buf.extend(data)
        out = []
        while self.buf:
            i = self.buf.find(0xAA)
            if i < 0:
                self.counters["discarded_bytes"] += len(self.buf)
                self.buf.clear()
                break
            if i:
                self.counters["discarded_bytes"] += i
                del self.buf[:i]
            if len(self.buf) < 2:
                break
            size = self.buf[1] + 1
            if size not in (5, MEASUREMENT_SIZE):
                self.counters["bad_lengths"] += 1
                self.counters["discarded_bytes"] += 1
                del self.buf[:1]
                continue
            if len(self.buf) < size:
                break
            packet = bytes(self.buf[:size])
            if sum(packet[:-1]) & 0xff != packet[-1]:
                self.counters["bad_checksums"] += 1
                self.counters["discarded_bytes"] += 1
                del self.buf[:1]
                continue
            del self.buf[:size]
            if size == 5:
                self.counters["polls"] += 1
            else:
                self.counters["measurements"] += 1
                out.append(decode_measurement(packet))
        return out


def open_passive_serial(port):
    """Set control lines inactive before opening; no flow control or writes."""
    ser = serial.Serial(port=None, baudrate=57600, bytesize=8, parity="N", stopbits=1,
                        timeout=0.2, xonxoff=False, rtscts=False, dsrdtr=False)
    ser.dtr = False
    ser.rts = False
    ser.port = port
    ser.open()
    drain_backlog(ser)
    return ser


def drain_backlog(ser, max_s: float = 2.0, live_bytes: int = 64):
    """Discard the stale data the FTDI/Windows driver hands over right after the port opens.

    Measured on COM4: ~20-60 KB arrive in the first second (minutes of old frames plus wrapped
    garbage), which showed up as bursts of bad checksums and old readings stamped "now". A single
    reset_input_buffer() is not enough - more keeps arriving for a moment - so read and drop until
    a 0.1 s read brings no more than the live rate (~30 B per 0.1 s at 5 frames/s). Host-side
    only: nothing is sent to the meter.
    """
    if not hasattr(ser, "timeout"):
        return
    timeout = ser.timeout
    try:
        ser.reset_input_buffer()
        ser.timeout = 0.1
        deadline = time.monotonic() + max_s
        while time.monotonic() < deadline:
            if len(ser.read(4096)) <= live_bytes:
                break
    except Exception:
        pass
    finally:
        ser.timeout = timeout


class VAX1030(DeviceBase):
    name = "VAX-1030"
    stale_after = 3.0
    measurement_notes = ("Current is unsigned /100; reverse-current encoding is unverified. "
                         "Power is calculated V x I. Packet power /1000 is inferred. "
                         "Temperature is a whole-degree candidate, validated only at 23/24 C; "
                         "capacity, energy, timer and status remain raw.")

    def __init__(self, store, settings):
        super().__init__(store)
        self.settings = settings
        self.parser = VAX1030Parser()
        self._latest = None
        self.sim_amplitude = lambda: 0.0
        self.sim_frequency = lambda: 0.0

    def connect(self, port):
        self.disconnect()
        self._latest = None
        self.parser = VAX1030Parser()
        super().connect(port)

    def open_serial(self, port):
        return open_passive_serial(port)

    def run_serial(self, ser):
        self.store.add_event("info", f"VAX-1030 passive input: {self.measurement_notes}")
        while not self._stop.is_set():
            chunk = ser.read(min(ser.in_waiting or 1, 4096))
            readings = self.parser.feed(chunk)  # empty input also expires a partial frame
            for d in readings:
                self._emit(d, self.store.now())
            counts = self.parser.counters
            self.status_text = (f"{self.port} receive-only | {counts['measurements']} readings, "
                                f"{counts['polls']} polls, {counts['bytes']} bytes, "
                                f"{counts['bad_checksums']} bad checksums")
            if counts["polls"] and not counts["measurements"]:
                self.status_text += " - polls only; check RX is on module TX"

    def _emit(self, d: dict, t: float):
        self._latest = d
        self.mark_rx()
        source = f"{self.name} (unsigned current; calculated power)"
        for key, name, unit in (("volts", "Voltage", "V"), ("amps", "Current", "A"),
                                ("watts", "Power", "W")):
            self.store.add(name, d[key], unit, "power", source, t)
        for key in ("voltage_raw", "current_raw", "packet_power_raw", "capacity_raw",
                    "energy_raw", "timer_raw", "temperature_raw", "status_raw"):
            if key in d:
                self.store.add(f"VAX {key}", d[key], "raw", "other", self.name, t)
        for key, name, unit in (("packet_power_w_inferred", "VAX packet power (inferred)", "W"),
                                ("temperature_c_candidate", "VAX temperature (candidate)", "°C")):
            if d.get(key) is not None:
                self.store.add(name, d[key], unit, "other", self.name, t)
        if "packet_hex" in d:
            self.store.add_serial_packet({"t": t, "received_utc": datetime.now(timezone.utc).isoformat(),
                                          "source": self.name, "port": self.port,
                                          "fields": dict(d), "counters": dict(self.parser.counters)})

    def readout(self):
        if self._latest is None:
            return ""
        d = self._latest
        age = max(0.0, time.perf_counter() - self.last_rx)
        stale = f" | last {age:.1f}s ago (stale)" if self.health()[0] != "ok" else ""
        temperature = ""
        if "temperature_raw" in d:
            candidate = d.get("temperature_c_candidate")
            temperature = (f" | {candidate} °C candidate" if candidate is not None else
                           f" | temperature raw {d['temperature_raw']}")
        return f"{d['volts']:.2f} V  {d['amps']:.2f} A unsigned  {d['watts']:.3f} W calculated{temperature}{stale}"

    def run_simulated(self):
        while not self._stop.is_set():
            amp = self.sim_amplitude() if self.sim_frequency() > 0 else 0.0
            v = 12.0 - 0.4 * amp + random.gauss(0, 0.01)
            a = max(0.0, 0.08 + 2.2 * amp ** 2 + random.gauss(0, 0.01))
            self._emit({"volts": round(v, 2), "amps": round(a, 2), "watts": v * a}, self.store.now())
            time.sleep(0.2)
