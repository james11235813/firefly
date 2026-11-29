"""TOPDON TC001 transport, Celsius decoding, raw preservation and camera integration tests."""
import csv
import json

import cv2
import numpy as np
import pytest

from sonicfire.core.config import CameraSettings
from sonicfire.core.datastore import DataStore
from sonicfire.devices.camera import Camera, raw_driver
from sonicfire.devices import hikmicro, topdon
from sonicfire.devices.thermal_archive import load_celsius, load_words


def kelvin64(c):
    return int(round((c + 273.15) * 64))


def carrier(hot=(100, 50, 300.0)):
    """Top half: arbitrary image bytes; bottom half: 25 °C scene with one hot pixel."""
    image = np.full((192, 256, 2), 200, np.uint8)
    thermal = np.full((192, 256), kelvin64(25.0), '<u2')
    y, x, c = hot
    thermal[y, x] = kelvin64(c)
    return image.tobytes() + thermal.tobytes()


@pytest.mark.parametrize('shape', [(topdon.FRAME_BYTES,), (1, topdon.FRAME_BYTES), (384, 512), (384, 256, 2)])
def test_carrier_layouts_and_celsius(shape):
    raw = carrier()
    frame = topdon.decode_opencv_frame(np.frombuffer(raw, np.uint8).reshape(shape))
    assert frame.payload == raw
    assert frame.pixels.shape == (192, 256)
    assert frame.visible.shape == (192, 256, 2)
    stats = frame.stats()
    assert stats['max'] == pytest.approx(300.0, abs=0.02)
    assert stats['min'] == pytest.approx(25.0, abs=0.02)
    assert stats['center'] == pytest.approx(25.0, abs=0.02)
    assert frame.preview().shape == (192, 256, 3)


def test_little_endian_formula_matches_published_reference():
    # PyThermalCamera: rawtemp = byte0 + byte1*256; temp = rawtemp/64 - 273.15
    lo, hi = 0x12, 0x4A
    assert topdon.raw_to_celsius(np.frombuffer(bytes([lo, hi]), '<u2'))[0] == pytest.approx((lo + hi * 256) / 64 - 273.15)


@pytest.mark.parametrize('frame', [np.zeros((384, 256, 3), np.uint8),     # RGB-converted
                                   np.zeros((344, 256, 2), np.uint8),     # Mini2 carrier
                                   np.zeros((384, 256), np.uint16)])
def test_rejects_rgb_and_other_models(frame):
    with pytest.raises(ValueError):
        topdon.decode_opencv_frame(frame)


def test_profile_selection():
    assert raw_driver(CameraSettings(device='1:USB Camera', profile='topdon_tc001')) is topdon
    assert raw_driver(CameraSettings(device='1:TOPDON TC001')) is topdon
    assert raw_driver(CameraSettings(device='1:HIKMICRO Mini2 V2')) is hikmicro
    assert raw_driver(CameraSettings(device='1:USB Camera')) is None
    assert raw_driver(CameraSettings(device='1:TOPDON TC001', profile='generic')) is None


def test_backend_fallback_validates_actual_frame(monkeypatch):
    raw = np.frombuffer(carrier(), np.uint8).reshape(1, -1)
    caps = []
    class Capture:
        def __init__(self, index, backend):
            self.backend, self.settings, self.released = backend, {}, False
            caps.append(self)
        def isOpened(self): return True
        def set(self, prop, value): self.settings[prop] = value; return True
        def read(self):
            return True, np.zeros((384, 256, 3), np.uint8) if self.backend == cv2.CAP_MSMF else raw
        def release(self): self.released = True
    monkeypatch.setattr(topdon.cv2, 'VideoCapture', Capture)
    cap, first, backend = topdon.open_capture(0)
    assert backend == 'dshow' and caps[0].released and not cap.released
    assert cap.settings[cv2.CAP_PROP_CONVERT_RGB] == 0
    assert cap.settings[cv2.CAP_PROP_FRAME_HEIGHT] == 384
    assert first.payload == carrier()


def test_driver_publishes_celsius_channels_outside_thermocouple_group(monkeypatch):
    settings = CameraSettings(device='0:USB Camera', profile='topdon_tc001', crop_top_half=True, rotate=90)
    store = DataStore()
    camera = Camera('cam_b', 'Thermal', store, settings)
    raw = carrier()
    class Capture:
        released = False
        def read(self):
            camera._stop.set()
            return True, np.frombuffer(raw, np.uint8).reshape(1, -1)
        def release(self): self.released = True
    cap = Capture()
    monkeypatch.setattr(topdon, 'open_capture', lambda index, backend: (cap, topdon.TC001Frame(raw), 'msmf'))
    camera._run_real()
    assert cap.released and camera.latest_seq == 2
    assert camera.latest.shape == (256, 192, 3)
    assert store.latest('cam_b IR max temp')[1] == pytest.approx(300.0, abs=0.02)
    assert store.meta('cam_b IR max temp').unit == '°C'
    assert store.names('temperature') == ['cam_b IR max temp']   # chart, Tmax and flame-out
    assert store.meta('cam_b IR mean temp').group == 'thermal_camera'
    assert '°C' in camera.status_text


def test_raw_recording_is_lossless(tmp_path):
    camera = Camera('cam_b', 'Thermal', DataStore(), CameraSettings(device='0:USB Camera', profile='topdon_tc001'))
    raw = carrier()
    frame = topdon.TC001Frame(raw)
    camera.start_recording(tmp_path)
    camera._publish(frame.preview(), 0.1, [], raw)
    camera._publish(frame.preview(), 0.14, [], raw)
    info = camera.stop_recording()
    assert info['count'] == 2 and info['raw']['count'] == 2 and info['raw']['profile'] == 'topdon_tc001'
    assert info['raw']['lossless'] is True and info['raw']['dropped'] == 0
    assert not (tmp_path / 'cam_b_raw.bin').exists()            # replaced by the thermal-only archive
    with (tmp_path / 'cam_b_raw_frames.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert [r['frame'] for r in rows] == ['0', '1'] and [float(r['t_s']) for r in rows] == [0.1, 0.14]
    meta = json.loads((tmp_path / 'cam_b_raw.json').read_text(encoding='utf-8'))
    assert meta['celsius_formula'] == 'word / 64 - 273.15' and meta['requested_fps'] == 25
    assert meta['format'] in ('ffv1_gray16le_mkv', 'u16le_planar') and meta['bytes_per_frame'] == 192 * 256 * 2
    times, words = load_words(tmp_path)                           # bit-exact thermal half
    assert times.tolist() == [0.1, 0.14]
    expected = np.frombuffer(raw, '<u2', offset=topdon.THERMAL_OFFSET).reshape(192, 256)
    assert (words == expected).all() and words.shape == (2, 192, 256)
    _, celsius = load_celsius(tmp_path)
    assert celsius[1, 100, 50] == pytest.approx(300.0, abs=0.02)


def test_ir_max_drives_auto_flameout_and_stays_off_thermocouple_readout():
    from sonicfire.core.config import AppConfig
    from sonicfire.core.runner import TestRunner as Runner
    from sonicfire.core.schedule import build_schedule
    from sonicfire.devices.thermocouple import ThermocoupleMCU
    from sonicfire.core.flameout import DetectorSettings, FlameoutDetector
    store = DataStore(); store.reset(recording=True)
    runner = Runner(store, None, None, [], [])
    cfg = AppConfig(); cfg.setup.fo_auto_mark, cfg.setup.fo_method = True, 'absolute'
    cfg.setup.fo_threshold_c, cfg.setup.fo_hold_s = 100, 0
    runner._cfg, runner.state = cfg, 'running'
    runner.detector = FlameoutDetector(DetectorSettings.from_setup(cfg.setup))
    marked = lambda: [e for e in store.events if e.kind == 'flameout']  # noqa: E731
    runner.schedule = build_schedule('40', 1, 5, 'stepped', 0, 0, 'constant', 50)
    runner.tone = type('T', (), {'frequency': 40.0})()
    frame = topdon.TC001Frame(carrier(hot=(10, 10, 400.0)))
    for name, value, unit, group in topdon.channels(frame):
        store.add(f'cam_b {name}', value, unit, group, topdon.LABEL)
    runner._check_flameout()
    assert not marked()                         # flame still hot on camera
    for name, value, unit, group in topdon.channels(topdon.TC001Frame(carrier(hot=(10, 10, 60.0)))):
        store.add(f'cam_b {name}', value, unit, group, topdon.LABEL)
    runner._check_flameout()
    assert len(marked()) == 1 and 'Auto flame-out' in marked()[0].text
    tc = ThermocoupleMCU.__new__(ThermocoupleMCU); tc.store = store
    assert 'cam_b' not in tc.readout()
