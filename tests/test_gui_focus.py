"""Settings focus policy: actions that disable must not move focus into another control.

Three owner-reported defects, reproduced on the real MainWindow:
* Refresh disables during its check and focus lands on the Settings-file path, selecting it.
* Save defaults disables while saving and focus lands on the library list, selecting C:/Games.
* Blank-space clicks leave the bright active selection and focus ring on the library list.

The fixes are shared: park focus on the page scroll region while an action is unavailable and
give it back when the action is usable again, and keep a selected library folder with a subdued
inactive fill while blank clicks clear focus. Selection, Remove selected and path copy stay.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QPushButton

from xemfg.gui import production, theme
from xemfg.gui.contracts import LocalStatus, RenderGpu, UpdateItem
from xemfg.gui.core_worker import CoreWorker
from xemfg.gui.main_window import MainWindow
from xemfg.gui.theme import C


class FakeContext:
    """Disposable context: library and defaults live in memory, under tmp_path only."""

    def __init__(self, ui, tmp_path: Path, config: dict):
        self.ui = ui
        self.config = SimpleNamespace(
            roots=list(config.get("roots", ["C:/Games"])),
            dmfg_target=config.get("dmfg_target", 144),
            default_proxy=config.get("default_proxy", "winmm.dll"),
            fsr4=config.get("fsr4", "official"),
            exe_overrides={})
        self.paths = SimpleNamespace(
            config_file=tmp_path / "profile/config.toml",
            data_dir=tmp_path / "profile/data",
            cache_dir=tmp_path / "profile/cache",
            manifest_file=tmp_path / "profile/data/manifest.toml")
        self.config_writes = 0

    def library(self, **kwargs):
        assert set(kwargs) == {"refresh", "snapshot"} and kwargs["snapshot"] is False
        return SimpleNamespace(games=[], errors=[], steam=None, by_key=lambda key: None)

    def save_config(self):
        self.config_writes += 1

    def add_root(self, directory):
        self.config.roots.append(str(directory))
        self.save_config()
        return True

    def remove_root(self, directory):
        root = str(directory)
        if root not in self.config.roots:
            return False
        self.config.roots.remove(root)
        self.save_config()
        return True


@pytest.fixture
def env(qtbot, monkeypatch, tmp_path):
    theme.apply(QApplication.instance())
    monkeypatch.setattr(production, "fsr4_options", lambda ctx, gpu: ((), None))
    monkeypatch.setattr(production, "probe_gpu",
                        lambda ctx: (RenderGpu("Fake Radeon (RDNA 3)", "AMD", True), None))
    made = []

    def build(config=None):
        worker = CoreWorker(lambda ui: FakeContext(ui, tmp_path, config or {}))
        window = MainWindow(worker=worker, native_frame=False, auto_scan=False)
        made.append(window)
        window.resize(1534, 960)
        window.show()
        return window

    yield build
    for window in made:
        window.close()
        qtbot.waitUntil(lambda w=window: w._stopped, timeout=5000)


def finish(qtbot, window):
    qtbot.waitUntil(lambda: not window._jobs and window._active is None
                    and window.phase != "loading", timeout=5000)


def ready(qtbot, window):
    window.scan()
    finish(qtbot, window)
    window.title_bar.tabs.button(1).click()  # show Settings, as the owner did
    qtbot.wait(0)


def app_focus_is(widget):
    return QApplication.focusWidget() is widget


def item_pixel(view, row: int):
    rect = view.visualItemRect(view.item(row))
    image = view.grab().toImage()
    dpr = image.devicePixelRatio() or 1.0
    # Right of the short folder text, inside the item's rounded selected fill.
    return image.pixelColor(round((rect.right() - 8) * dpr), round(rect.center().y() * dpr))


def test_refresh_disable_parks_focus_off_the_settings_file(env, qtbot, monkeypatch):
    window = env({"roots": ["C:/Games"]})
    ready(qtbot, window)
    page = window.settings_page
    entered, release = Event(), Event()

    def live_status(_ctx, _version):
        entered.set()
        assert release.wait(5)
        return LocalStatus(True, "Upstream checked.", ("XeMFG Helper: test",), live=True)

    monkeypatch.setattr(production, "live_status", live_status)
    page.updates_section.refresh.setFocus(Qt.FocusReason.TabFocusReason)
    assert page.updates_section.refresh.hasFocus()
    qtbot.mouseClick(page.updates_section.refresh, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set, timeout=5000)
    assert not page.updates_section.refresh.isEnabled()  # genuine busy gate

    # The old behaviour: focus moved to the next tab stop and selected the whole path.
    assert QApplication.focusWidget() is page.scroll
    assert not page.config_path.hasFocus()
    assert page.config_path.selectedText() == ""
    assert page.roots.currentRow() == -1 and not page.roots.hasFocus()

    release.set()
    finish(qtbot, window)
    assert page.updates_section.refresh.isEnabled()
    qtbot.waitUntil(page.updates_section.refresh.hasFocus, timeout=2000)
    assert page.config_path.selectedText() == ""


def test_save_defaults_disable_keeps_the_library_unselected(env, qtbot):
    window = env({"roots": ["C:/Games"], "dmfg_target": 144})
    ready(qtbot, window)
    page = window.settings_page
    assert page.roots.currentRow() == -1 and not page.remove_root.isEnabled()

    page.dmfg.setValue(120)
    assert page.save.isEnabled()
    page.save.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.mouseClick(page.save, Qt.MouseButton.LeftButton)
    qtbot.wait(0)
    assert not page.save.isEnabled()  # saving runs on the worker

    # The old behaviour: Save disabling moved focus into the list and selected C:/Games.
    assert QApplication.focusWidget() is page.scroll
    assert not page.roots.hasFocus()
    assert page.roots.currentRow() == -1
    assert not page.remove_root.isEnabled()
    assert page.config_path.selectedText() == ""

    finish(qtbot, window)
    page = window.settings_page
    assert window._jobs == {} and page.dmfg.value() == 120
    assert not page.save.isEnabled()  # clean again, and still no implicit folder selection
    assert page.roots.currentRow() == -1 and not page.remove_root.isEnabled()
    assert QApplication.focusWidget() is page.scroll

    # Explicit mouse selection still works and still enables removal.
    rect = page.roots.visualItemRect(page.roots.item(0))
    qtbot.mouseClick(page.roots.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert page.roots.currentRow() == 0 and page.roots.hasFocus()
    assert page.remove_root.isEnabled()
    assert item_pixel(page.roots, 0).name() == C["selection"]


def test_blank_clicks_clear_focus_but_keep_a_subdued_library_selection(env, qtbot):
    window = env({"roots": ["C:/Games", "D:/Library"]})
    ready(qtbot, window)
    page = window.settings_page
    page.roots.setFocus(Qt.FocusReason.TabFocusReason)
    page.roots.setCurrentRow(0)
    qtbot.wait(0)
    assert item_pixel(page.roots, 0).name() == C["selection"]

    # Blank page body: focus leaves the list, selection and Remove selected stay.
    qtbot.mouseClick(page.scroll.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    qtbot.wait(0)
    assert not page.roots.hasFocus() and QApplication.focusWidget() is page.scroll
    assert page.roots.currentRow() == 0 and page.remove_root.isEnabled()
    assert item_pixel(page.roots, 0).name() == C["selection_inactive"]

    # Blank space below the rows inside the list behaves the same.
    page.roots.setFocus(Qt.FocusReason.TabFocusReason)
    last = page.roots.visualItemRect(page.roots.item(page.roots.count() - 1))
    blank = QPoint(8, min(page.roots.viewport().height() - 4, last.bottom() + 16))
    qtbot.mouseClick(page.roots.viewport(), Qt.MouseButton.LeftButton, pos=blank)
    qtbot.waitUntil(lambda: app_focus_is(page.scroll), timeout=2000)
    assert not page.roots.hasFocus() and QApplication.focusWidget() is page.scroll
    assert page.roots.currentRow() == 0 and page.remove_root.isEnabled()
    assert item_pixel(page.roots, 0).name() == C["selection_inactive"]

    # Keyboard focus is visible again and arrows still move the selection.
    page.roots.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.wait(0)
    assert page.roots.hasFocus()
    assert item_pixel(page.roots, 0).name() == C["selection"]
    qtbot.keyClick(page.roots, Qt.Key.Key_Down)
    qtbot.wait(0)
    assert page.roots.currentRow() == 1 and page.remove_root.isEnabled()

    # Remove selected is still reachable and activatable from the keyboard.
    page.remove_root.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(page.remove_root, Qt.Key.Key_Space)
    finish(qtbot, window)
    assert window.settings_page.roots.count() == 1
    assert [window.settings_page.roots.item(i).text()
            for i in range(window.settings_page.roots.count())] == ["C:/Games"]


def update_fixture(env, qtbot, count: int = 2):
    """A disposable window showing real Update rows for disposable games."""
    window = env({"roots": ["C:/Games"]})
    ready(qtbot, window)
    page = window.settings_page
    items = tuple(
        UpdateItem("mfgu", "MFG Unlocker (XeMFG component)", "v1.7.2", "v1.7.3", "update",
                   version="v1.7.3", game_key=f"root:/games/Game {index}",
                   game_title=f"Game {index}")
        for index in range(count))
    status = LocalStatus(True, f"Upstream checked. {count} component updates available.",
                         ("XeMFG Helper (application): test",), games=items, live=True)
    window._known_updates = status
    window.state.snapshot = replace(window.state.snapshot, updates=status)
    window._refresh_pages()
    buttons = page.updates_section.update_rows.findChildren(QPushButton)
    assert len(buttons) == count and all(button.isEnabled() for button in buttons)
    return window, page, items, buttons


def test_rebuilt_update_rows_park_focus_instead_of_jumping_to_navigation(env, qtbot):
    window, page, _, buttons = update_fixture(env, qtbot)
    games_tab = window.title_bar.tabs.button(0)
    buttons[0].setFocus(Qt.FocusReason.TabFocusReason)
    assert buttons[0].hasFocus()

    # Refreshing rebuilds the rows: their buttons are hidden while still enabled.
    window._refresh_pages()
    qtbot.wait(0)
    assert QApplication.focusWidget() is page.scroll
    assert not games_tab.hasFocus()
    qtbot.keyClick(page.scroll, Qt.Key.Key_Space)
    assert window.pages.currentWidget() is page


def test_clicking_update_keeps_focus_on_settings_during_the_rebuild(env, qtbot, monkeypatch):
    window, page, items, buttons = update_fixture(env, qtbot, count=1)
    games_tab = window.title_bar.tabs.button(0)
    game = SimpleNamespace(key=items[0].game_key, write_enabled=True)
    monkeypatch.setattr(window.state, "game", lambda key: game if key == game.key else None)
    monkeypatch.setattr(window, "_refresh_selected", lambda: None)
    monkeypatch.setattr(window.worker, "submit", lambda *args, **kwargs: 4242)

    buttons[0].setFocus(Qt.FocusReason.TabFocusReason)
    assert buttons[0].hasFocus()
    qtbot.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    qtbot.wait(0)

    assert 4242 in window._jobs  # the click started the explicit update path
    assert QApplication.focusWidget() is page.scroll
    assert not games_tab.hasFocus()
    qtbot.keyClick(page.scroll, Qt.Key.Key_Space)
    assert window.pages.currentWidget() is page
    window._jobs.clear()
    window._active = None


def test_settings_file_path_selects_and_copies_and_tab_order_is_unchanged(env, qtbot):
    window = env({"roots": ["C:/Games", "D:/Library"]})
    ready(qtbot, window)
    page = window.settings_page
    path = page.config_path.text()
    assert path

    page.config_path.setFocus(Qt.FocusReason.OtherFocusReason)
    page.config_path.selectAll()
    qtbot.keyClick(page.config_path, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert page.config_path.hasFocus() and page.config_path.selectedText() == path
    assert QGuiApplication.clipboard().text() == path

    # Tab from Save still reaches the library list; keyboard movement selects and
    # enables Remove selected with the visible active fill.
    page.dmfg.setValue(121)
    page.save.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(page.save, Qt.Key.Key_Tab)
    qtbot.wait(0)
    assert page.roots.hasFocus()
    qtbot.keyClick(page.roots, Qt.Key.Key_Down)
    qtbot.wait(0)
    assert page.roots.selectedItems() and page.remove_root.isEnabled()
    assert item_pixel(page.roots, page.roots.currentRow()).name() == C["selection"]
