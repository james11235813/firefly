"""Launch the UI with simulated instruments, run a short test and save screenshots.

Uses a temporary settings folder so your real settings are untouched.
    python tools/ui_screenshot.py <out_dir>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
out = Path(sys.argv[1] if len(sys.argv) > 1 else "shots").resolve()
out.mkdir(parents=True, exist_ok=True)
os.environ["APPDATA"] = tempfile.mkdtemp()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sonicfire.core.config import SIM, AppConfig  # noqa: E402

cfg = AppConfig()
for d in (cfg.mcu, cfg.sl451, cfg.vax):
    d.port = SIM
cfg.cam_a.device = cfg.cam_b.device = SIM
s = cfg.setup
s.test_name, s.nozzle, s.freq_spec, s.duration_s = "Nozzle sweep", "Cone 40 mm", "20-30", 11
s.pre_roll_s, s.post_roll_s, s.amplitude_pct = 2, 2, 1
s.output_dir = str(out / "runs")
cfg.save()

from sonicfire.ui import theme  # noqa: E402
from sonicfire.ui.main_window import MainWindow  # noqa: E402

app = QApplication(sys.argv)
theme.apply(app)
QMessageBox.exec = lambda self: 0     # don't block on the completion dialog
w = MainWindow()
w.resize(1680, 1000)
w.show()


T0 = time.perf_counter()


def log(*a):
    print(f"[{time.perf_counter() - T0:6.1f}s]", *a, flush=True)


def shot(name):
    w.grab().save(str(out / f"{name}.png"))
    log("saved", name, "state:", w.runner.state)


def wait_done():
    if w.runner.state in ("done", "error"):
        shot("done")
        w.close()
        app.quit()
    else:
        QTimer.singleShot(250, wait_done)


QTimer.singleShot(2500, lambda: shot("idle"))
QTimer.singleShot(3000, w.start_test)
QTimer.singleShot(3000 + 8500, lambda: (w.runner.mark("flameout"), None))
QTimer.singleShot(3000 + 9500, lambda: shot("running"))
QTimer.singleShot(3000 + 16000, wait_done)
app.exec()
log("run dir:", w.runner.run_dir, w.runner.state, w.runner.error)
