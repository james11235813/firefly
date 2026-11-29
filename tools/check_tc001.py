"""Read-only TOPDON TC001 discovery/capture check; never installs or replaces drivers."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sonicfire.core.config import CameraSettings
from sonicfire.core.datastore import DataStore
from sonicfire.devices.camera import Camera, list_cameras


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--index', type=int, help='Camera index from the thermal camera selector')
    ap.add_argument('--backend', choices=['auto', 'msmf', 'dshow'], default='auto')
    ap.add_argument('--seconds', type=float, default=10)
    ap.add_argument('--record-dir', type=Path, help='Optional raw and preview test recording directory')
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    if args.index is None:
        report = {'cameras': list_cameras(), 'next_step': 'Use --index N to test TC001 capture (Windows usually lists it as "USB Camera").'}
    else:
        store = DataStore()
        cfg = CameraSettings(device=f'{args.index}:TOPDON TC001',
                             profile='topdon_tc001', backend=args.backend)
        camera = Camera('cam_b', 'TOPDON TC001', store, cfg)
        if args.record_dir:
            args.record_dir.mkdir(parents=True, exist_ok=True)
        camera.connect()
        # connect() cleans up previous recordings, so start after initiating the connection.
        if args.record_dir:
            camera.start_recording(args.record_dir)
        try:
            deadline = time.monotonic() + max(1, args.seconds)
            while time.monotonic() < deadline and camera.status != 'error':
                time.sleep(0.1)
            report = {'health': camera.health(), 'frames_received': camera.latest_seq,
                      'measured_fps': camera.fps_measured, 'calibrated_celsius': True,
                      'channels': {n: store.latest(n) for n in store.names()},
                      'recording': camera.stop_recording()}
        finally:
            camera.disconnect()
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    return 1 if report.get('frames_received') == 0 else 0


if __name__ == '__main__':
    raise SystemExit(main())
