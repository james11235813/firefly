"""Window placement: restore saved geometry only where it is visible, and never exceed the screen.

`fit_geometry` is a pure function (rectangles are plain (x, y, w, h) tuples) so it can be tested without a display.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

Rect = tuple[int, int, int, int]

# Space the window frame takes around the client area (title bar + borders), used to keep the whole frame on screen.
CHROME_W = 16
CHROME_H = 39
FIRST_START_FRACTION = 0.9
# On screens smaller than this (logical px, taskbar excluded) the first start is simply maximised.
SMALL_SCREEN = (1500, 820)


@dataclass
class Placement:
    rect: Rect            # client-area geometry (x, y, w, h)
    maximized: bool


def _intersect(a: Rect, b: Rect) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def _centred(avail: Rect, w: int, h: int) -> Rect:
    return (avail[0] + (avail[2] - w) // 2, avail[1] + (avail[3] - h) // 2, w, h)


def _fit_in(avail: Rect, rect: Rect, min_size: tuple[int, int]) -> Rect:
    """Clamp size to the screen's usable area and move the whole frame inside it."""
    max_w, max_h = avail[2] - CHROME_W, avail[3] - CHROME_H
    w = max(min(min_size[0], max_w), min(rect[2], max_w))
    h = max(min(min_size[1], max_h), min(rect[3], max_h))
    # frame = client expanded by chrome (title bar on top, borders left/right/bottom)
    x = min(max(rect[0], avail[0] + CHROME_W // 2), avail[0] + avail[2] - w - CHROME_W // 2)
    y = min(max(rect[1], avail[1] + CHROME_H - CHROME_W // 2), avail[1] + avail[3] - h - CHROME_W // 2)
    return (int(x), int(y), int(w), int(h))


def fit_geometry(saved: Rect | None, saved_maximized: bool, screens: list[Rect], primary: int = 0,
                 min_size: tuple[int, int] = (0, 0)) -> Placement:
    """Decide where the main window goes.

    saved      last normal (non-maximised) client geometry, or None on first start
    screens    usable area (taskbar excluded) of every attached screen
    """
    if not screens:
        return Placement(saved or (100, 100, 1280, 720), saved_maximized)
    primary = primary if 0 <= primary < len(screens) else 0

    if saved is not None and saved[2] > 0 and saved[3] > 0:
        # must overlap a screen by a meaningful amount (enough to grab the title bar), else treat as off-screen
        best = max(range(len(screens)), key=lambda i: _intersect(saved, screens[i]))
        overlap = _intersect(saved, screens[best])
        if overlap >= min(saved[2], 200) * min(saved[3], 120):
            return Placement(_fit_in(screens[best], saved, min_size), bool(saved_maximized))

    avail = screens[primary]
    if avail[2] < SMALL_SCREEN[0] or avail[3] < SMALL_SCREEN[1]:
        w, h = avail[2] - CHROME_W, avail[3] - CHROME_H
        return Placement(_fit_in(avail, _centred(avail, w, h), min_size), True)
    w, h = int(avail[2] * FIRST_START_FRACTION), int(avail[3] * FIRST_START_FRACTION)
    return Placement(_fit_in(avail, _centred(avail, w, h), min_size), False)


# --------------------------------------------------------------------------- persistence (separate small file)
def _path():
    from ..core.config import config_dir
    return config_dir() / "window.json"


def _persist() -> bool:
    """Headless runs (tests, screenshot tools) must not read or overwrite the user's saved window position."""
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.platformName() not in ("offscreen", "minimal")


def load_saved() -> tuple[Rect | None, bool]:
    if not _persist():
        return None, False
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        r = d["rect"]
        return (int(r[0]), int(r[1]), int(r[2]), int(r[3])), bool(d.get("maximized", False))
    except Exception:
        return None, False


def save(rect: Rect, maximized: bool):
    if not _persist():
        return
    try:
        _path().write_text(json.dumps({"rect": list(rect), "maximized": maximized}), encoding="utf-8")
    except Exception:
        pass


def screen_areas() -> tuple[list[Rect], int]:
    from PySide6.QtGui import QGuiApplication
    screens = QGuiApplication.screens()
    areas = []
    for s in screens:
        g = s.availableGeometry()
        areas.append((g.x(), g.y(), g.width(), g.height()))
    primary = QGuiApplication.primaryScreen()
    return areas, (screens.index(primary) if primary in screens else 0)


def restore(window, min_size: tuple[int, int]):
    """Place `window` before it is first shown."""
    saved, was_max = load_saved()
    areas, primary = screen_areas()
    pl = fit_geometry(saved, was_max, areas, primary, min_size)
    window.setGeometry(*pl.rect)
    if pl.maximized:
        window.setWindowState(window.windowState() | _maximized_flag())


def _maximized_flag():
    from PySide6.QtCore import Qt
    return Qt.WindowMaximized


def remember(window):
    maximized = bool(window.isMaximized() or window.isFullScreen())
    g = window.normalGeometry() if maximized else window.geometry()
    save((g.x(), g.y(), g.width(), g.height()), maximized)
