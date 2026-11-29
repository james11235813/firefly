"""Generate the SonicFire app icon (flame + sound waves) as PNG and multi-size ICO.

    python tools/make_icon.py
Writes sonicfire/ui/assets/sonicfire.png (512 px) and sonicfire.ico (16-256 px, PNG-compressed).
Needs only PySide6 (draws offscreen, no display required).
"""
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPainterPath, QPen, QRadialGradient)

ACCENT = "#e8590c"
OUT = Path(__file__).resolve().parents[1] / "sonicfire" / "ui" / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def flame_path(s: float, cx: float, cy: float, w: float, h: float) -> QPainterPath:
    """A flame silhouette centred on cx, spanning w x h, base at cy + h/2."""
    top, bot = cy - h / 2, cy + h / 2
    l, r = cx - w / 2, cx + w / 2
    p = QPainterPath()
    p.moveTo(cx + w * 0.02, top)                                   # tip
    p.cubicTo(cx + w * 0.10, top + h * 0.22, r + w * 0.02, top + h * 0.40, r, top + h * 0.66)
    p.cubicTo(r - w * 0.02, bot - h * 0.04, cx + w * 0.30, bot, cx, bot)
    p.cubicTo(cx - w * 0.30, bot, l + w * 0.02, bot - h * 0.04, l, top + h * 0.64)
    p.cubicTo(l - w * 0.02, top + h * 0.46, cx - w * 0.30, top + h * 0.40, cx - w * 0.16, top + h * 0.22)
    p.cubicTo(cx - w * 0.10, top + h * 0.40, cx - w * 0.14, top + h * 0.44, cx - w * 0.08, top + h * 0.50)
    p.cubicTo(cx - w * 0.04, top + h * 0.28, cx - w * 0.04, top + h * 0.10, cx + w * 0.02, top)
    p.closeSubpath()
    return p


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    S = float(size)
    small = size <= 32

    # background tile
    bg = QLinearGradient(0, 0, 0, S)
    bg.setColorAt(0, QColor("#222b35"))
    bg.setColorAt(1, QColor("#0d1115"))
    m = S * 0.03
    rr = S * 0.22
    p.setPen(QPen(QColor("#33404d"), max(1.0, S * 0.012)))
    p.setBrush(QBrush(bg))
    p.drawRoundedRect(QRectF(m, m, S - 2 * m, S - 2 * m), rr, rr)

    cx, cy = S * 0.5, S * 0.56

    # sound waves: arcs radiating left and right of the flame
    nwaves = 2 if small else 3
    for i in range(nwaves):
        rad = S * (0.245 + 0.085 * i) if not small else S * (0.27 + 0.13 * i)
        alpha = int(255 * (1.0 - 0.30 * i))
        col = QColor(ACCENT)
        col.setAlpha(alpha)
        pen = QPen(col, S * (0.05 if not small else 0.075), Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        box = QRectF(cx - rad, cy - rad, 2 * rad, 2 * rad)
        span = 52 * 16
        p.drawArc(box, -span // 2 + 0, span)                      # right side (0 deg = 3 o'clock)
        p.drawArc(box, 180 * 16 - span // 2, span)                # left side

    # flame (outer)
    fw, fh = S * 0.34, S * 0.52
    outer = flame_path(S, cx, cy - S * 0.01, fw, fh)
    g = QLinearGradient(0, cy - fh / 2, 0, cy + fh / 2)
    g.setColorAt(0.0, QColor("#ffb347"))
    g.setColorAt(0.45, QColor("#f0731a"))
    g.setColorAt(1.0, QColor("#c2410c"))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawPath(outer)

    # inner hot core
    if not small or size >= 24:
        iw, ih = fw * 0.48, fh * 0.50
        inner = flame_path(S, cx + S * 0.004, cy + fh * 0.20, iw, ih)
        rg = QRadialGradient(QPointF(cx, cy + fh * 0.34), ih * 0.7)
        rg.setColorAt(0.0, QColor("#fff4c2"))
        rg.setColorAt(1.0, QColor("#ffc247"))
        p.setBrush(QBrush(rg))
        p.drawPath(inner)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def write_ico(path: Path, sizes) -> None:
    blobs = [(s, png_bytes(render(s))) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b"", b""
    for s, blob in blobs:
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    path.write_bytes(head + entries + data)


def write_glyphs() -> None:
    """Small UI glyphs referenced by the stylesheet (combo-box chevron, check mark)."""
    for name, colour, pts in (("chevron_down.png", "#8a96a3", [(2.5, 4), (6, 8), (9.5, 4)]),
                              ("check.png", "#ffffff", [(2.5, 6.5), (5.2, 9.2), (9.8, 3.5)])):
        s = 4  # supersample
        img = QImage(12 * s, 12 * s, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(colour), 1.8 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        for i, (x, y) in enumerate(pts):
            path.moveTo(x * s, y * s) if i == 0 else path.lineTo(x * s, y * s)
        p.drawPath(path)
        p.end()
        img.scaled(12, 12, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(str(OUT / name))


def main():
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    OUT.mkdir(parents=True, exist_ok=True)
    render(512).save(str(OUT / "sonicfire.png"))
    write_ico(OUT / "sonicfire.ico", SIZES)
    write_glyphs()
    print("wrote", OUT)


if __name__ == "__main__":
    main()
