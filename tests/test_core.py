import pytest

from sonicfire.core.schedule import ScheduleError, build_schedule, parse_frequencies
from sonicfire.devices.sl451 import SL451Parser
from sonicfire.devices.thermocouple import parse_line


def test_parse_frequencies():
    assert parse_frequencies("20-30") == [float(x) for x in range(20, 31)]
    assert parse_frequencies("20-30:5") == [20, 25, 30]
    assert parse_frequencies("40, 60Hz; 100-110:10") == [40, 60, 100, 110]
    assert parse_frequencies("30-20:5") == [30, 25, 20]
    with pytest.raises(ScheduleError):
        parse_frequencies("abc")


def test_stepped_schedule_timing():
    s = build_schedule("20-29", 1, 20, "stepped", pre_roll=3, post_roll=2)
    assert len(s.steps) == 10 and s.dwell == pytest.approx(2.0)
    assert s.frequency_at(2.9) == 0
    assert s.frequency_at(3.0) == 20
    assert s.frequency_at(4.99) == 20
    assert s.frequency_at(5.0) == 21
    assert s.frequency_at(22.99) == 29
    assert s.frequency_at(23.0) == 0
    assert s.total == 25


def test_sweep_schedule():
    s = build_schedule("20-80", 1, 10, "sweep_linear")
    assert len(s.steps) == 1
    assert s.frequency_at(5) == pytest.approx(50)
    s = build_schedule("20-80", 1, 10, "sweep_log")
    assert s.frequency_at(5) == pytest.approx(40)


def test_mcu_line_parser():
    assert parse_line("t1: 230") == [("T1", 230.0)]
    assert parse_line("t1: 230.5, t2:-12.25\tt3=99") == [("T1", 230.5), ("T2", -12.25), ("T3", 99.0)]
    assert parse_line("LED") == []


def test_sl451_parser():
    p = SL451Parser()
    stream = bytes([0x00, 0xA5, 0x1B, 0x00, 0xA5, 0x0D, 0x07, 0x18, 0xA5, 0x0B, 0x00,
                    0xA5, 0x0D, 0x09, 0x99, 0xA5, 0x0C, 0xA5, 0x02])
    out = p.feed(stream[:7]) + p.feed(stream[7:])
    spl = [v for k, v in out if k == "spl"]
    assert spl == [71.8]          # bar-graph value (0x0C) is ignored
    assert p.weighting == "dB(A)"


def test_sl451_rejects_bad_bcd_and_recovers():
    parser = SL451Parser()
    assert parser.weighting == "dB"
    stream = bytes.fromhex("a5 0d ff ff a5 0b 00 a5 0d 07 18 a5 0b 00")
    assert [v for k, v in parser.feed(stream) if k == "spl"] == [71.8]


def test_sl451_late_marker_does_not_duplicate_fallback(monkeypatch):
    parser = SL451Parser()
    clock = [10.0]
    monkeypatch.setattr("sonicfire.devices.sl451.time.perf_counter", lambda: clock[0])
    assert parser.feed(bytes.fromhex("a5 0d 07 18")) == []
    clock[0] = 13.0
    assert parser.feed(bytes.fromhex("a5 0d 07 20 a5 0b 00")) == [("spl", 72.0)]


def test_reconnect_clears_previous_receive_health(monkeypatch):
    from sonicfire.core.datastore import DataStore
    from sonicfire.devices.base import DeviceBase
    dev = DeviceBase(DataStore())
    dev.last_rx, dev.rx_count = 123, 40
    monkeypatch.setattr("threading.Thread.start", lambda self: None)
    dev.connect("COM99")
    assert dev.last_rx == 0 and dev.rx_count == 0


def test_mcu_csv_parser_esp32_max6675():
    from sonicfire.devices.thermocouple import CsvParser
    p = CsvParser()
    assert p.feed("# ready MAX6675x5 - send 'start'") is None
    assert p.feed("ms,t1,t2,t3,t4,t5") == []
    assert p.feed("0,231.25,240.00,nan,198.50,25.75") == [
        ("T1", 231.25), ("T2", 240.0), ("T4", 198.5), ("T5", 25.75)]
    assert p.feed("250,nan,nan,nan,nan,nan") == []
    assert p.feed("t1: 230, t2: 12") is None          # pair format falls through


def test_mcu_csv_rows_without_header():
    from sonicfire.devices.thermocouple import CsvParser
    assert CsvParser().feed("500,20.5,21.0") == [("T1", 20.5), ("T2", 21.0)]


def test_mcu_device_records_csv_stream():
    from sonicfire.core.config import McuSettings
    from sonicfire.core.datastore import DataStore
    from sonicfire.devices.thermocouple import ThermocoupleMCU
    store = DataStore()
    dev = ThermocoupleMCU(store, McuSettings())
    for line in ["# ready MAX6675x5 - send 'start'", "ms,t1,t2,t3,t4,t5",
                 "0,231.25,240.00,nan,198.50,25.75", "250,232.00,241.00,nan,199.00,25.50"]:
        dev._handle(line, store.now())
    assert set(store.names("temperature")) == {"T1", "T2", "T4", "T5"}
    assert store.latest("T1")[1] == 232.0
    assert "MS" not in store.names("mcu")
    assert dev.rx_count == 2
