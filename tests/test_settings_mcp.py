"""SonicFire settings MCP server and the shared settings API - on a temporary settings folder."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture
def appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return tmp_path / "SonicFire"


def test_set_values_validates_and_saves(appdata):
    from sonicfire.core import settings_api as sa
    from sonicfire.core.config import AppConfig
    done = sa.set_values({"setup.fo_drop_c": "60", "setup.fuel": "świeczka", "setup.fo_auto_mark": "yes",
                          "cam_b.rotate": 180})
    assert {d["key"]: d["new"] for d in done} == {"setup.fo_drop_c": 60.0, "setup.fuel": "świeczka",
                                                  "setup.fo_auto_mark": True, "cam_b.rotate": 180}
    cfg = AppConfig.load()
    assert cfg.setup.fo_drop_c == 60.0 and cfg.setup.fuel == "świeczka" and cfg.cam_b.rotate == 180
    assert not (appdata / "settings.tmp").exists()


@pytest.mark.parametrize("changes, msg", [
    ({"setup.fo_method": "magic"}, "must be one of"),
    ({"setup.amplitude_pct": 150}, "between 0 and 100"),
    ({"setup.trial": 2.5}, "whole number"),
    ({"setup.fo_auto_mark": "maybe"}, "true or false"),
    ({"fo_drop_c": 50}, "Did you mean setup.fo_drop_c"),
    ({"setup.flame_out_temp_c": 1}, "legacy"),
])
def test_bad_values_change_nothing(appdata, changes, msg):
    from sonicfire.core import settings_api as sa
    sa.set_values({"setup.fuel": "a"})
    before = (appdata / "settings.json").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match=msg):
        sa.set_values({"setup.fuel": "b", **changes})        # all or nothing
    assert (appdata / "settings.json").read_text(encoding="utf-8") == before


def test_refused_while_app_busy_and_unreadable_file_is_kept(appdata):
    from sonicfire.core import settings_api as sa
    sa.write_app_status(True, "running")
    with pytest.raises(ValueError, match="busy"):
        sa.set_values({"setup.fuel": "x"})
    sa.write_app_status(False, "idle")
    assert sa.app_status() == {"running": True, "busy": False, "state": "idle", "age_s": pytest.approx(0, abs=2)}
    (appdata / "settings.json").write_text("{ broken", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        sa.set_values({"setup.fuel": "x"})
    assert (appdata / "settings.json").read_text(encoding="utf-8") == "{ broken"


def test_stale_status_means_app_closed(appdata):
    from sonicfire.core import settings_api as sa
    sa.write_app_status(True, "running")
    st = json.loads((appdata / "app_status.json").read_text())
    st["time"] = time.time() - 60
    (appdata / "app_status.json").write_text(json.dumps(st))
    assert sa.app_status()["running"] is False and sa.app_status()["busy"] is False


def test_describe_has_choices_ranges_and_notes(appdata):
    from sonicfire.core import settings_api as sa
    rows = {r["key"]: r for r in sa.describe("setup.fo_")}
    assert set(rows["setup.fo_method"]["choices"]) == {"absolute", "drop", "percent"}
    assert rows["setup.fo_drop_c"]["range"] == [1, 2000] and "peak" in rows["setup.fo_drop_c"]["note"]
    assert all(k.startswith("setup.fo_") for k in rows)


def test_open_app_shows_settings_changed_outside(appdata, monkeypatch):
    from PySide6.QtWidgets import QApplication
    import sonicfire.ui.main_window as main
    from sonicfire.core import settings_api as sa
    from sonicfire.ui import setup_panel
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    monkeypatch.setattr(main, "list_cameras", lambda: [])
    monkeypatch.setattr(setup_panel, "output_devices", lambda: [])
    w = main.MainWindow()
    w.timer.stop()
    w.settings_timer.stop()
    try:
        w._save_cfg()
        w._watch_settings()                             # own save: nothing to reload
        assert sa.app_status()["running"] and not sa.app_status()["busy"]
        sa.set_values({"setup.fo_drop_c": 55, "setup.search_ramp_s": 42, "setup.fuel": "świeczka",
                       "setup.test_type": "extinguish_search", "setup.amplitude_pct": 65,
                       "setup.report_video": False})
        w._watch_settings()
        p = w.setup_panel
        assert p.flameout.drop.value() == 55 and p.search_opts.ramp.value() == 42
        assert p.fuel.text() == "świeczka" and p.test_type.currentData() == "extinguish_search"
        assert p.amp.value() == 65 and not p.c_vid.isChecked()
        assert w.cfg.setup.fo_drop_c == 55 and w.cfg.setup.report_video is False
        assert any("Settings changed outside the app" in e.text for e in w.store.events)
        # busy app: the change waits (and the tool refuses to write meanwhile)
        w.runner.state = "running"
        sa.write_app_status(True, "running")
        with pytest.raises(ValueError, match="busy"):
            sa.set_values({"setup.fo_drop_c": 70})
    finally:
        w.runner.state = "idle"
        w.close()


def test_mcp_server_over_stdio(appdata):
    import os
    env = {**os.environ, "APPDATA": str(appdata.parent), "PYTHONIOENCODING": "utf-8"}
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "set_settings", "arguments": {"changes": {"setup.fuel": "świeczka", "setup.fo_hold_s": 0.3}}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "get_settings", "arguments": {"prefix": "setup.fo_hold"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "set_settings", "arguments": {"changes": {"setup.fo_method": "nope"}}}},
    ]
    stdin = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in msgs).encode("utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "sonicfire_mcp.py")], input=stdin,
                       capture_output=True, env=env, timeout=60)
    replies = [json.loads(x) for x in r.stdout.decode("utf-8").splitlines() if x.strip()]
    assert [x["id"] for x in replies] == [1, 2, 3, 4, 5]        # no reply to the notification
    assert replies[0]["result"]["capabilities"] == {"tools": {}}
    assert {t["name"] for t in replies[1]["result"]["tools"]} == {"get_settings", "set_settings"}
    set_res = json.loads(replies[2]["result"]["content"][0]["text"])
    assert not replies[2]["result"]["isError"] and len(set_res["changed"]) == 2
    got = json.loads(replies[3]["result"]["content"][0]["text"])
    assert got["settings"] == {"setup.fo_hold_s": 0.3}
    assert replies[4]["result"]["isError"]
    saved = json.loads((appdata / "settings.json").read_text(encoding="utf-8"))
    assert saved["setup"]["fuel"] == "świeczka"
