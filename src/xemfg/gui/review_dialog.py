"""Reusable app-owned dialogs: a compact structured summary over collapsed, selectable detail.

Every string from disk or the backend is shown as literal text, never as markup. The safe button
(Cancel or Close) is the default; a confirming action must be chosen deliberately.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QProxyStyle, QStyle,
                               QLabel, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..core.review import BAD, BLOCKED, CAUTION, INFO, MUTED, OK, READY, WARN, PlanReview, ReviewGroup, ReviewRow
from .theme import C

WIDTH = 720
MIN_SIZE = (460, 240)
TONES = {INFO: C["info"], OK: C["ok"], WARN: C["warn"], BAD: C["bad"]}
STATE_TONES = {READY: "review", CAUTION: "caution", BLOCKED: "blocked"}
_BREAK = "​"  # lets a long path wrap; removed again from anything copied
_LONG = re.compile(r"\S{29,}")


def _breakable(text: str) -> str:
    def split(match: re.Match) -> str:
        pieces = re.sub(r"([\\/_.\-;,=])", "\\1" + _BREAK, match.group(0))
        return re.sub(f"[^{_BREAK}]{{28}}(?=[^{_BREAK}])", lambda m: m.group(0) + _BREAK, pieces)

    return _LONG.sub(split, text)


class TextLabel(QLabel):
    """Wrapped, selectable literal text whose copies are exactly the original characters."""

    def __init__(self, text: str, name: str = "", tone: str = "") -> None:
        super().__init__(_breakable(text))
        self.plain = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(1)
        self.setAccessibleName(text)
        if name:
            self.setObjectName(name)
        if tone in TONES:
            self.setStyleSheet(f"color: {TONES[tone]};")

    def copy(self) -> None:
        text = (self.selectedText() or self.plain).replace(_BREAK, "")
        QGuiApplication.clipboard().setText(text)

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction("Copy", self.copy)
        menu.exec(event.globalPos())


class TechnicalDetails(QWidget):
    """The exact backend text, collapsed until asked for, selectable and copyable."""

    def __init__(self, text: str, *, expanded: bool = False) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        row = QHBoxLayout()
        self.toggle = QToolButton()
        self.toggle.setObjectName("disclosure")
        self.toggle.setText("View technical details")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.copy_button = QPushButton("Copy All")
        self.copy_button.setAutoDefault(False)
        self.copy_button.setAccessibleName("Copy All technical details")
        self.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        row.addWidget(self.toggle)
        row.addStretch(1)
        row.addWidget(self.copy_button)
        col.addLayout(row)
        self.text = QPlainTextEdit(text)
        self.text.setReadOnly(True)
        self.text.setObjectName("technical")
        self.text.setAccessibleName("Technical details")
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.text.setMinimumHeight(220)
        self.text.setTabChangesFocus(True)
        col.addWidget(self.text, 1)
        self.toggle.toggled.connect(self._show)
        self.toggle.setChecked(expanded)
        self._show(expanded)

    def _show(self, on: bool) -> None:
        self.text.setVisible(on)
        self.copy_button.setVisible(on)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)


def _group_card(group) -> QFrame:
    card = QFrame()
    card.setObjectName("panel")
    col = QVBoxLayout(card)
    col.setContentsMargins(16, 12, 16, 12)
    col.setSpacing(8)
    title = TextLabel(group.title, "panelTitle", group.tone)
    col.addWidget(title)
    grid = QGridLayout()
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(8)
    grid.setColumnStretch(0, 5)
    grid.setColumnStretch(1, 6)
    line = 0
    for row in group.rows:
        value = QVBoxLayout()
        value.setSpacing(1)
        if row.value:
            grid.addWidget(TextLabel(row.label, "fieldLabel"), line, 0, Qt.AlignmentFlag.AlignTop)
            value.addWidget(TextLabel(row.value, tone=row.tone))
            if row.note:
                value.addWidget(TextLabel(row.note, "muted"))
            grid.addLayout(value, line, 1, Qt.AlignmentFlag.AlignTop)
        else:  # a statement: it takes the full width
            value.addWidget(TextLabel(row.label, tone=row.tone))
            if row.note:
                value.addWidget(TextLabel(row.note, "muted"))
            grid.addLayout(value, line, 0, 1, 2)
        line += 1
    col.addLayout(grid)
    return card


class _Body(QWidget):
    """Wrapped labels need the height for the real width, not for their narrowest possible one."""

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout is None or not layout.hasHeightForWidth():
            return super().minimumSizeHint()
        return QSize(0, layout.totalMinimumHeightForWidth(max(self.width(), MIN_SIZE[0] - 32)))


class _CancelFirstStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_DialogButtonLayout:
            return int(QDialogButtonBox.ButtonLayout.MacLayout.value)
        return super().styleHint(hint, option, widget, returnData)


class _Dialog(QDialog):
    """Fixed heading and buttons around a body that scrolls only when it does not fit."""

    def __init__(self, title: str, heading: str, sentence: str, parent: QWidget | None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        self.setMinimumSize(*MIN_SIZE)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 16, 16, 16)
        self.column.setSpacing(12)
        self.heading = TextLabel(heading, "pageTitle")
        self.column.addWidget(self.heading)
        self.sentence = TextLabel(sentence, "muted")
        self.sentence.setVisible(bool(sentence))
        self.column.addWidget(self.sentence)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("plain")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = _Body()
        body.setObjectName("scrollBody")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 2, 0)
        self.body.setSpacing(12)
        self.scroll.setWidget(body)
        self.column.addWidget(self.scroll, 1)
        self.buttons = QDialogButtonBox()
        self._layout_style = _CancelFirstStyle()
        self.buttons.setStyle(self._layout_style)  # Cancel on the left, the confirming button on the right

    def finish(self, confirm_label: str, cancel_label: str) -> None:
        self.confirm_button = None
        if confirm_label:
            self.confirm_button = self.buttons.addButton(confirm_label, QDialogButtonBox.ButtonRole.AcceptRole)
            self.confirm_button.setObjectName("primary")
            self.confirm_button.setAutoDefault(False)
            self.safe_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
            self.safe_button.setText(cancel_label)
        else:
            self.safe_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.safe_button.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.column.addWidget(self.buttons)
        self.safe_button.setFocus()

    def _available(self) -> QSize:
        screen = self.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        width, height = area.width() - 48, area.height() - 64
        if self.parentWidget() is not None:
            window = self.parentWidget().window()
            width, height = min(width, window.width() - 32), min(height, window.height() - 32)
        return QSize(max(width, MIN_SIZE[0]), max(height, MIN_SIZE[1]))

    def fit(self) -> None:
        """Size to the content, never beyond the window or screen."""
        limit = self._available()
        width = min(WIDTH, limit.width())
        self.ensurePolished()
        inner = width - 32
        content = self.scroll.widget()
        content.ensurePolished()
        for child in content.findChildren(QWidget):
            child.ensurePolished()
        self.body.activate()
        needed = self.body.totalHeightForWidth(inner) if self.body.hasHeightForWidth() \
            else self.body.totalSizeHint().height()
        fixed = 32 + self.buttons.sizeHint().height() + self.column.spacing() * 3
        for label in (self.heading, self.sentence):
            if not label.isHidden():
                fixed += label.heightForWidth(inner)
        self.resize(width, max(MIN_SIZE[1], min(fixed + needed + 8, limit.height())))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_fitted", False):
            self._fitted = True
            self.fit()
            self._keep_on_screen()

    def _keep_on_screen(self) -> None:
        """Qt placed the dialog for its size before `fit` grew it: centre it again and keep the whole
        frame, buttons included, inside the usable screen."""
        parent = self.parentWidget()
        screen = (parent.screen() if parent is not None else self.screen()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        title = max(self.frameGeometry().height() - self.height(), 32)
        height = self.height() + title
        anchor = parent.window().frameGeometry() if parent is not None else area
        x = anchor.center().x() - self.width() // 2
        y = anchor.center().y() - height // 2
        x = max(area.left(), min(x, area.right() + 1 - self.width()))
        y = max(area.top(), min(y, area.bottom() + 1 - height))
        self.move(x, y)


class ReviewDialog(_Dialog):
    """One `PlanReview`: state and impact, grouped facts, then collapsed technical details."""

    def __init__(self, review: PlanReview, parent: QWidget | None = None, *, title: str = "",
                 expanded: bool = False) -> None:
        super().__init__(title or "Review Game Changes", review.heading, review.sentence, parent)
        self.review = review
        self.state_box = QFrame()
        self.state_box.setObjectName("statusBox")
        self.state_box.setProperty("tone", STATE_TONES.get(review.state, ""))
        box = QVBoxLayout(self.state_box)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(2)
        box.addWidget(TextLabel(review.state_label, "statusTitle"))
        if review.impact:
            box.addWidget(TextLabel(review.impact))
        self.body.addWidget(self.state_box)
        self.cards = []
        for group in review.groups:
            card = _group_card(group)
            self.cards.append(card)
            self.body.addWidget(card)
        self.details = None
        if review.technical:
            self.details = TechnicalDetails(review.technical, expanded=expanded)
            self.details.toggle.toggled.connect(self._reveal)
            self.body.addWidget(self.details)
        self.body.addStretch(1)
        self.finish("" if review.blocked else review.confirm_label, review.cancel_label)

    def _reveal(self, on: bool) -> None:
        if not on or not self.isVisible():
            return
        limit = self._available().height()
        self.resize(self.width(), min(limit, self.height() + 240))
        # after the layout has grown the body: bring the disclosed text to the top of the view
        QTimer.singleShot(0, self, lambda: self.scroll.verticalScrollBar().setValue(self.details.y()))


def failure_dialog(summary: str, details: str, parent: QWidget | None = None, *,
                   heading: str = "XeMFG Helper hit an unexpected error",
                   sentence: str = "The last action may not have finished. Select Scan Again to see the actual state.",
                   state_label: str = "Error", reason: str = "") -> ReviewDialog:
    """A failure: what happened in one line, an optional exact reason, the full text behind the disclosure."""
    review = PlanReview(
        action="error", heading=heading, sentence=sentence,
        state=BLOCKED, state_label=state_label, impact=summary, confirm_label="", technical=details,
        groups=(ReviewGroup("reason", "Exact reason", (ReviewRow(reason),)),) if reason else ())
    return ReviewDialog(review, parent, title="XeMFG Helper error")


class ChoiceDialog(_Dialog):
    """Pick exactly one of the offered values; nothing happens unless the choice is confirmed."""

    def __init__(self, heading: str, sentence: str, options, parent: QWidget | None = None, *,
                 title: str = "XeMFG Helper", confirm_label: str = "Use Selected",
                 technical: str = "") -> None:
        super().__init__(title, heading, sentence, parent)
        self.options = QListWidget()
        self.options.setAccessibleName(heading)
        self.options.setWordWrap(True)
        self.options.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.options.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.options.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.options.setResizeMode(QListWidget.ResizeMode.Adjust)
        for text in options:
            item = QListWidgetItem(_breakable(str(text)))
            item.setToolTip("")
            self.options.addItem(item)
        self.options.setCurrentRow(0 if self.options.count() else -1)
        rows = sum(max(self.options.sizeHintForRow(i), 30) for i in range(self.options.count()))
        self.options.setMinimumHeight(min(rows + 16, 200))
        self.options.setMaximumHeight(max(rows + 16, 48))
        self.body.addWidget(self.options)
        self.details = None
        if technical:
            self.details = TechnicalDetails(technical)
            self.body.addWidget(self.details)
        self.body.addStretch(1)
        self.finish(confirm_label, "Cancel")
        self.confirm_button.setEnabled(self.options.currentRow() >= 0)
        self.options.itemDoubleClicked.connect(lambda _item: self.accept())
        self.options.setFocus()

    def choice(self) -> int | None:
        row = self.options.currentRow()
        return row if row >= 0 else None

    def ask(self) -> int | None:
        return self.choice() if self.exec() == QDialog.DialogCode.Accepted else None
