"""Move auto flame-out markers back to the moment the temperature started to fall.

The live detector fires only once the temperature is far below its peak (e.g. 80 degC below for
0.5 s), so it is typically ~1-2 s late - several % of volume on a 0 -> 100 % / 30 s ramp. After the
flame dies, the IR / thermocouple reading becomes a smooth, steadily falling cooling curve; the
flame-out moment is the start of that curve.

For each auto-detected flame-out of a "Find extinguish volume" run this tool walks back from the
detection through the steadily falling readings, takes the start of that fall as the flame-out,
and recomputes the volume at that moment from the ramp. Only the result and the marker move; the
sound that was actually played (the ramp went on until the detection) is not changed.

    .venv\\Scripts\\python.exe tools\\refine_flameouts.py "<run folder>"            # show the corrections
    .venv\\Scripts\\python.exe tools\\refine_flameouts.py "<run folder>" --apply    # save them

--apply keeps the original session.json in "_before_flameout_fix/". Regenerate the reports
afterwards (File > Regenerate reports for a run...) to update thresholds.csv, Excel, PDF, video.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sonicfire.core.flameout_onset import MIN_FALL_C, TOL_C, find_onset  # noqa: E402
from sonicfire.core.session import load_session  # noqa: E402

BACKUP = "_before_flameout_fix"
MIN_TRUST_VOL_PCT = 10.0   # a "fall" that starts below this volume is not a flame-out caused by the sound


def hottest(s):
    """(t, v): the hottest temperature-group reading over time (what the detector watches)."""
    chans = [c for c in s.group("temperature") if len(c.t)]
    if not chans:
        raise SystemExit("No temperature channels in this run")
    base = max(chans, key=lambda c: len(c.t))
    t = base.t
    v = np.max([np.interp(t, c.t, c.v, left=np.nan, right=np.nan) for c in chans], axis=0)
    ok = np.isfinite(v)
    return t[ok], v[ok]


def onset(t, v, t_det, t_from):
    """Start of the steady fall that ends at the detection time t_det (None if there is none).

    The rules live in sonicfire/core/flameout_onset.py, shared with the app's live detector.
    """
    return find_onset(t, v, t_det, t_from, MIN_FALL_C)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--redo", action="store_true",
                    help="start again from the original session.json saved in _before_flameout_fix/")
    a = ap.parse_args()
    run = a.run
    if a.redo:
        orig = run / BACKUP / "session.json"
        if not orig.exists():
            raise SystemExit("No _before_flameout_fix/session.json to start again from")
        if a.apply:
            shutil.copy2(orig, run / "session.json")
        else:            # preview from the original without touching the run
            import tempfile
            tmp = Path(tempfile.mkdtemp())
            for p in run.iterdir():
                if p.is_file() and p.name != "session.json":
                    try:
                        (tmp / p.name).hardlink_to(p)
                    except OSError:
                        shutil.copy2(p, tmp / p.name)
            shutil.copy2(orig, tmp / "session.json")
            run = tmp
    s = load_session(run)
    raw = json.loads((run / "session.json").read_text(encoding="utf-8"))
    results = raw["meta"].get("thresholds")
    if not results:
        raise SystemExit("Not a 'Find extinguish volume' run (no thresholds in session.json)")
    if any(r.get("detected_by") == "auto (moved to start of temperature fall)" for r in results):
        raise SystemExit("This run was already corrected (original values are in _before_flameout_fix/)")
    steps = raw["schedule"]["steps"]
    rate = raw["schedule"]["peak_amplitude_pct"] / raw["schedule"]["ramp_s"]      # % per second
    t, v = hottest(s)

    print(f"{'Hz':>5} {'detected':>9} {'vol':>6}  ->  {'fell at':>8} {'vol':>6}  {'earlier':>7}  temp at fall -> detection")
    changes = []
    for r in results:
        if not r.get("extinguished") or r.get("detected_by") != "auto" or r.get("t_s") is None:
            continue
        t_det = r["t_s"]
        seg = min(steps, key=lambda st: abs(st["t_end"] - t_det))        # the ramp that was cut at the detection
        if abs(seg["t_end"] - t_det) > 0.5:
            print(f"{r['frequency_hz']:5g}  no matching ramp - left as is")
            continue
        i = onset(t, v, t_det, seg["t_start"])
        if i is None:
            print(f"{r['frequency_hz']:5g}  no clear fall before the detection - left as is")
            continue
        t_on = float(t[i])
        vol = min(raw["schedule"]["peak_amplitude_pct"], (seg["v_start"] or 0.0) + rate * (t_on - seg["t_start"]))
        if vol < MIN_TRUST_VOL_PCT:
            print(f"{r['frequency_hz']:5g}  fall starts at {vol:.1f} % (almost no sound yet) - not a flame-out "
                  f"from the sound; kept the auto value, check by hand")
            continue
        j = int(np.searchsorted(t, t_det, side="right")) - 1
        print(f"{r['frequency_hz']:5g} {t_det:9.2f} {r['volume_pct']:6.1f}  ->  {t_on:8.2f} {vol:6.1f}  "
              f"{t_det - t_on:6.2f}s  {v[i]:5.0f} -> {v[j]:4.0f} degC")
        changes.append((r, t_det, t_on, vol))

    if not a.apply:
        print("\nNothing saved. Run again with --apply to save these corrections.")
        return
    bdir = run / BACKUP
    bdir.mkdir(exist_ok=True)
    for name in ("session.json", "events.csv", "thresholds.csv"):
        if (run / name).exists() and not (bdir / name).exists():
            shutil.copy2(run / name, bdir / name)
    events = raw["events"]
    for r, t_det, t_on, vol in changes:
        f = r["frequency_hz"]
        old_vol = r["volume_pct"]
        r.update({"detected_t_s": t_det, "detected_volume_pct": old_vol, "t_s": round(t_on, 3),
                  "volume_pct": round(vol, 2), "detected_by": "auto (moved to start of temperature fall)"})
        confirm = None          # the operator's confirmation that belongs to THIS flame-out (frequencies can repeat)
        for e in events:
            if e["kind"] == "flameout" and abs(e["t"] - t_det) < 0.01:
                e["t"] = t_on
                e["text"] = (f"Flame out @ {f:g} Hz, {vol:.1f} % volume (temperature started falling; "
                             f"auto-detected {t_det - t_on:.1f} s later at {old_vol:.1f} %)")
            elif (e["kind"] == "info" and e["t"] >= t_det - 0.01 and confirm is None
                  and re.match(rf"Confirmed: {f:g} Hz needed", e["text"])):
                confirm = e
        if confirm is not None:
            confirm["text"] = f"Confirmed: {f:g} Hz needed {vol:.0f} % volume (corrected from {old_vol:.0f} %)"
    events.sort(key=lambda e: e["t"])
    raw["meta"]["flameout_correction"] = (
        "Flame-out times moved back to the start of the steady temperature fall "
        f"(tools/refine_flameouts.py, noise tolerance {TOL_C:g} degC, minimum fall {MIN_FALL_C:g} degC)")
    (run / "session.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {len(changes)} corrections. Originals: {bdir}")
    print("Now regenerate the reports for this run to update thresholds.csv, Excel, PDF and video.")


if __name__ == "__main__":
    main()
