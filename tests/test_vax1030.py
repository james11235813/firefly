"""Regression fixtures from the user's VAX1030 protocol guide, revision 1.0."""
import json

import pytest

from sonicfire.core.config import AppConfig, VaxSettings
from sonicfire.core.datastore import DataStore
from sonicfire.core.schedule import build_schedule
from sonicfire.core.session import load_session, save_session
from sonicfire.devices.vax1030 import VAX1030, VAX1030Parser, decode_measurement, open_passive_serial

FIXTURE = bytes.fromhex('AA 1C 01 01 04 8A 00 01 00 00 00 74 00 00 00 00 00 00 00 09 00 00 00 F1 00 17 00 1A F6')
POLL = bytes.fromhex('AA 04 01 01 B0')


def changed(offset, data):
    frame = bytearray(FIXTURE)
    frame[offset:offset + len(data)] = data
    frame[-1] = sum(frame[:-1]) & 255
    return bytes(frame)


def test_verified_example_and_raw_uncertainties():
    d = decode_measurement(FIXTURE)
    assert d['volts'] == 11.62
    assert d['amps'] == 0.01
    assert d['watts'] == pytest.approx(0.1162)
    assert d['packet_power_w_inferred'] == 0.116
    assert d['capacity_raw'] == 0
    assert d['energy_raw'] == 9
    assert d['timer_raw'] == 241
    assert d['temperature_raw'] == d['temperature_c_candidate'] == 23
    assert d['status_raw'] == 26
    assert d['identifiers_raw'] == '01 01'
    assert bytes.fromhex(d['packet_hex']) == FIXTURE
    assert not {'ah', 'wh', 'uptime'} & d.keys()


@pytest.mark.parametrize('split', range(69))
def test_all_stream_splits(split):
    stream = b'noise' + POLL + FIXTURE + FIXTURE
    p = VAX1030Parser()
    out = p.feed(stream[:split], now=0) + p.feed(stream[split:], now=0.1)
    assert len(out) == 2
    assert p.counters['polls'] == 1
    assert p.counters['measurements'] == 2
    assert p.counters['bad_checksums'] == 0
    assert not p.buf


def test_byte_at_a_time_and_embedded_header():
    frame = changed(16, bytes.fromhex('aa 1c aa 04'))
    p = VAX1030Parser()
    out = []
    for b in frame:
        out.extend(p.feed(bytes([b]), now=0))
    assert len(out) == 1
    assert out[0]['energy_raw'] == 0xaa1caa04


def test_bad_checksum_length_noise_and_recovery():
    p = VAX1030Parser()
    bad = FIXTURE[:-1] + b'\x00'
    out = p.feed(b'\xaa\xff' + bad + POLL + FIXTURE, now=0)
    assert len(out) == 1
    assert p.counters['bad_lengths'] > 0
    assert p.counters['bad_checksums'] == 1
    assert p.counters['polls'] == 1


def test_expiry_before_new_data_and_on_timeout():
    p = VAX1030Parser()
    assert not p.feed(FIXTURE[:8], now=0)
    assert not p.feed(b'', now=1.1)
    assert p.counters['expired_partials'] == 1
    assert len(p.feed(FIXTURE, now=1.2)) == 1
    p.feed(FIXTURE[:8], now=2)
    assert len(p.feed(FIXTURE, now=3.1)) == 1
    assert p.counters['expired_partials'] == 2


def test_opaque_identifiers_no_filtering_and_no_power_consistency_rejection():
    p = VAX1030Parser()
    frame = changed(2, b'\xff\x80')
    assert p.feed(frame)[0]['identifiers_raw'] == 'ff 80'
    d = decode_measurement(changed(8, bytes(4)))
    assert d['packet_power_w_inferred'] == 0
    assert d['watts'] == pytest.approx(0.1162)
    assert decode_measurement(changed(6, b'\xff\xff'))['amps'] == 655.35


def test_invalid_temperature_preserved_without_rejecting_measurement():
    d = VAX1030Parser().feed(changed(24, b'\x00\xeb'))[0]
    assert d['temperature_raw'] == 235
    assert d['temperature_c_candidate'] is None
    store = DataStore()
    dev = VAX1030(store, VaxSettings())
    dev._emit(d, 0)
    assert store.latest('Voltage')[1] == 11.62
    assert store.latest('VAX temperature_raw')[1] == 235
    assert store.latest('VAX temperature (candidate)') is None
    assert 'temperature raw 235' in dev.readout()
    assert store.names('temperature') == []


@pytest.mark.parametrize('packet', [POLL, FIXTURE[:-1], FIXTURE[:-1] + b'\x00'])
def test_decoder_requires_checked_measurement(packet):
    with pytest.raises(ValueError):
        decode_measurement(packet)


def test_passive_port_settings_before_open(monkeypatch):
    import sonicfire.devices.vax1030 as module
    class Port:
        def __init__(self, **kwargs):
            assert kwargs == dict(port=None, baudrate=57600, bytesize=8, parity='N', stopbits=1,
                                  timeout=0.2, xonxoff=False, rtscts=False, dsrdtr=False)
        def open(self):
            assert self.dtr is False and self.rts is False and self.port == 'COM9'
        def write(self, data):
            pytest.fail('Passive reader must not write')
    monkeypatch.setattr(module.serial, 'Serial', Port)
    assert isinstance(open_passive_serial('COM9'), Port)


def test_reader_ignores_old_poll_configuration_and_never_writes():
    store = DataStore()
    settings = VaxSettings()
    settings.poll = True  # even an old in-memory configuration cannot enable writes
    dev = VAX1030(store, settings)
    dev.port = 'COM9'
    chunks = iter([POLL, FIXTURE[:10], FIXTURE[10:]])
    class Port:
        in_waiting = 1
        def read(self, size):
            chunk = next(chunks)
            if chunk == FIXTURE[10:]:
                dev._stop.set()
            return chunk
        def write(self, data):
            pytest.fail('Passive reader must never transmit')
    dev.run_serial(Port())
    assert dev.rx_count == 1
    assert store.latest('Power')[1] == pytest.approx(0.1162)
    assert 'unsigned' in dev.readout() and 'calculated' in dev.readout()
    assert '23 °C candidate' in dev.readout()
    assert len(store.serial_packets) == 1
    assert store.serial_packets[0]['fields']['packet_hex'] == FIXTURE.hex(' ')
    assert store.serial_packets[0]['received_utc'].endswith('+00:00')


def test_raw_packets_survive_session_and_jsonl_roundtrip(tmp_path):
    store = DataStore()
    dev = VAX1030(store, VaxSettings())
    dev._emit(decode_measurement(FIXTURE), 0.1)
    schedule = build_schedule('20', 1, 1, 'stepped')
    save_session(tmp_path, {}, {}, schedule, store.export(), {}, 1)
    session = load_session(tmp_path)
    assert session.serial_packets[0]['fields']['energy_raw'] == 9
    record = json.loads((tmp_path / 'serial_packets.jsonl').read_text())
    assert record['fields']['packet_hex'] == FIXTURE.hex(' ')
    assert session.channels['VAX energy_raw'].unit == 'raw'
    assert 'calculated' in session.channels['Power'].source
    from sonicfire.reports.analysis import wide_table, step_summary
    assert 'Power (calculated) [W]' in wide_table(session)[0]
    assert 'Current (unsigned) mean [A]' in step_summary(session)[0]
    store.reset()
    assert not store.export()['serial_packets']


def test_legacy_settings_are_ignored_on_load(tmp_path):
    path = tmp_path / 'settings.json'
    path.write_text(json.dumps({'vax': {'port': 'COM9', 'poll': True, 'current_scale': '0.1', 'address': 20}}))
    cfg = AppConfig.load(path)
    assert cfg.vax.port == 'COM9'
    assert not hasattr(cfg.vax, 'poll')


def test_stale_and_new_connection_do_not_look_live(monkeypatch):
    dev = VAX1030(DataStore(), VaxSettings())
    dev.status = 'connected'
    dev._emit(decode_measurement(FIXTURE), 0)
    dev.last_rx -= 4
    assert dev.health()[0] == 'stale'
    assert 'stale' in dev.readout()
    monkeypatch.setattr('threading.Thread.start', lambda self: None)
    dev.connect('COM9')
    assert dev.readout() == ''
    assert dev.rx_count == 0 and dev.parser.counters['measurements'] == 0
