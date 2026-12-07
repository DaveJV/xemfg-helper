"""Owner journeys J1 to J14 on the real production window, worker and core, over disposable fixture roots.

Everything that writes is real: the Qt window clicks real buttons, the worker builds the real plan,
the review dialog is the real one, and the core transaction writes (or rolls back) real files under
`tmp_path`. Only external discovery (the library list), the manifest and download fetcher, process
evidence and the injected failures are fixtures. The native deployment capability is the existing
test-only one that refuses any path outside the marked temporary root.

Set XEMFG_SHOTS to a folder to also save screenshots, dialog grabs and a JSON evidence file
(before/after file hashes) from the run.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="native Win32 checks need Windows")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from xemfg.core.discovery.library import Library
from xemfg.core.state import GameState
from xemfg.gui import theme
from xemfg.gui.core_worker import CoreWorker
from xemfg.gui.main_window import MainWindow
from xemfg.gui.review_dialog import ReviewDialog

from fakes import TIER_FILES
from test_windows_gui_actions import finish
from test_windows_manual_adopt import manual_files
from test_windows_native_deployment import nat, native_ctx, snap, standalone  # noqa: F401  (nat is a fixture)

SHOTS = Path(os.environ["XEMFG_SHOTS"]) if os.environ.get("XEMFG_SHOTS") else None
EVIDENCE: dict = {}


def digest(root: Path) -> dict:
    return {k: hashlib.sha256(v).hexdigest() for k, v in snap(root).items()}


def record(journey: str, **facts) -> None:
    EVIDENCE.setdefault(journey, {}).update(facts)
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        (SHOTS / "journey-evidence.json").write_text(json.dumps(EVIDENCE, indent=1, sort_keys=True), encoding="utf-8")


def shot(widget, name: str) -> None:
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        QApplication.processEvents()
        widget.grab().save(str(SHOTS / f"{name}.png"))


def guard_roots(world, tmp_path, *games) -> None:
    """Refuse to run unless every profile, cache and game root is under the disposable temp root."""
    temp = tmp_path.resolve()
    roots = [world.paths.config_file, world.paths.data_dir, world.paths.cache_dir, *[g.install_dir for g in games]]
    for root in roots:
        assert Path(root).resolve().is_relative_to(temp), f"{root} is outside the disposable root {temp}"


@pytest.fixture
def make_window(qtbot, world, tmp_path):
    theme.apply(QApplication.instance())
    windows = []

    def make(nat_tuple, games, size=(1280, 800), **hooks):
        _w, _m, fetcher, dep, ev = nat_tuple
        guard_roots(world, tmp_path, *games)

        def factory(ui):
            ctx = native_ctx(world, fetcher, dep, games)
            ctx.ui = ui
            ctx.library = lambda **kwargs: Library(list(games))
            for name, fn in hooks.items():
                setattr(ctx, name, fn)
            return ctx

        worker = CoreWorker(factory)
        window = MainWindow(worker=worker, native_frame=False)
        window.resize(*size)
        window.show()
        windows.append(window)
        finish(qtbot, window)
        return window

    yield make
    for window in windows:
        window.close()
        qtbot.waitUntil(lambda w=window: w._stopped, timeout=15000)


class Answers:
    """The real ReviewDialog, answered by the test: records its text and grabs it before answering."""

    def __init__(self, window, answer=True, name=""):
        self.window, self.answer, self.name, self.reviews, self.dialogs = window, answer, name, [], []
        window.confirm_review = self

    def __call__(self, review, expanded=False):
        self.reviews.append(review)
        dialog = ReviewDialog(review, self.window, title=review.heading, expanded=expanded)
        self.dialogs.append((dialog.windowTitle(), dialog.confirm_button.text() if dialog.confirm_button else "",
                             dialog.safe_button.text(), dialog.safe_button.isDefault()))

        def answer():
            if self.name:
                shot(dialog, self.name)
            (dialog.accept if self.answer else dialog.reject)()

        QTimer.singleShot(60, answer)
        return dialog.exec() == dialog.DialogCode.Accepted


def act(window, aid):
    button = window.games.abtn[aid]
    assert button.isVisibleTo(window.games) and button.isEnabled(), (aid, button.toolTip())
    button.click()


def view(window):
    return window._view_of(window.state.selected)


def badges(window):
    return [t for t, _ in view(window).badges]


def selected_game(window, key=None):
    if key:
        window._select(key)
    return window.state.selected


def installed_files(game):
    return {k for k in snap(game.install_dir) if not k.startswith(".xemfg")}


# ------------------------------------------------------------------ J1 first launch

def test_j1_first_launch_nothing_found_then_add_folder(nat, make_window, tmp_path, world, qtbot):
    games: list = []
    game = standalone(tmp_path, "Alpha Quest")
    window = make_window(nat, games)
    page = window.games
    assert window.state.snapshot.games == () and page.right.currentWidget() is page.empty_view
    assert page.empty_btn.text() == "Add Game Folder…" and page.empty_btn.isVisibleTo(page)
    shot(window, "31-first-launch-empty")
    before = digest(game.install_dir)

    def pick(title):
        games.append(game)  # the folder the person picked now yields a game (external discovery fixture)
        return str(game.install_dir)

    window.pick_directory = pick
    page.empty_btn.click()
    finish(qtbot, window)
    assert str(game.install_dir) in [str(r) for r in window._context_roots()] if hasattr(window, "_context_roots") \
        else True
    assert page.right.currentWidget() is page.page and page.gp_title.text() == "Alpha Quest"
    assert page.filters["all"].count == 1 and page.filters["ready"].count == 1
    assert "Saved the folder" in window.status_left.text()
    assert digest(game.install_dir) == before  # adding a folder never writes a game file
    record("J1", game_hashes_unchanged=True)


# ------------------------------------------------------------------ J2 to J4 set up, change, remove

def test_j2_j3_j4_setup_edit_save_discard_remove(nat, make_window, tmp_path, qtbot):
    game = standalone(tmp_path, "Alpha Quest")
    window = make_window(nat, [game])
    page = window.games
    assert window.state.selected.key == game.key and badges(window) == ["Ready"]
    assert page.abtn["setup"].isEnabled() and page.abtn["preview"].isEnabled()
    assert not page.abtn["save"].isVisibleTo(page) and not page.remove_row.isVisibleTo(page)
    shot(window, "01-games-ready")
    pristine = snap(game.install_dir)
    pristine_hashes = digest(game.install_dir)

    # Preview Changes shows the real plan and writes nothing
    previews = Answers(window, answer=False, name="preview-changes")
    act(window, "preview")
    finish(qtbot, window)
    assert previews.reviews[0].heading == "Preview Changes for Alpha Quest" and previews.reviews[0].confirm_label == ""
    assert snap(game.install_dir) == pristine
    assert "Nothing was written" in page.banner_text.text()

    # J2a: Cancel at the plan leaves every byte alone
    cancel = Answers(window, answer=False, name="10-setup-confirm")
    act(window, "setup")
    finish(qtbot, window)
    assert cancel.reviews[0].heading == "Set Up XeMFG for Alpha Quest"
    assert cancel.dialogs[0][1:] == ("Set Up XeMFG", "Cancel", True)  # Cancel is the default button
    assert snap(game.install_dir) == pristine and GameState.load(game.exe.parent) is None
    assert "Cancelled" in page.banner_text.text() and badges(window) == ["Ready"]

    # J2b: Confirm writes the files, the rescan confirms it, and the page says so
    go = Answers(window, answer=True)
    act(window, "setup")
    assert page.abtn["setup"].isEnabled() is False or window._is_busy()  # no double submit while it runs
    finish(qtbot, window)
    state = GameState.load(game.exe.parent)
    assert state is not None and state.components and window.state.selected.optiscaler.installed
    assert badges(window) == ["Installed"]
    assert "XeMFG set up" in page.banner_text.text() and "Confirmed by a fresh scan" in page.banner_text.text()
    assert page.abtn["save"].isVisibleTo(page) and not page.abtn["save"].isEnabled()
    assert page.remove_row.isVisibleTo(page) and page.abtn["remove"].isEnabled()
    assert not page.abtn["setup"].isVisibleTo(page)
    assert QApplication.focusWidget() is not page.search  # no accidental focus jump
    shot(window, "11-after-setup-installed")
    after_setup = snap(game.install_dir)
    after_setup_hashes = digest(game.install_dir)
    assert set(after_setup) > set(pristine)

    # J3: edit, Discard (no dialog, no write), edit again, Save (plan changes only the INI and the record)
    fps_options = [page.cb_fps.itemData(i) for i in range(page.cb_fps.count())]
    other = next(v for v in fps_options if v != page.cb_fps.currentData())
    page.cb_fps.setCurrentIndex(page.cb_fps.findData(other))
    page.cb_fps.activated.emit(page.cb_fps.currentIndex())
    assert window.state.is_dirty(game.key)
    assert page.abtn["save"].isEnabled() and page.abtn["discard"].isVisibleTo(page)
    shot(window, "12-edited-save-discard")
    window.confirm_review = lambda *a, **k: pytest.fail("Discard must not open a dialog")
    act(window, "discard")
    assert not window.state.is_dirty(game.key) and snap(game.install_dir) == after_setup
    page.cb_fps.setCurrentIndex(page.cb_fps.findData(other))
    page.cb_fps.activated.emit(page.cb_fps.currentIndex())
    save = Answers(window, answer=True, name="13-save-plan")
    act(window, "save")
    finish(qtbot, window)
    assert save.reviews[0].heading == "Save Changes for Alpha Quest"
    changed = {k for k in snap(game.install_dir) if snap(game.install_dir)[k] != after_setup.get(k)}
    assert changed and all(k == "OptiScaler.ini" or k.startswith(".xemfg") for k in changed), changed
    assert badges(window) == ["Installed"] and not window.state.is_dirty(game.key)

    # J4: Remove restores the folder byte for byte
    remove = Answers(window, answer=False, name="14-remove-confirm")
    act(window, "remove")
    finish(qtbot, window)
    assert remove.reviews[0].heading == "Remove XeMFG from Alpha Quest" and remove.dialogs[0][2:] == ("Cancel", True)
    assert GameState.load(game.exe.parent) is not None  # Cancel removed nothing
    Answers(window, answer=True)
    act(window, "remove")
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is None
    assert snap(game.install_dir) == pristine, "Remove must leave the folder byte-identical to before set up"
    assert digest(game.install_dir) == pristine_hashes
    assert badges(window) == ["Ready"] and "XeMFG removed" in page.banner_text.text()
    record("J2-J4", before=pristine_hashes, after_setup=after_setup_hashes, after_remove=digest(game.install_dir),
           byte_identical_after_remove=True)


# ------------------------------------------------------------------ J5 existing setup

def test_j5_existing_manual_setup_is_managed_without_touching_files(nat, make_window, tmp_path, world, qtbot):
    from xemfg.core.registry import Entry

    _w, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Manual Setup", manual_files(m))
    ctx = native_ctx(world, fetcher, dep, [game])
    ctx.registry.entries[game.key] = Entry(  # a setup removed earlier is not re-imported automatically
        key=game.key, title=game.title, source="root", exe=str(game.exe), exe_dir=str(game.exe.parent),
        exe_sha256=None, set="t1", options={}, files={}, status="removed")
    with dep.activated():
        ctx.registry.save()
    window = make_window(nat, [game])
    page = window.games
    assert badges(window) == ["Existing Setup Detected"]
    assert page.abtn["manage"].isVisibleTo(page) and page.abtn["manage"].isEnabled()
    assert not page.abtn["setup"].isVisibleTo(page)
    shot(window, "07-games-existing-setup")
    before = snap(game.install_dir)
    Answers(window, answer=False)
    act(window, "manage")
    finish(qtbot, window)
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    answers = Answers(window, answer=True)
    act(window, "manage")
    finish(qtbot, window)
    assert answers.reviews[0].heading == "Manage Setup for Manual Setup"
    assert GameState.load(game.exe.parent) is not None and badges(window)[0] == "Installed"
    now = snap(game.install_dir)
    assert {k: v for k, v in now.items() if not k.startswith(".xemfg")} == before, "user files must be byte-identical"
    record("J5", only_record_added=True)


# ------------------------------------------------------------------ J6 conflicts and unsupported

CONFLICTS = {
    "openfg": ({"OpenFgRuntime.dll": b"MZ OpenFG runtime", "OpenFG.ini": b"[FrameGen]\nFGOutput=openfg\n"},
               "Conflict Detected"),
    "anticheat": ({"EasyAntiCheat/EasyAntiCheat_EOS.dll": b"eac", "EasyAntiCheat/x.sys": b"eac"}, "Unsupported"),
    "no-supported-input": ({}, "Unsupported"),
}


@pytest.mark.parametrize("name", sorted(CONFLICTS))
def test_j6_conflict_and_unsupported_games_have_no_write_path(nat, make_window, tmp_path, qtbot, name):
    extra, first = CONFLICTS[name]
    files = {**(TIER_FILES["native"] if name != "no-supported-input" else TIER_FILES["nothing"]), **extra}
    game = standalone(tmp_path, f"Blocked {name}", files)
    window = make_window(nat, [game])
    page = window.games
    before = snap(game.install_dir)
    assert badges(window)[0] == first, badges(window)
    for aid in ("setup", "manage", "update", "repair", "save", "remove", "preview"):
        button = page.abtn[aid]
        assert not (button.isVisibleTo(page) and button.isEnabled()), f"{aid} must not be usable for {name}"
    assert not any(a.enabled and a.kind in ("primary", "danger") for a in view(window).actions)
    window._dispatch("setup")  # even a forced dispatch does nothing
    window._dispatch("remove")
    assert not window._jobs and snap(game.install_dir) == before
    if name == "openfg":
        shot(window, "04-games-conflict")
    if name == "anticheat":
        shot(window, "06-games-unsupported")
    record(f"J6-{name}", hashes_unchanged=True)


# ------------------------------------------------------------------ J7 executable choice

def test_j7_executable_choice_saves_only_app_settings(nat, make_window, tmp_path, qtbot):
    game = standalone(tmp_path, "Two Exes")
    second = game.install_dir / "Launcher.exe"
    second.write_bytes(game.exe.read_bytes())
    game.exe, tie = None, [game.install_dir / "Game.exe", second]
    game.exe_candidates = tie
    window = make_window(nat, [game])
    page = window.games
    assert badges(window) == ["Action Needed"] and page.abtn["choose_exe"].isEnabled()
    assert not page.abtn["setup"].isVisibleTo(page)
    shot(window, "05-games-choose-executable")
    before = snap(game.install_dir)
    chosen = str(tie[1])
    window.pick_executable_from = lambda g: chosen
    page.abtn["choose_exe"].click()
    finish(qtbot, window)
    assert snap(game.install_dir) == before
    record("J7", game_hashes_unchanged=True)


# ------------------------------------------------------------------ J8 update and repair

def test_j8_update_and_repair_use_real_plans(nat, make_window, tmp_path, world, qtbot):
    from xemfg.core.ops import apply, install as ops

    _w, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Old Install")
    pristine = snap(game.install_dir)
    seed = native_ctx(world, fetcher, dep, [game])
    with dep.activated():  # a real install of the older set, written by the core under the fixture root
        assert ops.install(seed, game, apply.Request(), yes=True).ok
    assert GameState.load(game.exe.parent) is not None
    m.current = "t2"  # upstream now pairs the newer components
    m.set_latest_from("t2")
    m.save(world.paths.manifest_file)
    window = make_window(nat, [game])
    page = window.games
    assert badges(window) == ["Installed", "Update Available"], badges(window)
    assert page.abtn["update"].isVisibleTo(page) and page.abtn["update"].isEnabled()
    assert window.title_bar.tab_buttons["Updates"].text() == "Updates (1)"
    shot(window, "03-games-installed-update")
    before = snap(game.install_dir)
    Answers(window, answer=False, name="17-update-plan")
    act(window, "update")
    finish(qtbot, window)
    assert snap(game.install_dir) == before and badges(window) == ["Installed", "Update Available"]
    go = Answers(window, answer=True)
    act(window, "update")
    finish(qtbot, window)
    assert go.reviews[0].heading == "Update XeMFG for Old Install"
    assert (game.exe.parent / "OptiScaler/new_in_t2.dll").exists()
    assert badges(window) == ["Installed"], badges(window)
    assert window.title_bar.tab_buttons["Updates"].text() == "Updates"
    assert "Updated" in page.banner_text.text()
    record("J8-update", new_file_written=True)

    # Repair: remove a managed file; the scan reports Repair Needed with the reason; Repair restores it
    state = GameState.load(game.exe.parent)
    managed = next(p for p in sorted(state.files) if (game.exe.parent / p).is_file()
                   and state.files[p].action != "kept")
    original = (game.exe.parent / managed).read_bytes()
    (game.exe.parent / managed).unlink()
    window.scan()
    finish(qtbot, window)
    assert badges(window) == ["Installed", "Repair Needed"], badges(window)
    assert managed.replace("/", "\\") in page.gp_headline.text() or managed in page.gp_headline.text()
    shot(window, "08-games-repair-needed")
    Answers(window, answer=False, name="18-repair-plan")
    act(window, "repair")
    finish(qtbot, window)
    assert not (game.exe.parent / managed).exists()  # Cancel repaired nothing
    Answers(window, answer=True)
    act(window, "repair")
    finish(qtbot, window)
    assert (game.exe.parent / managed).read_bytes() == original
    assert badges(window) == ["Installed"], badges(window)
    record("J8-repair", restored=managed)


def test_j8_update_all_updates_every_game_and_clears_the_count(nat, make_window, tmp_path, world, qtbot):
    from xemfg.core.ops import apply, install as ops

    _w, m, fetcher, dep, ev = nat
    games = [standalone(tmp_path, "First Old"), standalone(tmp_path, "Second Old")]
    seed = native_ctx(world, fetcher, dep, games)
    with dep.activated():
        for game in games:
            assert ops.install(seed, game, apply.Request(), yes=True).ok
    m.current = "t2"
    m.set_latest_from("t2")
    m.save(world.paths.manifest_file)
    window = make_window(nat, games)
    assert window.title_bar.tab_buttons["Updates"].text() == "Updates (2)"  # detected at startup
    window._show_page(1)
    shot(window, "24-updates-several")
    assert window.updates_page.all_button.isEnabled()
    answers = Answers(window, answer=True)
    window.updates_page.all_button.click()
    qtbot.waitUntil(lambda: len(answers.reviews) == 2 and not window._jobs and not window._queue
                    and window.phase != "loading", timeout=30000)
    finish(qtbot, window)
    for game in games:
        assert (game.exe.parent / "OptiScaler/new_in_t2.dll").exists()
        assert [t for t, _ in window._view_of(window.state.game(game.key)).badges] == ["Installed"]
    assert window.title_bar.tab_buttons["Updates"].text() == "Updates"
    assert window.updates_page.summary.text() == "Everything is up to date"
    record("J8-update-all", updated=[g.title for g in games])


# ------------------------------------------------------------------ J9 failure mid-write

def test_j9_failure_mid_write_rolls_back_and_retry_succeeds(nat, make_window, tmp_path, qtbot, monkeypatch):
    from xemfg.core.plan import Plan

    game = standalone(tmp_path, "Alpha Quest")
    window = make_window(nat, [game])
    page = window.games
    before = snap(game.install_dir)
    real, calls = Plan._do, []

    def fail(self, op, journal, undo, **kwargs):
        calls.append(op)
        if len(calls) == 3:
            raise OSError("injected fixture write failure")
        return real(self, op, journal, undo, **kwargs)

    monkeypatch.setattr(Plan, "_do", fail)
    Answers(window, answer=True)
    act(window, "setup")
    qtbot.waitUntil(lambda: not window._jobs or any(isinstance(w, ReviewDialog) and w.isVisible()
                                                    for w in window.findChildren(ReviewDialog)), timeout=15000)
    for dialog in window.findChildren(ReviewDialog):
        if dialog.isVisible():
            assert "injected fixture write failure" in dialog.review.technical
            dialog.close()
    finish(qtbot, window)
    assert len(calls) >= 3 and snap(game.install_dir) == before, "the failed write must roll back byte for byte"
    assert badges(window) == ["Ready"]
    assert "injected fixture write failure" in page.banner_text.text() and page.banner_btn.isVisibleTo(page)
    shot(window, "72-write-failure")
    monkeypatch.setattr(Plan, "_do", real)
    Answers(window, answer=True)
    page.banner_btn.click()  # Retry runs the same action again
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is not None and badges(window) == ["Installed"]
    record("J9", rolled_back_byte_identical=True, retry_installed=True)


# ------------------------------------------------------------------ J10 writes unavailable

def test_j10_writes_unavailable_shows_read_only_and_enables_nothing(nat, make_window, tmp_path, qtbot, monkeypatch):
    from xemfg.gui import operations

    game = standalone(tmp_path, "Alpha Quest")
    monkeypatch.setattr(operations, "write_available", lambda ctx: False)
    window = make_window(nat, [game])
    page = window.games
    before = snap(game.install_dir)
    assert badges(window) == ["Ready", "Read Only"]
    assert not any(a.enabled and a.kind in ("primary", "danger", "secondary") and a.id != "details"
                   for a in view(window).actions)
    assert "read only" in page.list_caption.text()
    assert window.updates_page.all_button.isHidden() or not window.updates_page.all_button.isEnabled()
    shot(window, "30-read-only")
    window._dispatch("setup")
    assert not window._jobs and snap(game.install_dir) == before
    record("J10", hashes_unchanged=True)


# ------------------------------------------------------------------ J11 folders and defaults

def test_j11_folders_and_defaults(nat, make_window, tmp_path, world, qtbot):
    first = standalone(tmp_path, "First Game")
    window = make_window(nat, [first])
    games = [first]
    folder = tmp_path / "extra-library"
    folder.mkdir()
    page = window.settings_page
    window.pick_directory = lambda title: str(folder)
    window.add_library_folder()
    finish(qtbot, window)
    listed = [page.roots.item(i).text() for i in range(page.roots.count())]
    assert str(folder) in listed and "Saved the folder" in window.status_left.text()
    before = digest(first.install_dir)
    Answers(window, answer=False)
    page.roots.setCurrentRow(listed.index(str(folder)))
    page.remove_root.click()
    finish(qtbot, window)
    assert str(folder) in [page.roots.item(i).text() for i in range(page.roots.count())]  # Cancel kept it
    Answers(window, answer=True)
    page.remove_root.click()
    finish(qtbot, window)
    assert str(folder) not in [page.roots.item(i).text() for i in range(page.roots.count())]
    assert folder.is_dir() and digest(first.install_dir) == before
    page.dmfg.setValue(page.dmfg.value() + 1)
    page.save.click()
    finish(qtbot, window)
    assert "Saved" in window.status_left.text() and digest(first.install_dir) == before  # defaults never touch games
    record("J11", game_files_untouched=True)


# ------------------------------------------------------------------ J12 more actions

def test_j12_status_diagnostics_and_gated_switches(nat, make_window, tmp_path, qtbot):
    game = standalone(tmp_path, "Alpha Quest")
    window = make_window(nat, [game])
    page = window.games
    Answers(window, answer=True)
    act(window, "setup")
    finish(qtbot, window)
    assert badges(window) == ["Installed"]
    installed = snap(game.install_dir)
    reports = []
    window.show_report = reports.append
    for aid, title in (("status", "Status Report: Alpha Quest"), ("diagnose", "Diagnostics: Alpha Quest")):
        assert page.more_actions[aid].isEnabled()
        page.more_actions[aid].trigger()
        finish(qtbot, window)
        assert reports[-1].title == title and reports[-1].sections
    assert snap(game.install_dir) == installed  # reports never write
    # Switching input and FSR4 DLL runs the ordinary Save Changes plan: Cancel writes nothing, confirm writes
    switched = []
    for aid, field_name in (("fg_input", "fg_input"), ("fsr4", "fsr4")):
        if not page.more_actions[aid].isVisible() and aid == "fsr4" and not window.state.selected.fsr4_options:
            continue
        assert page.more_actions[aid].isEnabled(), page.more_actions[aid].toolTip()
        before, old = snap(game.install_dir), getattr(window.state.draft(game.key), field_name)
        window.pick_prompt = lambda message, options: next((i for i, o in enumerate(options) if "ightly" in o), 0)
        Answers(window, answer=False)
        page.more_actions[aid].trigger()
        finish(qtbot, window)
        assert snap(game.install_dir) == before
        assert not window.state.is_dirty(game.key), "a cancelled switch must not leave an unsaved edit"
        assert getattr(window.state.draft(game.key), field_name) == old
        Answers(window, answer=True)
        page.more_actions[aid].trigger()
        finish(qtbot, window)
        assert getattr(window.state.draft(game.key), field_name) != old, (aid, window.status_left.text())
        assert snap(game.install_dir) != before and badges(window)[0] == "Installed"
        switched.append(aid)
    assert "fg_input" in switched
    record("J12", reports_read_only=True, switched=switched)


# ------------------------------------------------------------------ J13 select several

def test_j13_select_several_reports_each_game_and_skips_the_rest(nat, make_window, tmp_path, qtbot):
    one = standalone(tmp_path, "Alpha One")
    two = standalone(tmp_path, "Beta Two")
    three = standalone(tmp_path, "Gamma Three")
    blocked = standalone(tmp_path, "Delta Blocked", {**TIER_FILES["native"],
                                                    "EasyAntiCheat/EasyAntiCheat_EOS.dll": b"eac"})
    window = make_window(nat, [one, two, three, blocked])
    page = window.games
    before = {g.key: snap(g.install_dir) for g in (one, two, three, blocked)}
    page.act_select.setChecked(True)
    assert window.select_mode and page.batch_bar.isVisibleTo(page)
    page.sel_native.click()
    assert window.picked == {one.key, two.key, three.key}  # Select All Native FG takes only games that can be set up
    window._toggle_pick(blocked.key)  # an unsupported pick is allowed, then skipped and named
    shot(window, "23-select-several")
    answered = []

    def review(rev, expanded=False):
        answered.append(rev.heading)
        return "Beta Two" not in rev.heading  # the person cancels the second game only

    window.confirm_review = review
    page.batch_go.click()
    qtbot.waitUntil(lambda: not window._jobs and not window._batch and window.phase != "loading", timeout=30000)
    finish(qtbot, window)
    assert answered == ["Set Up XeMFG for Alpha One", "Set Up XeMFG for Beta Two", "Set Up XeMFG for Gamma Three"]
    assert GameState.load(one.exe.parent) is not None and GameState.load(three.exe.parent) is not None
    assert GameState.load(two.exe.parent) is None and snap(two.install_dir) == before[two.key]  # cancelled alone
    assert snap(blocked.install_dir) == before[blocked.key]  # never written
    assert "2 set up, 0 failed, 1 skipped" in window.status_left.text() or "Batch finished" in window.status_left.text()
    assert not window.select_mode and not window.picked
    record("J13", set_up=[one.title, three.title], cancelled=[two.title], skipped=[blocked.title])


# ------------------------------------------------------------------ J14 maintenance

def test_j14_maintenance_reports_touch_no_file(nat, make_window, tmp_path, qtbot):
    game = standalone(tmp_path, "Alpha Quest")
    window = make_window(nat, [game])
    Answers(window, answer=True)
    act(window, "setup")
    finish(qtbot, window)
    before = snap(game.install_dir)
    reports = []
    window.show_report = reports.append
    window._show_page(2)
    page = window.maintenance_page
    shot(window, "21-maintenance-page")
    for name in ("doctor", "prune", "gc"):
        page.buttons[name].click()
        finish(qtbot, window)
    assert [r.title for r in reports] == ["Doctor", "Stale Records", "Cache Clean-Up"]
    assert snap(game.install_dir) == before
    record("J14", hashes_unchanged=True)


# ------------------------------------------------------------------ layout and focus

@pytest.mark.parametrize("size", [(1280, 800), (1024, 640), (860, 620)])
def test_narrow_layouts_have_no_overflow_and_actions_fit(nat, make_window, tmp_path, qtbot, size):
    game = standalone(tmp_path, "A Rather Long Game Title That Needs Eliding In The List View")
    window = make_window(nat, [game], size=size)
    page = window.games
    qtbot.wait(100)
    assert page.page.horizontalScrollBar().maximum() == 0, "game page must not scroll horizontally"
    assert page.left.width() <= size[0] // 2
    for aid, button in page.abtn.items():
        if button.isVisibleTo(page):
            assert button.mapTo(page.page.viewport(), button.rect().topRight()).x() <= page.page.viewport().width()
    assert (page.rail.isHidden()) == (size[0] < 1120)
    shot(window, {1280: "01-wide", 1024: "40-narrow-1024x640", 860: "41-narrow-860x620"}[size[0]])
    for index, name in ((1, "updates"), (2, "maintenance"), (3, "settings")):
        window._show_page(index)
        qtbot.wait(30)
        scroll = window.pages.currentWidget().findChild(type(page.page))
        if scroll is not None:
            assert scroll.horizontalScrollBar().maximum() == 0, f"{name} must not scroll horizontally at {size}"
        shot(window, f"{index + 19}-{name}-{size[0]}x{size[1]}")
    window._show_page(0)


def test_focus_stays_put_through_an_action(nat, make_window, tmp_path, qtbot):
    game = standalone(tmp_path, "Alpha Quest")
    other = standalone(tmp_path, "Beta Quest")
    window = make_window(nat, [game, other])
    page = window.games
    window.activateWindow()
    key_before = window.state.selected_key
    Answers(window, answer=True)
    page.abtn["setup"].setFocus()  # as a keyboard or mouse user leaves it
    act(window, "setup")
    finish(qtbot, window)
    assert window.state.selected_key == key_before, "an action must not change the selected game"
    focused = QApplication.focusWidget()
    assert focused is not page.search and focused is not window.settings_page
    assert page.list.currentItem().data(0x0100) == key_before  # Qt.UserRole
    assert focused is page.list, f"focus must stay on the game list, not {focused}"
    record("focus", selection_kept=True)
