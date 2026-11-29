"""Report generation entry point.

Regenerate reports for an existing run folder from the command line:
    python -m sonicfire.reports "C:/.../SonicFire Runs/<run>"
"""
from __future__ import annotations

import traceback
from pathlib import Path

from ..core.session import load_session


def generate_all(run_dir: Path, setup=None, progress=None) -> list[Path]:
    """Build all enabled reports. `setup` is a TestSetup; None = use the options saved with the run."""
    progress = progress or (lambda f, t: None)
    s = load_session(run_dir)

    def opt(name, default):
        if setup is not None:
            return getattr(setup, name, default)
        return s.setup.get(name, default)

    want = {k: opt(f"report_{k}", True) for k in ("csv", "xlsx", "pdf", "video")}
    window = float(opt("video_window_s", 10.0) or 10.0)
    fps = int(opt("video_fps", 30) or 30)
    files: list[Path] = []
    errors = []

    def step(name, frac, fn):
        progress(frac, f"Writing {name}...")
        try:
            r = fn()
            files.extend(r if isinstance(r, list) else [r])
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            errors.append(f"{name}: {e}")

    if want["csv"]:
        from .tables import write_csv
        step("CSV", 0.02, lambda: write_csv(s))
    if want["xlsx"]:
        from .tables import write_xlsx
        step("Excel", 0.06, lambda: write_xlsx(s))
    if want["pdf"]:
        from .pdf_report import write_pdf
        step("PDF", 0.10, lambda: write_pdf(s))
    if want["video"]:
        from .video_report import write_video
        step("video", 0.18, lambda: write_video(
            s, window, fps, lambda f: progress(0.18 + 0.82 * f, f"Rendering video {f * 100:.0f}%")))
    progress(1.0, "Reports done" if not errors else "Finished with errors: " + "; ".join(errors))
    if errors:
        (Path(s.run_dir) / "report_errors.txt").write_text("\n".join(errors), encoding="utf-8")
    return files
