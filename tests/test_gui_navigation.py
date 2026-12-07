"""Navigation row (approved v2): four text tabs, one always active, keyboard reachable, update count in the label."""
from __future__ import annotations

import pytest

pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from xemfg.gui import theme
from xemfg.gui.title_bar import PAGES, TitleBar


@pytest.fixture
def bar(qtbot):
    theme.apply(QApplication.instance())
    bar = TitleBar(window_buttons=False)
    qtbot.addWidget(bar)
    bar.resize(900, 44)
    bar.show()
    return bar


def test_four_tabs_with_one_active(bar):
    assert PAGES == ("Games", "Updates", "Maintenance", "Settings")
    assert [b.text() for b in bar.tabs.buttons()] == list(PAGES)
    assert [b.isChecked() for b in bar.tabs.buttons()] == [True, False, False, False]


def test_switching_tabs_emits_the_page_and_keeps_exactly_one_checked(bar, qtbot):
    seen = []
    bar.page_requested.connect(seen.append)
    for index in (2, 3, 1, 0):
        bar.tabs.button(index).click()
        assert [b.isChecked() for b in bar.tabs.buttons()].count(True) == 1 and bar.tabs.button(index).isChecked()
    assert seen == [2, 3, 1, 0]


def test_keyboard_focus_and_activation(bar, qtbot):
    button = bar.tabs.button(1)
    button.setFocus(Qt.FocusReason.TabFocusReason)
    assert button.hasFocus() and not button.isChecked()  # focus is not selection
    qtbot.keyClick(button, Qt.Key.Key_Space)
    assert button.isChecked()


def test_update_count_is_text_and_accessible_name(bar):
    bar.set_update_count(3)
    button = bar.tab_buttons["Updates"]
    assert button.text() == "Updates (3)" and "3 games have an update available" in button.accessibleName()
    bar.set_update_count(1)
    assert button.text() == "Updates (1)" and "1 game has an update" in button.accessibleName()
    bar.set_update_count(0)
    assert button.text() == "Updates" and button.accessibleName() == "Updates page"
