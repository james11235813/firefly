"""SonicFire settings MCP server (stdio, standard library only).

Lets Claude (or any MCP client) read and change the SonicFire Test Bench settings quickly:

  get_settings   current values (all, one section such as "setup.fo_", or one key), with
                 defaults, allowed values, ranges and notes when details=true
  set_settings   change one or more settings at once, e.g. {"setup.fo_drop_c": 60, "setup.fuel": "świeczka"}

Changes are validated (type, allowed values, ranges), written atomically, and refused while the
app is running a test or making reports. The open app shows them within about a second.

Registered for this project in .mcp.json:
    {"mcpServers": {"sonicfire": {"command": "<repo>/.venv/Scripts/python.exe",
                                  "args": ["<repo>/tools/sonicfire_mcp.py"]}}}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sonicfire import APP_VERSION  # noqa: E402
from sonicfire.core import settings_api  # noqa: E402

PROTOCOL = "2025-06-18"

TOOLS = [
    {
        "name": "get_settings",
        "description": (
            "Read SonicFire Test Bench settings. Keys look like 'setup.fo_drop_c', 'setup.fuel', "
            "'vax.port', 'cam_b.profile'. Give `key` for one setting, `prefix` (e.g. 'setup.fo_' for "
            "flame-out detection, 'setup.search_' for the extinguish search, 'cam_b.' for the thermal "
            "camera) for a group, or nothing for all. details=true adds default, type, allowed values, "
            "range and a short note for each. Also says whether the app is open and busy."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "One setting, e.g. 'setup.amplitude_pct'"},
                "prefix": {"type": "string", "description": "Only keys starting with this, e.g. 'setup.fo_'"},
                "details": {"type": "boolean", "description": "Include default, type, choices, range, note"},
            },
        },
    },
    {
        "name": "set_settings",
        "description": (
            "Change one or more SonicFire settings at once (all or nothing). `changes` maps keys to new "
            "values, e.g. {\"setup.fo_drop_c\": 60, \"setup.search_ramp_s\": 40, \"setup.fuel\": \"świeczka\"}. "
            "Values are checked against the setting's type, allowed values and range. Refused while a test "
            "or report is running. The open app shows the new values within about a second; changed ports or "
            "cameras need a reconnect in the app."),
        "inputSchema": {
            "type": "object",
            "properties": {"changes": {"type": "object", "description": "{key: new value}"}},
            "required": ["changes"],
        },
    },
]


def _text(obj, error=False):
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=1)}],
            "isError": error}


def get_settings(args: dict):
    key, prefix, details = args.get("key"), args.get("prefix") or "", bool(args.get("details"))
    rows = settings_api.describe(key or prefix)
    if key:
        rows = [r for r in rows if r["key"] == key]
        if not rows:
            return _text({"error": f"Unknown setting {key!r}"}, True)
        return _text({"app": settings_api.app_status(), "setting": rows[0]})
    if not rows:
        return _text({"error": f"No settings start with {prefix!r}"}, True)
    settings = rows if details else {r["key"]: r["value"] for r in rows}
    return _text({"app": settings_api.app_status(), "settings": settings})


def set_settings(args: dict):
    changes = args.get("changes")
    if not isinstance(changes, dict):
        return _text({"error": "`changes` must be an object like {\"setup.fo_drop_c\": 60}"}, True)
    try:
        done = settings_api.set_values(changes)
    except ValueError as e:
        return _text({"error": str(e), "changed": []}, True)
    st = settings_api.app_status()
    note = ("The open app will show the new values within about a second." if st["running"] else
            "The app is not open: the new values are used the next time it starts.")
    return _text({"changed": done, "note": note})


HANDLERS = {"get_settings": get_settings, "set_settings": set_settings}


def handle(msg: dict):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:                     # notification (e.g. notifications/initialized): no reply
        return None
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        result = {"protocolVersion": version, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "sonicfire-settings", "version": APP_VERSION},
                  "instructions": "Read and change SonicFire Test Bench settings. Use get_settings with a "
                                  "prefix and details=true to discover keys, then set_settings."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        fn = HANDLERS.get(params.get("name"))
        if fn is None:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32602, "message": f"Unknown tool {params.get('name')!r}"}}
        try:
            result = fn(params.get("arguments") or {})
        except Exception as e:          # noqa: BLE001 - report, never crash the server
            result = _text({"error": f"{type(e).__name__}: {e}"}, True)
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    out = sys.stdout.buffer
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(msg)
        if reply is not None:
            out.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
            out.flush()


if __name__ == "__main__":
    main()
