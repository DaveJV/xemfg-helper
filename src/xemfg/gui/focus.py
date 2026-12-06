"""Small shared Qt focus policy for pages whose actions disable or whose lists hold selection.

Qt moves focus to the next tab stop when the focused widget is disabled. On Settings that put
focus on the read-only Settings-file field (selecting its text) after Refresh, and on the library
list (selecting the first folder) after Save defaults. An action that disables while it runs now
parks focus on its page's scroll region, and returns it to the action only when the action is
usable again and the user has not moved focus elsewhere.

Item views keep the bright selected fill even after focus leaves, and a blank click can leave the
list focused. A selected row is still a real selection: a blank click clears visible focus and
uses a subdued inactive fill, while the row, the selected value and Remove selected stay.

A control can also lose focus when its container is rebuilt while the control is still enabled
(update rows, fact grids). Those containers park focus on the page scroll region first, so Qt
does not hand it to the next tab stop.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QApplication, QWidget


def _scroll_region(widget: QWidget) -> QWidget | None:
    """The page scroll area around a control, else the window; never a control next to it."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return widget.window()


def park_before_rebuild(container: QWidget) -> None:
    """Move focus to the page scroll region before hiding or replacing a focused control.

    Qt hands focus to the next tab stop when a focused widget is hidden, which can be a
    title-bar tab or an unrelated field even while the action is still enabled. Rebuilt rows,
    fact grids and other replaceable containers call this first so focus stays on the page.
    """
    current = QApplication.focusWidget()
    if current is None:
        return
    try:
        inside = current is container or container.isAncestorOf(current)
    except RuntimeError:
        return
    if not inside:
        return
    target = _scroll_region(container)
    if target is not None and target.isVisible():
        target.setFocus(Qt.FocusReason.OtherFocusReason)


class _ActionFocusGuard(QObject):
    """Keep a disabling action from handing focus to the next control in the tab chain."""

    def __init__(self, action: QWidget) -> None:
        super().__init__(action)
        self._action = action
        self._left = False
        self._parked = False
        action.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.FocusOut:
            self._left = True
            self._park()
            QTimer.singleShot(0, self._park)  # Qt may finish handing focus on after this event
        elif kind == QEvent.Type.FocusIn:
            self._left = False
        elif kind == QEvent.Type.EnabledChange and self._parked:
            if self._action.isEnabled():
                QTimer.singleShot(0, self._restore)
        return False

    def _park(self) -> None:
        if not self._left:
            return
        try:
            inactive = not self._action.isEnabled()
        except RuntimeError:  # a rebuilt row's button is already gone
            self._left = False
            return
        if not inactive:
            return
        self._left = False
        target = _scroll_region(self._action)
        if target is None or not target.isVisible():
            return
        self._parked = True
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _restore(self) -> None:
        if not self._parked:
            return
        self._parked = False
        try:
            usable = self._action.isEnabled()
        except RuntimeError:
            return
        target = _scroll_region(self._action)
        if usable and target is not None and QApplication.focusWidget() is target:
            self._action.setFocus(Qt.FocusReason.OtherFocusReason)


class _InactiveSelection(QObject):
    """Paint a lost-focus selection subdued without dropping it."""

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view
        view.installEventFilter(self)
        self._sync()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._sync()
        return False

    def _sync(self) -> None:
        try:
            inactive = not self._view.hasFocus()
            if self._view.property("inactiveSelection") == inactive:
                return
            self._view.setProperty("inactiveSelection", inactive)
            self._view.style().unpolish(self._view)
            self._view.style().polish(self._view)
            self._view.update()
        except RuntimeError:
            return


class _BlankAreaClick(QObject):
    """A click on empty list space clears focus, not the library selection."""

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view
        self._selected: tuple = ()
        self._current = None
        view.viewport().installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            try:
                blank = not self._view.indexAt(event.position().toPoint()).isValid()
            except RuntimeError:
                return False
            if blank:
                self._selected = tuple(self._view.selectionModel().selectedIndexes())
                self._current = self._view.currentIndex()
                QTimer.singleShot(0, self._settle)
        return False

    def _settle(self) -> None:
        try:
            model = self._view.selectionModel()
            if self._selected and not model.hasSelection():
                flags = (QItemSelectionModel.SelectionFlag.ClearAndSelect
                         | QItemSelectionModel.SelectionFlag.Rows)
                for index in self._selected:
                    model.select(index, flags)
                if self._current is not None and self._current.isValid():
                    self._view.setCurrentIndex(self._current)
            target = _scroll_region(self._view)
            if target is not None and target.isVisible():
                target.setFocus(Qt.FocusReason.OtherFocusReason)
        except RuntimeError:
            return


def guard_actions(*actions: QWidget) -> None:
    """Install the shared disabling-action focus policy on explicit action widgets."""
    for action in actions:
        if action is not None:
            _ActionFocusGuard(action)


def item_views(*views: QAbstractItemView) -> None:
    """Selection stays, visible focus clears on blank clicks, inactive fill is subdued."""
    for view in views:
        if view is not None:
            _InactiveSelection(view)
            _BlankAreaClick(view)


def page_focus(page: QWidget) -> None:
    """A click on blank page space takes focus off the last control."""
    page.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
