"""Read-only inventory, plus optional listen-only protocol check on one port."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--device", choices=["sl451", "vax1030"])
    ap.add_argument("--port", help="COM port to listen to (never sends commands)")
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    if bool(args.device) != bool(args.port):
        ap.error("--device and --port must be supplied together")
    from serial.tools import list_ports
    report = {"serial_ports": [
        {"port": p.device, "description": p.description, "vid": p.vid, "pid": p.pid,
         "serial_number": p.serial_number} for p in list_ports.comports()
    ]}
    if sys.platform == "win32":
        command = ("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB*' } | "
                   "Select-Object Status,Class,FriendlyName,InstanceId | ConvertTo-Json")
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command],
                                    capture_output=True, text=True, timeout=25,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                report["usb_inventory_error"] = result.stderr.strip()
            else:
                report["usb_devices"] = json.loads(result.stdout or "[]")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            report["usb_inventory_error"] = str(exc)
    if not report["serial_ports"]:
        report["next_step"] = ("No serial ports detected. SL-451: power on, check the USB data cable, "
                               "then the CP210x driver. VAX-1030: connect the verified passive UART "
                               "or RS-485 adapter and keep the original display polling.")
    if args.port:
        import serial
        from sonicfire.devices.sl451 import SL451Parser
        from sonicfire.devices.vax1030 import VAX1030Parser, open_passive_serial
        parser = SL451Parser() if args.device == "sl451" else VAX1030Parser()
        capture = {"device": args.device, "port": args.port, "bytes_received": 0,
                   "readings": 0, "sample": None, "hex_prefix": ""}
        report["capture"] = capture
        try:
            connection = (open_passive_serial(args.port) if args.device == "vax1030" else
                          serial.Serial(args.port, 9600, timeout=0.2))
            with connection as ser:
                end = time.monotonic() + max(0.1, args.seconds)
                while time.monotonic() < end:
                    chunk = ser.read(ser.in_waiting or 1)
                    capture["bytes_received"] += len(chunk)
                    capture["hex_prefix"] = (capture["hex_prefix"] + chunk.hex())[:256]
                    for reading in parser.feed(chunk):
                        if args.device == "sl451" and reading[0] != "spl":
                            continue
                        capture["readings"] += 1
                        capture["sample"] = reading
                    if args.device == "vax1030":
                        capture["validation_counters"] = dict(parser.counters)
        except (OSError, serial.SerialException) as exc:
            capture["error"] = str(exc)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
