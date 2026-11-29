"""Lossless thermal archive for the TOPDON TC001, plus readback for every recording format.

What is stored
--------------
Each TC001 carrier frame (256x384 YUY2, 196608 B) holds two images: rows 0-191 are the camera's own
8-bit AGC picture, rows 192-383 are 256x192 little-endian uint16 thermal words (1/64 K). Only the
**thermal half is archived** - the AGC picture carries no temperature information (the preview video
``cam_b.mp4`` already shows the colourised thermal data). Archived pixels are bit-exact.

Formats (``raw.format`` in session.json / ``cam_b_raw.json``)
-------------------------------------------------------------
``ffv1_gray16le_mkv``  ``cam_b_thermal.mkv`` - FFV1 level 3 lossless gray16le, one frame per thermal frame
                       (about 2.4-4x smaller than raw). Written in real time through an ffmpeg pipe.
``u16le_planar``       ``cam_b_thermal_N.u16`` - plain uint16 frames back to back (fallback segment when
                       ffmpeg is missing or crashed).
``raw_carrier_bin``    ``cam_b_raw.bin`` - legacy runs (and HIKMICRO Mini2): complete 256xN carrier frames,
                       located through ``byte_offset`` in ``cam_b_raw_frames.csv``.

``cam_b_raw_frames.csv`` has one row per archived frame, in archive order: ``frame`` (row of
``cam_b_frames.csv``/``cam_b.mp4`` showing the same instant, blank if that preview frame was dropped),
``t_s`` (seconds on the sensor clock), ``received_utc`` and, for new runs, ``archive_index``.

Usage::

    from sonicfire.devices.thermal_archive import load_celsius
    times, frames = load_celsius(run_dir, "cam_b")      # (N,), (N, 192, 256) float32 in degC
"""
from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path
from typing import Iterator

import numpy as np

from ..core import ffmpeg_tools as ft
from .recording import FfmpegWriter, FrameSink, Opener, RawU16Writer

ROWS, COLS = 192, 256
THERMAL_BYTES = ROWS * COLS * 2
FORMAT_FFV1 = "ffv1_gray16le_mkv"
FORMAT_U16 = "u16le_planar"
FORMAT_LEGACY = "raw_carrier_bin"
# Lossless FFV1 in Matroska. Small clusters (<= 1 s / 0.5 MB) so a killed encoder loses at most ~1 s.
FFV1_ARGS = ["-c:v", "ffv1", "-level", "3", "-coder", "1", "-context", "1", "-g", "300", "-slices", "4",
             "-threads", "2", "-cluster_time_limit", "1000", "-cluster_size_limit", "524288"]
INDEX_HEADER = ["frame", "t_s", "received_utc", "archive_index"]


# ---------------------------------------------------------------------------------- writing
def make_archive_sink(stem: Path, fps: float, notify, label: str, exe: str | None = None) -> FrameSink:
    """Sink for (192, 256) uint16 thermal frames: FFV1 lossless, falling back to raw uint16 frames."""
    exe = exe if exe is not None else ft.ffmpeg_exe()
    openers = []
    if exe:
        def make(path, fr):
            return FfmpegWriter(exe, path,
                                ["-f", "rawvideo", "-pix_fmt", "gray16le", "-s", f"{COLS}x{ROWS}",
                                 "-framerate", f"{float(fps):g}"],
                                FFV1_ARGS)
        openers.append(Opener("FFV1 lossless", FORMAT_FFV1, ".mkv", make))
    else:
        notify("warning", f"{label}: ffmpeg not available - thermal archive is stored uncompressed")
    openers.append(Opener("raw uint16", FORMAT_U16, ".u16", lambda path, fr: RawU16Writer(path)))
    return FrameSink(stem, openers, notify, label)


def segments_info(sink: FrameSink) -> list[dict]:
    return [{"file": s.path.name, "format": s.opener.codec, "count": len(s.times)} for s in sink.segments]


def write_index(path: Path, times, received, frame_numbers):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(INDEX_HEADER)
        for i, (t, r, n) in enumerate(zip(times, received, frame_numbers)):
            w.writerow(["" if n is None else n, f"{t:.6f}", r, i])


# ---------------------------------------------------------------------------------- reading
def _metadata(run_dir: Path, role: str) -> dict:
    p = run_dir / f"{role}_raw.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    sj = run_dir / "session.json"
    if sj.exists():
        raw = json.loads(sj.read_text(encoding="utf-8")).get("cameras", {}).get(role, {}).get("raw")
        if raw:
            return raw
    raise FileNotFoundError(f"No raw thermal recording for {role} in {run_dir}")


def _read_index(run_dir: Path, meta: dict, role: str):
    path = run_dir / meta.get("raw_index", f"{role}_raw_frames.csv")
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _ffmpeg_words(path: Path) -> Iterator[np.ndarray]:
    exe = ft.ffmpeg_exe()
    if not exe:
        raise RuntimeError(f"ffmpeg (imageio-ffmpeg) is required to read {path.name}")
    proc = subprocess.Popen([exe, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-f", "rawvideo",
                             "-pix_fmt", "gray16le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=ft.NO_WINDOW)
    try:
        while True:
            buf = proc.stdout.read(THERMAL_BYTES)
            if len(buf) < THERMAL_BYTES:
                return
            yield np.frombuffer(buf, "<u2").reshape(ROWS, COLS)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def _u16_words(path: Path) -> Iterator[np.ndarray]:
    with path.open("rb") as f:
        while True:
            buf = f.read(THERMAL_BYTES)
            if len(buf) < THERMAL_BYTES:
                return
            yield np.frombuffer(buf, "<u2").reshape(ROWS, COLS)


def _legacy_words(run_dir: Path, meta: dict, rows: list[dict]) -> Iterator[np.ndarray]:
    width = int(meta.get("width", COLS))
    image_h = int(meta.get("image_height", ROWS))
    offset = int(meta.get("thermal_byte_offset", 0))
    nbytes = image_h * width * 2
    with (run_dir / meta.get("raw_file", "cam_b_raw.bin")).open("rb") as f:
        for r in rows:
            f.seek(int(r["byte_offset"]) + offset)
            buf = f.read(nbytes)
            if len(buf) < nbytes:
                return
            yield np.frombuffer(buf, "<u2").reshape(image_h, width)


def iter_words(run_dir, role: str = "cam_b") -> Iterator[tuple[float, np.ndarray]]:
    """Yield (t_s, uint16 words) for every archived thermal frame of any supported format."""
    run_dir = Path(run_dir)
    meta = _metadata(run_dir, role)
    rows = _read_index(run_dir, meta, role)
    times = [float(r["t_s"]) for r in rows]
    segments = meta.get("segments")
    if segments:
        def frames():
            for seg in segments:
                path = run_dir / seg["file"]
                yield from (_ffmpeg_words(path) if seg["format"] == FORMAT_FFV1 else _u16_words(path))
        source = frames()
    elif meta.get("raw_file", "").endswith(".bin"):
        source = _legacy_words(run_dir, meta, rows)
    else:
        raise ValueError(f"Unrecognised thermal archive metadata in {run_dir}")
    yield from zip(times, source)


def load_words(run_dir, role: str = "cam_b", start: int = 0, stop: int | None = None, step: int = 1):
    """(times, words): float64 (N,), uint16 (N, 192, 256). Selection is by archive index, like a slice."""
    times, frames = [], []
    for i, (t, w) in enumerate(iter_words(run_dir, role)):
        if stop is not None and i >= stop:
            break
        if i >= start and (i - start) % step == 0:
            times.append(t)
            frames.append(w)
    if not frames:
        return np.empty(0), np.empty((0, ROWS, COLS), "<u2")
    return np.asarray(times), np.stack(frames)


def load_celsius(run_dir, role: str = "cam_b", start: int = 0, stop: int | None = None, step: int = 1):
    """Thermal frames in degC from a TOPDON TC001 recording (new FFV1 archive or legacy ``_raw.bin``).

    Returns ``(times, frames)``: seconds on the sensor clock (N,) and float32 (N, 192, 256).
    ``start/stop/step`` select frames; a whole 10 min run is about 3 GB as float32, so prefer slices
    or ``iter_words`` for long runs. If the archive is shorter than its index (interrupted write), only
    the decodable frames are returned.
    """
    meta = _metadata(Path(run_dir), role)
    if meta.get("profile", "topdon_tc001") != "topdon_tc001" or meta.get("calibrated") is False:
        raise ValueError(f"{meta.get('profile')} recordings hold raw counts, not degrees Celsius")
    times, words = load_words(run_dir, role, start, stop, step)
    return times, words.astype(np.float32) / 64.0 - 273.15
