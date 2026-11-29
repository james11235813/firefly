"""Generate the Firefly project wiring schematics (SVG + PNG).

Run from any folder:
    python generate_schematics.py            # all drawings
    python generate_schematics.py 1 3        # only drawings 1 and 3

Requires: schemdraw (>= 0.19), matplotlib.  Output goes next to this script.

Sources of the pin numbers (keep these in sync when the firmware changes):
  1. firmware/esp32_max6675/src/main.cpp + platformio.ini, README.md "Thermocouples"
  2. firmware/esp32_igniter/src/main.cpp + firmware/esp32_igniter/README.md
  3. README.md "Hardware", docs/VAX1030-protocol-guide.md, project notes
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import schemdraw  # noqa: E402
import schemdraw.elements as elm  # noqa: E402

OUT = Path(__file__).resolve().parent
FONT = "DejaVu Sans"
schemdraw.config(font=FONT, fontsize=11, lw=1.6, bgcolor="white")

# wire colours
C_GND = "#222222"
C_3V3 = "#d62728"
C_5V = "#d62728"
C_SCK = "#1f77b4"
C_SO = "#2ca02c"
C_CS = "#8e44ad"
C_SIG = "#e67e22"
C_TCP = "#b8860b"   # thermocouple + (ANSI yellow, darkened for print)
C_TCN = "#c0392b"   # thermocouple - (ANSI red)
C_USB = "#555555"
C_BOX = "#333333"
F_MCU = "#e8f0fb"
F_MOD = "#eef7ee"
F_PC = "#f2f2f2"
F_NOTE = "#fffbe6"
F_REL = "#fdf0e6"


# ---------------------------------------------------------------- helpers
def box(d, x1, y1, x2, y2, fill=None, ls="-", lw=1.6, color=C_BOX):
    d.add(elm.Rect(corner1=(x1, y1), corner2=(x2, y2), fill=fill, ls=ls, lw=lw).at((0, 0)).theta(0).color(color))


def text(d, x, y, s, ha="center", va="center", size=11, color="black", rot=0):
    lab = elm.Label().at((x, y)).label(s, halign=ha, valign=va, fontsize=size, color=color,
                                       rotate=rot)
    d.add(lab)


def wire(d, pts, color="black", ls="-", lw=None, arrow=None):
    for i, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
        ln = elm.Line().at(a).to(b).color(color)
        if ls != "-":
            ln = ln.linestyle(ls)
        if lw:
            ln = ln.linewidth(lw)
        if arrow == "end" and i == len(pts) - 2:
            ln = elm.Arrow().at(a).to(b).color(color)
            if ls != "-":
                ln = ln.linestyle(ls)
        if arrow == "both" and len(pts) == 2:
            ln = elm.Arrow(double=True).at(a).to(b).color(color)
        d.add(ln)


def dot(d, xy, color="black"):
    d.add(elm.Dot(radius=0.09).at(xy).color(color))


def save(d, name):
    d.save(str(OUT / f"{name}.svg"))
    d.save(str(OUT / f"{name}.png"), dpi=200)
    print("saved", name)


# ------------------------------------------------- 1. ESP32 + 5x MAX6675
ESP_SPI = [("GND", "GND", C_GND), ("3V3", "3V3", C_3V3),
           ("GPIO18", "SCK", C_SCK), ("GPIO19", "SO (MISO)", C_SO)]
CS_PINS = [4, 16, 17, 21, 22]           # CS1..CS5, from esp32_max6675/src/main.cpp


def drawing_termopary():
    d = schemdraw.Drawing(show=False)
    # --- title
    text(d, -8, 5.2, "Firefly — sonda temperatury: ESP32 + 5 × MAX6675 "
         "(termopary typu K)", ha="left", size=17)
    text(d, -8, 4.1, "Wspólne SCK i SO, osobny CS dla każdego modułu; zasilanie 3V3; "
         "dane do komputera przez USB (port szeregowy 115200 baud)", ha="left", size=11.5,
         color="#444")

    # --- ESP32 box, pins on the right edge
    ex1, ex2, etop, ebot = 0.0, 5.4, 1.9, -9.4
    box(d, ex1, etop, ex2, ebot, fill=F_MCU, lw=2)
    text(d, (ex1 + ex2) / 2, 1.25, "ESP32 DevKit", size=13)
    text(d, (ex1 + ex2) / 2, 0.75, "(płytka esp32dev)", size=9.5, color="#444")
    ys = {"GND": 0.0, "3V3": -1.0, "GPIO18": -2.0, "GPIO19": -3.0}
    cs_y = [-4.5, -5.5, -6.5, -7.5, -8.5]
    for gp, _, _c in ESP_SPI:
        text(d, ex2 - 0.15, ys[gp], gp, ha="right", size=10.5)
    for i, gp in enumerate(CS_PINS):
        text(d, ex2 - 0.15, cs_y[i], f"GPIO{gp}", ha="right", size=10.5)
    # USB on the left side + LED note
    text(d, ex1 + 0.15, -4.0, "USB", ha="left", size=10.5)
    text(d, ex1 + 0.15, -8.2, "LED GPIO2\n(wbudowany,\nsynchr. kamer)", ha="left", size=8.5,
         color="#444")

    # --- PC
    box(d, -8.0, -2.6, -3.2, -5.4, fill=F_PC)
    text(d, -5.6, -3.6, "Laptop / PC", size=12)
    text(d, -5.6, -4.5, "aplikacja SonicFire", size=9.5, color="#444")
    wire(d, [(-3.2, -4.0), (ex1, -4.0)], color=C_USB, lw=3)
    text(d, -1.6, -3.7, "kabel USB", size=9.5, color=C_USB, va="bottom")
    text(d, -1.6, -4.3, "zasilanie 5 V\n+ dane", size=8.5, color=C_USB, va="top")

    # --- geometry of the right part
    bus_x = {"SO (MISO)": 11.4, "SCK": 12.4, "3V3": 13.4, "GND": 14.4}
    lane_x = [10.2, 9.4, 8.6, 7.8, 7.0]         # CS1..CS5 vertical lanes
    mx1, mx2 = 16.8, 21.4                        # module box
    m_top0, m_step = -3.6, 5.6                   # module 1 first pin y, module pitch
    pin_dy = {"GND": 0.0, "VCC": -0.8, "SCK": -1.6, "CS": -2.4, "SO": -3.2}
    bus_of = {"GND": "GND", "VCC": "3V3", "SCK": "SCK", "SO": "SO (MISO)"}
    col_of = {"GND": C_GND, "VCC": C_3V3, "SCK": C_SCK, "SO": C_SO, "CS": C_CS}
    last_top = m_top0 - 4 * m_step

    # ESP32 -> buses (horizontal), then bus verticals down to the last module
    for gp, net, col in ESP_SPI:
        y = ys[gp]
        bx = bus_x[net]
        wire(d, [(ex2, y), (bx, y)], color=col)
        text(d, ex2 + 0.25, y + 0.08, net, ha="left", va="bottom", size=9.5, color=col)
        mod_pin = {"GND": "GND", "3V3": "VCC", "SCK": "SCK", "SO (MISO)": "SO"}[net]
        wire(d, [(bx, y), (bx, last_top + pin_dy[mod_pin])], color=col)

    # ESP32 CS pins -> lanes -> module CS
    for i in range(5):
        y0 = cs_y[i]
        lx = lane_x[i]
        ty = m_top0 - i * m_step + pin_dy["CS"]
        wire(d, [(ex2, y0), (lx, y0), (lx, ty), (mx1, ty)], color=C_CS)
        text(d, ex2 + 0.25, y0 + 0.08, f"CS{i + 1}", ha="left", va="bottom", size=9.5,
             color=C_CS)

    # modules
    for i in range(5):
        top = m_top0 - i * m_step
        box(d, mx1, top + 1.35, mx2, top - 3.75, fill=F_MOD, lw=2)
        text(d, (mx1 + mx2) / 2 + 0.25, top + 0.85, f"MAX6675  #{i + 1}", size=12)
        for p, dy in pin_dy.items():
            y = top + dy
            text(d, mx1 + 0.15, y, p, ha="left", size=10)
            if p == "CS":
                dot(d, (mx1, y), C_CS)
                continue
            bx = bus_x[bus_of[p]]
            wire(d, [(bx, y), (mx1, y)], color=col_of[p])
            dot(d, (bx, y), col_of[p])
            dot(d, (mx1, y), col_of[p])
        # thermocouple terminals
        yp, yn = top - 0.8, top - 2.4
        text(d, mx2 - 0.3, yp, "T+", ha="right", size=10)
        text(d, mx2 - 0.3, yn, "T−", ha="right", size=10)
        jx, jy = mx2 + 3.0, (yp + yn) / 2
        wire(d, [(mx2, yp), (mx2 + 1.2, yp), (jx, jy)], color=C_TCP, lw=2.4)
        wire(d, [(mx2, yn), (mx2 + 1.2, yn), (jx, jy)], color=C_TCN, lw=2.4)
        dot(d, (mx2, yp), C_TCP)
        dot(d, (mx2, yn), C_TCN)
        d.add(elm.Dot(radius=0.16).at((jx, jy)).color("black"))
        text(d, jx + 0.35, jy + 0.3, f"termopara K  nr {i + 1}  (t{i + 1})", ha="left",
             size=10.5)
        text(d, jx + 0.35, jy - 0.35, "spoina pomiarowa przy płomieniu", ha="left", size=9,
             color="#555")
    # keep a right margin for the long thermocouple labels
    text(d, mx2 + 12.0, m_top0, " ", size=4)

    # --- pin table under the ESP32
    tx, ty = -8.0, -11.0
    rows = [("Sygnał", "ESP32", "MAX6675 (każdy)"),
            ("SCK (wspólny)", "GPIO18", "SCK"),
            ("SO / MISO (wspólny)", "GPIO19", "SO"),
            ("CS1 … CS5", "GPIO4, 16, 17, 21, 22", "CS (osobno)"),
            ("Zasilanie", "3V3", "VCC"),
            ("Masa", "GND", "GND"),
            ("Dioda synchr.", "GPIO2 (LED na płytce)", "—")]
    colw = [4.6, 5.0, 3.6]
    rh = 0.75
    tw = sum(colw)
    box(d, tx, ty + 0.55, tx + tw, ty - rh * len(rows) + 0.25, fill="white")
    text(d, tx, ty + 1.2, "Przypisanie pinów (firmware esp32_max6675)", ha="left", size=12)
    for r, row in enumerate(rows):
        y = ty - r * rh
        x = tx + 0.2
        for c, cell in enumerate(row):
            text(d, x, y, cell, ha="left", size=10 if r else 10.5,
                 color="black" if r else "#1a3d7c")
            x += colw[c]
        if r == 0:
            wire(d, [(tx, y - rh / 2), (tx + tw, y - rh / 2)], color="#999", lw=1)

    # --- notes / legend
    nx, ny = -8.0, -17.6
    box(d, nx, ny + 0.6, nx + tw, ny - 7.0, fill=F_NOTE, lw=1.2)
    notes = [
        "Uwagi",
        "• SPI (VSPI) 1 MHz, tryb 0; odczyt wszystkich modułów",
        "   co 250 ms (4 Hz), rozdzielczość 0,25 °C.",
        "• 115200 baud. Komendy z PC: start / stop / status.",
        "   Po „start” LED GPIO2 błyska 100 ms (t = 0",
        "   dla kamer), potem dane CSV: ms,t1,…,t5.",
        "• „nan” = termopara rozwarta lub brak modułu.",
        "• Polaryzacja termopary: T+ / T− jak na module",
        "   (przy złej polaryzacji temperatura maleje).",
        "• Kropka = połączenie. Przecięcie bez kropki",
        "   = brak połączenia.",
    ]
    for k, s in enumerate(notes):
        text(d, nx + 0.25, ny - k * 0.66, s, ha="left", size=12 if k == 0 else 10,
             color="#1a3d7c" if k == 0 else "black")

    # legend of colours
    lx, ly = -8.0, -26.0
    text(d, lx, ly, "Kolory przewodów:", ha="left", size=10.5)
    items = [("GND", C_GND), ("3V3", C_3V3), ("SCK", C_SCK), ("SO", C_SO), ("CS", C_CS)]
    x = lx
    for k, (n, c) in enumerate(items):
        yy = ly - 0.8 - (k // 3) * 0.7
        xx = lx + (k % 3) * 4.4
        wire(d, [(xx, yy), (xx + 1.2, yy)], color=c, lw=2.5)
        text(d, xx + 1.4, yy, n, ha="left", size=10)
    yy = ly - 0.8 - 2 * 0.7
    wire(d, [(lx, yy), (lx + 1.2, yy)], color=C_TCP, lw=2.5)
    wire(d, [(lx, yy - 0.15), (lx + 1.2, yy - 0.15)], color=C_TCN, lw=2.5)
    text(d, lx + 1.4, yy - 0.07, "termopara K: T+ / T−", ha="left", size=10)

    text(d, -8, last_top - 6.6, "Źródło: firmware/esp32_max6675/src/main.cpp, "
         "platformio.ini, README.md (sekcja Termopary)", ha="left", size=9, color="#666")
    save(d, "esp32_termopary")


# ------------------------------------------------------------ 2. igniter
C_LIGHT = "#7f4f24"   # lighter battery circuit


def text_mono(d, x, y, s, size=10, color="black"):
    d.add(elm.Label().at((x, y)).label(s, halign="left", valign="center", fontsize=size,
                                       color=color, font="DejaVu Sans Mono"))


def drawing_zapalarka():
    d = schemdraw.Drawing(show=False)
    text(d, -9, 7.0, "Firefly — zapalarka: ESP32 + moduł przekaźnika + zapalarka "
         "łukowa", ha="left", size=17)
    text(d, -9, 6.0, "Przekaźnik (styki COM–NO) zastępuje przycisk zapalarki; ESP32 steruje "
         "nim z komputera przez port szeregowy", ha="left", size=11.5, color="#444")

    # --- PC + ESP32
    box(d, -9.0, 0.9, -4.6, -1.7, fill=F_PC)
    text(d, -6.8, -0.05, "Laptop / PC", size=12)
    text(d, -6.8, -0.85, "aplikacja SonicFire", size=9.5, color="#444")
    wire(d, [(-4.6, -0.4), (0, -0.4)], color=C_USB, lw=3)
    text(d, -2.3, -0.1, "kabel USB", size=9.5, color=C_USB, va="bottom")
    text(d, -2.3, -0.7, "zasilanie 5 V\n+ dane", size=8.5, color=C_USB, va="top")

    ex1, ex2 = 0.0, 5.6
    box(d, ex1, 4.0, ex2, -5.0, fill=F_MCU, lw=2)
    text(d, (ex1 + ex2) / 2, 3.35, "ESP32 DevKit", size=13)
    text(d, ex1 + 0.15, -0.4, "USB", ha="left", size=10.5)
    y_v, y_in, y_g = 2.0, -1.4, -3.6
    text(d, ex2 - 0.15, y_v, "VIN (5 V)", ha="right", size=10.5)
    text(d, ex2 - 0.15, y_in, "GPIO26", ha="right", size=10.5)
    text(d, ex2 - 0.15, y_in - 0.5, "(RELAY_PIN)", ha="right", size=8.5, color="#444")
    text(d, ex2 - 0.15, y_g, "GND", ha="right", size=10.5)
    text(d, ex1 + 0.15, -4.45, "LED GPIO2 = stan wyjścia", ha="left", size=8.5, color="#444")

    # --- relay module (dashed outline)
    rx1, rx2 = 9.4, 22.0
    box(d, rx1, 4.6, rx2, -5.0, fill=F_REL, ls="--", lw=1.6)
    text(d, (rx1 + rx2) / 2, 4.05, "Moduł przekaźnika 5 V (z tranzystorem i diodą)", size=12.5)
    wire(d, [(ex2, y_v), (rx1, y_v)], color=C_5V)
    wire(d, [(ex2, y_in), (rx1, y_in)], color=C_SIG)
    wire(d, [(ex2, y_g), (rx1, y_g)], color=C_GND)
    text(d, ex2 + 0.25, y_v + 0.08, "+5 V", ha="left", va="bottom", size=9.5, color=C_5V)
    text(d, ex2 + 0.25, y_in + 0.08, "sygnał sterujący", ha="left", va="bottom", size=9.5,
         color=C_SIG)
    text(d, ex2 + 0.25, y_g + 0.08, "GND", ha="left", va="bottom", size=9.5, color=C_GND)
    for y, n, c in [(y_v, "VCC", C_5V), (y_in, "IN", C_SIG), (y_g, "GND", C_GND)]:
        dot(d, (rx1, y), c)
        text(d, rx1 + 0.2, y - 0.38, n, ha="left", size=10)

    # coil + flyback diode + NPN driver
    cx = 15.6
    wire(d, [(rx1, y_v), (cx, y_v)], color=C_5V)
    coil = elm.Inductor2(loops=4).at((cx, y_v)).down().to((cx, 0.0))
    d.add(coil)
    text(d, cx + 0.45, 1.0, "cewka", ha="left", size=9.5)
    dx = 13.9
    wire(d, [(cx, 0.0), (dx, 0.0)])
    d.add(elm.Diode().at((dx, 0.0)).to((dx, y_v)))
    dot(d, (dx, y_v), C_5V)
    dot(d, (cx, 0.0))
    text(d, dx - 0.4, 1.0, "D", ha="right", size=10)
    text(d, dx - 0.4, 0.5, "(gasząca)", ha="right", size=8.5, color="#444")
    q = elm.BjtNpn(circle=True).right().anchor("collector").at((cx, 0.0))
    d.add(q)
    bx_, by_ = q.absanchors["base"]
    ex_, ey_ = q.absanchors["emitter"]
    text(d, cx + 0.5, by_ - 0.1, "T (NPN)", ha="left", size=9.5)
    wire(d, [(rx1, y_in), (10.4, y_in)], color=C_SIG)
    d.add(elm.Resistor().at((10.4, y_in)).to((12.6, y_in)).color(C_SIG))
    text(d, 11.5, y_in - 0.55, "R", size=10)
    wire(d, [(12.6, y_in), (12.6, by_), (bx_, by_)], color=C_SIG)
    wire(d, [(ex_, ey_), (ex_, y_g), (rx1, y_g)], color=C_GND)

    # contacts COM / NO / NC
    px, py = 19.4, 1.0
    y_com, y_no, y_nc = 1.6, -0.6, -2.6
    wire(d, [(rx2, y_com), (px, y_com), (px, py)], color=C_LIGHT)
    dot(d, (px, py), C_LIGHT)
    wire(d, [(px, py), (18.35, -0.45)], color=C_LIGHT, lw=2.2)        # lever (rest = NC)
    no_c, nc_c = (20.4, -0.6), (18.2, -0.6)
    d.add(elm.Dot(radius=0.11, open=True).at(no_c))
    d.add(elm.Dot(radius=0.11, open=True).at(nc_c))
    wire(d, [no_c, (rx2, y_no)], color=C_LIGHT)
    wire(d, [nc_c, (18.2, y_nc), (rx2, y_nc)], color="#999")
    wire(d, [(cx + 0.45, 0.55), (18.85, 0.25)], color="#666", ls="--", lw=1.2)
    text(d, rx2 - 0.15, y_com + 0.35, "COM", ha="right", size=10)
    text(d, rx2 - 0.15, y_no + 0.35, "NO", ha="right", size=10)
    text(d, rx2 - 0.15, y_nc + 0.35, "NC", ha="right", size=10)
    text(d, 20.2, y_nc - 0.55, "NC nieużywany", size=8.5, color="#777")
    for y in (y_com, y_no):
        dot(d, (rx2, y), C_LIGHT)

    # --- lighter
    lx1, lx2 = 25.0, 37.0
    box(d, lx1, 4.6, lx2, -5.0, fill="#fff4f2", ls="--", lw=1.6)
    text(d, (lx1 + lx2) / 2, 4.05, "Zapalarka łukowa (plazmowa)", size=12.5)
    text(d, (lx1 + lx2) / 2, 3.45, "schemat poglądowy jej wnętrza", size=9, color="#555")
    bx = 28.0
    wire(d, [(rx2, y_com), (bx, y_com)], color=C_LIGHT, lw=2.2)
    wire(d, [(rx2, y_no), (bx, y_no)], color=C_LIGHT, lw=2.2)
    text(d, 23.5, y_com + 0.1, "COM", va="bottom", size=9, color=C_LIGHT)
    text(d, 23.5, y_no + 0.1, "NO", va="bottom", size=9, color=C_LIGHT)
    d.add(elm.Button().at((bx, y_no)).to((bx, y_com)).color("#999"))
    dot(d, (bx, y_com), C_LIGHT)
    dot(d, (bx, y_no), C_LIGHT)
    text(d, bx + 0.75, 0.75, "przycisk", ha="left", size=9.5, color="#666")
    text(d, bx + 0.75, 0.25, "zapalarki", ha="left", size=9.5, color="#666")
    text(d, bx + 0.75, -0.25, "(zastąpiony", ha="left", size=8.5, color="#666")
    text(d, bx + 0.75, -0.7, "przez COM–NO)", ha="left", size=8.5, color="#666")
    batx = 34.6
    wire(d, [(bx, y_com), (bx, 2.6), (batx, 2.6), (batx, 1.7)], color=C_LIGHT)
    d.add(elm.BatteryCell().at((batx, 1.7)).to((batx, -0.5)).reverse().color(C_LIGHT))
    text(d, batx + 0.4, 1.45, "+", ha="left", size=11)
    text(d, batx + 0.4, -0.25, "−", ha="left", size=11)
    text(d, batx - 0.6, 0.6, "akumulator", ha="right", size=9.5)
    hv_y1, hv_y2 = -2.2, -4.4
    wire(d, [(batx, -0.5), (batx, hv_y1)], color=C_LIGHT)
    wire(d, [(bx, y_no), (bx, -3.3), (29.0, -3.3)], color=C_LIGHT)
    box(d, 29.0, hv_y1, 35.6, hv_y2, fill="white", lw=1.4)
    text(d, 31.9, -2.95, "przetwornica WN", size=10)
    text(d, 31.9, -3.65, "(generator łuku)", size=9, color="#444")
    # electrodes + arc, outside the lighter outline
    wire(d, [(35.6, -2.9), (38.6, -2.9)], color="#444")
    wire(d, [(35.6, -3.7), (38.6, -3.7)], color="#444")
    zig = [(38.6, -2.9), (38.85, -3.15), (38.55, -3.3), (38.85, -3.5), (38.6, -3.7)]
    wire(d, zig, color="#e74c3c", lw=2.2)
    text(d, 39.3, -2.95, "łuk na końcówce", ha="left", size=10)
    text(d, 39.3, -3.6, "(obok knota świecy)", ha="left", size=9, color="#444")

    # --- notes
    nx, ny = -9.0, -6.4
    box(d, nx, ny + 0.5, 15.0, ny - 5.8, fill=F_NOTE, lw=1.2)
    text(d, nx + 0.3, ny, "Komendy z PC (115200 baud, jedna na linię, wielkość liter dowolna)",
         ha="left", size=11.5, color="#1a3d7c")
    cmds = [("ON", "załącz na 3000 ms (domyślnie)", "OK ON 3000"),
            ("ON <ms>", "załącz na <ms>, 1…10000", "OK ON <ms>"),
            ("OFF", "wyłącz natychmiast", "OK OFF"),
            ("PING", "test połączenia", "PONG")]
    for k, (c, s, r) in enumerate(cmds):
        text_mono(d, nx + 0.5, ny - 0.9 - k * 0.65, f"{c:<8} {s:<31} → {r}", size=9.5)
    safe = ["• Twardy limit 10 s (MAX_ON_MS): po czasie wyjście wyłącza się samo",
            "   i ESP32 wypisuje „OFF timeout”; każde ON liczy czas od nowa.",
            "• Przy starcie pin jest ustawiany na OFF jako pierwsza czynność w setup()."]
    for k, s in enumerate(safe):
        text(d, nx + 0.3, ny - 3.75 - k * 0.65, s, ha="left", size=10)

    hx = 16.0
    box(d, hx, ny + 0.5, 42.0, ny - 5.8, fill="white", lw=1.2)
    text(d, hx + 0.3, ny, "Uwagi sprzętowe", ha="left", size=11.5, color="#1a3d7c")
    hw = ["• ACTIVE_HIGH = 1 (domyślnie): GPIO26 = HIGH → przekaźnik załączony.",
          "   Dla modułu aktywnego stanem niskim ustaw ACTIVE_HIGH 0 w main.cpp.",
          "• Gołej cewki przekaźnika nie wolno podłączać do GPIO: potrzebny tranzystor",
          "   i dioda gasząca (flyback) — dlatego moduł przekaźnika, a nie sam przekaźnik.",
          "• W czasie resetu ESP32 GPIO26 chwilowo „wisi” — moduł powinien mieć rezystor",
          "   ściągający zgodny z poziomem aktywnym.",
          "• Prąd zapalarki płynie tylko przez styki COM–NO; ESP32 go nie zasila.",
          "• Do sprawdzenia: czy wejście IN modułu 5 V reaguje na 3,3 V z GPIO."]
    for k, s in enumerate(hw):
        text(d, hx + 0.3, ny - 0.85 - k * 0.65, s, ha="left", size=10)
    text(d, -9, ny - 6.6, "Źródło: firmware/esp32_igniter/src/main.cpp i README.md "
         "(RELAY_PIN 26, ACTIVE_HIGH 1, MAX_ON_MS 10000)", ha="left", size=9, color="#666")
    save(d, "esp32_zapalarka")


# ---------------------------------------------------- 3. system overview
class _Shapes(elm.Element):
    """Free-form polygons / circles / arcs in absolute drawing coordinates."""

    def __init__(self, segs):
        super().__init__()
        self.segments.extend(segs)


def shapes(d, *segs):
    d.add(_Shapes(list(segs)).at((0, 0)).theta(0))


def poly(pts, fill=None, color="black", lw=1.6, ls="-", closed=True, z=None):
    return schemdraw.segments.SegmentPoly(pts, closed=closed, fill=fill, color=color, lw=lw,
                                          ls=ls, zorder=z)


def circle(c, r, fill=None, color="black", lw=1.6, z=None):
    return schemdraw.segments.SegmentCircle(c, r, fill=fill, color=color, lw=lw, zorder=z)


def arc(c, w, h, t1, t2, color="black", lw=1.6):
    return schemdraw.segments.SegmentArc(c, w, h, theta1=t1, theta2=t2, color=color, lw=lw)


def badge(d, x, y, n, r=0.36):
    shapes(d, circle((x, y), r, fill="#1a3d7c", color="#1a3d7c", z=3))
    text(d, x, y, str(n), size=10, color="white")


C_BT = "#1f5fbf"
C_SPK = "#7f4f24"
C_TAP = "#e67e22"


def drawing_system():
    d = schemdraw.Drawing(show=False)
    text(d, -2.0, 19.6, "Firefly — połączenia całego stanowiska", ha="left",
         size=18)
    text(d, -2.0, 18.5, "Wszystkie czujniki przez hub USB do laptopa (wspólny zegar); tor "
         "mocy: zasilacz → miernik VAX-1030 → wzmacniacz → głośnik → nakładka → świeca",
         ha="left", size=11.5, color="#444")

    # --- laptop + hub
    box(d, -2.0, 12.6, 6.0, 7.6, fill=F_PC, lw=2)
    text(d, 2.0, 11.6, "Laptop (Windows)", size=13)
    text(d, 2.0, 10.6, "aplikacja SonicFire", size=10.5)
    text(d, 2.0, 10.0, "Test Bench", size=10.5)
    text(d, 2.0, 9.0, "nagrywa wszystko", size=9, color="#444")
    text(d, 2.0, 8.5, "na wspólnym zegarze", size=9, color="#444")
    hx1, hx2 = 9.0, 11.2
    box(d, hx1, 16.3, hx2, 2.7, fill="#e9e9e9", lw=2)
    text(d, (hx1 + hx2) / 2, 9.5, "Hub USB", size=12, rot=90)
    wire(d, [(6.0, 10.1), (hx1, 10.1)], color=C_USB, lw=3.2)
    text(d, 7.5, 10.35, "USB", va="bottom", size=9.5, color=C_USB)

    devs = [
        ("TOPDON TC001 — kamera termowizyjna", "USB, UVC"),
        ("Kamera wideo USB", "UVC, w Windows „USB Camera” (0BDA:5830)"),
        ("ESP32 + 5 × MAX6675 — termopary K", "USB-UART, 115200 baud (rysunek 1)"),
        ("ESP32 + przekaźnik — zapalarka", "USB-UART, 115200 baud (rysunek 2)"),
        ("Voltcraft SL-451 — miernik poziomu dźwięku", "USB, chip CP2102, 9600 baud"),
        ("Adapter USB-UART — odczyt VAX-1030", "tylko RX + GND, 57600 baud 8N1"),
    ]
    dx1, dx2 = 13.4, 23.4
    dev_y = [15.2, 12.9, 10.6, 8.3, 6.0, 3.7]
    for i, ((t1, t2), y) in enumerate(zip(devs, dev_y)):
        box(d, dx1, y + 0.9, dx2, y - 0.9, fill=F_MOD if i in (2, 3) else F_MCU, lw=1.8)
        badge(d, dx1 + 0.55, y, i + 1)
        text(d, dx1 + 1.15, y + 0.3, t1, ha="left", size=10.5)
        text(d, dx1 + 1.15, y - 0.38, t2, ha="left", size=9, color="#444")
        wire(d, [(hx2, y), (dx1, y)], color=C_USB, lw=2.4)
        dot(d, (hx2, y), C_USB)

    # --- scene panel
    sx1, sx2, sy1, sy2 = 26.0, 46.0, 2.0, 16.3
    box(d, sx1, sy2, sx2, sy1, fill="#fbfbfb", ls="--", lw=1.4, color="#777")
    text(d, sx1 + 0.3, sy2 - 0.55, "Ustawienie przy świecy (widok z boku, poglądowo, nie w skali)",
         ha="left", size=11, color="#1a3d7c")
    ax = 7.2                       # acoustic axis height
    # speaker in sealed box
    shapes(d,
           poly([(27.0, 4.4), (31.4, 4.4), (31.4, 10.0), (27.0, 10.0)], fill="#d9c7b0",
                color="#5a3d1e", lw=2),
           poly([(30.0, ax - 0.5), (31.4, ax - 1.9), (31.4, ax + 1.9), (30.0, ax + 0.5)],
                fill="#555", color="#222", lw=1.4),
           poly([(29.4, ax - 0.45), (30.0, ax - 0.45), (30.0, ax + 0.45), (29.4, ax + 0.45)],
                fill="#333", color="#222", lw=1.2))
    text(d, 29.0, 9.5, "głośnik", size=9.5)
    text(d, 29.0, 9.0, "Lanzar MAXP64", size=9)
    text(d, 28.6, 5.4, "skrzynka", size=9)
    text(d, 28.6, 4.9, "zamknięta ok. 20 l", size=8.5)
    # 3D printed front end / nozzle
    shapes(d, poly([(31.4, ax - 1.9), (33.0, ax - 1.9), (34.6, ax - 0.45), (34.6, ax + 0.45),
                    (33.0, ax + 1.9), (31.4, ax + 1.9)], fill="#cfe3f7", color="#1f4f8f",
                   lw=1.8))
    text(d, 33.0, ax + 2.6, "nakładka / dysza", size=9.5, color="#1f4f8f")
    text(d, 33.0, ax + 2.1, "(druk 3D)", size=9, color="#1f4f8f")
    # sound
    for k in range(3):
        shapes(d, arc((35.3 + 0.55 * k, ax), 0.7, 1.4, -55, 55, color="#1f4f8f", lw=1.6))
    text(d, 36.3, ax + 1.25, "dźwięk", size=9, color="#1f4f8f")
    # candle
    cx = 40.0
    shapes(d,
           poly([(cx - 0.6, 3.1), (cx + 0.6, 3.1), (cx + 0.6, ax - 1.0), (cx - 0.6, ax - 1.0)],
                fill="#fdf6e3", color="#888", lw=1.6),
           poly([(cx, ax - 1.0), (cx, ax - 0.6)], closed=False, color="#222", lw=2),
           poly([(cx, ax - 0.75), (cx + 0.35, ax - 0.35), (cx + 0.3, ax + 0.25),
                 (cx, ax + 1.0), (cx - 0.3, ax + 0.25), (cx - 0.35, ax - 0.35)],
                fill="#ffb347", color="#e67e22", lw=1.4))
    text(d, cx, 2.55, "świeca", size=9.5)
    # distance
    d.add(elm.Arrow(double=True).at((34.6, 3.4)).to((cx - 0.75, 3.4)).color("#555"))
    text(d, (34.6 + cx - 0.75) / 2, 3.5, "ok. 1,2 m", va="bottom", size=9, color="#555")
    # 1 thermal camera + 2 camera, looking at the flame
    for n, x0, lab in [(1, 33.6, "TC001"), (2, 41.6, "kamera")]:
        shapes(d, poly([(x0, 13.0), (x0 + 2.2, 13.0), (x0 + 2.2, 14.2), (x0, 14.2)],
                       fill="#e8f0fb", color="#333"))
        badge(d, x0 - 0.5, 13.6, n, r=0.3)
        text(d, x0 + 1.1, 13.6, lab, size=9)
        wire(d, [(x0 + 1.1, 13.0), (cx, ax + 0.9)], color="#888", ls=":", lw=1.4)
    # 3 thermocouples near the flame (from the right)
    for k, (yy, tx) in enumerate([(ax + 1.3, cx + 0.25), (ax + 0.6, cx + 0.45),
                                  (ax + 0.05, cx + 0.5)]):
        wire(d, [(44.5, 10.0 - 0.25 * k), (tx, yy)], color=C_TCP, lw=1.6)
        shapes(d, circle((tx, yy), 0.08, fill="black"))
    badge(d, 44.9, 10.0 - 0.25, 3, r=0.3)
    text(d, 42.0, 11.3, "termopary K przy płomieniu", size=9)
    # 4 igniter tip next to the wick
    shapes(d, poly([(cx + 0.55, ax - 0.75), (43.5, 5.0), (44.6, 5.0), (44.6, 5.6),
                    (43.6, 5.6), (cx + 0.6, ax - 0.55)], fill="#bbb", color="#555", lw=1.2))
    badge(d, 45.1, 5.3, 4, r=0.3)
    text(d, 42.8, 4.4, "końcówka zapalarki przy knocie", size=9)
    # 5 SL-451 microphone near the outlet
    mic = (35.2, 5.0)
    shapes(d, circle(mic, 0.22, fill="#333", color="#333"),
           poly([(mic[0] + 0.05, mic[1] - 0.2), (mic[0] + 0.3, 4.1)], closed=False,
                color="#333", lw=2))
    badge(d, 34.4, 4.6, 5, r=0.3)
    text(d, 35.9, 5.15, "mikrofon SL-451", ha="left", size=9)
    text(d, 35.9, 4.65, "przy wylocie", ha="left", size=9)

    # --- power chain (bottom row)
    py_t, py_b = -2.0, -5.0
    pm = (py_t + py_b) / 2
    blocks = [(-2.0, 5.0, "Zasilacz 48 V DC", "(typ S-350)"),
              (8.5, 15.5, "VAX-1030 — moduł", "pomiarowy (bocznik)"),
              (18.5, 24.5, "Wzmacniacz", "ZK-3002")]
    for x1, x2, t1, t2 in blocks:
        box(d, x1, py_t, x2, py_b, fill="#f6eee0", lw=2)
        text(d, (x1 + x2) / 2, pm + 0.35, t1, size=11)
        text(d, (x1 + x2) / 2, pm - 0.4, t2, size=10, color="#444")
    for (xa, xb) in [(5.0, 8.5), (15.5, 18.5)]:
        wire(d, [(xa, pm + 0.3), (xb, pm + 0.3)], color=C_5V, lw=2.2)
        wire(d, [(xa, pm - 0.3), (xb, pm - 0.3)], color=C_GND, lw=2.2)
        text(d, (xa + xb) / 2, pm + 0.45, "+48 V", va="bottom", size=9, color=C_5V)
        text(d, (xa + xb) / 2, pm - 0.45, "−", va="top", size=10, color=C_GND)
    d.add(elm.Arrow().at((1.5, -6.6)).to((1.5, py_b)).color("#444"))
    text(d, 1.8, -6.1, "sieć 230 V AC", ha="left", size=9, color="#444")
    # amplifier -> speaker
    wire(d, [(24.5, pm), (29.2, pm), (29.2, 4.4)], color=C_SPK, lw=2.4)
    text(d, 25.0, pm + 0.15, "przewód głośnikowy", ha="left", va="bottom", size=9,
         color=C_SPK)
    # VAX display + UART tap
    box(d, 8.5, 1.6, 15.5, 0.0, fill="#f6eee0", lw=1.6)
    text(d, 12.0, 1.05, "VAX-1030 — wyświetlacz", size=10)
    text(d, 12.0, 0.45, "(zostaje podłączony, odpytuje moduł)", size=8.5, color="#444")
    wire(d, [(12.0, 0.0), (12.0, py_t)], color="#333", lw=2)
    tap = (12.0, -1.0)
    wire(d, [(16.6, dev_y[5] - 0.9), (16.6, tap[1]), tap], color=C_TAP, lw=2)
    dot(d, tap, C_TAP)
    text(d, 17.0, 1.4, "RX adaptera ← TX modułu:", ha="left", size=9, color=C_TAP)
    text(d, 17.0, 0.85, "MCU pin 42 / SOIC-8 pin 4 (DI)", ha="left", size=9, color=C_TAP)
    text(d, 17.0, 0.3, "GND ← masa logiki / SOIC-8 pin 5", ha="left", size=9, color=C_TAP)
    text(d, 17.0, -0.25, "TX, VCC adaptera — niepodłączone", ha="left", size=9,
         color=C_TAP)
    text(d, 11.8, -1.5, "łącze wyświetlacz–moduł", ha="right", size=8.5, color="#444")

    # --- audio: laptop -> amplifier (Bluetooth now, AUX optional)
    wire(d, [(-2.0, 8.6), (-3.2, 8.6), (-3.2, -7.4), (21.5, -7.4)], color=C_BT, ls="--",
         lw=2)
    d.add(elm.Arrow().at((21.5, -7.4)).to((21.5, py_b)).color(C_BT).linestyle("--"))
    text(d, 4.0, -7.25, "sygnał audio z laptopa → wejście wzmacniacza: Bluetooth "
         "(używany we wszystkich pomiarach od T15)", ha="left", va="bottom", size=9.5,
         color=C_BT)
    text(d, 4.0, -7.6, "alternatywnie kabel AUX (jack 3,5 mm) — nieużywany, bo sterownik Waves MaxxAudio "
         "ograniczał moc", ha="left", va="top", size=9, color=C_BT)

    # --- legend
    lx, ly = 30.5, -2.2
    text(d, lx, ly + 0.2, "Legenda", ha="left", size=11, color="#1a3d7c")
    items = [("USB", C_USB, "-", 2.6), ("zasilanie 48 V DC (+ / −)", C_5V, "-", 2.2),
             ("przewód głośnikowy", C_SPK, "-", 2.4), ("podsłuch UART (tylko odbiór)", C_TAP,
                                                     "-", 2.0),
             ("Bluetooth / audio", C_BT, "--", 2.0), ("pole widzenia kamery", "#888", ":", 1.4)]
    for k, (n, c, ls, lw) in enumerate(items):
        xx = lx + (k % 2) * 8.0
        yy = ly - 0.8 - (k // 2) * 0.65
        wire(d, [(xx, yy), (xx + 1.4, yy)], color=c, ls=ls, lw=lw)
        text(d, xx + 1.7, yy, n, ha="left", size=9.5)
    text(d, -2.0, -9.2, "Szczegóły: README.md (sekcja Sprzęt) i docs/VAX1030-protocol-guide.md.", ha="left", size=8.5, color="#666")
    save(d, "polaczenia_systemu")


if __name__ == "__main__":
    which = set(sys.argv[1:]) or {"1", "2", "3"}
    if "1" in which:
        drawing_termopary()
    if "2" in which:
        drawing_zapalarka()
    if "3" in which:
        drawing_system()
