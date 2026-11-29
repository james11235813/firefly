"""Non-blocking recording sinks: a bounded hand-off queue, a writer thread and an ffmpeg pipe.

A capture thread calls ``FrameSink.submit`` which never blocks: if the writer cannot keep up and
the queue is full, the frame is *counted as dropped* (and reported through ``notify``) instead of
stalling the camera. The writer thread feeds the frames to the first working "opener"
(for example ``h264_qsv`` -> ``libx264`` -> OpenCV MJPG). If the active writer dies (ffmpeg crash,
disk error) the already written part is kept as one segment, the frames lost in the pipe are
removed from the timestamp list, a warning is raised and recording continues with the next
opener in a new segment file, so the run is never lost.

Every sink keeps, per segment, the timestamps (and an optional extra value) of exactly the frames
that reached the file, so the ``<role>_frames.csv`` written from them is always aligned with the
video, whatever happened during the run.
"""
from __future__ import annotations

import subprocess
import threading
import queue
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import cv2
import numpy as np

from ..core import ffmpeg_tools as ft


def video_files(info: dict) -> list[str]:
    """Video file names of a recorded camera, in playback order (``info`` is session.json cameras[role])."""
    segments = info.get("segments")
    if segments:
        return [s["file"] for s in segments]
    return [info["file"]]


class WriterError(Exception):
    pass


# ---------------------------------------------------------------------------------- writers
class FfmpegWriter:
    """Raw frames in through a pipe, encoded file out. ``write`` raises WriterError if ffmpeg died."""

    is_pipe = True

    def __init__(self, exe: str, path: Path, in_args: list[str], out_args: list[str]):
        self.path = path
        cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-nostdin",
               *in_args, "-i", "-", *out_args, "-flush_packets", "1", str(path)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     creationflags=ft.NO_WINDOW)
        self.pid = self.proc.pid
        self._err = bytearray()
        self._err_thread = threading.Thread(target=self._drain, daemon=True, name="ffmpeg-stderr")
        self._err_thread.start()

    def _drain(self):
        try:
            for chunk in iter(lambda: self.proc.stderr.read(512), b""):
                self._err += chunk
                del self._err[:-2000]
        except Exception:       # noqa: BLE001
            pass

    def error_text(self) -> str:
        return self._err.decode(errors="replace").strip()[-300:]

    def write(self, arr: np.ndarray):
        try:
            self.proc.stdin.write(memoryview(np.ascontiguousarray(arr)).cast("B"))
        except (OSError, ValueError) as e:
            self._err_thread.join(timeout=1)
            raise WriterError(f"{self.error_text() or e}") from e

    def kill(self):
        try:
            self.proc.kill()
        except OSError:
            pass

    def close(self, timeout: float = 60.0) -> str | None:
        """Flush and finish. Returns an error text, or None when ffmpeg ended cleanly."""
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            self.proc.wait()
            rc = -1
        self._err_thread.join(timeout=2)
        if rc != 0:
            return f"ffmpeg exited with code {rc}: {self.error_text()}"
        return None


class CvMjpgWriter:
    """Last-resort in-process writer (the pre-ffmpeg behaviour): MJPG in an AVI. Big files."""

    is_pipe = False

    def __init__(self, path: Path, size: tuple[int, int], fps: float):
        self.path = path
        self.vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
        if not self.vw.isOpened():
            raise WriterError(f"Cannot create recording {path}")

    def write(self, arr):
        self.vw.write(arr)

    def kill(self):
        pass

    def close(self, timeout: float = 0) -> str | None:
        self.vw.release()
        return None


class RawU16Writer:
    """Plain little-endian uint16 frames, appended back to back (fallback thermal archive)."""

    is_pipe = False

    def __init__(self, path: Path):
        self.path = path
        self.f = path.open("wb")

    def write(self, arr):
        self.f.write(np.ascontiguousarray(arr, dtype="<u2").tobytes())

    def kill(self):
        pass

    def close(self, timeout: float = 0) -> str | None:
        self.f.close()
        return None


@dataclass
class Opener:
    name: str                 # human-readable encoder name (goes to the log and session.json)
    codec: str                # short format label stored in session.json
    ext: str
    make: Callable[[Path, np.ndarray], object]      # (path, first frame) -> writer


# ---------------------------------------------------------------------------------- sink
@dataclass
class Segment:
    path: Path
    opener: Opener
    writer: object
    times: list = field(default_factory=list)
    extras: list = field(default_factory=list)


_STOP = object()


class FrameSink:
    """Bounded queue + writer thread. ``submit`` is safe to call from a capture thread."""

    def __init__(self, stem: Path, openers: Sequence[Opener] | Callable[[np.ndarray], Sequence[Opener]],
                 notify: Callable[[str, str], None], label: str, max_bytes: int = 160_000_000):
        self.stem, self._openers, self.notify, self.label = stem, openers, notify, label
        self.max_bytes = max_bytes
        self.submitted = self.dropped = self.lost = 0
        self.segments: list[Segment] = []
        self._seg: Segment | None = None
        self._next = 0
        self._q: queue.Queue = queue.Queue()
        self._pending = 0
        self._lock = threading.Lock()
        self._dead = self._closed = self._abort = False
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"{label}-writer")
        self._thread.start()

    # -- capture side (never blocks) --
    def submit(self, t: float, payload: np.ndarray, extra=None) -> bool:
        n = int(payload.nbytes)
        with self._lock:
            ok = not (self._closed or self._dead) and (self._pending == 0 or self._pending + n <= self.max_bytes)
            if ok:
                self._pending += n
        if not ok:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 100 == 0:
                why = "recorder failed" if self._dead else "writer cannot keep up (queue full)"
                self.notify("warning", f"{self.label}: dropped frame - {why}; {self.dropped} dropped so far")
            return False
        self.submitted += 1
        self._q.put((t, payload, extra, n))
        return True

    @property
    def pids(self) -> list[int]:
        return [s.writer.pid for s in self.segments if hasattr(s.writer, "pid")]

    # -- writer thread --
    def _run(self):
        while True:
            item = self._q.get()
            if item is _STOP:
                break
            t, payload, extra, n = item
            with self._lock:
                self._pending -= n
            if self._abort:
                self.lost += 1
                continue
            try:
                self._handle(t, payload, extra)
            except Exception as e:      # noqa: BLE001 - never let the writer thread die silently
                self.lost += 1
                self.notify("warning", f"{self.label}: writer error: {e}")
        self._finish()

    def _resolve_openers(self, payload) -> Sequence[Opener]:
        if callable(self._openers):
            self._openers = list(self._openers(payload))
        return self._openers

    def _open(self, payload) -> bool:
        openers = self._resolve_openers(payload)
        while self._next < len(openers):
            idx = self._next
            op = openers[idx]
            self._next += 1
            path = self.stem.with_name(f"{self.stem.name}{'' if idx == 0 else f'_{idx + 1}'}{op.ext}")
            try:
                writer = op.make(path, payload)
            except Exception as e:      # noqa: BLE001
                self.notify("warning", f"{self.label}: cannot start {op.name}: {e}")
                continue
            self._seg = Segment(path, op, writer)
            self.segments.append(self._seg)
            return True
        self._dead = True
        self.notify("warning", f"{self.label}: no working recorder left - frames are being lost")
        return False

    def _handle(self, t, payload, extra):
        for _ in range(len(self._resolve_openers(payload)) + 2):
            if self._dead:
                self.lost += 1
                return
            if self._seg is None and not self._open(payload):
                self.lost += 1
                return
            try:
                self._seg.writer.write(payload)
                self._seg.times.append(t)
                self._seg.extras.append(extra)
                return
            except Exception as e:      # noqa: BLE001
                self._abandon(f"{self._seg.opener.name} stopped: {e}")
        self.lost += 1

    def _salvage(self, seg: Segment):
        """Drop timestamps of frames that never reached the file (they were lost with the dead encoder)."""
        if getattr(seg.writer, "is_pipe", False):
            n = ft.count_frames(seg.path)
            if n < len(seg.times):
                self.lost += len(seg.times) - n
                del seg.times[n:]
                del seg.extras[n:]
            return n
        return len(seg.times)

    def _abandon(self, reason: str):
        seg, self._seg = self._seg, None
        seg.writer.kill()
        seg.writer.close(timeout=5)
        before = len(seg.times)
        kept = self._salvage(seg)
        more = self._next < len(self._openers)
        self.notify("warning", f"{self.label}: {reason}. Kept {kept} of {before} frames in {seg.path.name}"
                               f"{'; falling back to the next recorder' if more else ''}")

    def _finish(self):
        seg, self._seg = self._seg, None
        if seg is not None:
            err = seg.writer.close()
            if err:
                before = len(seg.times)
                kept = self._salvage(seg)
                self.notify("warning", f"{self.label}: {seg.opener.name} did not finish cleanly ({err}); "
                                       f"{kept} of {before} frames are in {seg.path.name}")
        for s in list(self.segments):           # an encoder that never produced a frame leaves no segment
            if not s.times:
                self.segments.remove(s)
                try:
                    s.path.unlink()
                except OSError:
                    pass
        if self.dropped or self.lost:
            self.notify("warning", f"{self.label}: {self.dropped} frames dropped (queue full / recorder down), "
                                   f"{self.lost} lost in a failed encoder; {self.count} frames recorded")

    # -- shutdown --
    def close(self, timeout: float = 120.0):
        """Flush everything queued and finish the file(s). Safe to call twice."""
        if self._closed:
            return
        with self._lock:
            self._closed = True
        self._q.put(_STOP)
        self._thread.join(timeout)
        if self._thread.is_alive():       # hung encoder: kill it so the writer thread can finish
            self._abort = True
            if self._seg is not None:
                self._seg.writer.kill()
            self.notify("warning", f"{self.label}: encoder did not finish within {timeout:.0f} s and was stopped")
            self._thread.join(30)

    @property
    def count(self) -> int:
        return sum(len(s.times) for s in self.segments)

    @property
    def times(self) -> list:
        return [t for s in self.segments for t in s.times]

    @property
    def extras(self) -> list:
        return [x for s in self.segments for x in s.extras]


# ---------------------------------------------------------------------------------- preview video
def make_video_sink(stem: Path, fps: float, quality: str, notify, label: str,
                    exe: str | None = None) -> FrameSink:
    """H.264 (GPU if possible) via ffmpeg, falling back to libx264 and finally to OpenCV MJPG.

    quality: "standard" | "high" (H.264 presets, see core.ffmpeg_tools) | "mjpeg" (legacy AVI, large).
    """
    exe = exe if exe is not None else ft.ffmpeg_exe()
    fps = float(fps or 30)

    def mjpg_opener():
        return Opener("OpenCV MJPG", "mjpeg", ".avi",
                      lambda path, fr: CvMjpgWriter(path, (fr.shape[1], fr.shape[0]), fps))

    def openers(first: np.ndarray):
        if quality == "mjpeg" or not exe:
            if quality != "mjpeg":
                notify("warning", f"{label}: ffmpeg not available - recording large MJPG video instead of H.264")
            return [mjpg_opener()]
        h, w = first.shape[:2]
        out = []
        for name, args in ft.record_encoders(exe, quality, w * h):
            def make(path, fr, args=args):
                h2, w2 = fr.shape[:2]
                return FfmpegWriter(
                    exe, path,
                    ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w2}x{h2}", "-framerate", f"{fps:g}"],
                    ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", *args,
                     "-movflags", "+frag_keyframe+empty_moov+default_base_moof"])
            out.append(Opener(name, "h264", ".mp4", make))
        out.append(mjpg_opener())
        return out

    return FrameSink(stem, openers, notify, label)
