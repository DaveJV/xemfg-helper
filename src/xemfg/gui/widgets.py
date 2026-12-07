"""Shared v2 building blocks: status badges, filter rail button, game list row, small helpers."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from . import art, lifecycle
from .contracts import GameEntry
from .theme import BADGE, C


def label(text: str = "", name: str = "", tone: str = "", wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    lab.setWordWrap(wrap)
    if name:
        lab.setObjectName(name)
    if tone:
        lab.setProperty("tone", tone)
    return lab


def retone(w: QWidget, tone: str) -> None:
    w.setProperty("tone", tone)
    w.style().unpolish(w)
    w.style().polish(w)


def badge(text: str, tone: str) -> QLabel:
    """Status badge: non-interactive, tinted pill, 12px semibold. Never used for actions."""
    fg, bg = BADGE[tone]
    b = QLabel(text)
    b.setTextFormat(Qt.TextFormat.PlainText)
    b.setObjectName("badge")
    b.setProperty("tone", tone)
    b.setStyleSheet(f"QLabel#badge {{ color: {fg}; background: {bg};" +
                    (f" border: 1px solid {C['neutral_bd']};" if tone == "neutral" else "") + " }")
    b.setAlignment(Qt.AlignmentFlag.AlignCenter)
    b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return b


def clear_layout(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
        elif it.layout():
            clear_layout(it.layout())


def hline() -> QFrame:
    f = QFrame()
    f.setObjectName("divider")
    f.setFixedHeight(1)
    return f


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


class FilterButton(QAbstractButton):
    """Action-list item with a trailing counter. text() reads 'Installed (4)'."""

    def __init__(self, key: str, name: str):
        super().__init__()
        self.key, self.name, self.count = key, name, 0
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("filter_" + key)
        self.set_count(0)

    def set_count(self, n: int):
        self.count = n
        self.setText(f"{self.name} ({n})")
        self.setAccessibleName(self.text())
        self.update()

    def sizeHint(self):
        return QSize(160, 36)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        if self.isChecked():
            p.setBrush(QColor(C["sel"]))
        elif self.underMouse():
            p.setBrush(QColor(C["raised"]))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(C["focus"]), 2) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.drawRoundedRect(r, 6, 6)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(C["bar"]))
            p.drawRoundedRect(r.left() + 1, r.top() + 8, 3, r.height() - 16, 1.5, 1.5)
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.Weight.DemiBold if self.isChecked() else QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(QColor(C["text"] if self.isChecked() or self.underMouse() else C["muted"]))
        p.drawText(r.adjusted(14, 0, -52, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.name)
        cf = QFont(f)
        cf.setPixelSize(12)
        cf.setWeight(QFont.Weight.DemiBold)
        p.setFont(cf)
        fm = p.fontMetrics()
        txt = str(self.count)
        w = max(24, fm.horizontalAdvance(txt) + 14)
        pill = QRect(r.right() - w - 8, r.top() + (r.height() - 20) // 2, w, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#323847" if self.isChecked() else C["muted_bg"]))
        p.drawRoundedRect(pill, 10, 10)
        p.setPen(QColor(C["text"] if self.isChecked() else C["muted"]))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, txt)


def tile(game: GameEntry, width: int, height: int, dpr: float = 1.0, *, header: bool = False):
    """Local game artwork when the scan found some (existing artwork service), else the drawn placeholder."""
    path = game.art_header if header else game.art_portrait
    return art.picture(path, game.title, game.art_seed, width, height, dpr)


class Row(QWidget):
    """Library list row: cover, title, then status badges and an optional one-line reason."""

    def __init__(self, g: GameEntry, view: lifecycle.View, dpr: float = 1.0, check: str = ""):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 10, 6)
        lay.setSpacing(12)
        if check:
            cb = QLabel("✓" if check == "on" else "")
            cb.setObjectName("rowCheck")
            cb.setFixedSize(18, 18)
            cb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cb.setStyleSheet("QLabel#rowCheck { border-radius: 4px; font-size: 12px; font-weight: 700; " +
                             (f"background: {C['accent']}; border: 1px solid {C['accent']}; color: white; }}"
                              if check == "on" else f"background: {C['raised']}; border: 1px solid #5a6475; }}"))
            lay.addWidget(cb)
        t = QLabel()
        t.setPixmap(tile(g, 32, 44, dpr))
        lay.addWidget(t)
        col = QVBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)
        title = label(g.title, "", wrap=False)
        title.setStyleSheet("font-weight: 600;")
        title.setMinimumWidth(10)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setToolTip(g.title)
        title.setText(self.fontMetrics().elidedText(g.title, Qt.TextElideMode.ElideRight, 230))
        col.addWidget(title)
        line = QHBoxLayout()
        line.setSpacing(6)
        used = 0
        for i_, (t_, tone) in enumerate(view.badges):
            bd = badge(t_, tone)
            if i_ and used + bd.sizeHint().width() > 262:
                break  # the detail page always shows every badge
            used += bd.sizeHint().width() + 6
            line.addWidget(bd)
        self.reason = None
        if view.reason and len(view.badges) == 1 and view.state != lifecycle.READ_ONLY:
            self.reason = label("", "caption", wrap=False)
            self.reason.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.reason.setMinimumWidth(10)
            self.reason.setToolTip(view.headline)
            self.reason.setText(self.reason.fontMetrics().elidedText(view.reason, Qt.TextElideMode.ElideRight,
                                                                     max(40, 258 - used)))
            line.addWidget(self.reason, 1)
        else:
            line.addStretch(1)
        col.addLayout(line)
        lay.addLayout(col, 1)


def button(text: str, name: str = "", aid: str = "") -> QPushButton:
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if aid:
        b.setProperty("aid", aid)
    return b
