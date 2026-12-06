"""Updates: explicit upstream component discovery, comparison and per-component updates."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from . import focus
from .contracts import LocalStatus, UpdateItem, UpdateRequest
from .theme import plain_tooltip

ALWAYS = ("Refresh reads the latest component releases from GitHub and downloads nothing. "
          "Update buttons replace only the selected component after you confirm; "
          "your recorded per-game settings are preserved.")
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
        focus.park_before_rebuild(self)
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
    """Settings section: an explicit upstream check, version comparison and component updates."""

    refresh_requested = Signal()
    update_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: tuple[UpdateItem, ...] = ()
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
        self.refresh.setToolTip("Checks component releases upstream. Reads only; changes nothing.")
        self.refresh.clicked.connect(self.refresh_requested)
        head.addWidget(self.refresh, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        self.note = QLabel(ALWAYS)
        self.note.setObjectName("muted")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        col.addWidget(self.note)

        self.update_rows = QWidget()
        self.update_rows.setAccessibleName("Available component updates")
        self._update_layout = QVBoxLayout(self.update_rows)
        self._update_layout.setContentsMargins(0, 0, 0, 0)
        self._update_layout.setSpacing(4)
        col.addWidget(self.update_rows)

        self.toggle = QToolButton()
        self.toggle.setObjectName("disclosure")
        self.toggle.setText("Versions and files")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleName("Show update versions and files")
        self.toggle.toggled.connect(self._toggle_details)
        col.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.details = QWidget()
        dcol = QVBoxLayout(self.details)
        dcol.setContentsMargins(0, 0, 0, 0)
        dcol.setSpacing(6)
        self.versions = FactList("Version comparison")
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
        """Everything shown in the version and file facts."""
        return "\n".join(part for part in (self.versions.toPlainText(), self.files.toPlainText()) if part)

    def _show(self, summary: str, lines) -> None:
        self.summary.setText(summary)
        files = [line for line in lines if line.startswith(_FILE_LABELS)]
        self.versions.setPlainText("\n".join(line for line in lines if line not in files))
        self.files.setPlainText("\n".join(files))

    def _clear_updates(self) -> None:
        self._items = ()
        focus.park_before_rebuild(self.update_rows)
        while self._update_layout.count():
            widget = self._update_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _add_update_row(self, item: UpdateItem, *, busy: bool, demo: bool) -> None:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        if item.status == "pinned":
            text = (f"{item.game_title}: {item.label} {item.installed} is pinned; "
                    f"{item.available} is available")
        else:
            text = (f"{item.game_title}: {item.label} {item.installed} -> {item.available}")
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                      | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        line.addWidget(label, 1)
        if item.status == "update":
            button = QPushButton("&Update")
            button.setAccessibleName(f"Update {item.label} for {item.game_title}")
            button.setEnabled(not busy and not demo and bool(item.version))
            button.clicked.connect(
                lambda _checked=False, chosen=item: self.update_requested.emit(
                    UpdateRequest(chosen.game_key, chosen.component, chosen.version)))
            line.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            focus.guard_actions(button)
        self._update_layout.addWidget(row)

    def show_status(self, status: LocalStatus | None, *, demo: bool = False, busy: bool = False) -> None:
        self.refresh.setEnabled(not busy)
        self._clear_updates()
        if demo:
            self._show("Demo mode: nothing on this computer is read.",
                       ("Synthetic demo data cannot show local versions, paths or status.",))
            return
        if status is None:
            self._show("Update metadata is unavailable in this build.",
                       ("No local manifest or version information was read.",))
            return
        self._show(status.summary, status.details or ("No update details were read.",))
        shown = [item for item in status.games if item.status in ("update", "pinned")]
        for item in shown:
            self._items += (item,)
            self._add_update_row(item, busy=busy, demo=demo)
        if not shown:
            note = QLabel("No component update is pending for a managed game."
                          if status.live else "No managed game could be compared.")
            note.setObjectName("muted")
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            self._update_layout.addWidget(note)

    def show_refresh_error(self, message: str) -> None:
        """A failed check keeps the last known comparison on screen and says why it is stale."""
        text = str(message).strip() or "the upstream check failed"
        self.summary.setText(f"Could not check upstream: {text}. "
                             "Showing the last known component state; nothing was changed.")
