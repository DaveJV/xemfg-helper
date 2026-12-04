"""The upper, sortable games table and its compact compatibility and setup tooltips."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPersistentModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QHelpEvent, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QTableView, QToolTip, QWidget)

from . import art
from .assessment import MARKS
from .contracts import BLOCKER, FOUND, INFO, MISSING, WARNING, GameEntry
from .state import API, COLUMNS, COMPATIBILITY, EXECUTABLE, INSTALL_DIR, SETUP, TITLE, INSTALLED, installation_label
from .theme import C, KIND_COLORS, SETUP_COLORS, TIER_COLORS, plain_tooltip

KEY_ROLE = Qt.ItemDataRole.UserRole
ROW_HEIGHT = 52
TOOLTIP_FACTS = 5
TOOLTIP_WIDTH = 360


def _card(heading: str, color: str, body: str) -> str:
    return (f"<table width='{TOOLTIP_WIDTH}' cellspacing='0' cellpadding='0'><tr><td>"
            f"<p style='margin:0 0 6px 0'><b style='color:{color}'>{escape(heading)}</b></p>{body}</td></tr></table>")


def _rows(items) -> str:
    """(kind, text) rows. The mark follows the kind, so only observed support gets a check mark."""
    cells = "".join(f"<tr><td style='color:{KIND_COLORS.get(kind, C['text_muted'])}; padding-right:8px'>"
                    f"{MARKS.get(kind, MARKS[INFO])}</td><td>{escape(text)}</td></tr>" for kind, text in items)
    return f"<table cellspacing='0' cellpadding='1'>{cells}</table>" if cells else ""


def compat_tooltip_html(game: GameEntry) -> str:
    """The estimate and a handful of facts: blockers and warnings first, then what was observed."""
    c = game.compatibility
    ordered = sorted(c.evidence, key=lambda i: (BLOCKER, WARNING, FOUND, INFO, MISSING).index(i.kind))
    if any(i.kind == BLOCKER for i in ordered):
        # A blocked game shows its reasons only; what was observed follows as one unmarked line.
        problems = [i for i in ordered if i.kind in (BLOCKER, WARNING)][:TOOLTIP_FACTS]
        body = _rows((i.kind, i.text) for i in problems)
        seen = " · ".join(i.text for i in ordered if i.kind == FOUND)
        if seen:
            body += f"<p style='margin:6px 0 0 0; color:{C['text_muted']}'>Also observed: {escape(seen)}</p>"
    else:
        body = _rows((i.kind, i.text) for i in ordered[:TOOLTIP_FACTS])
        if not any(i.kind == FOUND for i in ordered):
            body = f"<p style='margin:0 0 4px 0'>{escape(c.summary)}</p>{body}"
    return _card(f"Compatibility estimate: {c.label}", TIER_COLORS.get(c.tier, C["text"]), body)


def setup_tooltip_html(game: GameEntry) -> str:
    """Why setup can or cannot be previewed, with the next step when one is known."""
    if not game.show_setup_status:
        return ""
    setup = game.setup
    parts = []
    issues = setup.issues[:3]
    if not any(i.text == setup.headline for i in issues):
        parts.append(f"<p style='margin:0'>{escape(setup.headline)}</p>")
    for issue in issues:
        parts.append(_rows(((issue.kind, issue.text),)))
        if issue.next_step:
            parts.append(f"<p style='margin:0 0 4px 16px; color:{C['text_muted']}'>{escape(issue.next_step)}</p>")
    if len(setup.issues) > len(issues):
        parts.append(f"<p style='margin:4px 0 0 0; color:{C['text_muted']}'>"
                     f"{len(setup.issues) - len(issues)} more in Details</p>")
    return _card(game.setup_label, SETUP_COLORS.get(setup.state, C["text"]), "".join(parts))


def cell_text(game: GameEntry, column: int) -> str:
    if column == TITLE:
        return game.title
    if column == COMPATIBILITY:
        return game.compatibility.label
    if column == INSTALLED:
        return installation_label(game)
    if column == SETUP:
        return game.setup_label if game.show_setup_status else ""
    if column == API:
        return game.api_text
    if column == EXECUTABLE:
        return game.executable or "Not found"
    if column == INSTALL_DIR:
        return game.install_dir
    return ""


class GamesModel(QAbstractTableModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.games: list[GameEntry] = []

    def set_games(self, games: list[GameEntry]) -> None:
        self.beginResetModel()
        self.games = list(games)
        self.endResetModel()

    def row_of(self, key: str | None) -> int:
        return next((i for i, g in enumerate(self.games) if g.key == key), -1)

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.games)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        game, col = self.games[index.row()], index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return cell_text(game, col)
        if role == Qt.ItemDataRole.AccessibleDescriptionRole and col == COMPATIBILITY:
            return game.compatibility.summary
        if role == Qt.ItemDataRole.AccessibleDescriptionRole and col == SETUP:
            return game.setup.headline if game.show_setup_status else ""
        if role == Qt.ItemDataRole.ForegroundRole and col in (API, EXECUTABLE, INSTALL_DIR):
            return QColor(C["text_muted"])
        if role == KEY_ROLE:
            return game.key
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None


class _Delegate(QStyledItemDelegate):
    """Draws artwork beside the title, a dot before the compatibility estimate and a setup status pill."""

    def __init__(self, model: GamesModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = model

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        col = index.column()
        if col not in (TITLE, COMPATIBILITY, SETUP):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else None
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        game = self.model.games[index.row()]
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        r = opt.rect.adjusted(8, 0, -8, 0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QColor(C["selection_text"] if selected else C["text"])
        if col == TITLE:
            w, h = art.CAPSULE
            dpr = widget.devicePixelRatioF() if widget else 1.0
            top = r.top() + (r.height() - h) // 2
            painter.drawPixmap(r.left(), top, art.picture(game.art_header, game.title, game.art_seed, w, h, dpr))
            r = r.adjusted(w + 12, 0, 0, 0)
        elif col == COMPATIBILITY:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(TIER_COLORS.get(game.compatibility.tier, C["text_muted"])))
            d = 8
            painter.drawEllipse(r.left(), r.top() + (r.height() - d) // 2, d, d)
            r = r.adjusted(d + 8, 0, 0, 0)
        else:
            if not text:
                painter.restore()
                return
            color = QColor(SETUP_COLORS.get(game.setup.state, C["text_muted"]))
            font = QFont(opt.font)
            font.setWeight(QFont.Weight.DemiBold)
            metrics = QFontMetrics(font)
            width = min(r.width(), metrics.horizontalAdvance(text) + 20)
            pill = QRectF(r.left(), r.top() + (r.height() - 24) / 2, width, 24)
            fill = QColor(C["titlebar"]) if selected else QColor(color)
            fill.setAlpha(150 if selected else 34)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(pill, 12, 12)
            painter.setFont(font)
            painter.setPen(QColor(C["selection_text"]) if selected else color)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter,
                             metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(width) - 16))
            painter.restore()
            return
        painter.setPen(pen)
        painter.setFont(opt.font)
        elided = opt.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, r.width())
        painter.drawText(r, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        size = super().sizeHint(option, index)
        return QSize(size.width() + (art.CAPSULE[0] + 12 if index.column() == TITLE else 16), ROW_HEIGHT)


class GamesTable(QTableView):
    game_selected = Signal(object)  # key or None
    sort_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.games_model = GamesModel(self)
        self.setModel(self.games_model)
        self.setItemDelegate(_Delegate(self.games_model, self))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # keeps both ends of long paths
        self.setTabKeyNavigation(False)  # Tab leaves the table; arrows move inside it
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setAccessibleName("Games")
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(60)
        self._fitting = False
        self._user_widths = False
        self._fit_columns(1500)
        header.sectionResized.connect(self._section_resized)
        header.sectionClicked.connect(self.sort_requested)
        self.selectionModel().currentRowChanged.connect(self._row_changed)

    def _section_resized(self, *_args) -> None:
        if not self._fitting and self.horizontalHeader().underMouse():
            self._user_widths = True  # a dragged column keeps its width when the window resizes

    def _fit_columns(self, width: int) -> None:
        """Share the width by importance; the install folder takes what is left."""
        fixed = {COMPATIBILITY: 140, INSTALLED: 124, SETUP: 156, API: 104}
        rest = max(0, width - sum(fixed.values()))
        widths = dict(fixed)
        widths[TITLE] = max(250, min(380, int(rest * 0.36)))
        widths[EXECUTABLE] = max(170, min(340, int(rest * 0.30)))
        widths[INSTALL_DIR] = max(80, width - sum(widths.values()))
        self._fitting = True
        for col, value in widths.items():
            self.horizontalHeader().resizeSection(col, value)
        self._fitting = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._user_widths:
            self._fit_columns(self.viewport().width())

    def set_games(self, games: list[GameEntry], selected: str | None, sort_column: int, descending: bool) -> None:
        self.selectionModel().blockSignals(True)
        self.games_model.set_games(games)
        self.horizontalHeader().moveSection(self.horizontalHeader().visualIndex(INSTALLED), 2)
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        self.horizontalHeader().setSortIndicator(sort_column, order)
        self.select_key(selected)
        self.selectionModel().blockSignals(False)

    def select_key(self, key: str | None) -> None:
        row = self.games_model.row_of(key)
        if row < 0:
            self.clearSelection()
            return
        idx = self.games_model.index(row, 0)
        sm = self.selectionModel()
        sm.setCurrentIndex(idx, sm.SelectionFlag.ClearAndSelect | sm.SelectionFlag.Rows)
        self.scrollTo(idx)

    def _row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        self.game_selected.emit(current.data(KEY_ROLE) if current.isValid() else None)

    def viewportEvent(self, event: QEvent) -> bool:
        """Facts on the compatibility and setup cells; elsewhere the full text, only when a cell is elided."""
        if event.type() != QEvent.Type.ToolTip:
            return super().viewportEvent(event)
        help_event: QHelpEvent = event  # Qt delivers ToolTip events as QHelpEvent
        idx = self.indexAt(help_event.pos())
        if not idx.isValid():
            QToolTip.hideText()
            return True
        game = self.games_model.games[idx.row()]
        rect: QRect = self.visualRect(idx)
        if idx.column() in (COMPATIBILITY, SETUP):
            build = compat_tooltip_html if idx.column() == COMPATIBILITY else setup_tooltip_html
            QToolTip.showText(help_event.globalPos(), build(game), self.viewport(), rect)
            return True
        text = cell_text(game, idx.column())
        room = rect.width() - 16 - (art.CAPSULE[0] + 12 if idx.column() == TITLE else 0)
        if self.fontMetrics().horizontalAdvance(text) > room:
            QToolTip.showText(help_event.globalPos(), plain_tooltip(text), self.viewport(), rect)
        else:
            QToolTip.hideText()
        return True
