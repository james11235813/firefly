"""Compress an old SonicFire run with the same codecs the recorder now uses in real time.

    .venv\\Scripts\\python.exe tools\\compress_run.py "<run folder>" [more folders...]
    .venv\\Scripts\\python.exe tools\\compress_run.py --delete-originals "<run folder>"

Step 1 (default) - nothing is deleted:
  * cam_b_raw.bin (full TC001 carrier frames) -> cam_b_thermal.mkv, FFV1 lossless, thermal half only.
    Every frame is decoded back and compared bit for bit with the original before anything switches.
  * cam_a.avi / cam_b.avi (MJPG) -> cam_a.mp4 / cam_b.mp4, H.264 like the live recorder
    (GPU encoder when available), every frame kept so <role>_frames.csv stays valid.
  * session.json, cam_b_raw.json and cam_b_raw_frames.csv are switched to the new files.
    The previous versions are saved in "_before_compression/" so the switch can be undone.
Step 2 (--delete-originals): after a successful step 1, deletes the .bin/.avi originals.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sonicfire.core import ffmpeg_tools as ft  # noqa: E402
from sonicfire.devices import thermal_archive as ta  # noqa: E402

BACKUP = "_before_compression"
DONE = "compression.json"


def mb(p: Path) -> float:
    return p.stat().st_size / 1e6


def thermal_frames(run: Path, meta: dict, rows: list[dict]):
    yield from ta._legacy_words(run, meta, rows)


def compress_thermal(run: Path, exe: str, role="cam_b") -> dict | None:
    meta = ta._metadata(run, role)
    if meta.get("format", ta.FORMAT_LEGACY) != ta.FORMAT_LEGACY or not meta.get("raw_file", "").endswith(".bin"):
        print(f"  {role}: thermal data already compressed")
        return None
    if meta.get("profile") != "topdon_tc001":
        print(f"  {role}: {meta.get('profile')} raw data is not a TC001 carrier - skipped")
        return None
    rows = ta._read_index(run, meta, role)
    out = run / f"{role}_thermal.mkv"
    fps = float(meta.get("requested_fps", 25))
    cmd = [exe, "-y", "-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "gray16le",
           "-s", f"{ta.COLS}x{ta.ROWS}", "-framerate", f"{fps:g}", "-i", "-", *ta.FFV1_ARGS, str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=ft.NO_WINDOW)
    n = 0
    for w in thermal_frames(run, meta, rows):
        proc.stdin.write(np.ascontiguousarray(w).tobytes())
        n += 1
        if n % 2000 == 0:
            print(f"  {role}: encoded {n}/{len(rows)} thermal frames", flush=True)
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg FFV1 failed: {proc.stderr.read().decode(errors='replace')[-400:]}")
    if n != len(rows):
        raise RuntimeError(f"{role}: only {n} of {len(rows)} indexed frames could be read from the .bin")

    # bit-exact check of every frame
    checked = 0
    for a, b in zip(thermal_frames(run, meta, rows), ta._ffmpeg_words(out)):
        if not np.array_equal(a, b):
            raise RuntimeError(f"{role}: frame {checked} differs after compression - originals kept")
        checked += 1
    if checked != n:
        raise RuntimeError(f"{role}: decoded {checked} of {n} frames - originals kept")
    print(f"  {role}: {n} thermal frames verified bit-exact")

    new = {k: v for k, v in meta.items() if k != "thermal_byte_offset"}
    new.update({
        "raw_file": out.name, "raw_index": f"{role}_raw_frames.csv", "format": ta.FORMAT_FFV1,
        "segments": [{"file": out.name, "format": ta.FORMAT_FFV1, "count": n}], "count": n,
        "carrier_height": meta.get("height", 384), "height": ta.ROWS, "image_height": ta.ROWS,
        "bytes_per_frame": ta.THERMAL_BYTES, "lossless": True,
        "layout": "thermal half only: 192x256 little-endian uint16 per frame, 1/64 K. The camera's own "
                  "8-bit AGC image (top 192 rows of the carrier frame) carries no temperature and is not stored",
        "converted_from": meta["raw_file"]})
    index_rows = [[r.get("frame", ""), r["t_s"], r.get("received_utc", ""), i] for i, r in enumerate(rows)]
    return {"meta": new, "index": index_rows, "file": out, "original": run / meta["raw_file"]}


def compress_video(run: Path, exe: str, role: str, info: dict, quality: str) -> dict | None:
    src = run / info["file"]
    if src.suffix.lower() != ".avi" or not src.exists():
        print(f"  {role}: video already compressed")
        return None
    cap = cv2.VideoCapture(str(src))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    out = src.with_suffix(".mp4")
    expected = int(info.get("count") or ft.count_frames(src, exe))
    last_err = ""
    for name, args in ft.record_encoders(exe, quality, w * h):
        cmd = [exe, "-y", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0", "-an",
               "-fps_mode", "passthrough", *args, "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, capture_output=True, creationflags=ft.NO_WINDOW)
        got = ft.count_frames(out, exe) if r.returncode == 0 else 0
        if r.returncode == 0 and got == expected:
            print(f"  {role}: {got} frames -> {out.name} ({name})")
            return {"file": out, "original": src, "codec": "h264", "encoder": name}
        last_err = r.stderr.decode(errors="replace")[-300:] or f"{got} of {expected} frames"
        print(f"  {role}: {name} failed ({last_err.strip()}), trying next encoder")
    out.unlink(missing_ok=True)
    raise RuntimeError(f"{role}: could not compress video: {last_err}")


def backup(run: Path, names):
    bdir = run / BACKUP
    bdir.mkdir(exist_ok=True)
    for n in names:
        p = run / n
        if p.exists() and not (bdir / n).exists():
            shutil.copy2(p, bdir / n)


def compress(run: Path, quality: str):
    exe = ft.ffmpeg_exe()
    if not exe:
        raise SystemExit("ffmpeg (imageio-ffmpeg) is not installed in this environment")
    sess_path = run / "session.json"
    session = json.loads(sess_path.read_text(encoding="utf-8"))
    cams = session.get("meta", {}).get("cameras") or session.get("cameras") or {}
    before = sum(p.stat().st_size for p in run.iterdir() if p.is_file())
    print(f"{run.name}  ({before / 1e6:,.0f} MB)")

    thermal = compress_thermal(run, exe) if "raw" in cams.get("cam_b", {}) else None
    videos = {role: v for role, info in cams.items()
              if (v := compress_video(run, exe, role, info, quality)) is not None}
    if thermal is None and not videos:
        print("  nothing to do")
        return

    # switch metadata (old versions kept in _before_compression/)
    backup(run, ["session.json", "cam_b_raw.json", "cam_b_raw_frames.csv"])
    originals = []
    for role, v in videos.items():
        cams[role].update({"file": v["file"].name, "codec": v["codec"], "encoder": v["encoder"],
                           "quality": quality, "converted_from": v["original"].name})
        originals.append(v["original"].name)
    if thermal:
        cams["cam_b"]["raw"] = thermal["meta"]
        (run / "cam_b_raw.json").write_text(json.dumps(thermal["meta"], indent=2), encoding="utf-8")
        with (run / "cam_b_raw_frames.csv").open("w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(ta.INDEX_HEADER)
            wr.writerows(thermal["index"])
        originals.append(thermal["original"].name)
    sess_path.write_text(json.dumps(session, indent=1, ensure_ascii=False), encoding="utf-8")
    prev = json.loads((run / DONE).read_text(encoding="utf-8")) if (run / DONE).exists() else {}
    prev.setdefault("originals", [])
    prev["originals"] = sorted(set(prev["originals"]) | set(originals))
    (run / DONE).write_text(json.dumps(prev, indent=2), encoding="utf-8")

    # final check through the app's own reader
    t, c = ta.load_celsius(run, "cam_b", stop=3) if thermal else (None, None)
    if thermal:
        print(f"  readback OK: {c.shape}, {c.min():.1f}..{c.max():.1f} degC")
    kept = sum(mb(run / n) for n in prev["originals"] if (run / n).exists())
    after = sum(p.stat().st_size for p in run.iterdir() if p.is_file()) - kept * 1e6
    print(f"  without the originals the folder is {after / 1e6:,.0f} MB "
          f"(originals still kept: {kept:,.0f} MB, delete with --delete-originals)")


def delete_originals(run: Path):
    done = run / DONE
    if not done.exists():
        raise SystemExit(f"{run.name}: not compressed yet - run without --delete-originals first")
    for n in json.loads(done.read_text(encoding="utf-8"))["originals"]:
        p = run / n
        if p.exists():
            print(f"  deleting {n} ({mb(p):,.0f} MB)")
            p.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--quality", choices=ft.RECORD_QUALITIES, default="standard")
    ap.add_argument("--delete-originals", action="store_true")
    a = ap.parse_args()
    for run in a.runs:
        if a.delete_originals:
            delete_originals(run)
        else:
            compress(run, a.quality)


if __name__ == "__main__":
    main()
