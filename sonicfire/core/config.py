"""Persistent application / test configuration."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

SIM = "SIMULATED"


def config_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    p = Path(base) / "SonicFire"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class TestSetup:
    test_name: str = "Test"
    nozzle: str = "No nozzle"
    trial: int = 1
    distance_mm: float = 100.0
    fuel: str = ""
    notes: str = ""
    freq_spec: str = "20-30"
    step_hz: float = 1.0
    mode: str = "stepped"
    duration_s: float = 20.0          # total sound time ("total" duration mode)
    duration_mode: str = "total"      # total | per_frequency
    per_frequency_s: float = 2.0      # stepped: s per frequency; sweeps: s per Hz swept
    pre_roll_s: float = 3.0
    post_roll_s: float = 5.0
    amplitude_pct: float = 80.0
    volume_mode: str = "constant"
    waveform: str = "sine"
    audio_device: str = ""
    output_dir: str = str(Path.home() / "Documents" / "SonicFire Runs")
    report_csv: bool = True
    report_xlsx: bool = True
    report_pdf: bool = True
    report_video: bool = True
    video_window_s: float = 10.0
    video_fps: int = 30
    flame_out_temp_c: float = 0.0   # legacy (<= 0.1.x): migrated to fo_* on load, no longer used
    # --- flame-out detection (see core/flameout.py) ---
    fo_auto_mark: bool = False        # mark "Auto flame-out" events during normal programs
    fo_source: str = "both"           # both | thermocouples | thermal
    fo_method: str = "drop"           # absolute | drop | percent
    fo_threshold_c: float = 150.0     # absolute: out below this
    fo_drop_c: float = 80.0           # drop: out when this far below the recent peak
    fo_percent: float = 60.0          # percent: out below this % of the recent peak
    fo_peak_window_s: float = 10.0    # how far back "recent peak" looks
    fo_hold_s: float = 0.5            # condition must last this long (debounce)
    fo_stale_s: float = 1.5           # readings older than this are ignored
    fo_min_flame_c: float = 80.0      # flame counts as burning (armed) only above this
    fo_rearm_rise_c: float = 30.0     # relight: rise above the lowest reading since flame-out
    fo_flicker_c: float = 1.0         # climbing back this much during the hold = still burning (0 = off)
    # --- test type ---
    test_type: str = "program"        # program | extinguish_search
    search_ramp_s: float = 30.0       # extinguish search: 0 -> peak ramp time per frequency
    search_auto_continue: bool = False  # continue automatically once the flame is seen again
    search_settle_s: float = 5.0      # ... after it has burned this long
    search_pause_s: float = 10.0      # silent wait before each next frequency (flame settles)
    # --- automatic runs (docs/superpowers/specs/2026-11-28-auto-flameout-igniter-design.md) ---
    search_peak_mode: str = "hold"    # at the peak, flame still burning: hold | watch | off
    search_peak_s: float = 5.0        # ... hold the peak volume / keep watching (sound off) this long
                                      # (replay of T20-T53: detection comes 2 s after the fall starts,
                                      # 4 s for 90 % of flame-outs, 7 s at worst on weak flames)
    search_auto_confirm: bool = False  # confirm a flame-out (or call a false alarm) without the operator
    search_confirm_s: float = 2.0     # ... after watching this long once the sound was cut
    search_auto_relight: bool = False  # relight with the Igniter device after a confirmed flame-out
    search_spark_s: float = 3.0       # igniter on-time per try
    search_relight_tries: int = 3     # tries before the run is stopped
    search_relight_wait_s: float = 2.0  # wait after the flame-out before the first try


def migrate_setup(setup: TestSetup, saved: dict):
    """Old configs had one 'Auto flame-out' threshold; map it onto the new detection settings."""
    old = saved.get("flame_out_temp_c") or 0
    if "fo_method" not in saved and old > 0:
        setup.fo_auto_mark = True
        setup.fo_method = "absolute"
        setup.fo_threshold_c = float(old)
        setup.fo_min_flame_c = min(setup.fo_min_flame_c, float(old))


@dataclass
class McuSettings:
    port: str = ""
    baud: int = 115200
    start_cmd: str = "startmeasurement"
    stop_cmd: str = "stopmeasurement"
    line_ending: str = "\\n"


@dataclass
class IgniterSettings:
    port: str = ""
    baud: int = 115200


@dataclass
class Sl451Settings:
    port: str = ""


@dataclass
class VaxSettings:
    port: str = ""


@dataclass
class CameraSettings:
    device: str = ""        # "index:name" or SIMULATED
    profile: str = "auto"    # auto | generic | topdon_tc001 | hikmicro_mini2_v2
    backend: str = "auto"    # auto | msmf | dshow
    thermal_palette: str = "inferno"
    width: int = 1280
    height: int = 720
    fps: int = 30
    rotate: int = 0
    false_color: bool = False
    crop_top_half: bool = False
    record_quality: str = "standard"   # standard | high (H.264, real time) | mjpeg (legacy AVI, much larger)


@dataclass
class AppConfig:
    setup: TestSetup = field(default_factory=TestSetup)
    mcu: McuSettings = field(default_factory=McuSettings)
    igniter: IgniterSettings = field(default_factory=IgniterSettings)
    sl451: Sl451Settings = field(default_factory=Sl451Settings)
    vax: VaxSettings = field(default_factory=VaxSettings)
    cam_a: CameraSettings = field(default_factory=CameraSettings)
    cam_b: CameraSettings = field(default_factory=lambda: CameraSettings(false_color=False))
    plot_window_s: float = 20.0
    nozzle_history: list = field(default_factory=list)

    def save(self, path: Path | None = None):
        path = path or config_dir() / "settings.json"
        tmp = path.with_suffix(".tmp")      # write + rename: readers never see a half-written file
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        path = path or config_dir() / "settings.json"
        cfg = cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return cfg
        for f in fields(cls):
            val = data.get(f.name)
            if val is None:
                continue
            cur = getattr(cfg, f.name)
            if hasattr(cur, "__dataclass_fields__") and isinstance(val, dict):
                for k, v in val.items():
                    if k in cur.__dataclass_fields__:
                        setattr(cur, k, v)
                if f.name == "setup":
                    migrate_setup(cur, val)
            else:
                setattr(cfg, f.name, val)
        return cfg
