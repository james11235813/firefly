"""Report video: both cameras side by side + rolling sensor graphs below.

Cameras are aligned to the sensor data through the per-frame timestamps saved
during recording, so a frame and the graph cursor always show the same instant.
"""
from __future__ import annotations

import math
import os
import queue
import subprocess
import threading
import wave
from pathlib import Path

import cv2
import numpy as np

from ..core import ffmpeg_tools
from ..core.ffmpeg_tools import (CPU_ENCODER, HW_ENCODERS, NO_WINDOW, ffmpeg_exe as _ffmpeg_exe,  # noqa: F401
                                 pick_encoder)
from ..core.session import ChannelData, Session, channel_label
from ..devices.recording import video_files

W, H = 1920, 1080
HEADER_H = 64
CAM_H = 540
GRAPH_Y = HEADER_H + CAM_H

BG = (23, 19, 16)
PANEL = (34, 29, 25)
GRID = (58, 52, 46)
TEXT = (228, 222, 214)
MUTED = (150, 140, 128)
ACCENT = (12, 89, 232)          # #e8590c
PALETTE = [(12, 89, 232), (194, 113, 25), (68, 158, 47), (181, 54, 156), (0, 140, 240), (153, 133, 12),
           (92, 37, 194), (14, 148, 92)]
MARKER_COLORS = {"flameout": (43, 42, 201), "mark": TEXT, "sync": (68, 158, 47)}   # same as the event banner
MARKER_LABELS = {"flameout": "FLAME OUT", "mark": "MARK", "sync": "SYNC"}
FONT = cv2.FONT_HERSHEY_SIMPLEX
FONT_B = cv2.FONT_HERSHEY_DUPLEX


def _text(img, s, org, scale=0.5, color=TEXT, thick=1, font=FONT, anchor="l"):
    if anchor != "l":
        (tw, th), _ = cv2.getTextSize(s, font, scale, thick)
        x, y = org
        org = (x - tw // 2, y) if anchor == "c" else (x - tw, y)
    cv2.putText(img, s, org, font, scale, color, thick, cv2.LINE_AA)


def nice_step(span: float, target: int = 5) -> float:
    if span <= 0:
        return 1.0
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


class CamReader:
    """Camera frames for the report, decoded and scaled ahead of time on a background thread.

    OpenCV releases the GIL while decoding/resizing, so this runs in parallel with drawing.
    """

    def __init__(self, run_dir: Path, info: dict | None, box: tuple[int, int], prefetch: int = 12,
                 t_start: float = 0.0):
        self.box = box
        self.times = np.empty(0)
        self.idx = -1
        self.frame = None
        self.title = (info or {}).get("title", "")
        bw, bh = box
        self._blank = np.full((bh, bw, 3), (10, 10, 10), np.uint8)
        self._queue: queue.Queue = queue.Queue(maxsize=prefetch)
        self._stop = threading.Event()
        self._done = True
        self._thread = None
        if info:
            files = [run_dir / name for name in video_files(info)]     # one file, or several after a recorder fallback
            ts = run_dir / info["frames"]
            if files and all(f.exists() for f in files) and ts.exists():
                self.times = np.loadtxt(ts, delimiter=",", skiprows=1, ndmin=2)[:, 1]
                # start mid-video (parallel rendering): first frame shown at t_start
                skip = max(0, int(np.searchsorted(self.times, t_start, side="right")) - 1) if t_start > 0 else 0
                self.idx = skip - 1
                counts = [int(sg.get("count", 0)) for sg in info.get("segments") or []]
                self._done = False
                self._thread = threading.Thread(target=self._produce, args=(files, skip, counts), daemon=True,
                                                name="report-cam-decode")
                self._thread.start()

    def _put(self, item) -> bool:
        while not self._stop.is_set():
            try:
                self._queue.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    @staticmethod
    def _skip_to(path: Path, cap, n: int):
        """Position `cap` so the next read returns frame `n`; returns the capture to use."""
        if cap.set(cv2.CAP_PROP_POS_FRAMES, n) and int(round(cap.get(cv2.CAP_PROP_POS_FRAMES))) == n:
            return cap
        cap.release()                    # seeking not supported or inexact: decode forward instead
        cap = cv2.VideoCapture(str(path))
        for _ in range(n):
            if not cap.grab():
                break
        return cap

    def _produce(self, files, skip: int = 0, counts=()):
        try:
            for i, path in enumerate(files):
                if skip and i < len(counts) and 0 < counts[i] <= skip:
                    skip -= counts[i]            # whole segment lies before the start
                    continue
                cap = cv2.VideoCapture(str(path))
                if skip:
                    cap = self._skip_to(path, cap, skip)
                    skip = 0
                try:
                    while not self._stop.is_set():
                        ok, fr = cap.read()
                        if not ok:
                            break               # end of this file: continue with the next segment
                        if not self._put(self._fit(fr)):
                            return
                finally:
                    cap.release()
                if self._stop.is_set():
                    break
        except Exception:      # noqa: BLE001 - a broken file just ends the camera stream
            pass
        finally:
            self._put(None)

    def get(self, t: float) -> np.ndarray:
        target = int(np.searchsorted(self.times, t, side="right")) - 1
        while not self._done and self.idx < target:
            item = self._queue.get()
            if item is None:
                self._done = True
                break
            self.idx += 1
            self.frame = item
        if self.frame is None:
            return self._placeholder()
        return self.frame

    def close(self):
        self._stop.set()
        while True:                     # unblock a producer waiting on a full queue
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _fit(self, fr):
        bw, bh = self.box
        h, w = fr.shape[:2]
        sc = min(bw / w, bh / h)
        nw, nh = max(1, int(w * sc)), max(1, int(h * sc))
        out = self._blank.copy()
        y, x = (bh - nh) // 2, (bw - nw) // 2
        out[y:y + nh, x:x + nw] = cv2.resize(fr, (nw, nh), interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR)
        return out

    def _placeholder(self):
        bw, bh = self.box
        out = np.full((bh, bw, 3), (14, 12, 10), np.uint8)
        _text(out, "NO SIGNAL", (bw // 2, bh // 2), 1.0, MUTED, 2, FONT_B, "c")
        self.frame = out           # drawn once; replaced as soon as a camera frame arrives
        return out


class Panel:
    """One rolling-window plot."""

    def __init__(self, title: str, unit: str, series: list[tuple[str, np.ndarray, np.ndarray, tuple]],
                 rect: tuple[int, int, int, int], window: float, step_plot: bool = False,
                 markers=(), marker_labels: bool = False):
        self.title, self.unit, self.series = title, unit, series
        self.markers = list(markers)            # [(t, kind)] drawn as dashed vertical lines, like the live chart
        self.marker_labels = marker_labels
        self.x, self.y, self.w, self.h = rect
        self.window = window
        self.step_plot = step_plot
        self.pl, self.pr, self.pt, self.pb = 64, 170, 30, 26
        vals = np.concatenate([s[2][np.isfinite(s[2])] for s in series]) if series else np.empty(0)
        lo, hi = (float(vals.min()), float(vals.max())) if vals.size else (0.0, 1.0)
        if hi - lo < 1e-6:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.08
        self.lo, self.hi = lo - pad, hi + pad
        if lo >= 0 and self.lo < 0 and lo < (hi - lo) * 0.3:
            self.lo = 0.0
        self.bg = self._background()
        self._tint = np.full((self.h, self.w, 3), ACCENT, np.uint8)

    @property
    def plot_rect(self):
        return self.pl, self.pt, self.w - self.pl - self.pr, self.h - self.pt - self.pb

    def _ypx(self, v):
        _, py, _, ph = self.plot_rect
        return py + ph - (v - self.lo) / (self.hi - self.lo) * ph

    def _background(self):
        img = np.full((self.h, self.w, 3), PANEL, np.uint8)
        px, py, pw, ph = self.plot_rect
        _text(img, self.title.upper(), (12, 20), 0.5, TEXT, 1, FONT_B)
        if self.unit:
            _text(img, f"[{self.unit}]", (12 + 12 * len(self.title), 20), 0.45, MUTED)
        step = nice_step(self.hi - self.lo, 4)
        v = math.ceil(self.lo / step) * step
        while v <= self.hi:
            y = int(self._ypx(v))
            cv2.line(img, (px, y), (px + pw, y), GRID, 1, cv2.LINE_AA)
            lab = f"{v:.0f}" if step >= 1 else f"{v:.2f}".rstrip("0").rstrip(".")
            _text(img, lab, (px - 8, y + 5), 0.42, MUTED, anchor="r")
            v += step
        cv2.rectangle(img, (px, py), (px + pw, py + ph), GRID, 1)
        return img

    def render(self, canvas, t: float, extra_shading=None):
        # Draw straight into the frame region (OpenCV draws into numpy views with a row stride).
        img = canvas[self.y:self.y + self.h, self.x:self.x + self.w]
        np.copyto(img, self.bg)
        px, py, pw, ph = self.plot_rect
        t0 = t - self.window

        def xpx(tt):
            return px + (tt - t0) / self.window * pw

        if extra_shading is not None:
            for a, b, idx in extra_shading:
                if b < t0 or a > t:
                    continue
                xa, xb = int(max(px, xpx(a))), int(min(px + pw, xpx(b)))
                if xb > xa:
                    sub = img[py + 1:py + ph, xa:xb]
                    alpha = 0.10 if idx % 2 == 0 else 0.18
                    # dst= cannot target a strided view, so assign the blended result back
                    sub[:] = cv2.addWeighted(sub, 1 - alpha, self._tint[py + 1:py + ph, xa:xb], alpha, 0)
        xs = nice_step(self.window, 5)
        g = math.ceil(max(0.0, t0) / xs) * xs
        while g <= t:
            x = int(xpx(g))
            if x >= px:
                cv2.line(img, (x, py), (x, py + ph), GRID, 1)
                _text(img, f"{g:g}s", (x, py + ph + 18), 0.4, MUTED, anchor="c")
            g += xs

        for tm, kind in self.markers:
            if not (t0 <= tm <= t):
                continue
            color = MARKER_COLORS[kind]
            x = int(round(xpx(tm)))
            for y in range(py + 1, py + ph, 13):            # dashed, 8 px on / 5 px off
                cv2.line(img, (x, y), (x, min(y + 8, py + ph - 1)), color, 2)
            if self.marker_labels:
                lab = MARKER_LABELS[kind]
                (tw, th), _ = cv2.getTextSize(lab, FONT_B, 0.42, 1)
                lx = min(x + 6, px + pw - tw - 6)
                cv2.rectangle(img, (lx - 4, py + 6), (lx + tw + 4, py + th + 14), PANEL, -1)
                _text(img, lab, (lx, py + th + 10), 0.42, color, 1, FONT_B)

        ly = py + 14
        for name, ts, vs, color in self.series:
            i0 = max(0, int(np.searchsorted(ts, t0)) - 1)
            i1 = int(np.searchsorted(ts, t, side="right"))
            st, sv = ts[i0:i1], vs[i0:i1]
            if st.size:
                xx = np.clip(xpx(st), px, px + pw)
                yy = np.clip(self._ypx(sv), py, py + ph)
                if self.step_plot:
                    xx = np.repeat(xx, 2)[1:]
                    yy = np.repeat(yy, 2)[:-1]
                    xx = np.append(xx, px + pw)
                    yy = np.append(yy, yy[-1])
                pts = np.stack([xx, yy], -1)
                pts = pts[np.isfinite(pts).all(axis=1)]
                if len(pts) > 1:
                    cv2.polylines(img, [np.round(pts * 4).astype(np.int32)], False, color, 2, cv2.LINE_AA, shift=2)
            cur = sv[-1] if sv.size else float("nan")
            lx = px + pw + 14
            cv2.rectangle(img, (lx, ly - 9), (lx + 14, ly + 1), color, -1)
            val = f"{cur:.1f}" if np.isfinite(cur) else ""
            vw = cv2.getTextSize(val, FONT_B, 0.55, 1)[0][0] if val else 0
            room = self.w - 10 - vw - 8 - (lx + 22)            # keep the name clear of the value
            label = name
            while label and cv2.getTextSize(label, FONT, 0.45, 1)[0][0] > room:
                label = label[:-1]
            if label != name:
                label = label[:-2].rstrip() + ".."
            _text(img, label, (lx + 22, ly), 0.45, TEXT)
            if val:
                _text(img, val, (self.w - 10, ly), 0.55, TEXT, 1, FONT_B, anchor="r")
            ly += 24


def _series(chans: list[ChannelData]):
    return [(channel_label(c), c.t, c.v, PALETTE[i % len(PALETTE)]) for i, c in enumerate(chans)]


def _tone_wav(s: Session, path: Path, rate: int = 48000):
    sch = s.schedule
    n = int(s.duration * rate)
    from ..devices.tone import render_program
    waveform = s.setup.get("waveform", "sine")
    fade = int(0.02 * rate) if s.duration < sch.tone_end else 0
    chunk = 10 * rate            # 10 s at a time: a whole 10 min run at once needs gigabytes of temporaries
    phase = 0.0
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        for a in range(0, n, chunk):
            b = min(n, a + chunk)
            sig, phase, _ = render_program(sch, np.arange(a, b) / rate, phase=phase, rate=rate, waveform=waveform)
            if fade and b > n - fade:            # recording stopped mid-tone: fade the last 20 ms out
                k = np.arange(a, b)
                sig = sig * np.clip((n - k) / fade, 0, 1)
            w.writeframes((np.clip(sig, -1, 1) * 32767).astype(np.int16).tobytes())


_NO_WINDOW = NO_WINDOW


def _open_encoder(path: Path, fps: int, audio: Path | None, encoder):
    exe = _ffmpeg_exe()
    if exe is None or encoder is None:
        return None
    _, args = encoder
    # Frames arrive as yuv420p, converted by OpenCV in _FrameSink (~3 ms/frame). Letting ffmpeg convert
    # bgr24 itself costs ~60 ms of CPU per 1080p frame - more than drawing the frame.
    cmd = [exe, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}",
           "-r", str(fps), "-thread_queue_size", "64", "-i", "-"]
    if audio is not None:
        cmd += ["-i", str(audio), "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += [*args, "-movflags", "+faststart", str(path)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)


class _FrameSink:
    """Hands finished frames to ffmpeg (or OpenCV) on a separate thread from a small buffer pool."""

    def __init__(self, proc, writer, pool: int = 4):
        self.proc, self.writer, self.error = proc, writer, None
        self._free: queue.Queue = queue.Queue()
        self._todo: queue.Queue = queue.Queue()
        for _ in range(pool):
            self._free.put(np.empty((H, W, 3), np.uint8))
        self._thread = threading.Thread(target=self._run, daemon=True, name="report-video-writer")
        self._thread.start()

    def buffer(self) -> np.ndarray:
        buf = self._free.get()
        self._raise()
        return buf

    def submit(self, buf: np.ndarray):
        self._todo.put(buf)

    def _run(self):
        while True:
            buf = self._todo.get()
            if buf is None:
                return
            if self.error is None:
                try:
                    if self.proc is not None:     # BT.601 limited range, same as ffmpeg's own conversion
                        self.proc.stdin.write(memoryview(cv2.cvtColor(buf, cv2.COLOR_BGR2YUV_I420)).cast("B"))
                    else:
                        self.writer.write(buf)
                except Exception as e:   # noqa: BLE001
                    self.error = e
            self._free.put(buf)

    def _raise(self):
        if self.error is not None:
            if self.proc is not None:
                err = self.proc.stderr.read().decode(errors="replace")
                raise RuntimeError(f"ffmpeg failed: {err[-400:]}")
            raise RuntimeError(f"Video writer failed: {self.error}")

    def close(self, check: bool = True):
        self._todo.put(None)
        self._thread.join()
        if check:
            self._raise()


PARALLEL_MIN_S = 45.0       # shorter videos render in one process (start-up cost is not worth it)


def video_workers() -> int:
    """Processes used to render the report video. SONICFIRE_VIDEO_WORKERS overrides (1 = no parallelism)."""
    forced = os.environ.get("SONICFIRE_VIDEO_WORKERS", "").strip()
    if forced.isdigit():
        return max(1, int(forced))
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def write_video(s: Session, window_s: float = 10.0, fps: int = 30, progress=None) -> Path:
    exe = _ffmpeg_exe()
    encoder = pick_encoder(exe) if exe else None
    workers = video_workers()
    if exe and workers > 1 and s.duration >= PARALLEL_MIN_S:
        try:
            return _write_video_parallel(s, window_s, fps, progress, encoder, workers)
        except Exception:   # noqa: BLE001 - anything goes wrong: render the proven single-process way
            import traceback
            traceback.print_exc()
            print("Parallel video rendering failed - rendering in one process instead", flush=True)
    try:
        return _write_video(s, window_s, fps, progress, encoder)
    except RuntimeError:
        if encoder is None or encoder[0] == CPU_ENCODER[0]:
            raise
        ffmpeg_tools.force_cpu_encoder(exe)        # GPU encoder failed on real data: use CPU from now on
        return _write_video(s, window_s, fps, progress, CPU_ENCODER)


class _Scene:
    """Everything needed to draw report frames; can start at any time (for parallel parts)."""

    def __init__(self, s: Session, window_s: float, t_start: float = 0.0):
        self.s = s
        self.cam_w = W // 2
        self.cams = [CamReader(s.run_dir, s.cameras.get(r), (self.cam_w, CAM_H), t_start=t_start)
                     for r in ("cam_a", "cam_b")]
        self.titles = ["CAMERA", "THERMAL CAMERA"]
        for i, c in enumerate(self.cams):
            if c.title:
                self.titles[i] = c.title.upper()
        gh = H - GRAPH_Y
        self.pw, self.ph = pw, ph = W // 2, gh // 2
        rects = [(0, GRAPH_Y, pw, ph), (pw, GRAPH_Y, pw, ph), (0, GRAPH_Y + ph, pw, gh - ph),
                 (pw, GRAPH_Y + ph, pw, gh - ph)]
        panels = []
        marks = [(float(e["t"]), e["kind"]) for e in s.events if e["kind"] in MARKER_COLORS]
        temps = s.group("temperature")
        panels.append(Panel("Temperature", "°C", _series(temps), rects[0], window_s, markers=marks,
                            marker_labels=True))
        spl = [s.channels["SPL"]] if "SPL" in s.channels else []
        panels.append(Panel("Sound level", spl[0].unit if spl else "dB", _series(spl), rects[1], window_s,
                            markers=marks))
        pwr = [s.channels["Power"]] if "Power" in s.channels else []
        panels.append(Panel(channel_label(pwr[0]) if pwr else "Power", "W", _series(pwr), rects[2], window_s,
                            markers=marks))
        ft = np.linspace(0, s.duration, max(2, int(s.duration * 50)))
        fv = np.array([s.schedule.frequency_at(x) for x in ft])
        panels.append(Panel("Frequency", "Hz", [("f", ft, fv, ACCENT)], rects[3], window_s,
                            step_plot=s.schedule.mode == "stepped", markers=marks))
        self.panels = panels
        self.shading = [(st.t_start, st.t_end, st.index) for st in s.schedule.steps]
        self.va = s.channels.get("Voltage")
        self.ia = s.channels.get("Current")
        self.events = sorted(s.events, key=lambda e: e["t"])
        title = f"{s.setup.get('test_name', '')}  |  {s.setup.get('nozzle', '')}  |  Trial {s.setup.get('trial', '')}"
        # Everything that never changes is drawn once; each frame starts as a fast copy of it.
        base = np.full((H, W, 3), BG, np.uint8)
        cv2.rectangle(base, (0, 0), (W, HEADER_H), (31, 25, 21), -1)
        cv2.rectangle(base, (0, HEADER_H - 3), (W, HEADER_H), ACCENT, -1)
        _text(base, "SONICFIRE", (20, 28), 0.7, ACCENT, 2, FONT_B)
        _text(base, title, (20, 52), 0.55, TEXT)
        self.base = base

    def draw(self, frame: np.ndarray, t: float):
        sch = self.s.schedule
        np.copyto(frame, self.base)
        f = sch.frequency_at(t)
        st = sch.step_at(t)
        ftxt = f"{f:.1f} Hz" if f > 0 else "NO TONE"
        _text(frame, ftxt, (W // 2, 44), 1.15, ACCENT if f > 0 else MUTED, 2, FONT_B, "c")
        phase = sch.phase_at(t)
        sub = f"STEP {st.index + 1}/{len(sch.steps)}" if st else phase.upper()
        sub += f" | {sch.amplitude_at(t) * 100:.0f}%"
        _text(frame, sub, (W // 2 + 210, 40), 0.55, MUTED, 1, FONT, "l")
        _text(frame, f"T+ {t:6.2f} s", (W - 20, 30), 0.75, TEXT, 2, FONT_B, "r")
        va, ia = self.va, self.ia
        if va is not None and ia is not None:
            v = va.value_at(np.array([t]))[0]
            a = ia.value_at(np.array([t]))[0]
            if np.isfinite(v) and np.isfinite(a):
                _text(frame, f"{v:.2f} V   {a:.2f} A" + (" unsigned" if "unsigned" in channel_label(ia) else ""),
                      (W - 20, 54), 0.5, MUTED, 1, FONT, "r")
        # cameras
        cam_w = self.cam_w
        for i, c in enumerate(self.cams):
            img = c.get(t)
            x0 = i * cam_w
            frame[HEADER_H:HEADER_H + CAM_H, x0:x0 + cam_w] = img
            cv2.rectangle(frame, (x0 + 12, HEADER_H + 12), (x0 + 24 + 11 * len(self.titles[i]), HEADER_H + 40),
                          (0, 0, 0), -1)
            _text(frame, self.titles[i], (x0 + 18, HEADER_H + 32), 0.5, TEXT, 1, FONT_B)
        cv2.line(frame, (cam_w, HEADER_H), (cam_w, GRAPH_Y), BG, 4)
        # event banner (flame out / marks) for 2.5 s
        recent = [e for e in self.events if e["kind"] in ("flameout", "mark", "sync") and 0 <= t - e["t"] < 2.5]
        if recent:
            e = recent[-1]
            col = {"flameout": (43, 42, 201), "sync": (68, 158, 47)}.get(e["kind"], (80, 80, 80))
            label = {"flameout": "FLAME OUT", "sync": "SYNC"}.get(e["kind"], "MARK")
            txt = f"{label}: {e['text'].split(' (')[0][:60]}"     # details in brackets stay in the event log
            (tw, _), _ = cv2.getTextSize(txt, FONT_B, 0.7, 2)
            cv2.rectangle(frame, (W // 2 - tw // 2 - 16, GRAPH_Y - 56), (W // 2 + tw // 2 + 16, GRAPH_Y - 16), col, -1)
            _text(frame, txt, (W // 2, GRAPH_Y - 28), 0.7, (255, 255, 255), 2, FONT_B, "c")
        for p in self.panels:
            p.render(frame, t, self.shading if p.title == "Frequency" else None)
        cv2.line(frame, (self.pw, GRAPH_Y), (self.pw, H), BG, 3)
        cv2.line(frame, (0, GRAPH_Y + self.ph), (W, GRAPH_Y + self.ph), BG, 3)

    def close(self):
        for c in self.cams:
            c.close()


def _render_frames(scene: _Scene, k0: int, k1: int, fps: int, out_path: Path, audio: Path | None, encoder,
                   tick=None) -> Path:
    """Render frames k0..k1-1 into out_path (ffmpeg, or MJPG .avi without ffmpeg). Returns the file written."""
    proc = _open_encoder(out_path, fps, audio, encoder)
    writer = None
    if proc is None:
        out_path = out_path.with_suffix(".avi")
        writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (W, H))
    sink = _FrameSink(proc, writer)
    ok = False
    try:
        for k in range(k0, k1):
            frame = sink.buffer()
            scene.draw(frame, k / fps)
            sink.submit(frame)
            if tick and (k - k0) % 15 == 0:
                tick(k - k0)
        ok = True
    finally:
        scene.close()
        sink.close(check=ok)
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:            # ffmpeg already exited; its error is reported below
                pass
            proc.wait()
        if writer is not None:
            writer.release()
    if proc is not None and proc.returncode != 0:
        raise RuntimeError(f"ffmpeg exited with {proc.returncode}: {proc.stderr.read().decode(errors='replace')[-400:]}")
    return out_path


def _write_video(s: Session, window_s: float, fps: int, progress, encoder) -> Path:
    n_frames = max(1, int(s.duration * fps))
    audio = s.run_dir / "_tone.wav"
    try:
        _tone_wav(s, audio)
    except Exception:
        audio = None
    try:
        return _render_frames(_Scene(s, window_s), 0, n_frames, fps, s.run_dir / "report_video.mp4", audio,
                              encoder, (lambda done: progress(done / n_frames)) if progress else None)
    finally:
        if audio is not None and audio.exists():
            try:
                audio.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ parallel rendering
_part_counters = None


def _init_part_worker(counters):
    global _part_counters
    _part_counters = counters


def _render_part(run_dir: str, window_s: float, fps: int, k0: int, k1: int, out: str, encoder, slot: int) -> str:
    """Worker process: load the run and render one contiguous part of the video (no audio)."""
    from ..core.session import load_session
    s = load_session(run_dir)

    def tick(done):
        if _part_counters is not None:
            _part_counters[slot] = done

    path = _render_frames(_Scene(s, window_s, t_start=k0 / fps), k0, k1, fps, Path(out), None, encoder, tick)
    tick(k1 - k0)
    return str(path)


def _part_encoder(encoder, workers: int):
    """Encoder for one part: libx264 gets a share of the CPU threads instead of all of them."""
    if encoder is None or encoder[0] != "libx264":
        return encoder
    threads = max(1, (os.cpu_count() or 2) // workers)
    return encoder[0], [*encoder[1], "-threads", str(threads)]


def _write_video_parallel(s: Session, window_s: float, fps: int, progress, encoder, workers: int) -> Path:
    """Split the video into `workers` time ranges, render them in separate processes, join without re-encoding."""
    import multiprocessing as mp
    from concurrent.futures import FIRST_EXCEPTION, ProcessPoolExecutor, wait

    exe = _ffmpeg_exe()
    run_dir = Path(s.run_dir)
    out_path = run_dir / "report_video.mp4"
    n_frames = max(1, int(s.duration * fps))
    bounds = np.linspace(0, n_frames, workers + 1).astype(int)
    parts = [run_dir / f"_video_part{i}.mp4" for i in range(workers)]
    listing = run_dir / "_video_parts.txt"
    audio = run_dir / "_tone.wav"
    ctx = mp.get_context("spawn")
    counters = ctx.Array("q", workers, lock=False)
    enc = _part_encoder(encoder, workers)
    try:
        with ProcessPoolExecutor(workers, mp_context=ctx, initializer=_init_part_worker,
                                 initargs=(counters,)) as pool:
            futures = [pool.submit(_render_part, str(run_dir), window_s, fps, int(bounds[i]), int(bounds[i + 1]),
                                   str(parts[i]), enc, i) for i in range(workers)]
            try:                     # the soundtrack is built here while the workers already render
                _tone_wav(s, audio)
            except Exception:
                audio = None
            while True:
                done, pending = wait(futures, timeout=0.5, return_when=FIRST_EXCEPTION)
                if progress:
                    progress(min(0.99, sum(counters) / n_frames))
                if not pending or any(f.exception() for f in done):
                    break
            written = [Path(f.result()) for f in futures]      # re-raises a worker's error
        if any(p.suffix != ".mp4" for p in written):
            raise RuntimeError("parallel parts were not written as MP4")
        listing.write_text("".join(f"file '{p.name}'\n" for p in written), encoding="utf-8")
        cmd = [exe, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing)]
        if audio is not None:
            cmd += ["-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"]
        cmd += ["-c:v", "copy", "-movflags", "+faststart", str(out_path)]
        r = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError(f"joining video parts failed: {r.stderr.decode(errors='replace')[-400:]}")
        got = ffmpeg_tools.count_frames(out_path, exe, decode=False)
        if abs(got - n_frames) > 2:
            raise RuntimeError(f"joined video has {got} frames, expected {n_frames}")
        if progress:
            progress(1.0)
        return out_path
    finally:
        for p in [*parts, listing, *([audio] if audio is not None else [])]:
            try:
                p.unlink(missing_ok=True)
                p.with_suffix(".avi").unlink(missing_ok=True) if p.suffix == ".mp4" else None
            except OSError:
                pass
