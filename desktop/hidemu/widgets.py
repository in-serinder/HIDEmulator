"""Small custom widgets: toggle switch, pills, log view, device rows."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QAbstractButton, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget, QFrame, QHBoxLayout,
)

from . import theme


def _c(hex_color: str, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


class ToggleSwitch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self.isEnabled():
            track = _c(theme.ACCENT) if self.isChecked() else _c("#2B3545")
            knob = _c("#F4F7FB") if self.isChecked() else _c("#9AA6B8")
        else:
            track = _c("#1E2634")
            knob = _c("#4A5568")
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1, 2, 42, 20), 10, 10)
        x = 24 if self.isChecked() else 4
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, 5, 14, 14))
        p.end()


class Pill(QLabel):
    def __init__(self, text: str = "", tone: str = "muted", parent=None):
        super().__init__(text, parent)
        self.setObjectName("pill")
        self.setAlignment(Qt.AlignCenter)
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class StatusDot(QWidget):
    def __init__(self, color: str = theme.DIM, size: int = 10, parent=None):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)

    def set_color(self, color: str) -> None:
        if color != self._color:
            self._color = color
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(1, 1, self.width() - 2, self.height() - 2)
        p.end()


class ModeButton(QPushButton):
    """Two-line segmented mode button, custom painted."""

    def __init__(self, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hovered = self.underMouse() and self.isEnabled()
        if not self.isEnabled():
            bg, border, title_c, sub_c = _c(theme.PANEL, 120), _c(theme.BORDER), _c(theme.DIM), _c(theme.DIM)
        elif self.isChecked():
            bg = _c(theme.ACCENT, 38)
            border = _c(theme.ACCENT, 180)
            title_c = _c(theme.TEXT)
            sub_c = _c(theme.MUTED)
        elif hovered:
            bg = _c(theme.PANEL_HI, 220)
            border = _c(theme.BORDER_HI)
            title_c = _c(theme.TEXT)
            sub_c = _c(theme.MUTED)
        else:
            bg = _c(theme.PANEL, 0)
            border = _c(theme.BORDER)
            title_c = _c("#B9C3D3")
            sub_c = _c(theme.DIM)
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 8, 8)

        f_title = QFont(self.font())
        f_title.setPixelSize(12)
        f_title.setBold(True)
        p.setFont(f_title)
        p.setPen(title_c)
        p.drawText(QRectF(4, 7, self.width() - 8, 18), Qt.AlignHCenter | Qt.AlignVCenter, self.title)

        f_sub = QFont(self.font())
        f_sub.setPixelSize(10)
        p.setFont(f_sub)
        p.setPen(sub_c)
        p.drawText(QRectF(4, 27, self.width() - 8, 20), Qt.AlignHCenter | Qt.AlignVCenter, self.subtitle)
        p.end()


class LogView(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setMaximumBlockCount(1500)
        self.setFrameShape(QFrame.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._auto_scroll = True

    def set_auto_scroll(self, enabled: bool) -> None:
        self._auto_scroll = enabled

    def add_input(self, ts: str, text: str) -> None:
        safe_text = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html = (
            f'<span style="color:{theme.DIM}">{ts}</span>&nbsp;&nbsp;'
            f'<span style="color:{theme.TEXT}">{safe_text}</span>'
        )
        self.appendHtml(html)
        if self._auto_scroll:
            sb = self.verticalScrollBar()
            sb.setValue(sb.maximum())

    def add_line(self, ts: str, tag: str, tag_color: str, text: str) -> None:
        safe_tag = (tag or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        safe_text = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html = (
            f'<span style="color:{theme.DIM}">{ts}</span>&nbsp;&nbsp;'
            f'<span style="color:{tag_color}; font-weight:600">{safe_tag}</span>'
            + (f'&nbsp;&nbsp;<span style="color:{theme.TEXT}">{safe_text}</span>' if safe_text else "")
        )
        self.appendHtml(html)
        if self._auto_scroll:
            sb = self.verticalScrollBar()
            sb.setValue(sb.maximum())


class DeviceRow(QWidget):
    def __init__(self, title: str, sub: str, tag: str, state: str, dot: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(10)

        self.dot = StatusDot(dot, 9)
        lay.addWidget(self.dot, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.title = QLabel(title)
        self.title.setStyleSheet(
            f"font-family:{theme.MONO}; font-size:12px; font-weight:600; color:{theme.TEXT}; background:transparent;")
        self.sub = QLabel(sub)
        self.sub.setStyleSheet(f"font-size:10px; color:{theme.MUTED}; background:transparent;")
        col.addWidget(self.title)
        col.addWidget(self.sub)
        lay.addLayout(col, 1)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(1)
        self.tag = QLabel(tag)
        self.tag.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.tag.setStyleSheet(
            f"font-size:10px; font-weight:700; color:{theme.ACCENT_HI}; letter-spacing:1px; background:transparent;")
        self.state = QLabel(state)
        self.state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.state.setStyleSheet(f"font-size:10px; color:{theme.MUTED}; background:transparent;")
        right.addWidget(self.tag)
        right.addWidget(self.state)
        lay.addLayout(right, 0)

    def update_row(self, sub: str, tag: str, state: str, dot: str) -> None:
        self.sub.setText(sub)
        self.tag.setText(tag)
        self.state.setText(state)
        self.dot.set_color(dot)
