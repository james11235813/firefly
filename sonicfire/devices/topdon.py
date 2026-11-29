"""TOPDON TC001 (InfiRay P2 family) raw UVC framing (256x384 YUY2 carrier).

The camera sends one 256x384 frame at 25 fps that is two images stacked:

* rows   0-191: the camera's own 8-bit visible-style image (YUYV, camera AGC)
* rows 192-383: 256x192 little-endian uint16 thermal words, unit 1/64 Kelvin

Celsius = word / 64 - 273.15 (default high-gain range, about -20..150 °C).
See docs/TOPDON-TC001.md for sources and limitations.
"""
from __future__ import annotations

from dataclasses import dataclass
import cv2
import numpy as np

WIDTH, HEIGHT, IMAGE_HEIGHT, FPS = 256, 384, 192, 25
FRAME_BYTES = WIDTH * HEIGHT * 2
PROFILE = "topdon_tc001"
LABEL = "TOPDON TC001"
THERMAL_ARCHIVE = True      # recorded as a lossless thermal-only archive (see thermal_archive.py)
THERMAL_OFFSET = IMAGE_HEIGHT * WIDTH * 2
USB_ID = (0x0BDA, 0x5830)   # VID, PID (Windows usually names it just "USB Camera")


def raw_to_celsius(words) -> np.ndarray:
    return np.asarray(words, dtype=np.float32) / 64.0 - 273.15


@dataclass(frozen=True)
class TC001Frame:
    payload: bytes

    def __post_init__(self):
        if len(self.payload) != FRAME_BYTES:
            raise ValueError(f"TC001 expected {FRAME_BYTES} raw bytes, got {len(self.payload)}")

    @property
    def visible(self) -> np.ndarray:
        """Top half: the camera's 8-bit image as (192, 256, 2) YUYV bytes."""
        return np.frombuffer(self.payload, dtype=np.uint8, count=IMAGE_HEIGHT * WIDTH * 2).reshape(IMAGE_HEIGHT, WIDTH, 2)

    @property
    def pixels(self) -> np.ndarray:
        """Bottom half: (192, 256) uint16 thermal words (1/64 K)."""
        return np.frombuffer(self.payload, dtype="<u2", offset=IMAGE_HEIGHT * WIDTH * 2).reshape(IMAGE_HEIGHT, WIDTH)

    @property
    def celsius(self) -> np.ndarray:
        return raw_to_celsius(self.pixels)

    def stats(self) -> dict[str, float]:
        c = self.celsius
        h = IMAGE_HEIGHT // 2
        return {"max": float(c.max()), "min": float(c.min()), "mean": float(c.mean()),
                "center": float(c[h - 1:h + 1, WIDTH // 2 - 1:WIDTH // 2 + 1].mean())}

    def preview(self, palette="inferno") -> np.ndarray:
        """Colourised thermal data (per-frame 1st/99th percentile stretch)."""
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


def decode_opencv_frame(frame: np.ndarray) -> TC001Frame:
    """Accept unconverted byte carriers only; reject RGB-converted frames and other layouts."""
    arr = np.asarray(frame)
    if arr.dtype != np.uint8:
        raise ValueError(f"TC001 raw format unsupported: {arr.shape}, {arr.dtype}")
    shapes = ((FRAME_BYTES,), (1, FRAME_BYTES), (HEIGHT, WIDTH * 2), (HEIGHT, WIDTH, 2))
    if arr.shape not in shapes:
        raise ValueError(f"TC001 needs unconverted 256x384 YUY2 bytes; got {arr.shape}")
    return TC001Frame(np.ascontiguousarray(arr).tobytes())


def matches(settings) -> bool:
    if settings.profile == PROFILE:
        return True
    if settings.profile != "auto":
        return False
    name = settings.device.split(":", 1)[-1].lower().replace(" ", "")
    return any(k in name for k in ("tc001", "topdon", "p2pro", "infiray"))


def channels(frame: TC001Frame):
    """(suffix, value, unit, group) live channels in °C.

    IR max joins the "temperature" group: it is drawn with the thermocouples, counts toward
    the Tmax tile, reports and auto flame-out. Min/mean/centre are logged separately.
    """
    return [(f"IR {n} temp", v, "°C", "temperature" if n == "max" else "thermal_camera")
            for n, v in frame.stats().items()]


def open_capture(index, backend="auto"):
    """Negotiate raw 256x384 and validate actual bytes before accepting a backend.

    index: one device index for every backend, or {"msmf": i, "dshow": j} - Windows numbers
    the same camera differently in Media Foundation and DirectShow."""
    choices = {"msmf": cv2.CAP_MSMF, "dshow": cv2.CAP_DSHOW}
    if backend not in ("auto", *choices):
        raise ValueError(f"Unsupported TC001 capture backend: {backend}")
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
            last = None
            for _ in range(8):
                ok, frame = cap.read()
                if ok and frame is not None:
                    try:
                        return cap, decode_opencv_frame(frame), name
                    except ValueError as exc:
                        last = exc
            raise RuntimeError(str(last) if last else "no frames received")
        except Exception as exc:
            cap.release()
            errors.append(f"{name}: {exc}")
    raise RuntimeError("TC001 raw capture failed. Close TOPDON TC View and check camera selection. " + "; ".join(errors))


def recording_metadata():
    return {"profile": PROFILE, "width": WIDTH, "height": HEIGHT, "image_height": IMAGE_HEIGHT,
            "dtype": "<u2", "bytes_per_frame": FRAME_BYTES, "requested_fps": FPS,
            "carrier_fourcc": "YUY2",
            "layout": "rows 0-191 camera image (YUYV bytes); rows 192-383 thermal uint16 little-endian",
            "thermal_byte_offset": IMAGE_HEIGHT * WIDTH * 2,
            "pixel_unit": "1/64 K", "celsius_formula": "word / 64 - 273.15", "calibrated": True,
            "calibration_note": "camera factory calibration, default (high-gain) range; emissivity not corrected",
            "preview": "thermal half, per-frame 1st/99th percentile normalization",
            "orientation": "raw data unrotated; preview follows camera rotation"}
