"""Production GUI wiring: fake worker-owned Context, real pytest-qt (offscreen), real core on the Linux fixtures.

Configuration changes are explicit user actions. The fake Context records them only in memory; the
real-core test writes underneath its temporary `World` profile, never the developer's own config.
"""
from __future__ import annotations

import ast
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from xemfg.core.models import CompatReport, Game, Source, Tier
from xemfg.gui import production
from xemfg.gui.contracts import ChoiceOption
from xemfg.gui.core_worker import CoreWorker

pytest.importorskip("pytestqt")

GUI_DIR = Path(production.__file__).parent
FSR4 = (ChoiceOption("official", "Newest official (4.1.1)", "AMD's own DLL", default=True),
        ChoiceOption("nightly", "Nightly", "bundled"))


def make_game(name, tier=Tier.NATIVE_FG, root="/games", *, source=Source.PATH, appid=None,
              install=None, exe="bin/Game.exe", candidates=(), key=None):
    install_dir = Path(install) if install is not None else Path(root) / name
    exe_path = (install_dir / exe) if exe else None
    if key is None:
        key = f"steam:{appid}" if source == Source.STEAM else f"root:{root}/{name}"
    game = Game(key, name, source, install_dir, exe_path, list(candidates), appid=appid)
    report = CompatReport(tier, "FSRFG" if tier == Tier.NATIVE_FG else None, reasons=[f"{name} reason <b>x</b>"],
                          warnings=["careful"], graphics_api=["DirectX 12"], inputs=["fsrfg"])
    return game, report


class FakeManifest:
    current = "set-a"
    source = None

    def newest(self):
        return {"optiscaler": "o1", "nightly": "n1", "mfgu": "m1", "cyboman": "c1"}


class FakeContext:
    def __init__(self, ui, games, errors, fail, *, tmp_path, steam_root=None, manifest=None, config=None):
        self.ui, self.games, self.errors, self.fail = ui, dict(games), list(errors), fail
        self.steam_root = steam_root
        self.manifest = manifest
        config = config or {}
        self.config = SimpleNamespace(
            roots=list(config.get("roots", ["/configured"])),
            dmfg_target=config.get("dmfg_target", 171),
            default_proxy=config.get("default_proxy", "dxgi.dll"),
            fsr4=config.get("fsr4", "official"),
            exe_overrides={})
        self.paths = SimpleNamespace(
            config_file=tmp_path / "profile/config.toml",
            data_dir=tmp_path / "profile/data",
            cache_dir=tmp_path / "profile/cache",
            manifest_file=tmp_path / "profile/data/manifest.toml")
        self.config_writes = 0
        self.saved = False
        self.seen_roots = []

    def library(self, **kwargs):
        assert set(kwargs) == {"refresh", "snapshot"} and kwargs["snapshot"] is False
        self.seen_roots.append(list(self.config.roots))
        if callable(self.fail):
            self.fail()
        steam = SimpleNamespace(root=self.steam_root) if self.steam_root else None
        games = [g for g, _ in self.games.values()]
        return SimpleNamespace(games=games, errors=self.errors, steam=steam,
                               by_key=lambda key: next((g for g in games if g.key == key), None))

    def compat(self, game):
        return self.games[game.key][1]

    def add_root(self, directory):
        path = Path(directory)
        if not path.is_dir():
            raise OSError(f"not a directory: {path}")
        root = str(path)
        if root in self.config.roots:
            return False
        self.config.roots.append(root)
        self.save_config()
        return True

    def remove_root(self, directory):
        root = str(Path(directory))
        if root not in self.config.roots:
            return False
        self.config.roots.remove(root)
        self.save_config()
        return True

    def save_config(self):
        self.saved = True
        self.config_writes += 1


@pytest.fixture
def env(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    from xemfg.gui import theme
    from xemfg.gui.main_window import MainWindow

    theme.apply(QApplication.instance())
    monkeypatch.setattr(production, "fsr4_options", lambda ctx, gpu: (FSR4, None) if gpu.fsr4_eligible else ((), None))
    made = []

    def build(games=None, errors=(), fail=None, auto_scan=False, gpu=("Fake Radeon (RDNA 3)", "AMD", True),
              steam_root=None, manifest=None, config=None):
        from xemfg.gui.contracts import RenderGpu

        monkeypatch.setattr(production, "probe_gpu", lambda ctx: (RenderGpu(*gpu), None))
        games = games if games is not None else dict((g.key, (g, r)) for g, r in
                                                   (make_game("Alpha"), make_game("Beta", Tier.INCOMPATIBLE)))
        contexts = []

        def factory(ui):
            contexts.append(FakeContext(ui, games, errors, fail, tmp_path=tmp_path, steam_root=steam_root,
                                        manifest=manifest, config=config))
            return contexts[-1]

        worker = CoreWorker(factory)
        window = MainWindow(worker=worker, native_frame=False, auto_scan=auto_scan)
        made.append(window)  # not qtbot.addWidget: it would delete the window before the worker stops
        window.resize(1534, 960)
        window.show()
        return window, worker, contexts

    yield build
    for window in made:
        window.close()
        qtbot.waitUntil(lambda w=window: w._stopped, timeout=5000)


def finish(qtbot, window):
    qtbot.waitUntil(lambda: not window._auto_scan_pending and not window._jobs
                    and window._active is None and window.phase != "loading", timeout=5000)


def test_initial_states_idle_loading_ready(env, qtbot):
    window, worker, _ = env()
    assert window.phase == "idle" and "Press Scan" in window.empty.text()
    assert window.table_stack.currentWidget() is window.empty
    assert not window.config.apply.isEnabled()
    window.scan_button.click()
    assert window.phase == "loading" and window.scan_button.text() == "&Cancel"
    assert "Scanning" in window.empty.text() or window.table_stack.currentWidget() is window.table
    finish(qtbot, window)
    assert window.phase == "ready" and window.table.model().rowCount() == 2
    assert window.table_stack.currentWidget() is window.table
    assert window.scan_button.text() == "&Scan" and "2 games" in window.status_left.text()
    assert "Synthetic" not in window.status_right.text() and "Preview and confirm" in window.status_right.text()
    assert not hasattr(window, "banner")  # production never shows demo labels


def test_auto_scan_selection_details_evidence_and_literal_text(env, qtbot):
    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    qtbot.waitUntil(lambda: window.table.model().rowCount() == 2)
    window.table.select_key("root:/games/Alpha")
    window.state.select("root:/games/Alpha")
    window._refresh_selected()
    assert window.details.name.text() == "Alpha"
    assert window.details.path.text().replace("\\", "/") == "/games/Alpha"
    assert window.details.exe.text().replace("\\", "/") == "bin/Game.exe"
    assert window.details.api.text() == "DirectX 12"
    assert window.details.compat.text().startswith("Native FG: Alpha reason <b>x</b>")  # literal, not markup
    assert "careful" in [i.text for i in window.state.selected.compatibility.evidence if i.kind == "warning"]
    assert "Warning: careful" in window.state.selected.compatibility.technical
    shown = []
    window.show_evidence = shown.append
    window.details.evidence_button.click()
    assert shown == [window.state.selected]
    from xemfg.gui.evidence_dialog import EvidenceDialog, evidence_text

    dialog = EvidenceDialog(window.state.selected)
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText() == evidence_text(window.state.selected)
    assert "! careful" in evidence_text(window.state.selected)
    assert "does not guarantee" in evidence_text(window.state.selected)


def test_search_empty_results_and_selection(env, qtbot):
    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    window.search.setText("zzz")
    assert window.table_stack.currentWidget() is window.empty and "No games match" in window.empty.text()
    window.search.setText("beta")
    assert window.table.model().rowCount() == 1 and window.state.selected_key == "root:/games/Beta"
    window.search.clear()
    assert window.table.model().rowCount() == 2


def test_no_games_found_and_scan_warnings(env, qtbot):
    window, _, _ = env(games={}, errors=["provider failed <i>x</i>"], auto_scan=True)
    finish(qtbot, window)
    assert "No games were found" in window.empty.text()
    assert window.scan_errors == ("provider failed <i>x</i>",)
    assert "1 warning" in window.status_left.text() and "provider failed" in window.status_left.toolTip()


def test_scan_error_then_retry_recovers(env, qtbot):
    state = {"fail": True}

    def fail():
        if state["fail"]:
            raise OSError("disk unreadable")

    window, _, _ = env(fail=fail)
    window.scan()
    finish(qtbot, window)
    assert window.phase == "error" and "OSError: disk unreadable" in window.empty.text()
    assert "Scan failed" in window.status_left.text() and window.scan_button.isEnabled()
    state["fail"] = False
    window.scan()
    finish(qtbot, window)
    assert window.phase == "ready" and window.table.model().rowCount() == 2


def test_error_keeps_previous_results(env, qtbot):
    state = {"fail": False}

    def fail():
        if state["fail"]:
            raise RuntimeError("boom")

    window, _, _ = env(fail=fail, auto_scan=True)
    finish(qtbot, window)
    state["fail"] = True
    window.scan()
    finish(qtbot, window)
    assert window.phase == "error" and window.table.model().rowCount() == 2
    assert window.table_stack.currentWidget() is window.table


def test_cancel_scan(env, qtbot):
    entered, release = Event(), Event()

    def fail():
        entered.set()
        release.wait(3)

    window, _, _ = env(fail=fail)
    window.scan()
    qtbot.waitUntil(entered.is_set)
    window.scan_button.click()  # becomes Cancel
    assert not window.scan_button.isEnabled()
    release.set()
    qtbot.waitUntil(lambda: window._active is None and window.phase == "idle", timeout=5000)
    assert window.phase == "idle" and "cancelled" in window.status_left.text()
    assert window.table.model().rowCount() == 0 and window.scan_button.isEnabled()


def test_custom_library_is_saved_listed_and_removed(env, qtbot, tmp_path):
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    folder = tmp_path / "lib"
    folder.mkdir()
    window.pick_directory = lambda title: str(folder)
    assert window.add_library_folder()
    finish(qtbot, window)
    context = contexts[0]
    assert context.config.roots == ["/configured", str(folder)]
    assert context.config_writes == 1 and context.saved
    assert context.seen_roots[-1] == ["/configured", str(folder)]
    assert "Saved the folder" in window.status_left.text()
    listed = [window.settings_page.roots.item(i).text()
              for i in range(window.settings_page.roots.count())]
    assert listed == ["/configured", str(folder)]
    # The same folder is not saved twice and no second config write happens.
    window.pick_directory = lambda title: str(folder)
    assert window.add_library_folder()
    finish(qtbot, window)
    assert context.config_writes == 1
    assert "Already saved" in window.status_left.text()
    # Removing it from Settings stops future scans and keeps the folder itself.
    window.settings_page.roots.setCurrentRow(1)
    window.settings_page.remove_root.click()
    finish(qtbot, window)
    assert context.config.roots == ["/configured"]
    assert context.config_writes == 2
    assert folder.is_dir()


def test_add_game_saves_folder_and_executable(env, qtbot, tmp_path, monkeypatch):
    install = tmp_path / "Solo"
    install.mkdir()
    exe = install / "Solo.exe"
    exe.write_bytes(b"MZ")
    extra, report = make_game("Solo", root=str(install), install=install, exe="Solo.exe")
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    contexts[0].games[extra.key] = (extra, report)
    monkeypatch.setattr(production, "game_from_path", lambda path: extra)
    window.pick_executable = lambda title: str(exe)
    assert window.add_game_executable()
    finish(qtbot, window)
    config = contexts[0].config
    assert str(install) in config.roots
    assert config.exe_overrides[extra.key] == str(exe)
    assert contexts[0].config_writes == 2  # one root, one executable selection
    assert not (install / ".xemfg").exists()  # no game state was written


def test_add_game_folder_saves_the_root(env, qtbot, tmp_path, monkeypatch):
    install = tmp_path / "FolderGame"
    install.mkdir()
    exe = install / "FolderGame.exe"
    exe.write_bytes(b"MZ")
    extra, report = make_game("FolderGame", root=str(install), install=install, exe=None, candidates=[exe])
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    contexts[0].games[extra.key] = (extra, report)
    monkeypatch.setattr(production, "game_from_path", lambda path: extra)
    window.pick_directory = lambda title: str(install)
    assert window.add_game_folder()
    finish(qtbot, window)
    assert str(install) in contexts[0].config.roots
    # A folder given as a folder already resolved its executable: only the root is new.
    assert contexts[0].config.exe_overrides == {}
    assert contexts[0].config_writes == 1


def test_executable_choice_is_saved_only_inside_the_game(env, qtbot, tmp_path):
    install = tmp_path / "TieGame"
    install.mkdir()
    first, second = install / "first.exe", install / "second.exe"
    first.write_bytes(b"MZ")
    second.write_bytes(b"MZ")
    game, report = make_game("TieGame", install=install, exe=None, candidates=[first, second])
    window, _, contexts = env(games={game.key: (game, report)}, auto_scan=True)
    finish(qtbot, window)
    entry = window.state.selected
    assert entry is not None and entry.executable_candidates == (str(first), str(second))
    assert not window.details.executable_button.isHidden()
    window.pick_executable_from = lambda g: str(second)
    window.details.executable_button.click()
    finish(qtbot, window)
    assert contexts[0].config.exe_overrides[entry.key] == str(second)
    assert contexts[0].config_writes == 1
    # A path outside the install folder is rejected before anything is saved.
    outside = tmp_path / "outside.exe"
    outside.write_bytes(b"MZ")
    window.pick_executable_from = lambda g: str(outside)
    window.details.executable_button.click()
    finish(qtbot, window)
    assert contexts[0].config.exe_overrides == {entry.key: str(second)}
    assert "Not saved" in window.status_left.text()


def test_settings_page_shows_and_saves_existing_defaults(env, qtbot):
    config = {"roots": ["C:/Games"], "dmfg_target": 144, "default_proxy": "winmm.dll", "fsr4": "keep"}
    window, _, contexts = env(auto_scan=True, config=config)
    finish(qtbot, window)
    page = window.settings_page
    assert page.dmfg.value() == 144
    assert page.proxy.currentText() == "winmm.dll"
    assert "dxgi.dll" in [page.proxy.itemText(i) for i in range(page.proxy.count())]
    assert page.fsr4.currentData() == "keep"
    assert [page.roots.item(i).text() for i in range(page.roots.count())] == ["C:/Games"]
    assert page.config_path.text() == str(contexts[0].paths.config_file)
    assert not page.save.isEnabled()  # nothing changed yet
    page.dmfg.setValue(120)
    page.proxy.setCurrentText("dxgi.dll")
    page.fsr4.setCurrentIndex(page.fsr4.findData("nightly"))
    assert page.save.isEnabled()
    page.save.click()
    finish(qtbot, window)
    cfg = contexts[0].config
    assert (cfg.dmfg_target, cfg.default_proxy, cfg.fsr4) == (120, "dxgi.dll", "nightly")
    assert contexts[0].config_writes == 1
    assert "Saved" in window.status_left.text()


def test_main_window_forwards_the_selected_render_gpu(env, qtbot):
    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    seen = []
    window._change = lambda operation, change, message: seen.append((operation, change))
    window._save_settings({"dmfg_target": 171, "default_proxy": "dxgi.dll", "fsr4": "official",
                           "gpu": "0000:03:00.0"})
    assert seen and seen[0][0] == "save_settings" and seen[0][1].gpu == "0000:03:00.0"


def test_settings_reject_unknown_fsr4_without_writing(env, qtbot):
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    page = window.settings_page
    page.fsr4.setCurrentText("bogus-choice")
    page.save.click()
    finish(qtbot, window)
    assert contexts[0].config.fsr4 == "official"
    assert contexts[0].config_writes == 0
    assert not page.fsr4.isEditable()
    assert page.fsr4.currentData() == "official"
    assert not page.save.isEnabled()


def test_configuration_is_preview_only_and_never_pretends(env, qtbot):
    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    window.state.select("root:/games/Alpha")
    window.table.select_key("root:/games/Alpha")
    window._refresh_selected()
    cfg = window.config
    assert cfg.advanced.isHidden() and not cfg.advanced_toggle.isChecked()  # collapsed by default
    assert "writes are locked" in cfg.note.text() and "reference" in cfg.note.text()
    assert cfg.frame_generation.count() == 4 and cfg.fg_input.isEnabled()
    assert not cfg.apply.isEnabled() and not cfg.restore.isEnabled()
    cfg.advanced_toggle.setChecked(True)
    assert [cfg.fsr4.itemData(i) for i in range(cfg.fsr4.count())] == ["official", "nightly"]  # backend choices
    assert not cfg.fsr4.isHidden() and cfg.fsr4.currentData() == "official"
    cfg.fsr4.setCurrentIndex(1)  # browsing is allowed, but nothing becomes a draft or enables Apply
    cfg.fg_input.setCurrentIndex(0)
    assert not cfg.apply.isEnabled() and not window.state.is_dirty("root:/games/Alpha")
    window._apply()
    assert "nothing was changed" in window.status_left.text()
    assert not hasattr(window.worker, "apply")
    # an incompatible game offers nothing to change
    window.state.select("root:/games/Beta")
    window._refresh_selected()
    assert not cfg.frame_generation.isEnabled() and "Not configurable" in cfg.note.text()


def test_fsr4_hidden_for_non_amd_or_unknown_gpu(env, qtbot):
    window, _, _ = env(auto_scan=True, gpu=("Fake GeForce", "NVIDIA", False))
    finish(qtbot, window)
    window.state.select("root:/games/Alpha")
    window._refresh_selected()
    window.config.advanced_toggle.setChecked(True)
    assert window.config.fsr4.isHidden() and "AMD" in window.config.fsr4_note.text()
    window2, _, _ = env(auto_scan=True, gpu=("GPU not detected", "unknown", False))
    finish(qtbot, window2)
    window2.state.select("root:/games/Alpha")
    window2._refresh_selected()
    assert window2.config.fsr4.isHidden()


def test_prompt_requires_explicit_answer_and_routes_to_seams(env, qtbot):
    answers = []

    window, worker, contexts = env()
    seen = {}

    def library_prompt():
        seen["answer"] = contexts[0].ui.confirm("Close the launcher?")
        seen["pick"] = contexts[0].ui.pick("Which exe?", ["a.exe", "b.exe"])

    window.scan()
    finish(qtbot, window)
    contexts[0].fail = library_prompt
    window.confirm_prompt = lambda message: answers.append(message) or False
    window.pick_prompt = lambda message, options: 1
    window.scan()
    finish(qtbot, window)
    assert answers == ["Close the launcher?"] and seen == {"answer": False, "pick": 1}


def test_responsive_splitter_keyboard_and_pages(env, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QBoxLayout

    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    assert window.lower_row.direction() == QBoxLayout.Direction.LeftToRight
    window.resize(1000, 700)
    qtbot.waitUntil(lambda: window.lower_row.direction() == QBoxLayout.Direction.TopToBottom)
    window.resize(1534, 960)
    qtbot.waitUntil(lambda: window.lower_row.direction() == QBoxLayout.Direction.LeftToRight)
    assert not window.splitter.childrenCollapsible()
    assert [b.text() for b in window.title_bar.tabs.buttons()] == ["Games", "Settings"]
    assert window.pages.count() == 2
    assert window.search.accessibleName() and window.table.accessibleName() and window.empty.accessibleName()
    assert window.focusPolicy() is not None
    assert window.scan_button.text().startswith("&")  # keyboard mnemonic
    window.table.setFocus()
    qtbot.keyClick(window.table, Qt.Key.Key_Down)
    assert window.state.selected_key is not None


def test_close_waits_for_worker_to_stop(env, qtbot):
    entered, release = Event(), Event()

    def fail():
        entered.set()
        release.wait(3)

    window, worker, _ = env(fail=fail)
    window.scan()
    qtbot.waitUntil(entered.is_set)
    window.close()
    assert window.isVisible() and window._closing and not window.scan_button.isEnabled()
    release.set()
    qtbot.waitUntil(lambda: window._stopped, timeout=5000)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


def test_stale_outcome_is_ignored(env, qtbot):
    from xemfg.gui.core_worker import Outcome

    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    window._completed(Outcome(999, "error", error="old"))
    assert window.phase == "ready"


def test_demo_is_labelled_everywhere_and_production_never(qtbot):
    from PySide6.QtWidgets import QApplication

    from xemfg.gui import fixtures, theme
    from xemfg.gui.main_window import MainWindow

    theme.apply(QApplication.instance())
    window = MainWindow(fixtures.FixtureBackend("amd"), native_frame=False)
    qtbot.addWidget(window)
    assert "Demo data" in window.banner.text() and "Synthetic" in window.status_right.text()
    assert not window.add_library.isVisibleTo(window) and window.demo
    assert "Demo mode" in window.settings_page.defaults_status.text()
    assert not window.settings_page.defaults.isEnabled()
    assert "Demo mode" in window.settings_page.updates_section.summary.text()
    with pytest.raises(ValueError):
        MainWindow(native_frame=False)


def test_only_the_expected_config_operations_exist():
    from xemfg.gui.bridge import ReadOnlyContext
    from xemfg.gui.core_worker import CONFIG_OPERATIONS, READ_OPERATIONS

    assert set(READ_OPERATIONS) == {"scan", "report", "check_updates"}
    assert set(CONFIG_OPERATIONS) == {"add_root", "remove_root", "add_game", "set_executable", "save_settings"}
    for name in ("apply", "install", "uninstall", "launch", "set_proton_overrides", "repair", "update"):
        assert not hasattr(ReadOnlyContext, name)


def test_updates_page_reports_local_metadata_without_an_update_claim(env, qtbot, tmp_path):
    manifest = FakeManifest()
    manifest.source = tmp_path / "data/manifest.toml"
    window, _, _ = env(manifest=manifest)
    window.scan()
    finish(qtbot, window)
    page = window.settings_page.updates_section
    assert "Local metadata only" in page.summary.text()
    details = page.details_text()
    assert "XeMFG Helper (application):" in details
    assert "Newest known OptiScaler (dashdogy): o1" in details
    assert "Newest known OptiScaler nightly: n1" in details
    assert "set-a" in details
    assert "Refresh reads the latest component releases" in page.note.text()
    assert "update available" not in (page.summary.text() + details).lower()
    # Refreshing is read-only; this fake context cannot reach upstream, so it says so.
    window.settings_page.updates_section.refresh.click()
    finish(qtbot, window)
    assert "could not be read" in window.settings_page.updates_section.summary.text()


def test_updates_section_lives_in_settings_and_keeps_its_refresh_action(env, qtbot):
    window, _, _ = env(auto_scan=True)
    finish(qtbot, window)
    settings = window.settings_page
    assert window.pages.count() == 2 and window.pages.widget(1) is settings
    assert settings.updates.isVisibleTo(settings)
    assert settings.updates_section.refresh.isEnabled()
    assert "Refresh reads the latest component releases" in settings.updates_section.note.text()

    window.title_bar.tabs.button(1).click()
    assert window.pages.currentWidget() is settings
    assert settings.updates_section.summary.text()

    settings.updates_section.refresh.click()
    finish(qtbot, window)
    assert settings.updates_section.refresh.isEnabled()


def test_updates_page_states_unavailability_explicitly(env, qtbot):
    window, _, _ = env()  # the fake context has no manifest
    window.scan()
    finish(qtbot, window)
    assert "unavailable" in window.settings_page.updates_section.summary.text().lower()
    assert "No local manifest" not in window.settings_page.updates_section.summary.text()
    assert window.settings_page.updates_section.refresh.isEnabled()


def test_updates_refresh_does_not_write_config(env, qtbot):
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    window.settings_page.updates_section.refresh.click()
    finish(qtbot, window)
    assert contexts[0].config_writes == 0


def _update_item(component="mfgu", key="root:/games/Alpha", title="Alpha", installed="v1.7.2",
                 available="v1.7.3", status="update", version="v1.7.3"):
    from xemfg.gui.contracts import UpdateItem

    return UpdateItem(component, "MFG Unlocker (XeMFG component)", installed, available, status,
                      version=version, game_key=key, game_title=title)


def _update_status(item, *, summary="Upstream checked. 1 component update available.", live=True):
    from xemfg.gui.contracts import LocalStatus

    return LocalStatus(True, summary, ("XeMFG Helper (application): test",),
                       app_version="test", upstream=(item,), games=(item,), live=live)


def test_launch_update_check_is_automatic_nonblocking_single_and_navigation(env, qtbot, monkeypatch):
    from PySide6.QtCore import Qt

    entered, release = Event(), Event()
    calls = []
    item = _update_item()

    def live_status(ctx, app_version):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return _update_status(item)

    monkeypatch.setattr(production, "live_status", live_status)
    window, _, contexts = env(auto_scan=True)
    window.confirm_prompt = lambda message: pytest.fail("the launch check must not open a dialog")
    window.pick_prompt = lambda *args: pytest.fail("the launch check must not open a dialog")
    qtbot.waitUntil(entered.is_set, timeout=5000)
    assert window.phase == "ready" and window.table.model().rowCount() == 2
    assert window._jobs  # the check is still running on the worker, not blocking the window
    assert window.title_bar.update_badge.isHidden()
    # The read-only launch check must not lock unrelated work or offer a duplicate refresh.
    assert not window._is_busy()
    assert window.scan_button.isEnabled()
    assert window.add_library.isEnabled()
    assert window.manage_libraries.isEnabled()
    assert window.config.isEnabled()
    window.refresh_updates()
    window.refresh_updates()
    assert len(calls) == 1
    release.set()
    finish(qtbot, window)

    assert len(calls) == 1
    assert contexts[0].config_writes == 0
    assert window._update_request is None
    assert window.title_bar.update_badge.isVisibleTo(window)
    assert window.title_bar.update_badge.text() == "1"
    assert "update" in window.title_bar.update_badge.accessibleName()
    assert window.title_bar.update_badge.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    window.title_bar.tabs.button(1).click()
    assert window.pages.currentWidget() is window.settings_page

    window.scan()
    finish(qtbot, window)
    assert len(calls) == 1  # a later scan does not start another automatic check

    window.settings_page.updates_section.refresh.click()
    finish(qtbot, window)
    assert len(calls) == 2  # the manual Refresh still works


def test_update_badge_preserves_known_state_on_failure_and_clears_when_current(env, qtbot, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    from xemfg.gui.contracts import LocalStatus

    item = _update_item()
    known = _update_status(item)
    current = LocalStatus(True, "Upstream checked. Installed components match the latest releases.",
                          ("XeMFG Helper (application): test",), app_version="test", live=True)
    mode = {"value": "known"}

    def live_status(ctx, app_version):
        if mode["value"] == "offline":
            raise RuntimeError("network unavailable")
        return known if mode["value"] == "known" else current

    monkeypatch.setattr(production, "live_status", live_status)
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    page = window.settings_page.updates_section
    assert window.title_bar.update_badge.text() == "1"
    assert page.update_rows.findChildren(QPushButton)

    mode["value"] = "offline"
    page.refresh.click()
    finish(qtbot, window)
    assert window.title_bar.update_badge.text() == "1"
    assert window.title_bar.update_badge.isVisibleTo(window)
    assert "last known component state" in page.summary.text()
    assert page.update_rows.findChildren(QPushButton)  # the known comparison is still shown
    assert contexts[0].config_writes == 0

    mode["value"] = "current"
    page.refresh.click()
    finish(qtbot, window)
    assert window.title_bar.update_badge.isHidden()
    assert "match the latest releases" in page.summary.text()
    assert not page.update_rows.findChildren(QPushButton)


def test_closing_during_the_launch_check_does_not_wait_for_it(env, qtbot, monkeypatch):
    entered, release = Event(), Event()
    item = _update_item()

    def live_status(ctx, app_version):
        entered.set()
        assert release.wait(10)
        return _update_status(item)

    monkeypatch.setattr(production, "live_status", live_status)
    window, _, contexts = env(auto_scan=True)
    qtbot.waitUntil(entered.is_set, timeout=5000)
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=2000)
    assert not window.isVisible()  # closing does not hide the window behind the read-only check
    release.set()
    qtbot.waitUntil(lambda: window._stopped, timeout=5000)
    assert contexts[0].config_writes == 0


def test_offline_check_keeps_known_status_without_a_scripted_failure(env, qtbot):
    """A real live_status returns a normal outcome with live=False when upstream is unreadable."""
    from dataclasses import replace
    from PySide6.QtWidgets import QPushButton

    window, _, contexts = env(auto_scan=False)
    item = _update_item()
    known = _update_status(item)
    window._known_updates = known
    window.state.snapshot = replace(window.state.snapshot, updates=known)
    window.refresh()
    page = window.settings_page.updates_section
    assert window.title_bar.update_badge.text() == "1"

    page.refresh.click()  # this fake context has no manifest, so live_status is non-live
    finish(qtbot, window)

    assert window.title_bar.update_badge.text() == "1"
    assert window.title_bar.update_badge.isVisibleTo(window)
    assert "last known component state" in page.summary.text()
    assert page.update_rows.findChildren(QPushButton)
    assert contexts[0].config_writes == 0


def test_user_work_runs_while_the_update_check_is_still_blocked(env, qtbot, monkeypatch, tmp_path):
    entered, release = Event(), Event()
    item = _update_item()

    def live_status(ctx, version):
        entered.set()
        assert release.wait(10)
        return _update_status(item)

    monkeypatch.setattr(production, "live_status", live_status)
    window, _, contexts = env(auto_scan=True)
    qtbot.waitUntil(entered.is_set, timeout=5000)
    context = contexts[0]
    before = len(context.seen_roots)

    window.scan()
    qtbot.waitUntil(lambda: len(context.seen_roots) > before, timeout=3000)
    qtbot.waitUntil(lambda: window.phase == "ready", timeout=3000)
    assert window._updates_running()  # the check is still waiting on the network

    folder = tmp_path / "extra-library"
    folder.mkdir()
    window.pick_directory = lambda title: str(folder)
    writes = context.config_writes
    assert window.add_library_folder()
    qtbot.waitUntil(lambda: context.config_writes > writes, timeout=3000)
    qtbot.waitUntil(lambda: window.phase == "ready" and not window._is_busy(), timeout=3000)
    assert window._updates_running()

    release.set()
    finish(qtbot, window)
    assert window.title_bar.update_badge.text() == "1"


def test_close_while_update_check_is_blocked_does_not_join_the_network(env, qtbot, monkeypatch):
    entered, release, returned = Event(), Event(), Event()
    item = _update_item()

    def live_status(ctx, version):
        entered.set()
        assert release.wait(10)
        returned.set()
        return _update_status(item)

    monkeypatch.setattr(production, "live_status", live_status)
    window, worker, contexts = env(auto_scan=True)
    qtbot.waitUntil(entered.is_set, timeout=5000)
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=2000)
    assert worker.wait(3000)  # the serial worker is idle even though the check is blocked
    release.set()
    qtbot.waitUntil(returned.is_set, timeout=5000)
    assert contexts[0].config_writes == 0


def test_failed_initial_scan_does_not_discard_a_live_update_comparison(env, qtbot, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    item = _update_item()
    monkeypatch.setattr(production, "live_status", lambda ctx, version: _update_status(item))
    state = {"fail": True}

    def fail():
        if state["fail"]:
            raise OSError("disk unreadable")

    window, _, _ = env(fail=fail, auto_scan=True)
    finish(qtbot, window)
    assert window.phase == "error" and window.state.snapshot.games == ()
    assert window.title_bar.update_badge.text() == "1"
    assert window.settings_page.updates_section.update_rows.findChildren(QPushButton)

    state["fail"] = False
    window.scan()
    finish(qtbot, window)
    assert window.phase == "ready" and window.table.model().rowCount() == 2
    assert window.title_bar.update_badge.text() == "1"


def test_cancelled_initial_scan_does_not_discard_a_live_update_comparison(env, qtbot, monkeypatch):
    entered, release = Event(), Event()
    item = _update_item()

    def fail():
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(production, "live_status", lambda ctx, version: _update_status(item))
    window, _, _ = env(fail=fail, auto_scan=True)
    qtbot.waitUntil(entered.is_set, timeout=5000)
    window.scan_button.click()  # becomes Cancel
    release.set()
    finish(qtbot, window)
    assert window.phase == "idle"
    assert window.title_bar.update_badge.text() == "1"


def test_known_updates_survive_a_rescan_and_steamgriddb_completion(env, qtbot, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    from xemfg.gui.core_worker import Outcome

    item = _update_item()
    monkeypatch.setattr(production, "live_status", lambda ctx, version: _update_status(item))
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    page = window.settings_page.updates_section
    assert window.title_bar.update_badge.text() == "1"
    assert page.update_rows.findChildren(QPushButton)

    window.scan()  # the rescan snapshot carries local-only status; the known comparison must stay
    finish(qtbot, window)
    assert window.title_bar.update_badge.text() == "1"
    assert page.update_rows.findChildren(QPushButton)

    window._jobs[77] = "sgdb_status"
    window._completed(Outcome(77, "ok", report=SimpleNamespace(ok=True, message="SteamGridDB status read")))
    assert window.title_bar.update_badge.text() == "1"
    assert page.update_rows.findChildren(QPushButton)
    assert contexts[0].config_writes == 0


def test_badge_clears_after_an_affected_game_is_removed_and_rescanned(env, qtbot, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    item = _update_item()
    monkeypatch.setattr(production, "live_status", lambda ctx, version: _update_status(item))
    window, _, contexts = env(auto_scan=True)
    finish(qtbot, window)
    assert window.title_bar.update_badge.text() == "1"

    contexts[0].games.pop("root:/games/Alpha")
    window.scan()
    finish(qtbot, window)
    assert window.title_bar.update_badge.isHidden()
    assert not window.settings_page.updates_section.update_rows.findChildren(QPushButton)


def test_applying_one_of_two_updates_recounts_the_remaining_summary(env, qtbot, monkeypatch):
    from types import SimpleNamespace

    from xemfg.gui.contracts import LocalStatus, UpdateItem, UpdateRequest
    from xemfg.gui.core_worker import Outcome

    alpha = _update_item(key="root:/games/Alpha")
    beta = _update_item(key="root:/games/Beta", title="Beta")
    status = LocalStatus(True, "Upstream checked. 2 component updates available.", (),
                         upstream=(alpha, beta), games=(alpha, beta), live=True)
    monkeypatch.setattr(production, "live_status", lambda ctx, version: status)
    games = {g.key: (g, r) for g, r in (make_game("Alpha"), make_game("Beta"))}
    window, _, contexts = env(games=games, auto_scan=True)
    finish(qtbot, window)
    assert window.title_bar.update_badge.text() == "2"

    request = UpdateRequest("root:/games/Alpha", "mfgu", "v1.7.3")
    window._update_request = request
    window._game_key = request.key
    window._jobs[88] = "update_component"
    window._completed(Outcome(88, "ok", report=SimpleNamespace(ok=True, message="Component updated")))
    finish(qtbot, window)

    assert window.title_bar.update_badge.text() == "1"
    assert "1 component update available" in window.settings_page.updates_section.summary.text()
    assert contexts[0].config_writes == 0


def test_local_steam_artwork_and_placeholder_fallback(qtbot, tmp_path):
    from PySide6.QtGui import QColor, QPixmap

    from xemfg.gui import art

    cache = tmp_path / "Steam/appcache/librarycache"
    cache.mkdir(parents=True)
    portrait = cache / "123456_library_600x900.png"
    header = cache / "123456_header.png"
    for path, size in ((portrait, (6, 9)), (header, (10, 5))):
        image = QPixmap(*size)
        image.fill(QColor("#336699"))
        assert image.save(str(path))
    game, _ = make_game("Art Game", source=Source.STEAM, appid="123456")
    assert production.local_artwork(game, tmp_path / "Steam") == (str(portrait.resolve()),
                                                                   str(header.resolve()))
    assert production.local_artwork(game, None) == (None, None)
    assert production.local_artwork(make_game("Local")[0], tmp_path / "Steam") == (None, None)
    pixmap = art.local_art(str(portrait), *art.PORTRAIT, 1.0)
    assert pixmap is not None and not pixmap.isNull()
    assert (pixmap.width(), pixmap.height()) == art.PORTRAIT
    high_dpi = art.local_art(str(header), *art.CAPSULE, 2.0)
    assert high_dpi is not None and high_dpi.devicePixelRatio() == 2.0
    assert (high_dpi.width(), high_dpi.height()) == (art.CAPSULE[0] * 2, art.CAPSULE[1] * 2)
    assert art.local_art(None, *art.PORTRAIT, 1.0) is None
    assert art.local_art(str(cache / "missing.jpg"), *art.PORTRAIT, 1.0) is None
    broken = cache / "broken.png"
    broken.write_bytes(b"not an image")
    assert art.local_art(str(broken), *art.PORTRAIT, 1.0) is None
    assert not art.picture(None, "Art Game", 1, *art.PORTRAIT, 1.0).isNull()  # drawn placeholder


def test_scan_uses_local_steam_artwork(env, qtbot, tmp_path):
    from PySide6.QtGui import QColor, QPixmap

    steam_root = tmp_path / "Steam"
    cache = steam_root / "appcache/librarycache"
    cache.mkdir(parents=True)
    for name, size in (("111_library_600x900.png", (6, 9)), ("111_header.png", (10, 5))):
        image = QPixmap(*size)
        image.fill(QColor("#336699"))
        assert image.save(str(cache / name))
    game, report = make_game("Art Game", source=Source.STEAM, appid="111")
    window, _, _ = env(games={game.key: (game, report)}, auto_scan=True, steam_root=steam_root)
    finish(qtbot, window)
    entry = window.state.game("steam:111")
    assert entry is not None
    assert entry.art_portrait == str((cache / "111_library_600x900.png").resolve())
    assert entry.art_header == str((cache / "111_header.png").resolve())


def test_artwork_and_production_have_no_network_path():
    for name in ("art.py", "production.py", "games_table.py", "details.py"):
        text = (GUI_DIR / name).read_text(encoding="utf-8").lower()
        for forbidden in ("http://", "https://", "urlopen", "requests.", "httpx", "socket."):
            assert forbidden not in text, (name, forbidden)


def test_worker_rejects_unknown_operations_before_context(env, qtbot):
    window, worker, contexts = env()
    outcomes = []
    worker.completed.connect(outcomes.append)
    worker.submit("apply")
    qtbot.waitUntil(lambda: bool(outcomes), timeout=5000)
    assert outcomes[0].status == "blocked"
    assert not contexts


def test_gui_core_imports_are_confined_and_have_no_side_effect_modules():
    allowed = {"operations.py": None, "reviews.py": None, "production.py": None, "smoke.py": None,
               "app.py": "core.context",  # app builds the worker's Context lazily; reviews runs on the worker
               "diagnostics.py": "core.platform",  # only to locate the log in xemfg's data folder
               "state.py": "version"}  # the shared version label, outside core
    for path in GUI_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 2 and node.module != "core.review":
                # core.review is the typed presentation contract: plain dataclasses, no I/O imports
                assert path.name in allowed, f"{path.name} imports the core ({node.module})"
                assert allowed[path.name] in (None, node.module), (path.name, node.module)
            names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                     [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else [])
            for name in names:
                if path.name == "steamgriddb.py":
                    continue  # optional explicitly requested artwork client; network behavior tested separately
                assert not name.startswith(("subprocess", "httpx", "socket", "winreg", "urllib", "requests",
                                            "xemfg.core", "xemfg.tui", "xemfg.cli")), f"{path.name} imports {name}"


def test_production_module_only_reads():
    text = (GUI_DIR / "production.py").read_text(encoding="utf-8")
    assert "apply.target_versions" in text and "apply.Request" in text  # metadata only
    for forbidden in ("save_config", "write_bytes", "write_text", "publish_registry", "build_swap", "subprocess",
                      "urlopen", "httpx", "Fetcher"):
        assert forbidden not in text, forbidden


# ---------------------------------------------------------------- real core Context on the Linux fixtures


@pytest.mark.parametrize("gpu_kwargs, vendor, eligible", [
    (dict(vendor_id=0x1002, device_id=0x7480, detected="rdna3"), "AMD", True),
    (dict(vendor_id=0x10DE, device_id=0x2786, detected="other", driver="nvidia"), "NVIDIA", False),
])
def test_real_context_scan_reports_gpu_and_backend_fsr4_choices(tmp_path, monkeypatch, gpu_kwargs, vendor, eligible):
    pytest.importorskip("tomli_w")
    from fakes import TIER_FILES, World
    from fakes import fake_runtime
    from fakeset import setup_sets
    from xemfg.core.context import Context
    from xemfg.core.gpu import Gpu
    from xemfg.gui.bridge import ReadOnlyContext

    world = World(tmp_path)
    monkeypatch.setenv("HOME", str(world.home))
    world.faugus_game("alpha", "Alpha", tmp_path / "Alpha", TIER_FILES["native"])
    world.faugus_game("beta", "Beta", tmp_path / "Beta", TIER_FILES["nothing"])
    _, fetcher = setup_sets(world)

    def factory(ui):
        ctx = Context(world.paths, world.locations(), ui, lambda: fetcher, steam_running_fn=lambda: False,
                      faugus_running_fn=lambda: False, sysfs=tmp_path / "sys", **fake_runtime(world.tmp))
        gpu = Gpu("card1", "0000:03:00.0", boot_vga=True, **{"driver": "amdgpu", **gpu_kwargs})
        ctx.gpus = lambda: [gpu]  # no sysfs symlinks needed
        return ctx

    result = ReadOnlyContext(factory, SimpleNamespace()).scan(lambda: None)
    snap = result.snapshot
    assert (snap.gpu.vendor, snap.gpu.fsr4_eligible) == (vendor, eligible)
    by_title = {g.title: g for g in snap.games}
    alpha, beta = by_title["Alpha"], by_title["Beta"]
    assert alpha.compatibility.ready and alpha.compatibility.evidence
    assert alpha.input_options and alpha.frame_generation_options
    assert alpha.current is not None and alpha.configurable and alpha.write_enabled
    assert not alpha.optiscaler.installed  # supported defaults are not an installed-state claim
    assert not beta.compatibility.ready and not beta.fsr4_options and not beta.input_options
    assert fetcher.calls == []  # choices come from manifest metadata: no downloads
    assert snap.settings is not None and not snap.settings.roots
    assert snap.updates is not None and snap.updates.available
    if eligible:
        assert alpha.fsr4_options and sum(o.default for o in alpha.fsr4_options) == 1
        assert any(o.value.startswith("official") for o in alpha.fsr4_options)
        assert all(".dll" not in o.label for o in alpha.fsr4_options)
        assert not result.errors
    else:
        assert alpha.fsr4_options == ()


def test_two_amd_gpus_auto_pick_discrete_and_keep_both_choices(tmp_path, monkeypatch):
    pytest.importorskip("tomli_w")
    from fakes import TIER_FILES, World, fake_gpu
    from fakes import fake_runtime
    from fakeset import setup_sets
    from xemfg.core.context import Context
    from xemfg.core.host import WindowsHost
    from xemfg.gui.bridge import ReadOnlyContext
    from xemfg.gui import production

    world = World(tmp_path)
    monkeypatch.setenv("HOME", str(world.home))
    world.faugus_game("alpha", "Alpha", tmp_path / "Alpha", TIER_FILES["native"])
    _, fetcher = setup_sets(world)
    dgpu = fake_gpu(0, "0000:03:00.0", 0x1002, 0x7480, (11, 0, 2))   # RX 7600 XT: RDNA 3 desktop INT8
    igpu = fake_gpu(1, "0000:12:00.0", 0x1002, 0x13C0, (10, 3, 6))   # Raphael / Radeon 610M
    contexts = []

    def factory(ui):
        ctx = Context(world.paths, world.locations(), ui, lambda: fetcher, host=WindowsHost(),
                      steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                      **fake_runtime(world.tmp))
        ctx.gpus = lambda: [dgpu, igpu]
        ctx.config.roots = [str(tmp_path / "Alpha")]
        contexts.append(ctx)
        return ctx

    result = ReadOnlyContext(factory, SimpleNamespace()).scan(lambda: None)

    assert not result.snapshot.gpu.needs_selection
    assert (result.snapshot.gpu.vendor, result.snapshot.gpu.fsr4_eligible) == ("AMD", True)
    assert "RX 7000" in result.snapshot.gpu.label  # the discrete RX 7600 XT wins over the iGPU
    assert result.snapshot.settings is not None
    labels = {slot: label for label, slot in result.snapshot.settings.gpu_options}
    assert set(labels) == {dgpu.slot, igpu.slot}
    assert "discrete" in labels[dgpu.slot] and "integrated" in labels[igpu.slot]
    alpha = next(game for game in result.snapshot.games if game.title == "Alpha")
    assert alpha.fsr4_options and any(o.value == "official" for o in alpha.fsr4_options)

    ctx = contexts[0]
    gpu, error = production.probe_gpu(ctx)
    assert error is None and (gpu.vendor, gpu.fsr4_eligible) == ("AMD", True)
    options, error = production.fsr4_options(ctx, gpu)
    assert error is None
    assert any(option.value == "official" and "INT8" in option.tooltip for option in options)

    ctx.config.gpu = igpu.slot
    other, _ = production.probe_gpu(ctx)
    assert other.label != gpu.label and "built-in" in other.label.lower()
    ctx.config.gpu = "0000:99:00.0"  # gone: recover the visible discrete default, mark stale
    recovered = ctx.gpu_selection()
    assert recovered.gpu is not None and recovered.stale and recovered.gpu.slot == dgpu.slot

    bridge = ReadOnlyContext(lambda ui: ctx, SimpleNamespace())
    saved = bridge.save_settings(lambda: None, SimpleNamespace(gpu=igpu.slot))
    assert saved.ok and ctx.config.gpu == igpu.slot
    assert production.settings_snapshot(ctx).gpu == igpu.slot


def test_settings_page_lists_render_gpus_separately(qtbot):
    from xemfg.gui.contracts import SettingsSnapshot
    from xemfg.gui.settings_page import SettingsPage

    page = SettingsPage()
    qtbot.addWidget(page)
    page.show_settings(SettingsSnapshot(
        gpu="0000:03:00.0",
        gpu_options=(("AMD Navi 33, RDNA 3 discrete [card0, 0000:03:00.0]", "0000:03:00.0"),
                     ("AMD Raphael, RDNA 2 integrated [card1, 0000:12:00.0]", "0000:12:00.0"))))
    texts = [page.gpu.itemText(i) for i in range(page.gpu.count())]
    assert any("discrete" in text for text in texts) and any("integrated" in text for text in texts)
    assert page.gpu.currentData() == "0000:03:00.0"
    page.gpu.setCurrentIndex(page.gpu.findData("0000:12:00.0"))
    assert page.values()["gpu"] == "0000:12:00.0" and page._dirty()


def test_gpu_setting_validation_rejects_an_unknown_slot():
    from xemfg.gui import production

    ctx = SimpleNamespace(gpus=lambda: [SimpleNamespace(slot="0000:03:00.0")])
    assert production.validate_settings(SimpleNamespace(gpu=""), ctx) == {"gpu": ""}
    assert production.validate_settings(SimpleNamespace(gpu="0000:03:00.0"), ctx) == {
        "gpu": "0000:03:00.0"}
    with pytest.raises(ValueError):
        production.validate_settings(SimpleNamespace(gpu="0000:99:00.0"), ctx)


def test_real_context_saves_only_under_its_fixture_profile(tmp_path, monkeypatch):
    pytest.importorskip("tomli_w")
    from fakes import World
    from fakes import fake_runtime
    from xemfg.core.context import Context
    from xemfg.gui.bridge import ReadOnlyContext

    world = World(tmp_path)
    monkeypatch.setenv("HOME", str(world.home))
    library = tmp_path / "MyLibrary"
    library.mkdir()

    def factory(ui):
        return Context(world.paths, world.locations(), ui, lambda: None, steam_running_fn=lambda: False,
                       faugus_running_fn=lambda: False, sysfs=tmp_path / "sys", **fake_runtime(world.tmp))

    adapter = ReadOnlyContext(factory, SimpleNamespace())
    result = adapter.add_root(lambda: None, str(library))
    assert result.ok
    config_file = world.paths.config_file
    assert config_file.exists() and config_file.is_relative_to(tmp_path)
    import tomllib

    saved = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert saved["roots"] == [str(library)]
    assert not (library / ".xemfg").exists()  # no game file or state was written
    removal = adapter.remove_root(lambda: None, str(library))
    assert removal.ok
    assert tomllib.loads(config_file.read_text(encoding="utf-8"))["roots"] == []
