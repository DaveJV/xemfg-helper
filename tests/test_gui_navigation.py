"""Rendered top-navigation states: the checked tab owns both the fill and the underline.

The tabs are plain checkable QToolButtons styled in theme.py. Run offscreen so the assertions read
the actual rendered colours instead of the stylesheet text.
"""
from __future__ import annotations

import pytest

pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QVBoxLayout, QWidget

from xemfg.gui import theme
from xemfg.gui.theme import C
from xemfg.gui.title_bar import TitleBar


def _pixel(button, x: float, y: float) -> QColor:
    image = button.grab().toImage()
    dpr = image.devicePixelRatio() or 1.0
    return image.pixelColor(round(x * dpr), round(y * dpr))


def _assert_selected(button) -> None:
    assert button.isChecked()
    assert _pixel(button, 4, button.height() / 2).name() == C["raised_hover"]
    assert _pixel(button, button.width() / 2, button.height() - 1).name() == C["accent_hover"]


def _assert_unselected(button) -> None:
    assert not button.isChecked()
    assert _pixel(button, 4, button.height() / 2).alpha() == 0
    assert _pixel(button, button.width() / 2, button.height() - 1).alpha() == 0


@pytest.fixture
def bar(qtbot):
    from PySide6.QtWidgets import QApplication

    theme.apply(QApplication.instance())
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    title_bar = TitleBar(window_buttons=False)
    layout.addWidget(title_bar)
    qtbot.addWidget(holder)
    holder.resize(420, 40)
    holder.show()
    qtbot.waitExposed(holder)
    return holder, title_bar


def test_checked_tab_owns_fill_and_underline_switching_both_ways(bar, qtbot):
    _holder, bar = bar
    games, settings = bar.tabs.button(0), bar.tabs.button(1)

    _assert_selected(games)
    _assert_unselected(settings)

    qtbot.mouseClick(settings, Qt.MouseButton.LeftButton)
    assert settings.hasFocus()  # a mouse click moves the focus with the selection
    _assert_selected(settings)
    _assert_unselected(games)

    qtbot.mouseClick(games, Qt.MouseButton.LeftButton)
    assert games.hasFocus()
    _assert_selected(games)
    _assert_unselected(settings)


def test_keyboard_focus_and_activation_keep_focus_distinct_from_selection(bar, qtbot):
    _holder, bar = bar
    games, settings = bar.tabs.button(0), bar.tabs.button(1)

    games.setFocus(Qt.FocusReason.TabFocusReason)
    settings.click()
    qtbot.wait(0)
    assert settings.isChecked() and not games.isChecked()
    _assert_selected(settings)
    # Keyboard focus on the inactive tab is a ring, never the selected background.
    assert _pixel(games, 0.5, games.height() / 2).name() == C["focus"]
    assert _pixel(games, 4, games.height() / 2).alpha() == 0
    assert _pixel(games, games.width() / 2, games.height() - 1).alpha() == 0

    qtbot.keyClick(games, Qt.Key.Key_Space)
    assert games.isChecked() and not settings.isChecked()
    _assert_selected(games)
    _assert_unselected(settings)

    settings.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(settings, Qt.Key.Key_Space)
    _assert_selected(settings)
    _assert_unselected(games)


def test_hover_and_badge_navigation_keep_their_behaviour(bar, qtbot):
    _holder, bar = bar
    games, settings = bar.tabs.button(0), bar.tabs.button(1)

    idle = settings.grab().toImage()
    QTest.mouseMove(settings, settings.rect().center())
    qtbot.wait(0)
    assert settings.underMouse()
    assert settings.grab().toImage() != idle  # hover still brightens the label
    _assert_unselected(settings)  # but never paints the selected fill

    bar.set_update_badge(3)
    qtbot.wait(0)
    assert bar.update_badge.isVisibleTo(bar)
    assert bar.update_badge.text() == "3"
    assert "3 component updates available" in bar.update_badge.accessibleName()
    assert settings.rect().contains(bar.update_badge.geometry().center())
    assert C["accent"] in {bar.update_badge.grab().toImage().pixelColor(x, y).name()
                           for x in range(0, bar.update_badge.width(), 2)
                           for y in range(0, bar.update_badge.height(), 2)}

    with qtbot.waitSignal(bar.page_requested) as requested:
        qtbot.mouseClick(settings, Qt.MouseButton.LeftButton, pos=bar.update_badge.geometry().center())
    assert requested.args == [1]
    assert settings.isChecked()
    _assert_selected(settings)
    _assert_unselected(games)
    assert bar.update_badge.text() == "3"  # navigation must not clear the count

    qtbot.mouseClick(games, Qt.MouseButton.LeftButton)
    assert games.isChecked() and not settings.isChecked()
    assert bar.update_badge.isVisibleTo(bar) and bar.update_badge.text() == "3"
