"""Real-time recording: H.264 preview sinks, lossless thermal archive, drops, ffmpeg failure fallback, readback."""
import csv
import json
import threading
import time

import cv2
import numpy as np
import pytest

from sonicfire.core import ffmpeg_tools
from sonicfire.core.config import CameraSettings
from sonicfire.core.datastore import DataStore
from sonicfire.devices import recording, thermal_archive, topdon
from sonicfire.devices.camera import Camera
from sonicfire.devices.recording import FfmpegWriter, FrameSink, Opener, RawU16Writer, make_video_sink, video_files
from sonicfire.devices.thermal_archive import load_celsius, load_words, make_archive_sink
from sonicfire.reports.video_report import CamReader


@pytest.fixture(autouse=True)
def cpu_encoder(monkeypatch):
    monkeypatch.setenv("SONICFIRE_VIDEO_ENCODER", "libx264")      # same result on every PC, no GPU probe


def rng_words(n, seed=1, base=26000):
    rng = np.random.default_rng(seed)
    return (base + rng.integers(-40, 40, (n, 192, 256))).astype("<u2")


def carrier(words):
    return bytes(topdon.THERMAL_OFFSET) + words.tobytes()


def bgr(i, w=320, h=240):
    f = np.full((h, w, 3), 40, np.uint8)
    cv2.rectangle(f, (10 + 5 * i, 20), (60 + 5 * i, 90), (30, 90, 250), -1)
    return f


def count_video(path):
    cap = cv2.VideoCapture(str(path))
    n = 0
    while cap.read()[0]:
        n += 1
    cap.release()
    return n


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


# ---------------------------------------------------------------- encoder module
def test_video_report_reuses_shared_encoder_probe():
    from sonicfire.reports import video_report
    assert video_report.pick_encoder is ffmpeg_tools.pick_encoder
    assert video_report.CPU_ENCODER is ffmpeg_tools.CPU_ENCODER and video_report.HW_ENCODERS is ffmpeg_tools.HW_ENCODERS
    assert ffmpeg_tools.pick_encoder(ffmpeg_tools.ffmpeg_exe())[0] == "libx264"        # forced by the fixture


def test_record_encoders_gpu_first_cpu_last(monkeypatch):
    monkeypatch.setenv("SONICFIRE_VIDEO_ENCODER", "h264_qsv")
    names = [n for n, _ in ffmpeg_tools.record_encoders("ffmpeg", "standard", 1280 * 720)]
    assert names == ["h264_qsv", "libx264"]
    assert [n for n, _ in ffmpeg_tools.record_encoders("ffmpeg", "standard", 256 * 192)] == ["libx264"]
    assert "-global_quality" in ffmpeg_tools.record_args("h264_qsv", "high")


# ---------------------------------------------------------------- video sink
def test_video_sink_h264_roundtrip_and_alignment(tmp_path):
    events = []
    sink = make_video_sink(tmp_path / "cam_a", 30, "standard", lambda k, m: events.append((k, m)), "Camera video")
    for i in range(40):
        assert sink.submit(i / 30, bgr(i))
    sink.close()
    seg, = sink.segments
    assert seg.path.name == "cam_a.mp4" and seg.opener.codec == "h264" and sink.count == 40 and not events
    assert count_video(seg.path) == 40
    assert sink.times == [i / 30 for i in range(40)] and sink.dropped == 0


def test_mjpeg_quality_keeps_legacy_avi(tmp_path):
    sink = make_video_sink(tmp_path / "cam_a", 30, "mjpeg", lambda k, m: None, "Camera video")
    for i in range(5):
        sink.submit(i, bgr(i))
    sink.close()
    assert sink.segments[0].path.name == "cam_a.avi" and count_video(sink.segments[0].path) == 5


def test_no_ffmpeg_falls_back_to_mjpg_with_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(ffmpeg_tools, "ffmpeg_exe", lambda: None)
    events = []
    sink = make_video_sink(tmp_path / "cam_a", 30, "standard", lambda k, m: events.append(m), "Camera video")
    sink.submit(0, bgr(0))
    sink.close()
    assert sink.segments[0].path.suffix == ".avi" and any("ffmpeg not available" in e for e in events)


def test_odd_frame_size_is_padded_not_rejected(tmp_path):
    sink = make_video_sink(tmp_path / "cam_a", 25, "standard", lambda k, m: None, "x")
    for i in range(6):
        sink.submit(i, bgr(i, 257, 191))
    sink.close()
    assert sink.segments[0].opener.codec == "h264" and count_video(sink.segments[0].path) == 6


# ---------------------------------------------------------------- never block, count drops
class SlowWriter:
    is_pipe = False

    def __init__(self, path):
        self.path, self.n = path, 0
        self.gate = threading.Event()

    def write(self, arr):
        self.gate.wait(5)
        self.n += 1

    def kill(self):
        self.gate.set()

    def close(self, timeout=0):
        self.gate.set()


def test_full_queue_drops_are_counted_logged_and_never_block(tmp_path):
    events = []
    writer = SlowWriter(tmp_path / "x.bin")
    sink = FrameSink(tmp_path / "x", [Opener("slow", "slow", ".bin", lambda p, f: writer)],
                     lambda k, m: events.append((k, m)), "Test video", max_bytes=3 * 240 * 320 * 3)
    start = time.perf_counter()
    accepted = [sink.submit(i, bgr(i)) for i in range(50)]
    assert time.perf_counter() - start < 1.0                       # submit() never waits for the writer
    wait_for(lambda: sink._pending <= 3 * 240 * 320 * 3)
    writer.gate.set()
    sink.close()
    assert sink.dropped == accepted.count(False) > 0
    assert sink.count == accepted.count(True) == sink.submitted
    assert sink.times == [i for i, ok in enumerate(accepted) if ok]
    assert events and events[0][0] == "warning" and "dropped" in events[0][1]
    assert "frames dropped" in events[-1][1]


def test_camera_reports_drops_in_info_and_keeps_csv_aligned(tmp_path, monkeypatch):
    store = DataStore()
    cam = Camera("cam_a", "Camera", store, CameraSettings(device="0:Phone", profile="generic", fps=30))
    real_make = recording.make_video_sink

    def tiny_queue(*a, **k):
        sink = real_make(*a, **k)
        sink.max_bytes = 4 * 240 * 320 * 3
        return sink
    monkeypatch.setattr("sonicfire.devices.camera.make_video_sink", tiny_queue)
    cam.start_recording(tmp_path)
    for i in range(300):
        cam._publish(bgr(i % 40), i / 100, [])            # 100 fps burst: faster than x264 + pipe at times
    info = cam.stop_recording()
    rows = list(csv.reader((tmp_path / "cam_a_frames.csv").open()))[1:]
    assert info["count"] == len(rows) == count_video(tmp_path / info["file"])
    assert info["count"] + info["dropped"] == 300
    if info["dropped"]:
        assert any("dropped" in e.text for e in store.events)


# ---------------------------------------------------------------- ffmpeg crash -> fallback, run not lost
def test_ffmpeg_crash_keeps_written_part_and_continues_in_next_segment(tmp_path):
    events = []
    holder = {}

    def make_ff(path, fr):
        w = FfmpegWriter(ffmpeg_tools.ffmpeg_exe(), path,
                         ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{fr.shape[1]}x{fr.shape[0]}", "-framerate", "30"],
                         ["-c:v", "libx264", "-preset", "ultrafast", "-g", "5", "-pix_fmt", "yuv420p",
                          "-movflags", "+frag_keyframe+empty_moov+default_base_moof"])
        holder["w"] = w
        return w

    sink = FrameSink(tmp_path / "cam_a", [
        Opener("libx264", "h264", ".mp4", make_ff),
        Opener("OpenCV MJPG", "mjpeg", ".avi", lambda p, fr: recording.CvMjpgWriter(p, (fr.shape[1], fr.shape[0]), 30)),
    ], lambda k, m: events.append(m), "Camera video")
    for i in range(30):
        sink.submit(i, bgr(i))
    assert wait_for(lambda: len(sink.segments) and len(sink.segments[0].times) == 30)
    time.sleep(0.5)
    holder["w"].kill()                                   # simulate ffmpeg crashing mid-run
    time.sleep(0.3)
    for i in range(30, 60):
        sink.submit(i, bgr(i))
        time.sleep(0.01)
    sink.close()
    assert len(sink.segments) == 2 and sink.segments[1].path.suffix == ".avi"
    assert any("stopped" in e for e in events)           # clear warning event
    # every timestamp kept corresponds to a frame that is really in a file
    assert [count_video(s.path) for s in sink.segments] == [len(s.times) for s in sink.segments]
    assert sink.count + sink.dropped + sink.lost == 60 and sink.segments[1].times[-1] == 59


def test_camera_info_lists_segments_and_camreader_plays_them(tmp_path):
    a = recording.CvMjpgWriter(tmp_path / "cam_a.avi", (64, 48), 30)
    for i in range(5):
        a.write(np.full((48, 64, 3), 20 * i, np.uint8))
    a.close()
    b = recording.CvMjpgWriter(tmp_path / "cam_a_2.avi", (64, 48), 30)
    for i in range(3):
        b.write(np.full((48, 64, 3), 200, np.uint8))
    b.close()
    (tmp_path / "cam_a_frames.csv").write_text("frame,t_s\n" + "".join(f"{i},{i / 30:.4f}\n" for i in range(8)))
    info = {"file": "cam_a.avi", "frames": "cam_a_frames.csv", "title": "Camera", "count": 8,
            "segments": [{"file": "cam_a.avi", "count": 5}, {"file": "cam_a_2.avi", "count": 3}]}
    assert video_files(info) == ["cam_a.avi", "cam_a_2.avi"]
    reader = CamReader(tmp_path, info, (64, 48))
    first, last = reader.get(0.0).mean(), reader.get(7 / 30).mean()
    reader.close()
    assert first < 30 and last > 150           # frame 7 comes from the second segment
    assert video_files({"file": "cam_a.avi"}) == ["cam_a.avi"]


def test_camreader_reads_new_h264_and_legacy_avi(tmp_path):
    for name, quality in (("new", "standard"), ("old", "mjpeg")):
        d = tmp_path / name
        d.mkdir()
        cam = Camera("cam_a", "Camera", DataStore(), CameraSettings(device="0:Phone", profile="generic", fps=30,
                                                                    record_quality=quality))
        cam.start_recording(d)
        for i in range(12):
            cam._publish(bgr(i), i / 30, [])
        info = cam.stop_recording()
        assert info["file"] == ("cam_a.mp4" if name == "new" else "cam_a.avi")
        reader = CamReader(d, info, (320, 240))
        shown = [reader.get(i / 30 + 0.001).copy() for i in range(12)]
        reader.close()
        assert shown[0].shape == (240, 320, 3) and not np.array_equal(shown[0], shown[11])


# ---------------------------------------------------------------- thermal archive
def test_ffv1_archive_is_bit_exact_and_loads_as_celsius(tmp_path):
    words = rng_words(30)
    cam = Camera("cam_b", "Thermal", DataStore(), CameraSettings(device="1:USB Camera", profile="topdon_tc001"))
    cam.start_recording(tmp_path)
    for i, w in enumerate(words):
        raw = carrier(w)
        cam._publish(topdon.TC001Frame(raw).preview(), 0.04 * i, [], raw)
    info = cam.stop_recording()
    assert info["raw"]["format"] == "ffv1_gray16le_mkv" and info["raw"]["count"] == 30 and info["raw"]["lossless"]
    assert (tmp_path / "cam_b_thermal.mkv").stat().st_size < words.nbytes
    times, got = load_words(tmp_path)
    assert np.array_equal(got, words) and times[3] == pytest.approx(0.12)
    t2, c = load_celsius(tmp_path, "cam_b", start=5, stop=25, step=4)
    assert c.shape == (5, 192, 256) and c.dtype == np.float32 and t2[0] == pytest.approx(0.2)
    assert np.allclose(c, words[5:25:4] / 64.0 - 273.15, atol=1e-4)
    index = list(csv.DictReader((tmp_path / "cam_b_raw_frames.csv").open()))
    assert [int(r["frame"]) for r in index] == list(range(30)) and [r["archive_index"] for r in index][-1] == "29"
    assert json.loads((tmp_path / "cam_b_raw.json").read_text())["segments"][0]["format"] == "ffv1_gray16le_mkv"


def test_thermal_archive_without_ffmpeg_falls_back_to_raw_uint16(tmp_path, monkeypatch):
    monkeypatch.setattr(ffmpeg_tools, "ffmpeg_exe", lambda: None)
    words = rng_words(4)
    cam = Camera("cam_b", "Thermal", DataStore(), CameraSettings(device="1:USB Camera", profile="topdon_tc001"))
    cam.start_recording(tmp_path)
    for i, w in enumerate(words):
        raw = carrier(w)
        cam._publish(topdon.TC001Frame(raw).preview(), i * 0.04, [], raw)
    info = cam.stop_recording()
    assert info["raw"]["format"] == "u16le_planar" and info["file"] == "cam_b.avi"
    assert (tmp_path / "cam_b_thermal.u16").stat().st_size == 4 * 98304
    assert np.array_equal(load_words(tmp_path)[1], words)


def test_thermal_archive_crash_midway_keeps_every_frame_readable(tmp_path):
    holder, events = {}, []
    exe = ffmpeg_tools.ffmpeg_exe()

    def make_ff(path, fr):
        w = FfmpegWriter(exe, path, ["-f", "rawvideo", "-pix_fmt", "gray16le", "-s", "256x192", "-framerate", "25"],
                         thermal_archive.FFV1_ARGS)
        holder["w"] = w
        return w
    sink = FrameSink(tmp_path / "cam_b_thermal", [
        Opener("FFV1", thermal_archive.FORMAT_FFV1, ".mkv", make_ff),
        Opener("raw", thermal_archive.FORMAT_U16, ".u16", lambda p, f: RawU16Writer(p))],
        lambda k, m: events.append(m), "Thermal archive")
    words = rng_words(40)
    for i in range(20):
        sink.submit(i, words[i], "u")
    assert wait_for(lambda: sink.segments and len(sink.segments[0].times) == 20)
    time.sleep(0.5)
    holder["w"].kill()
    time.sleep(0.3)
    for i in range(20, 40):
        sink.submit(i, words[i], "u")
        time.sleep(0.01)
    sink.close()
    assert [s.opener.codec for s in sink.segments] == ["ffv1_gray16le_mkv", "u16le_planar"]
    got = np.concatenate([np.stack(list(thermal_archive._ffmpeg_words(sink.segments[0].path))),
                          np.stack(list(thermal_archive._u16_words(sink.segments[1].path)))])
    kept = sink.times
    assert len(got) == len(kept) and np.array_equal(got, words[[int(t) for t in kept]])
    assert any("stopped" in e for e in events)


# ---------------------------------------------------------------- backward compatibility
def test_load_celsius_reads_legacy_raw_bin_run(tmp_path):
    words = rng_words(5, seed=3)
    with (tmp_path / "cam_b_raw.bin").open("wb") as f:
        for w in words:
            f.write(np.full((192, 256, 2), 7, np.uint8).tobytes() + w.tobytes())
    meta = topdon.recording_metadata()
    meta.update({"raw_file": "cam_b_raw.bin", "raw_index": "cam_b_raw_frames.csv", "count": 5})
    (tmp_path / "cam_b_raw.json").write_text(json.dumps(meta))
    with (tmp_path / "cam_b_raw_frames.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "t_s", "received_utc", "byte_offset", "byte_count"])
        for i in range(5):
            w.writerow([i, f"{i * 0.04:.6f}", "x", i * topdon.FRAME_BYTES, topdon.FRAME_BYTES])
    times, c = load_celsius(tmp_path)
    assert c.shape == (5, 192, 256) and np.allclose(c, words / 64.0 - 273.15, atol=1e-4)
    assert times.tolist() == pytest.approx([0, 0.04, 0.08, 0.12, 0.16])
    # metadata can also come from session.json when the sidecar is missing
    (tmp_path / "cam_b_raw.json").unlink()
    (tmp_path / "session.json").write_text(json.dumps({"cameras": {"cam_b": {"raw": meta}}}))
    assert load_celsius(tmp_path)[1].shape[0] == 5


def test_load_celsius_refuses_uncalibrated_mini2_counts(tmp_path):
    (tmp_path / "cam_b_raw.json").write_text(json.dumps({"profile": "hikmicro_mini2_v2", "calibrated": False,
                                                          "raw_file": "cam_b_raw.bin"}))
    with pytest.raises(ValueError, match="not degrees Celsius"):
        load_celsius(tmp_path)
    with pytest.raises(FileNotFoundError):
        load_celsius(tmp_path / "missing")


def test_start_stop_restart_leaves_no_open_encoders(tmp_path):
    cam = Camera("cam_a", "Camera", DataStore(), CameraSettings(device="0:Phone", profile="generic", fps=30))
    d1, d2 = tmp_path / "one", tmp_path / "two"
    d1.mkdir(), d2.mkdir()
    cam.start_recording(d1)
    cam._publish(bgr(0), 0.0, [])
    cam.start_recording(d2)                    # implicit stop of the first recording flushes and closes it
    assert (d1 / "cam_a_frames.csv").exists() and count_video(d1 / "cam_a.mp4") == 1
    cam._publish(bgr(1), 0.0, [])
    cam._publish(bgr(2), 0.04, [])
    info = cam.stop_recording()
    assert info["count"] == 2 and count_video(d2 / "cam_a.mp4") == 2 and cam.stop_recording() is None
    cam._publish(bgr(3), 0.08, [])             # not recording: ignored, no files
    assert not (tmp_path / "cam_a.mp4").exists()
