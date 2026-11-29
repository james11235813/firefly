"""The "Find extinguish volume" test: per frequency, ramp the volume up until the flame goes out.

The search is a small state machine driven by ``tick(now)`` (the runner thread calls it every
~50 ms). The operator answers prompts through ``respond()`` from the UI thread. It never touches
Qt or audio hardware directly: it gets a tone generator (``set_program`` / ``silence``), a data
store (``add_event``), a flame-out detector and a function returning the latest temperature
readings - all of which can be fakes in tests.

Phases::

    baseline -> ramp -> (flame-out) confirm -> Yes -> relight -> pause -> ramp (next frequency) ...
                     |                         No  -> ramp (continues from the same volume)
                     |                         Stop -> done
                     -> (peak reached, still burning) -> pause -> ramp (next frequency)
    after the last frequency: post (silent post-roll) -> done

The pause is a silent flame-settling wait before the next frequency; the operator can skip it.
Auto-continue after a relight skips it (the settle time already gave the flame time to burn).

Every stretch of sound is kept as a Step with its real start/end time and the volume actually
commanded at both ends, so the saved session can be re-rendered like any fixed program.
"""
from __future__ import annotations

import threading
from dataclasses import asdict, dataclass

from .flameout import FLAME, FlameoutDetector
from .schedule import SEARCH_VOLUME, Schedule, Step

SEARCH_LABEL = "Find extinguish volume"
MIN_TRUST_VOL_PCT = 10.0    # a temperature fall that starts below this volume is not trusted as the onset
AUTO_ONSET = "auto (start of temperature fall)"
REFINE_AFTER_S = 2.0        # seconds after an automatic cut when the flame-out onset is looked for again,
                            # using the fall that continued after the cut
TEST_TYPES = {
    "program": "Fixed program",
    "extinguish_search": SEARCH_LABEL,
}


@dataclass
class ThresholdResult:
    frequency_hz: float
    volume_pct: float | None    # commanded volume when the flame went out; None = not extinguished
    t_s: float                  # when the flame went out (start of the temperature fall), or the peak
    extinguished: bool
    confirmed: bool             # operator answered "Yes, it went out"
    peak_pct: float
    false_alarms: int = 0
    detected_by: str = "auto"   # auto | auto (start of temperature fall) | manual (FLAME OUT key) | ramp end
    detected_t_s: float | None = None          # when the detector decided (sound stopped here)
    detected_volume_pct: float | None = None   # volume at that moment
    phase: str = "ramp"         # when the sound was playing at the detection: ramp | hold | after_cut

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def result_text(self) -> str:
        if self.extinguished:
            return "extinguished" if self.confirmed else "extinguished (unconfirmed)"
        return f"not extinguished (≤ {self.peak_pct:g} %)"


class ThresholdSearch:
    def __init__(self, frequencies, peak_pct: float, ramp_s: float, tone, store,
                 detector: FlameoutDetector, readings, *, pre_roll: float = 0.0, post_roll: float = 0.0,
                 auto_continue: bool = False, settle_s: float = 5.0, pause_s: float = 0.0, epoch=None,
                 peak_mode: str = "off", peak_s: float = 3.0, auto_confirm: bool = False,
                 confirm_s: float = 2.0, igniter=None, auto_relight: bool = False, spark_s: float = 3.0,
                 relight_tries: int = 3, relight_wait_s: float = 2.0):
        if not frequencies:
            raise ValueError("No frequencies")
        if peak_pct <= 0 or ramp_s <= 0:
            raise ValueError("Peak volume and ramp time must be > 0")
        self.frequencies = list(frequencies)
        self.peak = float(peak_pct)
        self.ramp_s = float(ramp_s)
        self.rate = self.peak / self.ramp_s          # % per second
        self.tone = tone
        self.store = store
        self.detector = detector
        self.readings = readings
        self.pre_roll = float(pre_roll)
        self.post_roll = float(post_roll)
        self.auto_continue = auto_continue
        self.settle_s = float(settle_s)
        self.pause_s = float(pause_s)
        self.epoch = epoch or (lambda: store.t0)
        self.peak_mode = peak_mode if peak_mode in ("off", "hold", "watch") else "off"
        self.peak_s = float(peak_s)
        self.auto_confirm = bool(auto_confirm)
        self.confirm_s = float(confirm_s)
        self.igniter = igniter
        self.auto_relight = bool(auto_relight)
        self.spark_s = float(spark_s)
        self.relight_tries = max(1, int(relight_tries))
        self.relight_wait_s = float(relight_wait_s)
        self._hold_end: float | None = None     # hold mode: the peak is being held until then
        self._ramp: Step | None = None          # hold mode: the closed ramp Step
        self._watch: dict | None = None         # watch mode: {"seg": closed Step, "until": t}
        self._rl: dict | None = None            # automatic relight progress
        self.steps: list[Step] = []
        self.results: list[ThresholdResult] = []
        self.phase = "baseline"     # baseline | ramp | confirm | relight | pause | post | done
        self.index = 0              # current frequency index
        self.prompt: dict | None = None
        self.prompt_id = 0          # increments with every new prompt (UI change token)
        self.stopped = False
        self._lock = threading.Lock()
        self._commands: list[str] = []
        self._seg: Step | None = None   # sound segment playing now (t_end = planned ramp end)
        self._false_alarms = 0
        self._detect: dict | None = None
        self._post_end = 0.0
        self._pause_end = 0.0

    # ------------------------------------------------------------------ UI side
    def respond(self, action: str):
        """yes | no | stop | continue | manual (operator saw the flame go out)."""
        with self._lock:
            self._commands.append(action)

    @property
    def frequency(self) -> float:
        return self.frequencies[min(self.index, len(self.frequencies) - 1)]

    def volume_at(self, now: float) -> float:
        seg = self._seg
        if seg is None:
            return 0.0
        return min(self.peak, seg.v_start + self.rate * max(0.0, now - seg.t_start))

    def status(self, now: float) -> str:
        n = len(self.frequencies)
        head = f"{self.index + 1}/{n} · {self.frequency:g} Hz"
        if self.phase == "baseline":
            return f"Baseline - no sound ({max(0.0, self.pre_roll - now):.0f} s)"
        if self.phase == "ramp" and self._hold_end is not None:
            return f"{head} · holding {self.peak:g} % ({max(0.0, self._hold_end - now):.0f} s)"
        if self.phase == "ramp" and self._watch is not None:
            return f"{head} · peak reached - watching, sound off ({max(0.0, self._watch['until'] - now):.0f} s)"
        if self.phase == "ramp":
            return f"{head} · ramp {self.volume_at(now):.0f} % → {self.peak:g} %"
        if self.phase == "confirm":
            return f"{head} · flame-out at {self._detect['volume']:.0f} % - confirm"
        if self.phase == "relight" and self._rl is not None:
            st = {"wait": "waiting", "spark": "sparking", "late": "waiting for a flame",
                  "verify": "checking the flame", "lit": "flame burning"}.get(self._rl["state"], "")
            what = "ignition" if self._rl.get("start") else "relight"
            return f"{head} · {what} try {self._rl['try']}/{self.relight_tries} - {st}"
        if self.phase == "relight":
            return f"{head} done · relight the flame, then Continue"
        if self.phase == "pause":
            return f"{head} · pause - flame settling ({max(0.0, self._pause_end - now):.0f} s)"
        if self.phase == "post":
            return f"Post-roll - sound off ({max(0.0, self._post_end - now):.0f} s)"
        return "Finished"

    # -------------------------------------------------------------- runner side
    def tick(self, now: float):
        with self._lock:
            commands, self._commands = self._commands, []
        event = self.detector.update(now, self.readings())
        if "stop" in commands:
            self.stop(now)
            return
        if self.phase == "baseline":
            if now >= self.pre_roll:
                if (self.auto_relight and self.detector.state != FLAME and self.igniter is not None
                        and getattr(self.igniter, "available", False)):
                    self._start_ignition(now)
                else:
                    self._start_segment(now, 0.0)
        elif self.phase == "ramp":
            seg = self._seg
            if "manual" in commands or event == "out":
                self._flameout(now, "manual" if "manual" in commands else "auto")
            elif self._watch is not None:
                if now >= self._watch["until"]:
                    self._ramp_end(now, self._watch["seg"].t_end)
            elif self._hold_end is not None:
                if now >= self._hold_end:
                    self._close_segment(self._hold_end, self.peak)
                    self._ramp_end(now, self._ramp.t_end)
            elif now >= seg.t_end:
                self._at_peak(now, seg)
        elif self.phase == "confirm":
            d = self._detect
            if self.auto_confirm and "yes" not in commands and "no" not in commands:
                if self.detector.state == FLAME:
                    commands = commands + ["no"]
                    self.store.add_event("info", "Auto false alarm: flame back")
                elif now >= d["detected_t"] + self.confirm_s:
                    commands = commands + ["yes"]
                    self.store.add_event("info", "Auto-confirmed flame-out")
            if not d["refined"] and (now >= d["detected_t"] + REFINE_AFTER_S or "yes" in commands):
                d["refined"] = True
                self._refine_onset(now)
            if "yes" in commands:
                d = self._detect
                self._add_result(d["volume"], d["t"], True, d["by"], d["detected_t"], d["detected_volume"],
                                 d["phase"])
                self.store.add_event("info", f"Confirmed: {self.frequency:g} Hz needed {d['volume']:.0f} % volume")
                self._next_frequency(now, relight=True)
            elif "no" in commands:
                self._false_alarms += 1
                resume = self._detect["detected_volume"]       # the volume really reached before the cut
                self.store.add_event("info", f"False alarm at {self.frequency:g} Hz - ramp continues "
                                             f"from {resume:.0f} %")
                self.detector.confirm_flame()       # it still burns: a real flame-out later must fire
                self._set_prompt(None)
                self._start_segment(now, resume)
        elif self.phase == "relight":
            flame_ok = (self.detector.state == FLAME and self.detector.flame_since is not None
                        and now - self.detector.flame_since >= self.settle_s)
            if "continue" in commands:
                self._igniter_off()
                at_start = bool(self._rl and self._rl.get("start"))
                self._rl = None
                if not self.detector.armed:
                    self.store.add_event("warning", "Continuing although the detector does not see a flame")
                self._set_prompt(None)
                if at_start:
                    self._start_segment(now, 0.0)
                else:
                    self._start_pause(now)
            elif self._rl is not None:
                self._relight_tick(now, flame_ok)
            elif self.auto_continue and flame_ok:
                self._set_prompt(None)
                self._start_segment(now, 0.0)
        elif self.phase == "pause":
            if "continue" in commands or now >= self._pause_end:
                self._set_prompt(None)
                self._start_segment(now, 0.0)
        elif self.phase == "post":
            if now >= self._post_end:
                self.phase = "done"

    def stop(self, now: float):
        """End the search now (operator Stop or test abort). Keeps finished results."""
        if self.phase == "done":
            return
        self.tone.silence()
        self._igniter_off()
        self._rl = None
        self._hold_end = self._watch = None
        if self.phase == "ramp" and self._seg is not None:
            self._close_segment(now, self.volume_at(now))
        if self.phase == "confirm":       # detected but never confirmed: keep it, flagged
            d = self._detect
            self._add_result(d["volume"], d["t"], False, d["by"], d["detected_t"], d["detected_volume"],
                             d["phase"])
        self.stopped = True
        self._set_prompt(None)
        self.phase = "done"

    # ---------------------------------------------------------------- internals
    def _start_segment(self, now: float, v_start: float):
        self._igniter_off()         # a ramp never starts while the igniter is on
        self._hold_end = self._watch = None
        f = self.frequency
        if v_start == 0.0:
            self._false_alarms = 0
            self.store.add_event("step", f"Frequency {self.index + 1}/{len(self.frequencies)}: "
                                         f"{f:g} Hz, volume 0 → {self.peak:g} % over {self.ramp_s:g} s")
        t_end = now + (self.peak - v_start) / self.rate
        self._seg = Step(len(self.steps), now, t_end, f, f, v_start, self.peak)
        segment = Schedule("stepped", [self._seg], now, t_end - now, 0.0, [f], SEARCH_VOLUME,
                           self.peak, self.ramp_s)
        self.tone.set_program(segment, self.epoch())
        self.phase = "ramp"

    def _igniter_off(self):
        if self.igniter is not None:
            try:
                self.igniter.off()
            except Exception:       # never let the igniter break the search
                pass

    def _at_peak(self, now: float, seg: Step):
        """The ramp reached the peak and nothing fired."""
        if self.peak_mode == "hold" and self.peak_s > 0:
            f = self.frequency
            self._hold_end = seg.t_end + self.peak_s
            # Two saved Steps: the ramp (closed at the peak) and a constant-peak hold Step.
            self._close_segment(seg.t_end, self.peak)
            self._ramp = seg
            hold = Step(len(self.steps), seg.t_end, self._hold_end, f, f, self.peak, self.peak)
            self._seg = hold        # volume_at() clamps to the peak
            self.tone.set_program(Schedule("stepped", [hold], seg.t_end, self.peak_s, 0.0, [f], SEARCH_VOLUME,
                                           self.peak, self.ramp_s), self.epoch())
            self.store.add_event("step", f"{f:g} Hz: peak {self.peak:g} % reached - holding {self.peak_s:g} s")
        elif self.peak_mode == "watch" and self.peak_s > 0:
            self.tone.silence()
            self._close_segment(seg.t_end, self.peak)
            self._watch = {"seg": seg, "until": seg.t_end + self.peak_s}
            self.store.add_event("step", f"{self.frequency:g} Hz: peak {self.peak:g} % reached - sound off, "
                                         f"watching {self.peak_s:g} s")
        else:
            self._close_segment(seg.t_end, self.peak)
            self._ramp_end(now, seg.t_end)

    def _ramp_end(self, now: float, t_peak: float):
        self._hold_end = self._watch = None
        self._add_result(None, t_peak, False, "ramp end")
        self.store.add_event("step", f"{self.frequency:g} Hz: not extinguished up to {self.peak:g} %")
        self._next_frequency(now, relight=False)

    def _relight_tick(self, now: float, flame_ok: bool):
        rl = self._rl
        flame = self.detector.state == FLAME
        st = rl["state"]
        if st == "wait":
            if now >= rl["until"]:
                if self.igniter.fire(int(self.spark_s * 1000)):
                    rl.update(state="spark", t_fire=now)
                    self.store.add_event("info", f"Relight try {rl['try']}/{self.relight_tries}: "
                                                 f"igniter on for {self.spark_s:g} s")
                else:
                    self.store.add_event("warning", "Igniter did not accept the command")
                    self._relight_failed_try(now)
        elif st in ("spark", "late"):
            if flame:
                self._igniter_off()
                rl.update(state="verify", until=now + 2.0)
            elif st == "spark" and now >= rl["t_fire"] + self.spark_s:
                rl.update(state="late", until=now + 2.0)    # spark time over: the flame may still catch
            elif st == "late" and now >= rl["until"]:
                self._relight_failed_try(now)
        elif st == "verify":
            if now >= rl["until"]:
                if flame:
                    rl["state"] = "lit"
                    self.store.add_event("info", f"Relight: flame burning (try {rl['try']}/{self.relight_tries})")
                else:
                    self.store.add_event("info", f"Relight try {rl['try']}: the flame did not survive")
                    self._relight_failed_try(now)
        elif st == "lit":
            if flame_ok:
                self._rl = None
                self._set_prompt(None)
                self._start_segment(now, 0.0)
            elif not flame:         # went out again while settling: spark again
                self.store.add_event("info", f"Relight: the flame went out while settling (try {rl['try']})")
                self._relight_failed_try(now)

    def _start_ignition(self, now: float):
        """Automatic runs: the candle is not burning after the baseline - light it before the first
        ramp, with the same tries/verify/settle steps as a relight (spark at once, no wait)."""
        self.phase = "relight"
        self._rl = {"state": "wait", "try": 1, "until": now, "t_fire": None, "start": True}
        self.store.add_event("info", "No flame at the start - igniting the candle")
        self._set_prompt({"kind": "relight", "frequency": self.frequency, "auto": True,
                          "settle_s": self.settle_s, "auto_relight": True, "start": True})

    def _relight_failed_try(self, now: float):
        rl = self._rl
        self._igniter_off()
        if rl["try"] >= self.relight_tries:
            self.store.add_event("warning", f"Relight failed after {rl['try']} tries")
            self.stop(now)
            return
        rl.update(state="wait", until=now + self.relight_wait_s, t_fire=None)
        rl["try"] += 1

    def _start_pause(self, now: float):
        if self.pause_s <= 0:
            self._start_segment(now, 0.0)
            return
        self.phase = "pause"
        self._pause_end = now + self.pause_s
        self.store.add_event("step", f"Pause {self.pause_s:g} s - flame settling before {self.frequency:g} Hz")
        self._set_prompt({"kind": "pause", "frequency": self.frequency, "end": self._pause_end,
                          "pause_s": self.pause_s})

    def _close_segment(self, t_end: float, v_end: float):
        seg = self._seg
        self._seg = None
        if seg is None:
            return
        seg.t_end = max(seg.t_start, t_end)
        seg.v_end = v_end
        self.steps.append(seg)

    def _flameout(self, now: float, by: str):
        after_cut = self._watch is not None
        phase = "after_cut" if after_cut else ("hold" if self._hold_end is not None else "ramp")
        vol_det = self.peak if after_cut else self.volume_at(now)   # before _close_segment, which forgets it
        # the ramp Step the volume is measured on (hold / watch: the ramp that reached the peak)
        rseg = self._watch["seg"] if after_cut else (self._ramp if phase == "hold" else self._seg)
        seg_start = rseg.t_start if rseg is not None else now
        t_mark, vol_mark = now, vol_det
        if by == "auto" and rseg is not None:
            # The detector fires ~1-2 s after the flame dies (it waits for a big drop). Record the
            # moment the temperature started its final fall, and the volume playing then.
            t_on = self.detector.onset_time(seg_start, now)
            if t_on is not None and t_on < now:
                vol_on = min(self.peak, rseg.v_start + self.rate * (t_on - rseg.t_start))
                if after_cut and t_on > rseg.t_end:
                    t_mark, vol_mark = t_on, self.peak      # fall began after the cut: the peak
                elif vol_on >= MIN_TRUST_VOL_PCT:
                    t_mark, vol_mark = t_on, vol_on
        moved = t_mark < now
        self.tone.silence()     # ToneGenerator fades out over ~20 ms: no click
        if not after_cut:
            self._close_segment(now, vol_det)   # the saved sound ends where it really stopped
        self._hold_end = self._watch = self._ramp = None
        f = self.frequency
        if moved:
            text = self._moved_text(f, vol_mark, now - t_mark, vol_det)
        else:
            text = f"{'Flame out (operator)' if by == 'manual' else 'Auto flame-out'} @ {f:g} Hz, {vol_det:.1f} % volume"
        event = self.store.add_event("flameout", text, t=t_mark)
        # Only an automatic detection whose onset could not be found yet is looked at again later.
        self._detect = {"t": t_mark, "volume": vol_mark, "by": AUTO_ONSET if moved else by,
                        "detected_t": now, "detected_volume": vol_det, "seg_start": seg_start, "phase": phase, "rseg": rseg,
                        "refined": by != "auto" or moved, "event": event}
        self.phase = "confirm"
        self._set_prompt({"kind": "confirm", "frequency": f, "volume": vol_mark, "t": t_mark,
                          "detected_volume": vol_det, "by": by})

    @staticmethod
    def _moved_text(f: float, vol: float, before_s: float, vol_det: float) -> str:
        return (f"Auto flame-out @ {f:g} Hz, {vol:.1f} % volume (temperature started falling "
                f"{before_s:.1f} s before the detection at {vol_det:.1f} %)")

    def _refine_onset(self, now: float):
        """At the cut the fall may still be too small to trust (< 20 degC); a moment later the dead
        wick has cooled further, so look for the start of the fall again - it must lie before the cut."""
        d = self._detect
        t_on = self.detector.onset_time(d["seg_start"], now)
        if t_on is None or t_on > d["detected_t"] + 1e-6 or abs(t_on - d["t"]) < 0.05 or d["rseg"] is None:
            return
        seg = d["rseg"]                     # the ramp that was cut
        vol = min(self.peak, max(0.0, seg.v_start + self.rate * (t_on - seg.t_start)))
        if vol < MIN_TRUST_VOL_PCT:
            return
        d.update({"t": t_on, "volume": vol, "by": AUTO_ONSET})
        if d["event"] is not None:
            d["event"].t = t_on
            d["event"].text = self._moved_text(self.frequency, vol, d["detected_t"] - t_on, d["detected_volume"])
        self.store.add_event("info", f"Flame-out at {self.frequency:g} Hz moved to the start of the temperature "
                                     f"fall: {t_on:.2f} s, {vol:.1f} % (found after the cut)")
        if self.prompt is not None and self.prompt.get("kind") == "confirm":
            self._set_prompt({**self.prompt, "volume": vol, "t": t_on, "refined": True})

    def _add_result(self, volume, t, confirmed, by, detected_t=None, detected_volume=None, phase="ramp"):
        self.results.append(ThresholdResult(
            self.frequency, None if volume is None else round(volume, 2), round(t, 3), volume is not None,
            confirmed, self.peak, self._false_alarms, by,
            None if detected_t is None else round(detected_t, 3),
            None if detected_volume is None else round(detected_volume, 2), phase))

    def _next_frequency(self, now: float, relight: bool):
        self.index += 1
        if self.index >= len(self.frequencies):
            self.index = len(self.frequencies) - 1
            self._set_prompt(None)
            self.store.add_event("step", "Search finished" + (f" - post-roll {self.post_roll:g} s"
                                                              if self.post_roll else ""))
            self._post_end = now + self.post_roll
            self.phase = "post" if self.post_roll > 0 else "done"
            return
        if relight:
            self.phase = "relight"
            auto_rl = False
            if self.auto_relight:
                if self.igniter is None or not getattr(self.igniter, "available", False):
                    self.store.add_event("warning", "Auto-relight: no igniter, relight by hand")
                else:
                    auto_rl = True
                    self._rl = {"state": "wait", "try": 1, "until": now + self.relight_wait_s, "t_fire": None}
            self._set_prompt({"kind": "relight", "frequency": self.frequency,
                              "auto": self.auto_continue or auto_rl, "settle_s": self.settle_s,
                              "auto_relight": auto_rl})
        else:
            if self.pause_s > 0:
                self.tone.silence()     # ramp end: the program is still at the peak volume
            self._start_pause(now)

    def _set_prompt(self, prompt):
        self.prompt = prompt
        self.prompt_id += 1

    # ----------------------------------------------------------------- results
    def build_schedule(self, duration: float) -> Schedule:
        """The run as it really happened: one Step per stretch of sound."""
        steps = list(self.steps)
        if self._seg is not None:       # still open (should not happen after stop())
            steps.append(self._seg)
        tone_start = steps[0].t_start if steps else min(self.pre_roll, duration)
        tone_end = steps[-1].t_end if steps else tone_start
        return Schedule("stepped", steps, tone_start, tone_end - tone_start, max(0.0, duration - tone_end),
                        list(self.frequencies), SEARCH_VOLUME, self.peak, self.ramp_s)

    def best(self) -> ThresholdResult | None:
        ok = [r for r in self.results if r.extinguished and r.confirmed]
        return min(ok, key=lambda r: r.volume_pct) if ok else None
