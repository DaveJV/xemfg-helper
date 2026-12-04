"""Updates: compact, local, read-only metadata. No online check, download or automatic change."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from .contracts import LocalStatus
from .theme import plain_tooltip

ALWAYS = "XeMFG Helper does not check, download or install updates."
_FILE_LABELS = ("Configuration", "Local manifest")


class FactList(QWidget):
    """"Name: value" lines as aligned rows with selectable values; other lines span the row."""

    def __init__(self, accessible_name: str) -> None:
        super().__init__()
        self.setAccessibleName(accessible_name)
        self._lines: tuple[str, ...] = ()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(16)
        self._grid.setVerticalSpacing(4)
        self._grid.setColumnStretch(1, 1)

    def toPlainText(self) -> str:
        return "\n".join(self._lines)

    def setPlainText(self, text: str) -> None:
        lines = tuple(text.splitlines())
        if lines == self._lines:
            return
        self._lines = lines
        while self._grid.count():
            widget = self._grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for row, line in enumerate(lines):
            name, found, value = line.partition(": ")
            if not found:
                label = QLabel(line)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                              | Qt.TextInteractionFlag.TextSelectableByKeyboard)
                self._grid.addWidget(label, row, 0, 1, 2)
                continue
            caption = QLabel(name)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setObjectName("fieldLabel")
            caption.setMinimumWidth(200)
            path, state = value, ""
            if value.endswith(")") and " (" in value:
                path, _, state = value[:-1].rpartition(" (")
            field = QLineEdit(path)
            field.setObjectName("valueField")
            field.setReadOnly(True)
            field.setFrame(False)
            field.setAccessibleName(name)
            field.setCursorPosition(0)
            field.setToolTip(plain_tooltip(path))
            caption.setBuddy(field)
            self._grid.addWidget(caption, row, 0)
            self._grid.addWidget(field, row, 1)
            if state:
                note = QLabel(state[:1].upper() + state[1:])
                note.setTextFormat(Qt.TextFormat.PlainText)
                note.setObjectName("muted")
                self._grid.addWidget(note, row, 2)


class UpdatesSection(QWidget):
    """Compact Settings section: status line, one refresh action, collapsible local facts."""

    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setAccessibleName("Update status")
        head.addWidget(self.summary, 1)
        self.refresh = QPushButton("&Refresh")
        self.refresh.setToolTip("Reads the local files again. No network access.")
        self.refresh.clicked.connect(self.refresh_requested)
        head.addWidget(self.refresh, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        self.note = QLabel(ALWAYS)
        self.note.setObjectName("muted")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        col.addWidget(self.note)

        self.toggle = QToolButton()
        self.toggle.setObjectName("disclosure")
        self.toggle.setText("Local versions and files")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleName("Show local update versions and files")
        self.toggle.toggled.connect(self._toggle_details)
        col.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.details = QWidget()
        dcol = QVBoxLayout(self.details)
        dcol.setContentsMargins(0, 0, 0, 0)
        dcol.setSpacing(6)
        self.versions = FactList("Local versions")
        dcol.addWidget(self.versions)
        self.files = FactList("Local metadata files")
        dcol.addWidget(self.files)
        self.details.setVisible(False)
        col.addWidget(self.details)
        self.show_status(None)

    def _toggle_details(self, shown: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.details.setVisible(shown)

    def details_text(self) -> str:
        """Everything shown in the local facts."""
        return "\n".join(part for part in (self.versions.toPlainText(), self.files.toPlainText()) if part)

    def _show(self, summary: str, lines) -> None:
        self.summary.setText(summary)
        files = [line for line in lines if line.startswith(_FILE_LABELS)]
        self.versions.setPlainText("\n".join(line for line in lines if line not in files))
        self.files.setPlainText("\n".join(files))

    def show_status(self, status: LocalStatus | None, *, demo: bool = False, busy: bool = False) -> None:
        self.refresh.setEnabled(not busy)
        if demo:
            self._show("Demo mode: nothing on this computer is read.",
                       ("Synthetic demo data cannot show local versions, paths or status.",))
        elif status is None:
            self._show("Local update metadata is unavailable in this build.",
                       ("No local manifest or version information was read.",))
        else:
            self._show(status.summary, status.details or ("No local details were read.",))
