"""HIKMICRO Mini2 V2 raw UVC framing (256x344 YUY2 carrier).

The first 192 rows are little-endian uint16 sensor counts; remaining rows are
preserved as metadata. These counts are NOT Celsius. See docs/HIKMICRO-Mini2-V2.md.
"""
from __future__ import annotations

from dataclasses import dataclass
import cv2
import numpy as np

WIDTH, HEIGHT, IMAGE_HEIGHT, FPS = 256, 344, 192, 25
FRAME_BYTES = WIDTH * HEIGHT * 2
PROFILE = "hikmicro_mini2_v2"
LABEL = "HIKMICRO Mini2 V2"


@dataclass(frozen=True)
class Mini2Frame:
    payload: bytes

    def __post_init__(self):
        if len(self.payload) != FRAME_BYTES:
            raise ValueError(f"Mini2 V2 expected {FRAME_BYTES} raw bytes, got {len(self.payload)}")

    @property
    def words(self):
        return np.frombuffer(self.payload, dtype="<u2").reshape(HEIGHT, WIDTH)

    @property
    def pixels(self):
        return self.words[:IMAGE_HEIGHT]

    @property
    def addline(self):
        return self.payload[IMAGE_HEIGHT * WIDTH * 2:(IMAGE_HEIGHT + 2) * WIDTH * 2]

    def preview(self, palette="inferno") -> np.ndarray:
        pixels = self.pixels
        low, high = np.percentile(pixels, [1, 99])
        if high <= low:
            gray = np.zeros(pixels.shape, dtype=np.uint8)
        else:
            gray = np.clip((pixels.astype(np.float32) - low) * 255.0 / (high - low), 0, 255).astype(np.uint8)
        if palette == "gray":
            return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        if palette not in ("inferno", "turbo"):
            raise ValueError(f"Unknown thermal palette: {palette}")
        return cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO if palette == "inferno" else cv2.COLORMAP_TURBO)


def decode_opencv_frame(frame: np.ndarray) -> Mini2Frame:
    """Accept byte/word carriers only; reject RGB conversion and other layouts."""
    arr = np.asarray(frame)
    if arr.dtype == np.uint8:
        shapes = ((FRAME_BYTES,), (1, FRAME_BYTES), (HEIGHT, WIDTH * 2), (HEIGHT, WIDTH, 2))
        if arr.shape not in shapes:
            raise ValueError(f"Mini2 V2 needs unconverted 256x344 YUY2 bytes; got {arr.shape}")
        payload = np.ascontiguousarray(arr).tobytes()
    elif arr.dtype.kind == "u" and arr.dtype.itemsize == 2 and arr.shape == (HEIGHT, WIDTH):
        payload = arr.astype("<u2", copy=False).tobytes()
    else:
        raise ValueError(f"Mini2 V2 raw format unsupported: {arr.shape}, {arr.dtype}")
    return Mini2Frame(payload)


def is_mini2(settings) -> bool:
    if settings.profile == PROFILE:
        return True
    if settings.profile != "auto":
        return False
    name = settings.device.split(":", 1)[-1].lower().replace(" ", "")
    return "mini2" in name and ("hikmicro" in name or "v2" in name)


matches = is_mini2


def channels(frame: Mini2Frame):
    """(suffix, value, unit, group) live channels; raw counts only, never Celsius."""
    pixels = frame.pixels
    return [(f"IR raw {n}", float(v), "counts", "thermal_raw")
            for n, v in (("min", pixels.min()), ("max", pixels.max()), ("mean", pixels.mean()))]


def open_capture(index, backend="auto"):
    """Negotiate raw YUY2 and validate actual bytes before accepting a backend.

    index: one device index for every backend, or {"msmf": i, "dshow": j} (see topdon.open_capture)."""
    choices = {"msmf": cv2.CAP_MSMF, "dshow": cv2.CAP_DSHOW}
    if backend not in ("auto", *choices):
        raise ValueError(f"Unsupported Mini2 capture backend: {backend}")
    names = ["msmf", "dshow"] if backend == "auto" else [backend]
    errors = []
    for name in names:
        cap = cv2.VideoCapture(index[name] if isinstance(index, dict) else index, choices[name])
        try:
            if not cap.isOpened():
                raise RuntimeError("could not open device")
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"YUY2"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
            cap.set(cv2.CAP_PROP_FPS, FPS)
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
            for _ in range(8):
                ok, frame = cap.read()
                if ok and frame is not None:
                    decoded = decode_opencv_frame(frame)
                    return cap, decoded, name
            raise RuntimeError("no frames received")
        except Exception as exc:
            cap.release()
            errors.append(f"{name}: {exc}")
    raise RuntimeError("Mini2 V2 raw capture failed. Close Analyzer/Viewer and check camera selection. " + "; ".join(errors))


def recording_metadata():
    return {"profile": PROFILE, "width": WIDTH, "height": HEIGHT, "image_height": IMAGE_HEIGHT,
            "dtype": "<u2", "bytes_per_frame": FRAME_BYTES, "requested_fps": FPS,
            "carrier_fourcc": "YUY2", "pixel_unit": "raw counts", "calibrated": False,
            "preview": "per-frame 1st/99th percentile normalization; no Celsius conversion",
            "orientation": "raw data unrotated; preview follows camera rotation"}
