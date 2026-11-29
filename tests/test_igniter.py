import time

from sonicfire.core.config import SIM, IgniterSettings
from sonicfire.core.datastore import DataStore
from sonicfire.devices.igniter import Igniter


class FakeSerial:
    def __init__(self):
        self.written = b""

    def write(self, data):
        self.written += data

    def flush(self):
        pass


def make(connected=True):
    store = DataStore()
    dev = Igniter(store, IgniterSettings())
    ser = FakeSerial()
    if connected:
        dev._ser = ser
        dev.status = "connected"
    return dev, store, ser


def texts(store, kind=None):
    return [e.text for e in store.events if kind is None or e.kind == kind]


def test_fire_sends_on_and_sets_is_on():
    dev, store, ser = make()
    assert dev.available
    assert dev.fire(3000) is True
    assert ser.written == b"ON 3000\n"
    assert dev.is_on and dev.readout() == "ON"
    assert "Igniter ON 3000 ms" in texts(store)


def test_off_timeout_reply_clears_is_on():
    dev, store, ser = make()
    dev.fire(3000)
    dev._handle("OFF timeout")
    assert not dev.is_on and dev.readout() == "off"
    assert "Igniter: OFF timeout" in texts(store, "info")
    assert dev.rx_count == 1


def test_ok_off_reply_clears_is_on():
    dev, _, _ = make()
    dev.fire(3000)
    dev._handle("OK OFF")
    assert not dev.is_on


def test_off_sends_off():
    dev, store, ser = make()
    dev.fire(3000)
    assert dev.off() is True
    assert ser.written.endswith(b"OFF\n")
    assert not dev.is_on
    assert "Igniter OFF" in texts(store)


def test_host_side_expiry():
    dev, _, _ = make()
    dev.fire(30)
    assert dev.is_on
    time.sleep(0.06)
    assert not dev.is_on


def test_simulated_fire_and_off():
    store = DataStore()
    dev = Igniter(store, IgniterSettings())
    dev.port = SIM
    assert dev.available
    assert dev.fire(500) is True and dev.is_on
    assert "Igniter ON 500 ms" in texts(store)
    assert dev.off() is True and not dev.is_on
    assert "Igniter OFF" in texts(store)


def test_err_logged_as_warning():
    dev, store, _ = make()
    dev._handle("ERR bad arg")
    assert "Igniter: ERR bad arg" in texts(store, "warning")


def test_on_test_stop_sends_off():
    dev, _, ser = make()
    dev.fire(1000)
    dev.on_test_stop()
    assert ser.written.endswith(b"OFF\n") and not dev.is_on


def test_disconnected_is_safe():
    dev, _, _ = make(connected=False)
    assert not dev.available
    assert dev.fire(1000) is False and not dev.is_on
    assert dev.off() is False


def test_health_ok_when_connected_without_data():
    dev, _, _ = make()
    assert dev.health()[0] == "ok"


def test_write_exception_returns_false():
    dev, store, ser = make()

    def boom(data):
        raise OSError("gone")
    ser.write = boom
    assert dev.fire(1000) is False
    assert any("write failed" in t for t in texts(store, "warning"))
