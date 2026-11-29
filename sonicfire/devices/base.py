"""Common machinery for serial instruments (real or simulated)."""
from __future__ import annotations

import threading
import time

from ..core.config import SIM
from ..core.datastore import DataStore

try:
    import serial
    from serial.tools import list_ports
except ImportError:     # pragma: no cover
    serial = None
    list_ports = None


def available_ports() -> list[tuple[str, str]]:
    """[(device, description)] for all serial ports on this machine."""
    if list_ports is None:
        return []
    out = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        desc = p.description or ""
        if p.vid is not None:
            desc += f"  [{p.vid:04X}:{p.pid:04X}]"
        out.append((p.device, desc))
    return out


class DeviceBase:
    """A device owns one background thread that reads data into the store."""

    name = "Device"
    stale_after = 2.0       # seconds without data before status shows 'no data'

    def __init__(self, store: DataStore):
        self.store = store
        self.port = ""
        self.status = "disconnected"    # disconnected | connecting | connected | error
        self.status_text = "Not connected"
        self.last_rx = 0.0
        self.rx_count = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ser = None
        self._tx_lock = threading.Lock()

    # -- lifecycle ------------------------------------------------------------
    @property
    def simulated(self) -> bool:
        return self.port == SIM

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def connect(self, port: str):
        self.disconnect()
        if not port:
            self._set("error", "No port selected")
            return
        self.port = port
        self.last_rx = 0.0
        self.rx_count = 0
        self._stop.clear()
        self._set("connecting", f"Opening {port}...")
        self._thread = threading.Thread(target=self._run_guarded, name=f"{self.name}-rx", daemon=True)
        self._thread.start()

    def disconnect(self):
        self._stop.set()
        ser = self._ser
        if ser is not None:
            try:
                ser.cancel_read()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None
        self._set("disconnected", "Not connected")

    def _run_guarded(self):
        try:
            if self.simulated:
                self._set("connected", "Simulated")
                self.run_simulated()
            else:
                self._ser = self.open_serial(self.port)
                self._set("connected", f"Connected {self.port}")
                self.store.add_event("info", f"{self.name} connected on {self.port}")
                self.run_serial(self._ser)
        except Exception as e:     # noqa: BLE001 - surface any driver error in the UI
            if not self._stop.is_set():
                self._set("error", str(e).splitlines()[0][:120])
                self.store.add_event("warning", f"{self.name}: {e}")
        finally:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def _set(self, status: str, text: str):
        self.status, self.status_text = status, text

    def mark_rx(self):
        self.last_rx = time.perf_counter()
        self.rx_count += 1

    def health(self) -> tuple[str, str]:
        """(state, text) for the UI indicator."""
        if self.status == "connected":
            age = time.perf_counter() - self.last_rx if self.last_rx else None
            if age is None or age > self.stale_after:
                return "stale", f"{self.status_text} - waiting for data"
            return "ok", self.status_text
        return self.status, self.status_text

    # -- to override -------------------------------------------------------------
    def open_serial(self, port: str):
        raise NotImplementedError

    def run_serial(self, ser):
        raise NotImplementedError

    def run_simulated(self):
        raise NotImplementedError

    def write(self, data: bytes):
        ser = self._ser
        if ser is None:
            return False
        with self._tx_lock:
            ser.write(data)
            ser.flush()
        return True

    def on_test_start(self):
        pass

    def on_test_stop(self):
        pass

    def readout(self) -> str:
        return ""
