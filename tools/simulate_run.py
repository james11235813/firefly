"""Headless end-to-end run with simulated instruments (no hardware, no sound card needed).

    python tools/simulate_run.py [output folder]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sonicfire.core.config import SIM, AppConfig  # noqa: E402
from sonicfire.core.datastore import DataStore  # noqa: E402
from sonicfire.core.runner import TestRunner  # noqa: E402
from sonicfire.devices.camera import Camera  # noqa: E402
from sonicfire.devices.sl451 import SL451  # noqa: E402
from sonicfire.devices.thermocouple import ThermocoupleMCU  # noqa: E402
from sonicfire.devices.vax1030 import VAX1030  # noqa: E402


from sonicfire.devices.tone import ToneGenerator


class SilentTone(ToneGenerator):
    """Use the real program timeline without opening a sound device."""

    def start(self, device=""):
        return True


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "sim_runs"
    cfg = AppConfig()
    s = cfg.setup
    s.test_name, s.nozzle, s.output_dir = "Simulation", "Cone 40mm", str(out)
    s.freq_spec, s.duration_s, s.pre_roll_s, s.post_roll_s = "20-30", 11, 2, 2
    store = DataStore()
    tone = SilentTone()
    mcu, spl, vax = ThermocoupleMCU(store, cfg.mcu), SL451(store, cfg.sl451), VAX1030(store, cfg.vax)
    for d in (mcu, spl, vax):
        d.sim_frequency = lambda: tone.frequency
    spl.sim_amplitude = vax.sim_amplitude = lambda: tone.amplitude
    cam_a = Camera("cam_a", "Camera", store, cfg.cam_a)
    cam_b = Camera("cam_b", "Thermal camera", store, cfg.cam_b)
    flame = lambda: max(0.0, (max([v for _, v in filter(None, [store.latest(n) for n in store.names('temperature')])] or [400]) - 25) / 380)  # noqa: E731
    cam_a.sim_flame = cam_b.sim_flame = flame
    for d in (mcu, spl, vax):
        d.connect(SIM)
    cam_a.connect(SIM)
    cam_b.connect(SIM)
    time.sleep(1.0)
    r = TestRunner(store, tone, mcu, [mcu, spl, vax], [cam_a, cam_b])
    r.start(cfg)
    last = ""
    while r.busy:
        time.sleep(0.25)
        if r.state == "running":
            if r.store.now() > 9 and not any(e.kind == "flameout" for e in store.events):
                r.mark("flameout")
        else:
            msg = f"{r.state}: {r.report_progress[1]}"
            if msg != last:
                print(msg, flush=True)
                last = msg
    print("state:", r.state, r.error)
    print("run dir:", r.run_dir)
    for f in r.report_files:
        print("  ", f.name, f.stat().st_size, "bytes")
    for d in (mcu, spl, vax, cam_a, cam_b):
        d.disconnect()


if __name__ == "__main__":
    main()
