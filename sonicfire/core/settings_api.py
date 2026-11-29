"""Read and change SonicFire settings from outside the app (used by tools/sonicfire_mcp.py).

Settings are addressed as ``section.key`` (e.g. ``setup.fo_drop_c``, ``vax.port``,
``cam_b.profile``) or a top-level key (``plot_window_s``). Values are checked against the type of
the default value and, where the app offers a fixed list, against that list.

The open app writes ``app_status.json`` next to ``settings.json`` about once a second. Changes are
refused while a test or report is running; otherwise the open app notices the new
``settings.json`` within about a second and shows the new values (see ui/main_window.py).
"""
from __future__ import annotations

import ast
import json
import os
import time
from dataclasses import asdict, fields, is_dataclass
from pathlib import Path

from .config import AppConfig, config_dir

STATUS_FILE = "app_status.json"
STATUS_MAX_AGE_S = 5.0

# Fixed choices offered by the app's own controls.
def _choices() -> dict[str, list]:
    from .ffmpeg_tools import RECORD_QUALITIES
    from .flameout import METHODS, SOURCES
    from .schedule import DURATION_MODES, MODE_LABELS, VOLUME_LABELS
    from .threshold_search import TEST_TYPES
    cam = {"profile": ["auto", "generic", "topdon_tc001", "hikmicro_mini2_v2"],
           "backend": ["auto", "msmf", "dshow"],
           "thermal_palette": ["inferno", "gray", "turbo"],
           "record_quality": list(RECORD_QUALITIES) + ["mjpeg"],
           "rotate": [0, 90, 180, 270]}
    out = {"setup.mode": list(MODE_LABELS), "setup.volume_mode": list(VOLUME_LABELS),
           "setup.duration_mode": list(DURATION_MODES), "setup.test_type": list(TEST_TYPES),
           "setup.fo_method": list(METHODS), "setup.fo_source": list(SOURCES),
           "setup.waveform": ["sine", "square", "triangle"],
           "mcu.line_ending": ["\\n", "\\r\\n", "\\r"],
           "mcu.baud": [9600, 19200, 38400, 57600, 115200, 230400, 250000, 500000, 1000000]}
    for role in ("cam_a", "cam_b"):
        out.update({f"{role}.{k}": v for k, v in cam.items()})
    return out


# Ranges matching the app's input boxes (values outside would be clamped by the app).
RANGES = {
    "setup.amplitude_pct": (0, 100), "setup.trial": (1, 9999), "setup.step_hz": (0.01, 10000),
    "setup.duration_s": (0.1, 36000), "setup.per_frequency_s": (0.1, 36000),
    "setup.pre_roll_s": (0, 600), "setup.post_roll_s": (0, 600), "setup.video_window_s": (2, 120),
    "setup.distance_mm": (0, 10000),
    "setup.fo_threshold_c": (0, 2000), "setup.fo_drop_c": (1, 2000), "setup.fo_percent": (1, 99),
    "setup.fo_peak_window_s": (1, 600), "setup.fo_hold_s": (0, 30), "setup.fo_stale_s": (0.2, 30),
    "setup.fo_min_flame_c": (0, 2000), "setup.fo_rearm_rise_c": (0, 2000),
    "setup.fo_flicker_c": (0, 50),
    "setup.search_ramp_s": (0.5, 3600), "setup.search_settle_s": (0, 600),
    "setup.search_pause_s": (0, 600),
}
READ_ONLY = {"setup.flame_out_temp_c"}      # legacy field, migrated on load


def settings_path() -> Path:
    return config_dir() / "settings.json"


def flatten(cfg: AppConfig) -> dict:
    out = {}
    for f in fields(cfg):
        val = getattr(cfg, f.name)
        if is_dataclass(val):
            for k, v in asdict(val).items():
                out[f"{f.name}.{k}"] = v
        else:
            out[f.name] = val
    return out


def _comments() -> dict[str, str]:
    """Inline comments from config.py (``name: type = default  # comment``), keyed section.name."""
    src = Path(__file__).with_name("config.py").read_text(encoding="utf-8").splitlines()
    tree = ast.parse("\n".join(src))
    sections = {"TestSetup": "setup", "McuSettings": "mcu", "Sl451Settings": "sl451", "VaxSettings": "vax",
                "CameraSettings": "cam", "AppConfig": ""}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in sections:
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    line = src[st.lineno - 1]
                    if "#" in line:
                        sec = sections[node.name]
                        names = ["cam_a", "cam_b"] if sec == "cam" else [sec]
                        for s in names:
                            out[f"{s}.{st.target.id}" if s else st.target.id] = line.split("#", 1)[1].strip()
    return out


def describe(prefix: str = "") -> list[dict]:
    """Every setting (optionally only keys starting with `prefix`): value, default, type, choices, range, note."""
    cur, default = flatten(AppConfig.load(settings_path())), flatten(AppConfig())
    choices, notes = _choices(), _comments()
    out = []
    for key, val in cur.items():
        if prefix and not key.startswith(prefix):
            continue
        d = {"key": key, "value": val, "default": default.get(key), "type": type(default.get(key)).__name__}
        if key in choices:
            d["choices"] = choices[key]
        if key in RANGES:
            d["range"] = list(RANGES[key])
        if key in notes:
            d["note"] = notes[key]
        if key in READ_ONLY:
            d["read_only"] = True
        out.append(d)
    return out


def coerce(key: str, value, default):
    """Convert `value` to the type of `default`; raise ValueError with a readable message."""
    if key in READ_ONLY:
        raise ValueError(f"{key} is a legacy setting and cannot be changed")
    if isinstance(default, bool):
        if isinstance(value, bool):
            v = value
        elif isinstance(value, (int, float)) and value in (0, 1):
            v = bool(value)
        elif isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1", "false", "no", "off", "0"):
            v = value.strip().lower() in ("true", "yes", "on", "1")
        else:
            raise ValueError(f"{key} needs true or false, got {value!r}")
    elif isinstance(default, int):
        try:
            f = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} needs a whole number, got {value!r}") from None
        if f != int(f):
            raise ValueError(f"{key} needs a whole number, got {value!r}")
        v = int(f)
    elif isinstance(default, float):
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} needs a number, got {value!r}") from None
    elif isinstance(default, list):
        if not isinstance(value, list):
            raise ValueError(f"{key} needs a list")
        v = value
    else:
        v = "" if value is None else str(value)
    choices = _choices().get(key)
    if choices is not None and v not in choices:
        raise ValueError(f"{key} must be one of {choices}, got {v!r}")
    if key in RANGES:
        lo, hi = RANGES[key]
        if not lo <= v <= hi:
            raise ValueError(f"{key} must be between {lo} and {hi}, got {v}")
    return v


def app_status() -> dict:
    """{"running": bool, "busy": bool, ...} from the status file the open app keeps fresh."""
    p = config_dir() / STATUS_FILE
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"running": False, "busy": False}
    age = time.time() - float(st.get("time", 0))
    running = age <= STATUS_MAX_AGE_S
    return {"running": running, "busy": bool(st.get("busy")) and running,
            "state": st.get("state") if running else None, "age_s": round(age, 1)}


def write_app_status(busy: bool, state: str):
    """Called by the open app about once a second."""
    p = config_dir() / STATUS_FILE
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"time": time.time(), "pid": os.getpid(), "busy": busy, "state": state}),
                   encoding="utf-8")
    os.replace(tmp, p)


def save_atomic(cfg: AppConfig, path: Path | None = None):
    path = path or settings_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    os.replace(tmp, path)


def set_values(changes: dict) -> list[dict]:
    """Validate and save `changes` ({"setup.fo_drop_c": 60, ...}). All or nothing.

    Returns [{"key", "old", "new"}]. Raises ValueError for unknown keys, bad values, or when the
    app is busy with a test or report.
    """
    if not changes:
        raise ValueError("No changes given")
    st = app_status()
    if st["busy"]:
        raise ValueError(f"The app is busy ({st.get('state')}): change settings after the test/report ends")
    path = settings_path()
    if path.exists():       # AppConfig.load falls back to defaults on a bad file: never save those over it
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"settings.json could not be read ({e}); nothing was changed") from None
    cfg = AppConfig.load(path)
    cur, default = flatten(cfg), flatten(AppConfig())
    new = {}
    for key, value in changes.items():
        if key not in cur:
            close = [k for k in cur if k.split(".")[-1] == key.split(".")[-1]]
            hint = f" Did you mean {close[0]}?" if close else ""
            raise ValueError(f"Unknown setting {key!r}.{hint}")
        new[key] = coerce(key, value, default[key])
    result = []
    for key, v in new.items():
        sec, _, name = key.rpartition(".")
        target = getattr(cfg, sec) if sec else cfg
        setattr(target, name, v)
        result.append({"key": key, "old": cur[key], "new": v})
    save_atomic(cfg, path)
    return result


def diff(old: dict, new: dict) -> list[str]:
    """Readable "key: old -> new" lines between two flatten() results."""
    return [f"{k}: {old.get(k)!r} -> {new[k]!r}" for k in new if old.get(k) != new[k]]
