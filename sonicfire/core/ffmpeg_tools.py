"""Shared ffmpeg helpers: locate the bundled binary, probe hardware H.264 encoders, recording presets.

Used by the report video renderer (`sonicfire.reports.video_report`) and by the real-time camera
recorder (`sonicfire.devices.recording`).
"""
from __future__ import annotations

import os
import re
import subprocess
import threading

# Probe clip size used for the report video (1920x1080); kept so pick_encoder behaves as before.
_PROBE_W, _PROBE_H = 1920, 1080

CPU_ENCODER = ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"])
# GPU encoders, tried in order; the first that encodes a probe clip is used.
HW_ENCODERS = [
    ("h264_qsv", ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "23", "-pix_fmt", "nv12"]),
    ("h264_qsv", ["-c:v", "h264_qsv", "-preset", "veryfast", "-b:v", "10M", "-pix_fmt", "nv12"]),
    ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p"]),
    ("h264_amf", ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", "22", "-qp_p", "24",
                  "-pix_fmt", "yuv420p"]),
]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_encoder_cache: dict = {}
_probe_lock = threading.Lock()


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def pick_encoder(exe: str):
    """(name, ffmpeg args) of a GPU H.264 encoder that works on this PC, else libx264.

    Set SONICFIRE_VIDEO_ENCODER=libx264 (or h264_qsv / h264_nvenc / h264_amf) to force one.
    """
    forced = os.environ.get("SONICFIRE_VIDEO_ENCODER", "").strip()
    if forced:
        return next((e for e in [*HW_ENCODERS, CPU_ENCODER] if e[0] == forced), CPU_ENCODER)
    with _probe_lock:
        if exe not in _encoder_cache:
            _encoder_cache[exe] = CPU_ENCODER
            for name, args in HW_ENCODERS:
                cmd = [exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                       f"color=c=black:s={_PROBE_W}x{_PROBE_H}:r=30",
                       "-frames:v", "5", *args, "-f", "null", "-"]
                try:
                    if subprocess.run(cmd, capture_output=True, timeout=30, creationflags=NO_WINDOW).returncode == 0:
                        _encoder_cache[exe] = (name, args)
                        break
                except (OSError, subprocess.SubprocessError):
                    continue
        return _encoder_cache[exe]


def force_cpu_encoder(exe: str):
    """Remember that the GPU encoder failed on real data: use libx264 from now on."""
    _encoder_cache[exe] = CPU_ENCODER


# --- real-time recording presets ---------------------------------------------------------------
# Quality "standard" measured on 1280x720 30 fps phone-webcam footage from a real run:
#   h264_qsv ICQ 26      ~ 7 MB / 30 s  (~140 MB / 10 min), PSNR ~41 dB, > 5x real time on UHD 620
#   libx264 superfast 28 ~ 4 MB / 30 s  (~ 85 MB / 10 min), PSNR ~38 dB, ~3.5x real time on 8 threads
# "high" trades roughly 1.6x the size for visibly cleaner flame edges.
RECORD_QUALITIES = ("standard", "high")
_GQ = {"standard": "26", "high": "21"}
_CRF = {"standard": "28", "high": "23"}
_SMALL_FRAME_PIXELS = 160_000       # thermal previews (256x192): CPU encoder is trivially cheap


def record_args(name: str, quality: str = "standard") -> list[str]:
    """ffmpeg encoder arguments for real-time recording with encoder `name`."""
    q = quality if quality in RECORD_QUALITIES else "standard"
    if name == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", _GQ[q], "-g", "60", "-pix_fmt", "nv12"]
    if name == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", _GQ[q], "-b:v", "0", "-g", "60",
                "-pix_fmt", "yuv420p"]
    if name == "h264_amf":
        qp = int(_GQ[q])
        return ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", str(qp - 1), "-qp_p", str(qp),
                "-g", "60", "-pix_fmt", "yuv420p"]
    preset = "superfast" if q == "standard" else "veryfast"
    return ["-c:v", "libx264", "-preset", preset, "-crf", _CRF[q], "-g", "60", "-pix_fmt", "yuv420p"]


def record_encoders(exe: str, quality: str = "standard", frame_pixels: int = 1280 * 720):
    """Ordered [(name, args)] of H.264 encoders to try for recording: the GPU one first, libx264 last."""
    if frame_pixels < _SMALL_FRAME_PIXELS:      # thermal preview: tiny, keep it crisp, no GPU session needed
        return [("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "60",
                             "-pix_fmt", "yuv420p"])]
    out = []
    name = pick_encoder(exe)[0]
    if name != "libx264":
        out.append((name, record_args(name, quality)))
    out.append(("libx264", record_args("libx264", quality)))
    return out


def warm_up():
    """Probe encoders in the background so starting a recording never waits for the probe."""
    exe = ffmpeg_exe()
    if exe:
        threading.Thread(target=pick_encoder, args=(exe,), daemon=True, name="ffmpeg-probe").start()


_FRAME_RE = re.compile(r"frame=\s*(\d+)")


def count_frames(path, exe: str | None = None, timeout: float = 600.0, decode: bool = True) -> int:
    """Number of video frames ffmpeg can decode from `path` (0 if unreadable).

    decode=False counts the stored frames without decoding them (seconds instead of a minute for a
    long 1080p video) - enough to check that a file was written/joined completely.
    """
    exe = exe or ffmpeg_exe()
    if not exe:
        return 0
    copy = [] if decode else ["-c", "copy"]
    try:
        r = subprocess.run([exe, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v:0", *copy, "-f", "null", "-"],
                           capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return 0
    found = _FRAME_RE.findall(r.stderr.decode(errors="replace"))
    return int(found[-1]) if found else 0
