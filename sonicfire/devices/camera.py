"""Windows cameras (webcam and UVC thermal camera) via OpenCV DirectShow.

Each camera runs a grab thread. During a test every frame is handed (never blocking the grab
thread) to a writer thread that compresses it in real time to H.264 through an ffmpeg pipe
(<run>/<role>.mp4; GPU encoder when available, OpenCV MJPG <role>.avi as last resort), and its
timestamp (same clock as the sensors) goes to <role>_frames.csv, so the report video can align
cameras and sensor data. TOPDON TC001 thermal words are additionally archived losslessly
(<role>_thermal.mkv, see thermal_archive.py). Frames that could not be written are counted and
reported as warning events and in session.json - never dropped silently.
"""
from __future__ import annotations

import math
import csv
import json
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from ..core.config import SIM, CameraSettings
from ..core import ffmpeg_tools
from ..core.datastore import DataStore
from . import hikmicro, thermal_archive, topdon
from .recording import make_video_sink

RAW_DRIVERS = (hikmicro, topdon)

# Cameras are opened one at a time: enumerating DirectShow and Media Foundation devices from two
# grab threads at once left one camera stuck on "Opening..." (two cameras connecting together).
_OPEN_LOCK = threading.Lock()


def raw_driver(settings: CameraSettings):
    """Dedicated raw-thermal driver module for these settings, or None for a generic camera."""
    for drv in RAW_DRIVERS:
        if drv.matches(settings):
            return drv
    return None


def dshow_names() -> list[str]:
    """Camera names in DirectShow order (= OpenCV CAP_DSHOW indexes)."""
    try:
        from pygrabber.dshow_graph import FilterGraph
        return list(FilterGraph().get_input_devices())
    except Exception:
        return []


def msmf_names() -> list[str]:
    """Camera names in Media Foundation order (= OpenCV CAP_MSMF indexes).

    Windows numbers the same camera differently in DirectShow and Media Foundation, so an index
    taken from the DirectShow list must never be passed to CAP_MSMF as is."""
    try:
        import ctypes
        import uuid
        from ctypes import POINTER, byref, c_uint32, c_void_p, wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                        ("d4", ctypes.c_ubyte * 8)]

        def guid(s):
            u, g = uuid.UUID(s), GUID()
            g.d1, g.d2, g.d3 = u.fields[0], u.fields[1], u.fields[2]
            g.d4[:] = u.bytes[8:]
            return g

        def vcall(obj, slot, *args, argtypes=()):
            vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
            return ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)(vt[slot])(obj, *args)

        ole32, mfplat, mf = ctypes.OleDLL("ole32"), ctypes.OleDLL("mfplat"), ctypes.OleDLL("mf")
        try:
            ole32.CoInitializeEx(None, 0)
        except OSError:
            pass                                    # already initialised with another apartment model
        mfplat.MFStartup(0x20070, 0)
        try:
            attrs = c_void_p()
            mfplat.MFCreateAttributes(byref(attrs), 1)
            source_type = guid("c60ac5fe-252a-478f-a0ef-bc8fa5f7cad3")     # MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE
            vidcap = guid("8ac3587a-4ae7-42d8-99e0-0a6013eef90f")          # ..._SOURCE_TYPE_VIDCAP_GUID
            friendly = guid("60d0e559-52f8-4fa2-bbce-acdb34a8ec01")        # ..._FRIENDLY_NAME
            vcall(attrs, 24, byref(source_type), byref(vidcap), argtypes=(POINTER(GUID), POINTER(GUID)))  # SetGUID
            arr, n = POINTER(c_void_p)(), c_uint32()
            mf.MFEnumDeviceSources(attrs, byref(arr), byref(n))
            names = []
            for i in range(n.value):
                s, ln = wintypes.LPWSTR(), c_uint32()
                vcall(arr[i], 13, byref(friendly), byref(s), byref(ln),             # GetAllocatedString
                      argtypes=(POINTER(GUID), POINTER(wintypes.LPWSTR), POINTER(c_uint32)))
                names.append(s.value or "")
                ole32.CoTaskMemFree(s)
                vcall(arr[i], 2)                                                     # Release
            ole32.CoTaskMemFree(arr)
            vcall(attrs, 2)
            return names
        finally:
            mfplat.MFShutdown()
    except Exception:
        return []


def backend_index(device: str, backend: str, dshow: list[str] | None = None,
                  msmf: list[str] | None = None) -> int:
    """OpenCV index of `device` ('index:name' from list_cameras) for backend 'dshow' or 'msmf'.

    The camera is found by name, so the right camera opens even when the backends number cameras
    differently or a camera was plugged in/out since the setting was saved. Same-name cameras are
    matched by their order. Falls back to the stored index when the name is not found."""
    idx_s, _, name = device.partition(":")
    idx = int(idx_s)
    if not name:
        return idx
    ds = dshow_names() if dshow is None else dshow
    target = ms if backend == "msmf" and (ms := (msmf_names() if msmf is None else msmf)) else ds
    if name not in target:
        return idx
    nth = ds[:idx].count(name) if 0 <= idx < len(ds) and ds[idx] == name else 0
    hits = [i for i, n in enumerate(target) if n == name]
    return hits[min(nth, len(hits) - 1)]


def list_cameras(max_probe: int = 6) -> list[tuple[str, str]]:
    """[(id, label)] where id is 'index:name' (DirectShow index; see backend_index)."""
    names = dshow_names()
    if names:
        return [(f"{i}:{n}", f"{i}: {n}") for i, n in enumerate(names)]
    out = []
    for i in range(max_probe):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        if cap.isOpened():
            out.append((f"{i}:Camera {i}", f"{i}: Camera {i}"))
        cap.release()
    return out


def process_frame(frame: np.ndarray, s: CameraSettings) -> np.ndarray:
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    if s.crop_top_half:
        frame = frame[: frame.shape[0] // 2]
    if s.rotate in (90, 180, 270):
        frame = cv2.rotate(frame, {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180,
                                   270: cv2.ROTATE_90_COUNTERCLOCKWISE}[s.rotate])
    if s.false_color:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        frame = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
    return frame


class Camera:
    def __init__(self, role: str, title: str, store: DataStore, settings: CameraSettings):
        self.role = role            # "cam_a" / "cam_b" (file names)
        self.title = title
        self.store = store
        self.settings = settings
        self.status = "disconnected"
        self.status_text = "Not connected"
        self.fps_measured = 0.0
        self.latest: np.ndarray | None = None
        self.latest_seq = 0
        self._thread = None
        self._stop = threading.Event()
        self._rec_lock = threading.Lock()
        self._run_dir: Path | None = None
        self._video = None              # FrameSink: preview video
        self._archive = None            # FrameSink: lossless thermal words (TC001)
        self._raw_file = None           # legacy full-carrier .bin (HIKMICRO Mini2)
        self._legacy_rows: list = []
        self._raw_count = 0
        self._record_fps = 0.0
        self.last_frame_at = 0.0
        self._capture_backend = ""
        self._raw_driver = None
        self.sim_flame = lambda: 1.0

    @property
    def simulated(self):
        return self.settings.device == SIM

    @property
    def active(self):
        return self._thread is not None and self._thread.is_alive()

    def connect(self, device: str | None = None):
        self.disconnect()
        if self.active:
            return
        if device is not None:
            self.settings.device = device
        if not self.settings.device:
            self.status, self.status_text = "error", "No camera selected"
            return
        self._stop.clear()
        self.latest = None
        self.last_frame_at = 0.0
        self.status, self.status_text = "connecting", "Opening..."
        if self.settings.record_quality != "mjpeg":
            ffmpeg_tools.warm_up()      # probe the GPU encoder now so recording start never waits for it
        self._thread = threading.Thread(target=self._run, name=f"{self.role}-grab", daemon=True)
        self._thread.start()

    def disconnect(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self.active:
            self.stop_recording()
            self.status, self.status_text = "error", "Camera is still stopping; wait before reconnecting"
            return
        self._thread = None
        self.stop_recording()
        self.status, self.status_text = "disconnected", "Not connected"

    def health(self):
        if self.status == "connected":
            if not self.last_frame_at or time.perf_counter() - self.last_frame_at > 3.0:
                return "stale", f"{self.status_text} - waiting for frames"
            return "ok", f"{self.status_text}  {self.fps_measured:.0f} fps"
        return self.status, self.status_text

    # -- recording -----------------------------------------------------------------
    def _notify(self, kind: str, text: str):
        self.store.add_event(kind, text)

    def start_recording(self, run_dir: Path):
        self.stop_recording()
        if self.settings.record_quality != "mjpeg":
            ffmpeg_tools.warm_up()      # no-op when connect() already probed the encoders
        with self._rec_lock:
            self._run_dir = Path(run_dir)
            self._video = None          # sinks are created lazily on the first frame (size known)
            self._archive = None
            self._raw_count = 0
            self._legacy_rows = []
            drv = None if self.simulated else raw_driver(self.settings)
            self._raw_driver = drv
            self._record_fps = drv.FPS if drv else self.settings.fps

    def stop_recording(self) -> dict | None:
        with self._rec_lock:
            if self._run_dir is None:
                return None
            run_dir, video, archive = self._run_dir, self._video, self._archive
            raw_file, rows, raw_count, drv = self._raw_file, self._legacy_rows, self._raw_count, self._raw_driver
            self._run_dir = self._video = self._archive = None
            self._raw_file = None
            self._raw_count = 0
            self._legacy_rows = []
        # Flushing the encoders can take a moment; the grab thread is already detached from them.
        if video is not None:
            video.close()
        if archive is not None:
            archive.close()
        if raw_file is not None:
            raw_file.close()
        if video is None or not video.count:
            return None
        role = self.role
        times = video.times
        ts_path = run_dir / f"{role}_frames.csv"
        with open(ts_path, "w", encoding="utf-8") as f:
            f.write("frame,t_s\n")
            for i, t in enumerate(times):
                f.write(f"{i},{t:.4f}\n")
        first = video.segments[0]
        info = {"file": first.path.name, "frames": ts_path.name, "title": self.title, "count": len(times),
                "codec": first.opener.codec, "encoder": first.opener.name, "quality": self.settings.record_quality,
                "dropped": video.dropped, "lost": video.lost}
        if len(video.segments) > 1:
            info["segments"] = [{"file": sg.path.name, "codec": sg.opener.codec, "count": len(sg.times)}
                                for sg in video.segments]
        frame_of = {t: i for i, t in enumerate(times)}      # raw index -> row of <role>_frames.csv (None if dropped)
        metadata = None
        if archive is not None and archive.count:
            metadata = drv.recording_metadata()
            metadata.update({
                "raw_file": archive.segments[0].path.name, "raw_index": f"{role}_raw_frames.csv",
                "format": archive.segments[0].opener.codec, "segments": thermal_archive.segments_info(archive),
                "count": archive.count, "dropped": archive.dropped, "lost": archive.lost,
                "carrier_height": metadata["height"], "height": thermal_archive.ROWS,
                "image_height": thermal_archive.ROWS, "bytes_per_frame": thermal_archive.THERMAL_BYTES,
                "layout": "thermal half only: 192x256 little-endian uint16 per frame, 1/64 K. The camera's own "
                          "8-bit AGC image (top 192 rows of the carrier frame) carries no temperature and is not stored",
                "lossless": True})
            metadata.pop("thermal_byte_offset", None)
            thermal_archive.write_index(run_dir / metadata["raw_index"], archive.times, archive.extras,
                                        [frame_of.get(t) for t in archive.times])
        elif raw_count:
            metadata = drv.recording_metadata()
            metadata.update({"raw_file": f"{role}_raw.bin", "raw_index": f"{role}_raw_frames.csv",
                             "format": thermal_archive.FORMAT_LEGACY, "count": raw_count})
            with (run_dir / metadata["raw_index"]).open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["frame", "t_s", "received_utc", "byte_offset", "byte_count"])
                for t, utc, off, n in rows:
                    w.writerow([frame_of.get(t, ""), f"{t:.6f}", utc, off, n])
        if metadata is not None:
            metadata.update({"preview_rotation": self.settings.rotate, "backend": self._capture_backend,
                             "measured_fps": self.fps_measured})
            (run_dir / f"{role}_raw.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            info["raw"] = metadata
        return info

    def _record(self, frame: np.ndarray, t: float, raw: bytes | None = None):
        with self._rec_lock:
            if self._run_dir is None:
                return
            if self._video is None:
                self._video = make_video_sink(self._run_dir / self.role, self._record_fps or 30,
                                              self.settings.record_quality, self._notify, f"{self.title} video")
            if raw is not None:
                drv = self._raw_driver or raw_driver(self.settings)
                if drv is None:
                    raise ValueError("Raw frame recorded without a raw camera profile")
                self._raw_driver = drv
                if len(raw) != drv.FRAME_BYTES:
                    raise ValueError(f"Incomplete {drv.LABEL} raw frame cannot be recorded")
                utc = datetime.now(timezone.utc).isoformat()
                if getattr(drv, "THERMAL_ARCHIVE", False):
                    if self._archive is None:
                        self._archive = thermal_archive.make_archive_sink(
                            self._run_dir / f"{self.role}_thermal", drv.FPS, self._notify, f"{self.title} thermal archive")
                    words = np.frombuffer(raw, "<u2", offset=drv.THERMAL_OFFSET).reshape(
                        thermal_archive.ROWS, thermal_archive.COLS)
                    self._archive.submit(t, words.copy(), utc)
                else:       # legacy full-carrier .bin (HIKMICRO Mini2)
                    if self._raw_file is None:
                        self._raw_file = (self._run_dir / f"{self.role}_raw.bin").open("wb")
                    self._raw_file.write(raw)
                    self._legacy_rows.append((t, utc, self._raw_count * drv.FRAME_BYTES, len(raw)))
                    self._raw_count += 1
            self._video.submit(t, frame)

    # -- grab loop ------------------------------------------------------------------
    def _run(self):
        try:
            if self.simulated:
                self._run_sim()
            else:
                self._run_real()
        except Exception as e:      # noqa: BLE001
            self.status, self.status_text = "error", str(e)[:120]
            self.store.add_event("warning", f"{self.title}: {e}")

    def _publish(self, frame: np.ndarray, t: float, counter: list, raw: bytes | None = None):
        self.last_frame_at = time.perf_counter()
        self.latest = frame
        self.latest_seq += 1
        self._record(frame, t, raw)
        counter.append(time.perf_counter())
        while counter and counter[0] < counter[-1] - 1.0:
            counter.pop(0)
        self.fps_measured = len(counter)

    def _run_real(self):
        drv = raw_driver(self.settings)
        if drv is not None:
            self._run_raw(drv)
            return
        with _OPEN_LOCK:
            cap, note = self._open_generic(self.settings.device)
        try:
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            self.status, self.status_text = "connected", f"{w}x{h} {self._capture_backend}{note}"
            fails = 0
            counter: list = []
            while not self._stop.is_set():
                ok, frame = cap.read()
                t = self.store.now()
                if not ok or frame is None:
                    fails += 1
                    if fails > 50:
                        raise RuntimeError("Camera stopped delivering frames")
                    time.sleep(0.02)
                    continue
                fails = 0
                self._publish(process_frame(frame, self.settings), t, counter)
        finally:
            cap.release()

    def _open_generic(self, dev: str):
        """Open and configure a generic camera. Returns (cap, status note)."""
        order = ["msmf"] if self.settings.backend == "msmf" else (
            ["dshow"] if self.settings.backend == "dshow" else ["dshow", "msmf"])
        cap = None
        for name in order:
            cap = cv2.VideoCapture(backend_index(dev, name), cv2.CAP_MSMF if name == "msmf" else cv2.CAP_DSHOW)
            if cap.isOpened():
                self._capture_backend = name
                break
            cap.release()
        if not cap.isOpened():
            raise RuntimeError(f"Cannot open camera {dev}")
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        if self.settings.width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.settings.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.settings.height)
        if self.settings.fps:
            cap.set(cv2.CAP_PROP_FPS, self.settings.fps)
        if self._capture_backend == "msmf" and not any(cap.read()[0] for _ in range(15)):
            # Some cameras (e.g. UGREEN 4K: MJPG-only above 640x480) stop delivering frames in
            # OpenCV's Media Foundation backend after a format change. Reopen in the camera's
            # default mode instead of hanging on "Opening...".
            cap.release()
            cap = cv2.VideoCapture(backend_index(dev, "msmf"), cv2.CAP_MSMF)
            if not cap.isOpened():
                raise RuntimeError(f"Cannot open camera {dev}")
            return cap, f" (camera refused {self.settings.width}x{self.settings.height}, using its default)"
        return cap, ""

    def _run_raw(self, drv):
        """Raw thermal UVC capture (HIKMICRO Mini2 V2, TOPDON TC001) with lossless recording."""
        dev = self.settings.device
        with _OPEN_LOCK:
            idx = {name: backend_index(dev, name) for name in ("msmf", "dshow")}
            cap, first, backend = drv.open_capture(idx, self.settings.backend)
        self._capture_backend = backend
        unit_note = "°C" if drv is topdon else "raw counts, no Celsius"
        try:
            self.status, self.status_text = "connected", f"{drv.LABEL} {backend} 256x192 - {unit_note}"
            self.store.add_event("info", self.status_text)
            counter = []
            pending, fails = first, 0
            while not self._stop.is_set():
                if pending is None:
                    ok, carrier = cap.read()
                    if not ok or carrier is None:
                        fails += 1
                        if fails > 50:
                            raise RuntimeError(f"{drv.LABEL} stopped delivering raw frames")
                        self._stop.wait(0.02)
                        continue
                    pending = drv.decode_opencv_frame(carrier)
                t = self.store.now()
                for name, value, unit, group in drv.channels(pending):
                    self.store.add(f"{self.role} {name}", value, unit, group, drv.LABEL, t)
                preview = pending.preview(self.settings.thermal_palette)
                preview = process_frame(preview, replace(self.settings, crop_top_half=False, false_color=False))
                self._publish(preview, t, counter, pending.payload)
                pending, fails = None, 0
        finally:
            cap.release()

    def _run_sim(self):
        w, h = 640, 480
        thermal = "thermal" in self.title.lower()
        self.status, self.status_text = "connected", f"Simulated {w}x{h}"
        rng = np.random.default_rng()
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        counter: list = []
        period = 1.0 / max(1, self.settings.fps or 30)
        nxt = time.perf_counter()
        while not self._stop.is_set():
            t = self.store.now()
            flame = max(0.0, min(1.0, self.sim_flame()))
            flick = 1 + 0.15 * math.sin(t * 13) + 0.1 * math.sin(t * 7.3)
            fh = 170 * flame * flick
            cx = w / 2 + 6 * math.sin(t * 3)
            d = ((xx - cx) / (32 + 0.2 * fh)) ** 2 + ((yy - (h - 120 - fh / 2)) / (fh / 2 + 1)) ** 2
            heat = np.clip(1.2 - d, 0, 1) * flame
            if thermal:
                base = 0.12 + 0.6 * np.clip(1.5 - d / 3, 0, 1) * flame
                g = np.clip((base + heat * 0.5) * 255 + rng.normal(0, 3, (h, w)), 0, 255).astype(np.uint8)
                frame = cv2.applyColorMap(g, cv2.COLORMAP_INFERNO)
            else:
                frame = np.full((h, w, 3), (38, 34, 30), np.uint8)
                cv2.rectangle(frame, (0, h - 110), (w, h), (60, 60, 64), -1)
                cv2.rectangle(frame, (int(cx) - 40, h - 120), (int(cx) + 40, h - 100), (90, 90, 95), -1)
                col = np.stack([heat * 60, heat * 170 + heat ** 3 * 80, heat * 255], -1)
                frame = np.clip(frame + col, 0, 255).astype(np.uint8)
                cv2.rectangle(frame, (20, 150), (150, 260), (70, 70, 70), -1)
                cv2.circle(frame, (85, 205), 45, (40, 40, 40), -1)
                cv2.putText(frame, "speaker", (40, 285), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (150, 150, 150), 1, cv2.LINE_AA)
            cv2.putText(frame, f"SIM {t:7.2f}s", (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1, cv2.LINE_AA)
            self._publish(frame, t, counter)
            nxt += period
            delay = nxt - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.perf_counter()
