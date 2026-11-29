"""Mini2 V2 transport, raw preservation, and camera integration tests."""
import csv
import json
import time

import cv2
import numpy as np
import pytest

from sonicfire.core.config import CameraSettings
from sonicfire.core.datastore import DataStore
from sonicfire.devices.camera import Camera, process_frame
from sonicfire.devices import hikmicro


def carrier():
    words = np.arange(hikmicro.HEIGHT * hikmicro.WIDTH, dtype=np.uint16).reshape(hikmicro.HEIGHT, hikmicro.WIDTH)
    words[hikmicro.IMAGE_HEIGHT:] = 65535  # metadata must not leak into preview/statistics
    return words.astype('<u2').tobytes()


@pytest.mark.parametrize('shape', [(hikmicro.FRAME_BYTES,), (1, hikmicro.FRAME_BYTES),
                                 (344, 512), (344, 256, 2)])
def test_raw_byte_carrier_layouts(shape):
    raw = carrier()
    frame = hikmicro.decode_opencv_frame(np.frombuffer(raw, np.uint8).reshape(shape))
    assert frame.payload == raw
    assert frame.pixels.shape == (192, 256)
    assert frame.pixels[0, 1] == 1
    assert frame.pixels[1, 0] == 256
    assert frame.pixels[-1, -1] == 49151
    assert frame.addline == raw[98304:99328]
    assert len(frame.addline) == 1024
    assert frame.preview().shape == (192, 256, 3)


def test_word_carrier_and_metadata_exclusion():
    raw = carrier()
    words = np.frombuffer(raw, '<u2').reshape(344, 256)
    frame = hikmicro.decode_opencv_frame(words.astype('>u2'))
    assert frame.payload == raw
    assert frame.pixels.max() == 49151
    assert frame.words[192:].min() == 65535


def test_profile_selection_is_model_specific():
    assert hikmicro.is_mini2(CameraSettings(device='1:HIKMICRO Mini2 V2'))
    assert hikmicro.is_mini2(CameraSettings(device='1:USB Camera', profile=hikmicro.PROFILE))
    assert not hikmicro.is_mini2(CameraSettings(device='1:HIKMICRO Other Model'))
    assert not hikmicro.is_mini2(CameraSettings(device='1:HIKMICRO Mini2 V2', profile='generic'))


@pytest.mark.parametrize('frame', [np.zeros((344, 256, 3), np.uint8),
                                 np.zeros((192, 256, 2), np.uint8),
                                 np.zeros((344, 256), np.float32),
                                 np.zeros((384, 256, 2), np.uint8)])
def test_rejects_rgb_and_other_thermal_models(frame):
    with pytest.raises(ValueError):
        hikmicro.decode_opencv_frame(frame)


@pytest.mark.parametrize('palette', ['inferno', 'gray', 'turbo'])
def test_uniform_preview_is_finite(palette):
    frame = hikmicro.Mini2Frame(bytes(hikmicro.FRAME_BYTES))
    view = frame.preview(palette)
    assert view.dtype == np.uint8 and view.shape == (192, 256, 3)


def test_backend_fallback_validates_actual_frame_before_accepting(monkeypatch):
    captures = []
    raw = np.frombuffer(carrier(), np.uint8).reshape(1, -1)
    class Capture:
        def __init__(self, index, backend):
            assert index == 2
            self.backend, self.settings, self.released = backend, {}, False
            captures.append(self)
        def isOpened(self): return True
        def set(self, prop, value): self.settings[prop] = value; return True
        def read(self):
            return True, np.zeros((344,256,3), np.uint8) if self.backend == cv2.CAP_MSMF else raw
        def release(self): self.released = True
    monkeypatch.setattr(hikmicro.cv2, 'VideoCapture', Capture)
    cap, first, backend = hikmicro.open_capture(2)
    assert backend == 'dshow'
    assert captures[0].released and not cap.released
    assert cap.settings[cv2.CAP_PROP_CONVERT_RGB] == 0
    assert cap.settings[cv2.CAP_PROP_FRAME_HEIGHT] == 344
    assert cap.settings[cv2.CAP_PROP_FPS] == 25
    assert first.payload == carrier()


def test_raw_recording_is_lossless_and_has_aligned_index(tmp_path):
    settings = CameraSettings(device='2:Mini2 V2', profile=hikmicro.PROFILE, fps=60)
    camera = Camera('cam_b', 'Thermal', DataStore(), settings)
    raw = carrier()
    decoded = hikmicro.Mini2Frame(raw)
    camera.start_recording(tmp_path)
    camera._publish(decoded.preview(), 0.125, [], raw)
    camera._publish(decoded.preview(), 0.165, [], raw)
    info = camera.stop_recording()
    assert info['count'] == info['raw']['count'] == 2
    assert (tmp_path / 'cam_b_raw.bin').read_bytes() == raw + raw
    with (tmp_path / 'cam_b_raw_frames.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert [int(r['byte_offset']) for r in rows] == [0, hikmicro.FRAME_BYTES]
    assert [float(r['t_s']) for r in rows] == [0.125, 0.165]
    assert all(r['received_utc'].endswith('+00:00') for r in rows)
    metadata = json.loads((tmp_path / 'cam_b_raw.json').read_text())
    assert metadata['calibrated'] is False and metadata['dtype'] == '<u2'
    assert metadata['requested_fps'] == 25
    cap = cv2.VideoCapture(str(tmp_path / info['file']))     # H.264 preview (cam_b.mp4)
    try:
        assert cap.isOpened() and cap.get(cv2.CAP_PROP_FPS) == 25
        assert sum(1 for _ in iter(lambda: cap.read()[0], False)) == 2
    finally:
        cap.release()
    assert metadata['format'] == 'raw_carrier_bin'        # Mini2 keeps the legacy full-carrier raw format
    assert camera.stop_recording() is None


def test_driver_extracts_192_rows_ignoring_generic_crop(monkeypatch):
    settings = CameraSettings(device='2:Mini2 V2', profile=hikmicro.PROFILE,
                              crop_top_half=True, false_color=True, rotate=90)
    store = DataStore()
    camera = Camera('cam_b', 'Thermal', store, settings)
    raw = carrier()
    first = hikmicro.Mini2Frame(raw)
    class Capture:
        released = False
        def read(self):
            camera._stop.set()
            return True, np.frombuffer(raw, np.uint8).reshape(1, -1)
        def release(self): self.released = True
    cap = Capture()
    monkeypatch.setattr(hikmicro, 'open_capture', lambda index, backend: (cap, first, 'msmf'))
    camera._run_real()
    assert cap.released and camera.latest_seq == 2
    assert camera.latest.shape == (256, 192, 3)  # 90 degree rotation after exact 192-row extraction
    assert store.latest('cam_b IR raw max')[1] == 49151
    assert store.names('temperature') == []
    assert not any(c.unit == '°C' for c in store.channels.values())
    assert camera.health()[0] == 'ok'
    camera.last_frame_at -= 4
    assert camera.health()[0] == 'stale'


def test_generic_camera_process_and_recording_still_work(tmp_path):
    settings = CameraSettings(profile='generic', crop_top_half=True)
    camera = Camera('cam_a', 'Visible', DataStore(), settings)
    frame = process_frame(np.zeros((480,640,3), np.uint8), settings)
    assert frame.shape == (240,640,3)
    camera.start_recording(tmp_path)
    camera._record(frame, 0)
    info = camera.stop_recording()
    assert info['count'] == 1 and 'raw' not in info
    assert not (tmp_path / 'cam_a_raw.bin').exists()


def test_recording_restart_closes_old_raw_files(tmp_path):
    camera = Camera('cam_b', 'Thermal', DataStore(), CameraSettings(profile=hikmicro.PROFILE))
    raw = carrier()
    camera.start_recording(tmp_path)
    camera._record(hikmicro.Mini2Frame(raw).preview(), 0, raw)
    old_file = camera._raw_file
    next_dir = tmp_path / 'next'; next_dir.mkdir()
    camera.start_recording(next_dir)
    assert old_file.closed
    assert camera._raw_file is None
    camera.stop_recording()
