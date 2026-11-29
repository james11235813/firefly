"""Window placement must always stay on a real screen and the UI must fit small laptop screens."""
import pytest
from PySide6.QtWidgets import QApplication

from sonicfire.core.config import AppConfig
from sonicfire.ui import geometry, setup_panel
from sonicfire.ui.geometry import CHROME_H, CHROME_W, fit_geometry

S1080 = (0, 0, 1920, 1040)          # 1080p minus taskbar
S720 = (0, 0, 1280, 680)            # 1280x720 minus taskbar
SECOND = (1920, 0, 1920, 1040)      # second monitor on the right


def inside(rect, area):
    x, y, w, h = rect
    return (x - CHROME_W // 2 >= area[0] and y - (CHROME_H - CHROME_W // 2) >= area[1] and
            x + w + CHROME_W // 2 <= area[0] + area[2] and y + h + CHROME_W // 2 <= area[1] + area[3])


def test_first_start_is_centred_and_90_percent_on_big_screen():
    pl = fit_geometry(None, False, [S1080], 0, (1000, 400))
    assert not pl.maximized
    x, y, w, h = pl.rect
    assert w <= S1080[2] * 0.9 + 1 and h <= S1080[3] * 0.9 + 1 and w > 1500
    assert abs((x + w / 2) - 960) < 20
    assert inside(pl.rect, S1080)


def test_first_start_on_small_screen_is_maximised_and_fits():
    pl = fit_geometry(None, False, [S720], 0, (1000, 400))
    assert pl.maximized and inside(pl.rect, S720)


def test_saved_geometry_on_removed_monitor_falls_back_to_primary():
    saved = (2100, 100, 1600, 900)               # lived on the second monitor
    pl = fit_geometry(saved, False, [S1080], 0, (1000, 400))
    assert inside(pl.rect, S1080)


def test_saved_geometry_kept_when_screen_exists():
    saved = (2100, 100, 1500, 900)
    pl = fit_geometry(saved, True, [S1080, SECOND], 0, (1000, 400))
    assert pl.rect == saved and pl.maximized


def test_oversized_saved_geometry_is_clamped_to_screen():
    pl = fit_geometry((-300, -200, 2600, 1400), False, [S720], 0, (1000, 400))
    assert inside(pl.rect, S720)


def test_partly_off_screen_is_pulled_back():
    pl = fit_geometry((1500, 900, 1000, 700), False, [S1080], 0, (1000, 400))
    assert inside(pl.rect, S1080)


def test_minimum_size_never_exceeds_screen():
    pl = fit_geometry(None, False, [S720], 0, (5000, 5000))
    assert pl.rect[2] <= S720[2] and pl.rect[3] <= S720[3]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("size", [(1280, 720), (1366, 768)])
def test_main_window_minimum_size_fits_laptop_screens(app, monkeypatch, size):
    import sonicfire.ui.main_window as main
    cfg = AppConfig()
    cfg.save = lambda *a: None
    monkeypatch.setattr(main.AppConfig, "load", lambda: cfg)
    monkeypatch.setattr(main, "list_cameras", lambda: [])
    monkeypatch.setattr(setup_panel, "output_devices", lambda: [])
    window = main.MainWindow()
    window.timer.stop()
    hint = window.minimumSizeHint()
    assert hint.width() <= size[0] and hint.height() <= size[1] - 48
    window.close()
