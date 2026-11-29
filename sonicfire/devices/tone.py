"""Phase-continuous tone generator on the AUX / sound card output."""
from __future__ import annotations

import threading
import time

import numpy as np

try:
    import sounddevice as sd
except Exception:   # pragma: no cover - PortAudio missing
    sd = None

SAMPLE_RATE = 48000


def waveform_samples(phase, waveform):
    if waveform == "square":
        sine = np.sin(phase)
        return np.where(np.abs(sine) < 1e-10, 0.0, np.sign(sine)) * 0.9
    if waveform == "triangle":
        return (2 / np.pi) * np.arcsin(np.sin(phase))
    return np.sin(phase)


def render_program(schedule, times, phase=0.0, rate=SAMPLE_RATE, waveform="sine"):
    """Render the same sample-time program for audio output and report soundtrack."""
    times = np.asarray(times, dtype=float)
    frequency, gain = schedule.signal_at(times)
    # Short edge fades also cover constant-volume programs. The requested volume
    # envelope is otherwise evaluated per sample, not by the UI/runner timer.
    edge = np.clip(np.minimum((times - schedule.tone_start) / 0.02,
                              (schedule.tone_end - times) / 0.02), 0, 1)
    gain = gain * edge
    phases = phase + np.cumsum(2 * np.pi * frequency / rate)
    signal = waveform_samples(phases, waveform) * gain
    final_phase = float(phases[-1] % (2 * np.pi)) if len(phases) else phase
    return signal, final_phase, gain


def output_devices() -> list[tuple[str, str]]:
    """[(id, label)] of output devices (id = device name; '' = system default)."""
    out = [("", "System default output")]
    if sd is None:
        return out
    try:
        apis = sd.query_hostapis()
        seen = set()
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] <= 0:
                continue
            api = apis[d["hostapi"]]["name"]
            if api not in ("MME", "Windows WASAPI", "Windows DirectSound"):
                continue
            label = f"{d['name']}  ({api})"
            if label in seen:
                continue
            seen.add(label)
            out.append((f"{i}", label))
    except Exception:
        pass
    return out


class ToneGenerator:
    def __init__(self):
        self._lock = threading.Lock()
        self._stream = None
        self._phase = 0.0
        self._gain = 0.0            # current (smoothed) gain
        self.target_gain = 0.0
        self._amplitude = 0.8
        self.waveform = "sine"
        self._freq = 0.0
        self._sweep = None          # (t_start_perf, duration, f0, f1, log)
        self._program = None        # (Schedule, PC clock epoch)
        self.device = ""
        self.error = ""

    # -- control ---------------------------------------------------------------------
    @property
    def available(self) -> bool:
        return sd is not None

    def start(self, device: str = ""):
        if sd is None:
            self.error = "sounddevice / PortAudio not available"
            return False
        if self._stream is not None and device == self.device:
            return True
        self.stop()
        self.device = device
        dev = int(device) if device else None
        try:
            self._stream = sd.OutputStream(samplerate=SAMPLE_RATE, channels=2, dtype="float32",
                                           device=dev, blocksize=512, latency="low",
                                           callback=self._callback)
            self._stream.start()
            self.error = ""
            return True
        except Exception as e:  # noqa: BLE001
            self._stream = None
            self.error = str(e)
            return False

    def stop(self):
        self.silence()
        if self._stream is not None:
            time.sleep(0.05)
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
        self._stream = None

    def set_frequency(self, f: float):
        with self._lock:
            self._program = None
            self._sweep = None
            self._freq = float(f)
        self.target_gain = self.amplitude

    def set_sweep(self, f0: float, f1: float, duration: float, log: bool):
        with self._lock:
            self._program = None
            self._sweep = (time.perf_counter(), max(duration, 1e-3), f0, f1, log)
            self._freq = f0
        self.target_gain = self.amplitude

    def set_program(self, schedule, epoch: float):
        schedule._lookup  # prepare frequency lookup before the audio callback
        with self._lock:
            self._program = (schedule, epoch)
            self._sweep = None
            self.target_gain = schedule.peak_amplitude_pct / 100.0

    @property
    def amplitude(self):
        program = self._program
        return program[0].amplitude_at(time.perf_counter() - program[1]) if program else self._amplitude

    @amplitude.setter
    def amplitude(self, value):
        self._amplitude = max(0.0, min(1.0, float(value)))

    def silence(self):
        with self._lock:
            self._program = None
            self._sweep = None
            self.target_gain = 0.0

    @property
    def frequency(self) -> float:
        program = self._program
        if program:
            return program[0].frequency_at(time.perf_counter() - program[1])
        return self._freq if self.playing else 0.0

    @property
    def playing(self) -> bool:
        program = self._program
        if program:
            t = time.perf_counter() - program[1]
            return program[0].tone_start <= t < program[0].tone_end and program[0].peak_amplitude_pct > 0
        return self.target_gain > 0

    # -- audio thread ----------------------------------------------------------------
    def _freq_at(self, t: float) -> float:
        sw = self._sweep
        if sw is None:
            return self._freq
        t0, dur, f0, f1, log = sw
        x = min(1.0, max(0.0, (t - t0) / dur))
        return f0 * (f1 / f0) ** x if log and f0 > 0 and f1 > 0 else f0 + (f1 - f0) * x

    def _callback(self, outdata, frames, _time, _status):
        now = time.perf_counter()
        with self._lock:
            program = self._program
            fa = self._freq_at(now)
            fb = self._freq_at(now + frames / SAMPLE_RATE)
            if self._sweep is not None:
                self._freq = fb
        if program:
            schedule, epoch = program
            times = now - epoch + np.arange(frames) / SAMPLE_RATE
            out, self._phase, gain = render_program(schedule, times, self._phase, waveform=self.waveform)
            self._gain = float(gain[-1])
            self._freq = schedule.frequency_at(float(times[-1]))
            outdata[:, 0] = out
            outdata[:, 1] = out
            return
        freqs = np.linspace(fa, fb, frames, endpoint=False, dtype=np.float64)
        phase = self._phase + np.cumsum(2 * np.pi * freqs / SAMPLE_RATE)
        self._phase = float(phase[-1] % (2 * np.pi))
        sig = waveform_samples(phase, self.waveform)
        # ~20 ms gain ramp avoids clicks when starting/stopping
        g_target = self.target_gain
        step = 1.0 / (0.02 * SAMPLE_RATE)
        g = self._gain + np.clip(g_target - self._gain, -step * frames, step * frames) * \
            np.linspace(1.0 / frames, 1.0, frames)
        self._gain = float(g[-1])
        out = (sig * g).astype(np.float32)
        outdata[:, 0] = out
        outdata[:, 1] = out
