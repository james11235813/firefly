"""Executes one test: baseline -> frequency program -> post-roll -> save -> reports."""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import threading
import traceback
from dataclasses import asdict
from pathlib import Path

from .. import APP_VERSION
from .config import AppConfig
from .datastore import DataStore
from .flameout import DetectorSettings, FlameoutDetector, collect_readings
from .schedule import Schedule, build_schedule, parse_frequencies, program_duration
from .session import safe_name, save_session
from .threshold_search import ThresholdSearch


class TestRunner:
    def __init__(self, store: DataStore, tone, mcu, devices: list, cameras: list,
                 igniter=None):
        self.igniter = igniter
        self.store = store
        self.tone = tone
        self.mcu = mcu
        self.devices = devices
        self.cameras = cameras
        self.state = "idle"         # idle | running | saving | reports | done | error
        self.schedule: Schedule | None = None
        self.run_dir: Path | None = None
        self.current_step = None
        self.report_progress = (0.0, "")
        self.report_files: list[Path] = []
        self.error = ""
        self._abort = threading.Event()
        self._skip_reports = False
        self._thread = None
        self.detector: FlameoutDetector | None = None
        self.search: ThresholdSearch | None = None

    @property
    def busy(self) -> bool:
        return self.state in ("running", "saving", "reports")

    def elapsed(self) -> float:
        return self.store.now() if self.state == "running" else 0.0

    def start(self, cfg: AppConfig):
        if self.busy:
            raise RuntimeError("A test is already running")
        s = cfg.setup
        self.detector = FlameoutDetector(DetectorSettings.from_setup(s))
        self.search = None
        if s.test_type == "extinguish_search":
            self.search = ThresholdSearch(
                parse_frequencies(s.freq_spec, s.step_hz), s.amplitude_pct, s.search_ramp_s, self.tone,
                self.store, self.detector, lambda: collect_readings(self.store, self.detector.settings.source),
                pre_roll=s.pre_roll_s, post_roll=s.post_roll_s, auto_continue=s.search_auto_continue,
                settle_s=s.search_settle_s, pause_s=s.search_pause_s,
                peak_mode=s.search_peak_mode, peak_s=s.search_peak_s, auto_confirm=s.search_auto_confirm,
                confirm_s=s.search_confirm_s, igniter=self.igniter, auto_relight=s.search_auto_relight,
                spark_s=s.search_spark_s, relight_tries=s.search_relight_tries,
                relight_wait_s=s.search_relight_wait_s)
            self.schedule = self.search.build_schedule(s.pre_roll_s)
        else:
            duration = program_duration(s.freq_spec, s.step_hz, s.mode, s.duration_mode, s.duration_s,
                                        s.per_frequency_s)
            self.schedule = build_schedule(s.freq_spec, s.step_hz, duration, s.mode, s.pre_roll_s, s.post_roll_s,
                                           s.volume_mode, s.amplitude_pct)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = f"{stamp}_{safe_name(s.test_name)}_{safe_name(s.nozzle)}_T{s.trial}"
        self.run_dir = Path(s.output_dir) / name
        self.run_dir.mkdir(parents=True, exist_ok=True)
        if not self.tone.start(s.audio_device):
            raise RuntimeError(f"Audio output failed: {self.tone.error}")
        self.tone.amplitude = max(0.0, min(1.0, s.amplitude_pct / 100.0))
        self.tone.waveform = s.waveform
        self._abort.clear()
        self._skip_reports = False
        self.error = ""
        self.report_files = []
        self.state = "running"
        self._thread = threading.Thread(target=self._run, args=(cfg,), name="test-runner", daemon=True)
        self._thread.start()

    def abort(self, skip_reports: bool = False):
        self.tone.silence()
        self._skip_reports = skip_reports
        self._abort.set()

    def mark(self, kind: str, text: str = ""):
        if self.state != "running":
            return
        if kind == "flameout" and not text and self.search is not None:
            if self.search.phase == "ramp":
                self.search.respond("manual")     # the search logs it and asks for confirmation
                return
        step = self.schedule.step_at(self.store.now()) if self.schedule else None
        f = self.tone.frequency
        label = text or ("Flame out" if kind == "flameout" else "Marker")
        self.store.add_event(kind, f"{label} @ {f:.1f} Hz" + (f" (step {step.index + 1})" if step else ""))

    # ---------------------------------------------------------------------------------
    def _wait_until(self, t_rel: float) -> bool:
        """Sleep until store time t_rel; logs commanded frequency. False if aborted."""
        while True:
            now = self.store.now()
            if now >= t_rel:
                return True
            if self._abort.wait(min(0.05, t_rel - now)):
                return False
            self._log_signal()
            self._check_flameout()

    def _log_signal(self):
        self.store.add("Frequency", self.tone.frequency, "Hz", "signal", "Generator")
        self.store.add("Volume", self.tone.amplitude * 100 if self.tone.playing else 0.0,
                       "%", "signal", "Generator (commanded amplitude)")

    def _check_flameout(self):
        """Normal programs: optional auto-marking of each flame-out while the tone plays."""
        det = self.detector
        if det is None or not self._cfg.setup.fo_auto_mark:
            return
        now = self.store.now()
        event = det.update(now, collect_readings(self.store, det.settings.source))
        if event == "out" and now >= self.schedule.tone_start:
            lim = f"{det.limit:.0f}" if det.limit is not None else "?"
            self.mark("flameout", f"Auto flame-out ({det.value:.0f} °C, limit {lim} °C)")
        elif event == "flame" and now >= self.schedule.tone_start:
            self.store.add_event("info", "Flame detected again (flame-out detection re-armed)")

    def _run_search(self) -> bool:
        """Variable-length 'Find extinguish volume' run. False if stopped or aborted."""
        search = self.search
        while search.phase != "done":
            if self._abort.is_set():
                search.stop(self.store.now())
                return False
            search.tick(self.store.now())
            self._log_signal()
            self._abort.wait(0.05)
        return not search.stopped

    def _run(self, cfg: AppConfig):
        self._cfg = cfg
        sched = self.schedule
        started = dt.datetime.now()
        cams_info = {}
        aborted = False
        try:
            self.store.reset(recording=True)
            self.tone.silence()
            self.store.add_event("info", f"Recording started -> {self.run_dir}")
            for cam in self.cameras:
                if cam.status == "connected":
                    cam.start_recording(self.run_dir)
            for d in self.devices:
                try:
                    d.on_test_start()
                except Exception as e:  # noqa: BLE001
                    self.store.add_event("warning", f"{d.name} start failed: {e}")
            self.store.add("Frequency", 0.0, "Hz", "signal", "Generator")
            self.store.add("Volume", 0.0, "%", "signal", "Generator (commanded amplitude)")
            self.store.add_event("info", sched.volume_summary())
            if not self._abort.is_set() and self.search is None:   # the search plays its own segments
                self.tone.set_program(sched, self.store.t0)

            if sched.pre_roll > 0:
                self.store.add_event("step", f"Baseline {sched.pre_roll:g} s (no sound)")
            if self.search is not None:
                self.store.add_event("info", self.detector.settings.describe())
            ok = self._wait_until(sched.tone_start) if self.search is None else self._run_search()
            for step in sched.steps if ok and self.search is None else []:
                self.current_step = step
                self.store.add("Frequency", step.f_start, "Hz", "signal", "Generator")
                self.store.add_event("step", f"Step {step.index + 1}/{len(sched.steps)}: {step.label}")
                if not self._wait_until(step.t_end):
                    ok = False
                    break
            self.store.add("Frequency", self.tone.frequency, "Hz", "signal", "Generator")
            self.tone.silence()
            self.current_step = None
            self.store.add("Frequency", 0.0, "Hz", "signal", "Generator")
            self.store.add("Volume", 0.0, "%", "signal", "Generator (commanded amplitude)")
            if ok and self.search is None:
                self.store.add_event("step", "Tone off" + (f" - post-roll {sched.post_roll:g} s" if sched.post_roll else ""))
                ok = self._wait_until(sched.total)
            aborted = not ok
            if aborted:
                self.store.add_event("warning", "Search stopped by operator" if self.search is not None and
                                     not self._abort.is_set() else "Test aborted by operator")
            duration = self.store.now()
            if self.search is not None:     # save what really happened as the session's schedule
                sched = self.schedule = self.search.build_schedule(duration)
            for d in self.devices:
                try:
                    d.on_test_stop()
                except Exception:
                    pass
            self.state = "saving"
            for cam in self.cameras:
                info = cam.stop_recording()
                if info:
                    cams_info[cam.role] = info
            self.store.recording = False
            meta = {
                "app_version": APP_VERSION,
                "started": started.isoformat(timespec="seconds"),
                "aborted": aborted,
                "devices": {d.name: {"port": d.port, "status": d.status} for d in self.devices},
                "audio_device": cfg.setup.audio_device,
                  "measurement_notes": {d.name: d.measurement_notes for d in self.devices
                                        if hasattr(d, "measurement_notes")},
            }
            if self.search is not None:
                meta["test_type"] = "extinguish_search"
                meta["flameout_detection"] = self.detector.settings.describe()
                meta["thresholds"] = [r.to_dict() for r in self.search.results]
            save_session(self.run_dir, meta, asdict(cfg.setup), sched, self.store.export(), cams_info, duration)
            if self.search is not None:
                from ..reports.thresholds import write_thresholds_csv
                write_thresholds_csv(self.run_dir, meta["thresholds"], asdict(cfg.setup))
            self.store.add_event("info", "Session data saved")

            if not self._skip_reports:
                self.state = "reports"
                self.report_files = generate_reports(self.run_dir, self._progress)
            self.state = "done"
        except Exception as e:  # noqa: BLE001
            self.tone.silence()
            self.error = f"{e}"
            traceback.print_exc()
            self.store.add_event("warning", f"Run failed: {e}")
            for cam in self.cameras:
                cam.stop_recording()
            self.store.recording = False
            self.state = "error"

    def _progress(self, frac: float, text: str):
        self.report_progress = (frac, text)


def generate_reports(run_dir: Path, progress) -> list[Path]:
    """Build reports in a child process (keeps the UI and capture threads responsive).

    Report options are read from the run's session.json. Falls back to in-process.
    """
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--reports", str(run_dir), "--machine"]
    else:
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
            exe = exe.with_name("python.exe")   # needs real stdout for progress lines
        cmd = [str(exe), "-m", "sonicfire", "--reports", str(run_dir), "--machine"]
    try:
        # UTF-8 both ways: run folders can contain Polish letters (ę, ś, ...) that cp1252 cannot encode
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", env=env,
                                cwd=str(Path(__file__).resolve().parents[2]),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        from ..reports import generate_all
        return generate_all(run_dir, None, progress)
    files, tail = [], []
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("PROGRESS "):
            _, frac, text = line.split(" ", 2)
            progress(float(frac), text)
        elif line.startswith("FILE "):
            files.append(Path(line[5:]))
        elif line:
            tail = (tail + [line])[-15:]
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("Report generation failed:\n" + "\n".join(tail))
    return files
