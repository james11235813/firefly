"""Replay a recorded run into the real Camera recording path at real-time rate (no hardware).

Both cameras are fed at once from a finished run folder: cam_a frames from its video at 30 fps (the
phone/webcam card, 1280x720) and cam_b TOPDON TC001 frames (256x384 carrier, 25 fps) from its raw
archive - old runs (`cam_b_raw.bin`) and new ones (`cam_b_thermal.mkv`) both work. Frames go through
`Camera._publish` exactly like the grab threads do, so the queues, writer threads, ffmpeg pipes,
fallbacks and drop accounting are the production code.

Reports achieved fps, dropped frames, publish latency (how long the "capture thread" was blocked),
CPU use (whole machine, python process, ffmpeg children), output sizes extrapolated to 10 minutes
and a bit-exact check of the thermal archive.

    python tools/bench_recording.py "C:/.../SonicFire Runs/<run>" --seconds 60
    python tools/bench_recording.py <run> --seconds 600 --keep OUTDIR      # full 10 minute test

Source frames are decoded once into memory (--preload-s seconds, looped) so the benchmark's own
decoding does not distort the CPU numbers. The run folder is only read, never written.
"""
from __future__ import annotations

import argparse
import ctypes
import itertools
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sonicfire.core.config import CameraSettings          # noqa: E402
from sonicfire.core.datastore import DataStore            # noqa: E402
from sonicfire.devices import thermal_archive, topdon     # noqa: E402
from sonicfire.devices.camera import Camera, process_frame  # noqa: E402


# --------------------------------------------------------------------------- Windows CPU counters
class _FT(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    @property
    def sec(self):
        return ((self.hi << 32) | self.lo) / 1e7


def machine_cpu():
    """(busy_s, total_s) summed over all logical CPUs since boot."""
    idle, kern, user = _FT(), _FT(), _FT()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
    return kern.sec + user.sec - idle.sec, kern.sec + user.sec


def process_cpu(pid: int) -> float:
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return 0.0
    try:
        c, e, kern, user = _FT(), _FT(), _FT(), _FT()
        k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kern), ctypes.byref(user))
        return kern.sec + user.sec
    finally:
        k.CloseHandle(h)


# --------------------------------------------------------------------------- source frames
def load_cam_a(run: Path, info: dict, n: int, start_s: float, settings) -> list[np.ndarray]:
    from sonicfire.devices.recording import video_files
    cap = cv2.VideoCapture(str(run / video_files(info)[0]))
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(start_s * 30))
    frames = []
    while len(frames) < n:
        ok, fr = cap.read()
        if not ok:
            break
        frames.append(process_frame(fr, settings))
    cap.release()
    return frames


def load_cam_b(run: Path, n: int, start: int):
    """[(carrier_bytes, words)] - carrier has a zero top half; only the thermal half matters."""
    pad = bytes(topdon.THERMAL_OFFSET)
    out = []
    for _, words in itertools.islice(thermal_archive.iter_words(run, "cam_b"), start, start + n):
        out.append((pad + words.astype("<u2").tobytes(), words.copy()))
    return out


# --------------------------------------------------------------------------- replay
def replay(cam: Camera, frames: list, fps: float, seconds: float, t0: float, stats: dict, previews=None):
    period = 1.0 / fps
    lat = []
    counter: list = []
    sent_t: dict = {}
    n = int(seconds * fps)
    start = time.perf_counter()
    for i in range(n):
        due = start + i * period
        delay = due - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        k = i % len(frames)
        t = time.perf_counter() - t0
        a = time.perf_counter()
        if previews is None:
            cam._publish(frames[k], t, counter)
        else:
            cam._publish(previews[k], t, counter, frames[k][0])
        lat.append(time.perf_counter() - a)
        sent_t[f"{t:.6f}"] = k
    stats.update(published=n, wall=time.perf_counter() - start, max_publish_ms=max(lat) * 1000,
                 p99_publish_ms=float(np.percentile(lat, 99)) * 1000, sent=sent_t)


def mb(p: Path) -> float:
    return p.stat().st_size / 1e6 if p.exists() else 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path, help="finished run folder to replay (read only)")
    ap.add_argument("--seconds", type=float, default=60.0, help="replay length (600 = a full test)")
    ap.add_argument("--preload-s", type=float, default=8.0, help="seconds of source frames held in RAM and looped")
    ap.add_argument("--a-start-s", type=float, default=300.0, help="where in cam_a to start reading")
    ap.add_argument("--b-start", type=int, default=8000, help="first cam_b frame")
    ap.add_argument("--quality", default="standard", choices=("standard", "high", "mjpeg"))
    ap.add_argument("--encoder", default="", help="force ffmpeg encoder: libx264 | h264_qsv (default: auto)")
    ap.add_argument("--keep", type=Path, default=None, help="write outputs here and keep them")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.encoder:
        os.environ["SONICFIRE_VIDEO_ENCODER"] = args.encoder
    run = args.run
    session = json.loads((run / "session.json").read_text(encoding="utf-8"))["cameras"]
    ctypes.windll.winmm.timeBeginPeriod(1)

    sa = CameraSettings(device="0:Phone", profile="generic", fps=30, record_quality=args.quality)
    sb = CameraSettings(device="1:USB Camera", profile="topdon_tc001", record_quality=args.quality)
    print(f"preloading {args.preload_s:.0f} s of source frames ...", flush=True)
    a_frames = load_cam_a(run, session["cam_a"], int(args.preload_s * 30), args.a_start_s, sa)
    b_src = load_cam_b(run, int(args.preload_s * 25), args.b_start)
    b_prev = [topdon.TC001Frame(c).preview() for c, _ in b_src]
    print(f"  cam_a {len(a_frames)} frames {a_frames[0].shape}, cam_b {len(b_src)} frames", flush=True)

    from sonicfire.core import ffmpeg_tools
    exe = ffmpeg_tools.ffmpeg_exe()
    print('encoder probe (done at camera connect in the app):', ffmpeg_tools.pick_encoder(exe)[0], flush=True)
    out = args.keep or Path(tempfile.mkdtemp(prefix="sonicfire_bench_"))
    out.mkdir(parents=True, exist_ok=True)
    store = DataStore()
    cam_a = Camera("cam_a", "Camera", store, sa)
    cam_b = Camera("cam_b", "Thermal camera", store, sb)
    events = []
    store.listeners.append(lambda ev: events.append(f"[{ev.kind}] {ev.text}"))
    store.reset(recording=True)
    for cam in (cam_a, cam_b):
        cam.start_recording(out)

    t0 = time.perf_counter()
    stats_a, stats_b = {}, {}
    ta = threading.Thread(target=replay, args=(cam_a, a_frames, 30, args.seconds, t0, stats_a))
    tb = threading.Thread(target=replay, args=(cam_b, b_src, 25, args.seconds, t0, stats_b, b_prev))
    busy0, total0 = machine_cpu()
    cpu0 = time.process_time()
    ta.start()
    tb.start()
    ta.join()
    tb.join()
    wall = time.perf_counter() - t0
    busy1, total1 = machine_cpu()
    # ffmpeg CPU time must be read while the processes still exist (before they are closed)
    pids = [p for cam in (cam_a, cam_b) for sink in (cam._video, cam._archive) if sink for p in sink.pids]
    ffmpeg_cpu = sum(process_cpu(p) for p in pids)
    py_cpu = time.process_time() - cpu0
    t_stop = time.perf_counter()
    info_a, info_b = cam_a.stop_recording(), cam_b.stop_recording()
    flush_s = time.perf_counter() - t_stop
    ncpu = os.cpu_count() or 1
    machine_pct = 100 * (busy1 - busy0) / max(total1 - total0, 1e-9)

    files = {}
    for name in ("cam_a.mp4", "cam_a.avi", "cam_b.mp4", "cam_b.avi", "cam_b_thermal.mkv", "cam_b_thermal.u16",
                 "cam_a_frames.csv", "cam_b_frames.csv", "cam_b_raw_frames.csv", "cam_b_raw.json"):
        if (out / name).exists():
            files[name] = mb(out / name)
    total = sum(files.values())

    # bit-exact thermal check against the source frames that were fed in
    t_arch, words = thermal_archive.load_words(out, "cam_b")
    sent = stats_b["sent"]
    exact = len(t_arch) > 0 and all(np.array_equal(words[i], b_src[sent[f"{t:.6f}"]][1]) for i, t in enumerate(t_arch))
    res = {
        "seconds": round(wall, 1), "cpus": ncpu,
        "cam_a": {"target_fps": 30, "published": stats_a["published"], "recorded": info_a["count"],
                  "dropped": info_a["dropped"], "lost": info_a["lost"], "encoder": info_a["encoder"],
                  "achieved_publish_fps": round(stats_a["published"] / stats_a["wall"], 2),
                  "max_publish_ms": round(stats_a["max_publish_ms"], 2), "p99_publish_ms": round(stats_a["p99_publish_ms"], 2)},
        "cam_b": {"target_fps": 25, "published": stats_b["published"], "recorded": info_b["count"],
                  "dropped": info_b["dropped"], "lost": info_b["lost"], "encoder": info_b["encoder"],
                  "thermal_archived": info_b["raw"]["count"], "thermal_dropped": info_b["raw"]["dropped"],
                  "thermal_format": info_b["raw"]["format"], "thermal_bit_exact": bool(exact),
                  "achieved_publish_fps": round(stats_b["published"] / stats_b["wall"], 2),
                  "max_publish_ms": round(stats_b["max_publish_ms"], 2), "p99_publish_ms": round(stats_b["p99_publish_ms"], 2)},
        "cpu": {"machine_pct": round(machine_pct, 1), "python_cores": round(py_cpu / wall, 2),
                "ffmpeg_cores": round(ffmpeg_cpu / wall, 2),
                "total_pct_of_machine": round(100 * (py_cpu + ffmpeg_cpu) / wall / ncpu, 1)},
        "flush_after_stop_s": round(flush_s, 2),
        "files_mb": {k: round(v, 2) for k, v in files.items()},
        "total_mb": round(total, 1), "per_10min_mb": round(total / wall * 600, 0),
        "per_10min_by_file_mb": {k: round(v / wall * 600) for k, v in files.items() if not k.endswith((".csv", ".json"))},
        "events": events,
    }
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        for k in ("cam_a", "cam_b"):
            r = res[k]
            print(f"{k}: published {r['published']} @ {r['achieved_publish_fps']} fps (target {r['target_fps']}), "
                  f"recorded {r['recorded']}, dropped {r['dropped']}, lost {r['lost']}, encoder {r['encoder']}, "
                  f"publish() max {r['max_publish_ms']} ms / p99 {r['p99_publish_ms']} ms")
        r = res["cam_b"]
        print(f"thermal archive: {r['thermal_format']}, {r['thermal_archived']} frames, dropped {r['thermal_dropped']}, "
              f"bit-exact vs source: {r['thermal_bit_exact']}")
        c = res["cpu"]
        print(f"CPU over {res['seconds']} s: machine {c['machine_pct']}% | python {c['python_cores']} cores | "
              f"ffmpeg {c['ffmpeg_cores']} cores | = {c['total_pct_of_machine']}% of {ncpu} logical CPUs | "
              f"flush at stop {res['flush_after_stop_s']} s")
        for k, v in files.items():
            print(f"  {k:24s} {v:9.2f} MB   -> {v / wall * 600:7.0f} MB / 10 min")
        print(f"  {'TOTAL':24s} {total:9.2f} MB   -> {res['per_10min_mb']:7.0f} MB / 10 min (test folder, without report video)")
        for e in events:
            print("  event", e)
    if args.keep is None:
        shutil.rmtree(out, ignore_errors=True)
    ctypes.windll.winmm.timeEndPeriod(1)


if __name__ == "__main__":
    main()
