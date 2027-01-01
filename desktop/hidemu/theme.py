"""Flat dark theme: palette constants and application stylesheet."""
import os

BG = "#0E1116"
SIDEBAR = "#11151C"
PANEL = "#161B24"
PANEL_HI = "#1B2230"
INPUT = "#0E1219"
BORDER = "#232B38"
BORDER_HI = "#2E3849"
TEXT = "#E7ECF3"
MUTED = "#8B95A7"
DIM = "#5D6778"
ACCENT = "#4C8DFF"
ACCENT_HI = "#6AA0FF"
OK = "#3DD68C"
WARN = "#F0B35B"
ERR = "#FF6470"

FONT = '"Segoe UI", "Microsoft YaHei UI", "Noto Sans CJK SC", "PingFang SC", sans-serif'
MONO = '"Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono", monospace'

QSS = f"""
* {{
    outline: none;
}}
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: {FONT};
    font-size: 13px;
}}
QToolTip {{
    background: {PANEL_HI};
    color: {TEXT};
    border: 1px solid {BORDER_HI};
    padding: 4px 6px;
}}

QFrame#sidebar {{
    background: {SIDEBAR};
    border-right: 1px solid {BORDER};
}}
QFrame#panel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#divider {{
    background: {BORDER};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}

QLabel#brandMark {{
    color: {ACCENT};
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 2px;
}}
QLabel#brandSub {{
    color: {MUTED};
    font-size: 10px;
    letter-spacing: 1px;
}}
QLabel#caption {{
    color: {DIM};
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1.5px;
}}
QLabel#muted {{
    color: {MUTED};
}}
QLabel#dim {{
    color: {DIM};
    font-size: 11px;
}}
QLabel#mono {{
    font-family: {MONO};
    font-size: 12px;
}}
QLabel#title {{
    font-family: {MONO};
    font-size: 17px;
    font-weight: 600;
}}
QLabel#emptyTitle {{
    color: {TEXT};
    font-size: 16px;
    font-weight: 600;
}}

QLabel#pill {{
    border-radius: 9px;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
    background: {PANEL_HI};
    color: {MUTED};
    border: 1px solid {BORDER};
}}
QLabel#pill[tone="ok"] {{
    color: {OK};
    border-color: rgba(61, 214, 140, 0.45);
    background: rgba(61, 214, 140, 0.10);
}}
QLabel#pill[tone="accent"] {{
    color: {ACCENT_HI};
    border-color: rgba(76, 141, 255, 0.5);
    background: rgba(76, 141, 255, 0.12);
}}
QLabel#pill[tone="warn"] {{
    color: {WARN};
    border-color: rgba(240, 179, 91, 0.45);
    background: rgba(240, 179, 91, 0.10);
}}
QLabel#pill[tone="err"] {{
    color: {ERR};
    border-color: rgba(255, 100, 112, 0.45);
    background: rgba(255, 100, 112, 0.10);
}}

QPushButton {{
    background: {PANEL_HI};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: #222A39;
    border-color: {BORDER_HI};
}}
QPushButton:pressed {{
    background: #1A202D;
}}
QPushButton:disabled {{
    color: {DIM};
    background: {PANEL};
    border-color: {BORDER};
}}
QPushButton#primary {{
    background: {ACCENT};
    color: #08111F;
    border: 1px solid {ACCENT};
}}
QPushButton#primary:hover {{
    background: {ACCENT_HI};
    border-color: {ACCENT_HI};
}}
QPushButton#primary:pressed {{
    background: #3B79E6;
}}
QPushButton#primary:disabled {{
    background: #22314E;
    color: #5F7196;
    border-color: #22314E;
}}
QPushButton#ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {MUTED};
    padding: 5px 9px;
}}
QPushButton#ghost:hover {{
    color: {TEXT};
    background: {PANEL_HI};
}}
QPushButton#chip {{
    background: transparent;
    border: 1px solid {BORDER};
    border-radius: 6px;
    color: {MUTED};
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#chip:hover {{
    color: {TEXT};
    border-color: {BORDER_HI};
}}
QPushButton#chip:checked {{
    color: {ACCENT_HI};
    border-color: rgba(76, 141, 255, 0.55);
    background: rgba(76, 141, 255, 0.12);
}}

QPushButton#mode {{
    background: transparent;
    border: 1px solid {BORDER};
    border-radius: 8px;
    color: {MUTED};
    padding: 8px 6px;
    font-size: 12px;
    font-weight: 600;
    text-align: center;
}}
QPushButton#mode:hover {{
    border-color: {BORDER_HI};
    color: {TEXT};
}}
QPushButton#mode:checked {{
    background: rgba(76, 141, 255, 0.14);
    border: 1px solid rgba(76, 141, 255, 0.65);
    color: {TEXT};
}}
QPushButton#mode:disabled {{
    color: {DIM};
    border-color: {BORDER};
    background: transparent;
}}
QPushButton#tab {{
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    color: {MUTED};
    padding: 8px 4px;
    margin-right: 14px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#tab:hover {{
    color: {TEXT};
}}
QPushButton#tab:checked {{
    color: {TEXT};
    border-bottom: 2px solid {ACCENT};
}}

QLineEdit {{
    background: {INPUT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 9px;
    color: {TEXT};
    selection-background-color: rgba(76, 141, 255, 0.35);
}}
QLineEdit:focus {{
    border-color: {ACCENT};
}}
QLineEdit:disabled {{
    color: {DIM};
}}
QLineEdit#small {{
    padding: 5px 8px;
    font-family: {MONO};
    font-size: 11px;
}}

QListWidget {{
    background: transparent;
    border: none;
    padding: 0;
}}
QListWidget::item {{
    border: none;
    border-radius: 8px;
    margin: 0 0 2px 0;
    padding: 0;
}}
QListWidget::item:hover {{
    background: {PANEL};
}}
QListWidget::item:selected {{
    background: rgba(76, 141, 255, 0.14);
}}

QPlainTextEdit {{
    background: transparent;
    border: none;
    padding: 6px 2px;
    font-family: {MONO};
    font-size: 12px;
    color: {TEXT};
    selection-background-color: rgba(76, 141, 255, 0.35);
}}
QPlainTextEdit#ioView {{
    background: {INPUT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 8px;
    font-size: 13px;
}}

QDialog {{
    background: {BG};
}}
QMenu {{
    background: {PANEL_HI};
    border: 1px solid {BORDER_HI};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 18px 6px 10px;
    border-radius: 5px;
    color: {TEXT};
}}
QMenu::item:selected {{
    background: rgba(76, 141, 255, 0.18);
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 6px;
}}

QSlider {{
    background: transparent;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {BORDER};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
    background: {TEXT};
    border: 1px solid {ACCENT};
}}
QSlider::handle:horizontal:disabled {{
    background: {DIM};
    border-color: {BORDER};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER_HI};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #3B475C;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    height: 0;
}}

"""

_CHEVRON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "chevron.svg").replace("\\", "/")

QSS += f"""
QLabel#pageTitle {{
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QComboBox {{
    background: {INPUT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 9px;
    color: {TEXT};
    min-height: 18px;
}}
QComboBox:focus {{
    border-color: {ACCENT};
}}
QComboBox:disabled {{
    color: {DIM};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url({_CHEVRON});
    width: 10px;
    height: 6px;
}}
QComboBox QLineEdit {{
    background: transparent;
    border: none;
    padding: 0;
    color: {TEXT};
}}
QComboBox QAbstractItemView {{
    background: {PANEL_HI};
    border: 1px solid {BORDER_HI};
    color: {TEXT};
    selection-background-color: rgba(76, 141, 255, 0.22);
    selection-color: {TEXT};
    outline: none;
    padding: 4px;
}}
QPushButton#navBtn {{
    background: transparent;
    border: 1px solid {BORDER};
    border-radius: 8px;
    color: {MUTED};
    padding: 7px 12px;
    text-align: left;
    font-weight: 600;
}}
QPushButton#navBtn:hover {{
    color: {TEXT};
    border-color: {BORDER_HI};
    background: {PANEL};
}}
QPushButton#navBtn:checked {{
    color: {ACCENT_HI};
    border-color: rgba(76, 141, 255, 0.6);
    background: rgba(76, 141, 255, 0.12);
}}
"""
