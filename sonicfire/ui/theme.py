from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPalette

ASSETS = Path(__file__).resolve().parent / "assets"

BG = "#11151a"
PANEL = "#181e25"
PANEL_2 = "#1f262e"
PANEL_3 = "#27303a"
BORDER = "#2a333d"
BORDER_HI = "#3d4a57"
TEXT = "#d9dfe6"
MUTED = "#8a96a3"
DISABLED = "#5d6875"
ACCENT = "#e8590c"
ACCENT_HI = "#ff7a2e"
OK = "#2f9e44"
WARN = "#f08c00"
ERR = "#e03131"
INFO = "#1c7ed6"

PLOT_COLORS = ["#ff6b1a", "#339af0", "#51cf66", "#cc5de8", "#fcc419", "#22b8cf", "#f06595", "#94d82d"]

STATE_COLORS = {
    "ok": OK, "connected": OK, "stale": WARN, "connecting": WARN,
    "error": ERR, "disconnected": "#4a5562",
}

# spacing scale (px) and type scale (pt) used across the UI
SP_XS, SP_S, SP_M, SP_L, SP_XL = 4, 8, 12, 16, 24
FS_SMALL, FS_BODY, FS_TITLE = 8, 9.5, 11


def _url(name: str) -> str:
    return (ASSETS / name).as_posix()


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / "sonicfire.ico")) if (ASSETS / "sonicfire.ico").exists() else QIcon()


QSS = f"""
* {{ font-family: "Segoe UI", "Inter", sans-serif; font-size: {FS_BODY}pt; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER_HI}; padding: 4px 6px; }}
QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; padding: 2px 4px; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: 4px; background: transparent; }}
QMenuBar::item:selected {{ background: {PANEL_2}; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER_HI}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px; border-radius: 3px; }}
QMenu::item:selected {{ background: {PANEL_3}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QStatusBar {{ background: {BG}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {MUTED}; font-size: {FS_SMALL + 0.5}pt; }}
QSplitter::handle {{ background: {BG}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_HI}; border-radius: 4px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: #55646f; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_HI}; border-radius: 4px; min-width: 36px; }}
QScrollBar::handle:horizontal:hover {{ background: #55646f; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QFrame#card, QGroupBox {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px;
}}
QGroupBox {{ margin-top: 16px; padding: 18px 10px 10px 10px; }}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 12px; padding: 0 6px;
    color: {ACCENT}; font-weight: 700; font-size: {FS_SMALL + 0.5}pt;
}}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#section {{ color: {MUTED}; font-size: {FS_SMALL}pt; font-weight: 700; }}
QLabel#cardTitle {{ font-weight: 600; font-size: 10pt; }}
QLabel#readout {{ font-family: "Consolas", monospace; color: {TEXT}; font-size: 9pt; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 5px; padding: 4px 8px; min-height: 20px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover, QPlainTextEdit:hover {{
    border-color: {BORDER_HI};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {ACCENT};
}}
QLineEdit[invalid="true"] {{ border: 1px solid {ERR}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled, QPlainTextEdit:disabled {{
    color: {DISABLED}; background: {PANEL}; border-color: {BORDER};
}}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{ border: none; width: 22px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url({_url("chevron_down.png")}); width: 10px; height: 10px; }}
QComboBox::down-arrow:disabled {{ image: none; }}
QComboBox QAbstractItemView {{
    background: {PANEL}; border: 1px solid {BORDER_HI}; outline: 0; padding: 2px;
    selection-background-color: {PANEL_3}; selection-color: {TEXT};
}}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; }}

QPushButton {{
    background: {PANEL_2}; border: 1px solid {BORDER_HI}; border-radius: 5px; padding: 5px 14px; min-height: 20px;
}}
QPushButton:hover {{ border-color: #55646f; background: {PANEL_3}; }}
QPushButton:pressed {{ background: {BG}; }}
QPushButton:focus {{ border: 1px solid {ACCENT}; }}
QPushButton:disabled {{ color: {DISABLED}; background: {PANEL}; border: 1px solid {BORDER}; }}
QPushButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton:checked:hover {{ background: {ACCENT_HI}; }}
/* primary: start */
QPushButton#start {{
    background: {OK}; border: 1px solid #3fae54; color: white; font-weight: 700; font-size: {FS_TITLE}pt; padding: 7px 22px;
}}
QPushButton#start:hover {{ background: #37b24d; }}
QPushButton#start:pressed {{ background: #2b8a3e; }}
QPushButton#start:focus {{ border: 2px solid #b2f2bb; }}
QPushButton#start:disabled {{ background: #1f3326; border: 1px solid #2a4a33; color: #7fa48a; }}
/* danger: stop */
QPushButton#stop {{
    background: {ERR}; border: 1px solid #f05252; color: white; font-weight: 700; font-size: {FS_TITLE}pt; padding: 7px 22px;
}}
QPushButton#stop:hover {{ background: #f03e3e; }}
QPushButton#stop:pressed {{ background: #c92a2a; }}
QPushButton#stop:focus {{ border: 2px solid #ffc9c9; }}
QPushButton#stop:disabled {{ background: #3a2226; border: 1px solid #54303a; color: #a47f84; }}
/* event buttons */
QPushButton#flame {{ background: #4a1f1c; border: 1px solid #a8392b; color: #ffd8cc; font-weight: 700; padding: 7px 14px; }}
QPushButton#flame:hover {{ background: #5f2722; border-color: #d44a38; }}
QPushButton#flame:disabled {{ background: {PANEL}; border: 1px solid {BORDER}; color: {DISABLED}; }}
QPushButton#tool {{ padding: 3px 8px; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER_HI}; border-radius: 4px; background: {BG}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({_url("check.png")}); }}
QCheckBox:disabled {{ color: {DISABLED}; }}

QProgressBar {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER_HI}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; border: 2px solid {PANEL}; }}
QSlider::handle:horizontal:hover {{ background: {ACCENT_HI}; }}
QSlider::handle:horizontal:focus {{ border: 2px solid #ffd8a8; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}

QFrame#header {{ background: {PANEL}; border-bottom: 2px solid {ACCENT}; }}
QFrame#headerSep {{ background: {BORDER}; border: none; max-width: 1px; min-width: 1px; }}
QLabel#brand {{ color: {ACCENT}; font-size: 15pt; font-weight: 800; }}
QLabel#brandSub {{ color: {MUTED}; font-size: {FS_SMALL - 0.5}pt; font-weight: 600; }}
QLabel#bigFreq {{ font-family: "Consolas", monospace; font-size: 22pt; font-weight: 700; color: {ACCENT}; }}
QLabel#bigTime {{ font-family: "Consolas", monospace; font-size: 15pt; font-weight: 700; }}
QLabel#programText {{ font-size: {FS_TITLE}pt; font-weight: 600; }}
QLabel#badge {{ border-radius: 4px; padding: 1px 8px; font-weight: 700; font-size: {FS_SMALL}pt; }}

QFrame#tile {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QLabel#tileTitle {{ color: {MUTED}; font-size: {FS_SMALL - 0.5}pt; font-weight: 700; }}
QLabel#tileValue {{ font-family: "Consolas", monospace; font-size: 16pt; font-weight: 600; }}
QLabel#tileUnit {{ color: {MUTED}; font-size: 9pt; }}

QPlainTextEdit#log {{ font-family: "Consolas", monospace; font-size: 8.5pt; background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QDialog {{ background: {PANEL}; }}
QTextBrowser {{ background: {BG}; border: 1px solid {BORDER}; padding: 8px; }}
"""


def apply(app):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [
        (QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, BG),
        (QPalette.AlternateBase, PANEL), (QPalette.Text, TEXT), (QPalette.Button, PANEL_2),
        (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#ffffff"),
        (QPalette.ToolTipBase, PANEL_2), (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, "#5c6773"),
    ]:
        pal.setColor(role, QColor(col))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(DISABLED))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(DISABLED))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(DISABLED))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
