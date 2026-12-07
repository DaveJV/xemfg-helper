"""Real core files, native fixture gate, and the one actual GUI worker end to end."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from xemfg.gui.main_window import MainWindow
from xemfg.gui.core_worker import CoreWorker
from xemfg.gui.contracts import GameChange
from xemfg.core.context import Context
from xemfg.core.discovery.library import Library
from xemfg.core.host import WindowsHost
from xemfg.core.state import GameState
from xemfg.core import host
import gui_shim
from fakes import fake_runtime, TIER_FILES
from fakeset import default_gpus, default_sysfs, setup_sets
from test_windows_native_deployment import nat, native_ctx, standalone, snap


def finish(qtbot, window):
    qtbot.waitUntil(lambda: not window._auto_scan_pending and not window._jobs and window._active is None and window.phase != "loading", timeout=15000)


@pytest.fixture
def ui_window(qtbot):
    windows = []
    def make(factory):
        worker = CoreWorker(factory)
        window = MainWindow(worker=worker, native_frame=False)
        window.pick_prompt = lambda message, options: 0 if options else None
        gui_shim.attach(window)
        window.show()
        windows.append(window)
        finish(qtbot, window)
        return window, worker
    yield make
    for window in windows:
        window.close()
        qtbot.waitUntil(lambda: window._stopped, timeout=15000)


def native_window(nat, tmp_path, ui_window):
    world, manifest, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    def factory(ui):
        ctx = native_ctx(world, fetcher, dep, [game])
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([game])
        return ctx
    window, worker = ui_window(factory)
    return window, worker, game, ev


def test_native_apply_cancel_then_apply_restore(nat, tmp_path, ui_window, qtbot):
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    before = snap(game.install_dir)
    prompts, notices = [], []
    worker.notice.connect(notices.append)
    def confirm(message):
        prompts.append(message)
        return False
    window.confirm_prompt = confirm
    assert window.config.apply.isEnabled()
    window.config.apply.click()
    finish(qtbot, window)
    assert snap(game.install_dir) == before
    assert "copy" in prompts[0] or "add" in prompts[0]
    assert "not runtime proof" in prompts[0]
    window.confirm_prompt = lambda message: prompts.append(message) or True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is not None
    assert window.state.selected.optiscaler.installed
    assert window.config.restore.isEnabled()
    assert any(n.kind == "progress" and n.total == 2 for n in notices)
    assert host.active_native_deployment() is None
    window.config.restore.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is None
    assert snap(game.install_dir) == before
    assert not window.state.selected.optiscaler.installed
    assert "Remove XeMFG" in prompts[-1]


def test_native_apply_banner_reports_installed_and_up_to_date(nat, tmp_path, ui_window, qtbot):
    """A successful set up and rescan reports the managed install; an edit shows Save Changes, not a claim."""
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    assert window.state.selected.optiscaler.installed
    assert [t for t, _ in window._view_of(window.state.selected).badges] == ["Installed"]
    assert not window.config.apply.isEnabled()  # nothing edited: nothing to save
    applied = window.state.draft(game.key).frame_generation
    other = next(o.value for o in window.state.selected.frame_generation_options if o.value != applied)
    window.state.set_draft(game.key, "frame_generation", other)
    window._render_games()
    assert window.config.apply.isEnabled()
    window.state.restore(game.key)
    window._render_games()
    assert not window.config.apply.isEnabled()


def test_native_failed_rescan_after_restore_does_not_claim_installed(nat, tmp_path, ui_window,
                                                                     qtbot, monkeypatch):
    """A change whose follow-up scan did not finish must not keep the old success wording."""
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is not None
    assert [t for t, _ in window._view_of(window.state.selected).badges] == ["Installed"]

    real_submit = worker.submit
    def submit(operation, request=None):
        if operation == "scan":
            raise RuntimeError("injected scan start failure")
        return real_submit(operation, request)
    monkeypatch.setattr(worker, "submit", submit)
    window.config.restore.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is None
    assert window.phase == "error"
    # the retained snapshot is stale: no write control is usable until a scan confirms the new state
    assert window._stale_snapshot
    assert not window.config.apply.isEnabled() and not window.config.restore.isEnabled()
    assert "scan" in window._view_of(window.state.selected).act("remove").why.lower()


def test_native_rejects_changed_after_preview_and_rescans(nat, tmp_path, ui_window, qtbot):
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    foreign = game.exe.parent / "dxgi.dll"
    def confirm(message):
        foreign.write_bytes(b"external mod appeared during confirmation")
        return True
    window.confirm_prompt = confirm
    window.config.apply.click()
    finish(qtbot, window)
    assert foreign.read_bytes() == b"external mod appeared during confirmation"
    assert GameState.load(game.exe.parent) is None
    assert "rebuild the preview" in window.status_left.text().lower()
    assert not window.state.selected.optiscaler.installed


def test_native_unsupported_choice_is_blocked_before_any_write(nat, tmp_path, ui_window, qtbot):
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    outcomes = []
    worker.completed.connect(outcomes.append)
    selection = replace(window.state.draft(game.key), frame_generation="dmfg:9999")
    worker.submit("apply_game", GameChange(game.key, selection))
    qtbot.waitUntil(lambda: bool(outcomes), timeout=10000)
    assert outcomes[-1].status == "blocked"
    assert not GameState.load(game.exe.parent)
    assert host.NATIVE_WINDOWS_GAME_WRITES is False  # the global direct-write interlock is still closed


def test_linux_gui_apply_restore_uses_existing_backend(world, tmp_path, monkeypatch, ui_window, qtbot):
    monkeypatch.setattr(host, "native_platform", lambda: "linux")
    root = world.faugus_game("a", "Linux fixture", tmp_path / "Linux", TIER_FILES["native"])
    _, fetcher = setup_sets(world)
    def factory(ui):
        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), **fake_runtime(world.tmp))
    window, worker = ui_window(factory)
    prompts = []
    window.confirm_prompt = lambda text: prompts.append(text) or True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(root) is not None
    assert window.state.selected.optiscaler.installed
    window.config.restore.click()
    finish(qtbot, window)
    assert GameState.load(root) is None
    assert not window.state.selected.optiscaler.installed
    assert len(prompts) >= 2


def test_restore_conflict_retains_record_and_backups(nat, tmp_path, ui_window, qtbot):
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    state_before = (game.exe.parent / ".xemfg/state.json").read_bytes()
    proxy = game.exe.parent / "dxgi.dll"
    proxy.write_bytes(b"new owner")
    window.config.restore.click()
    finish(qtbot, window)
    assert proxy.read_bytes() == b"new owner"
    assert (game.exe.parent / ".xemfg/state.json").read_bytes() == state_before
    assert "retained" in window.status_left.text()


def test_gui_auto_gpu_is_not_saved_as_an_explicit_pin(nat, tmp_path, ui_window, qtbot):
    world, manifest, fetcher, dep, ev = nat
    world.add_gpu(0, "0000:03:00.0", 0x1002, 0x7480, (11, 0, 2), boot_vga=True)   # RX 7600 XT
    world.add_gpu(1, "0000:12:00.0", 0x1002, 0x13C0, (10, 3, 6), boot_vga=False)  # Radeon 610M
    first = standalone(tmp_path, "First")
    second = standalone(tmp_path, "Second")
    contexts = []

    def factory(ui):
        ctx = native_ctx(world, fetcher, dep, [first, second])
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([first, second])
        contexts.append(ctx)
        return ctx

    window, worker = ui_window(factory)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(first.exe.parent) is not None
    assert contexts[0].config.gpu == ""  # the automatic discrete pick was not persisted
    assert contexts[0].gpu_selection().gpu.slot == "0000:03:00.0"

    # A stale explicit slot recovers visibly for the operation but is not replaced by a new pin.
    contexts[0].config.gpu = "0000:99:00.0"
    window._select(second.key)
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(second.exe.parent) is not None
    assert contexts[0].config.gpu == "0000:99:00.0"


def test_native_apply_preserves_ini_and_selected_target(nat, tmp_path, ui_window, qtbot):
    from xemfg.core import ini
    world, manifest, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ini_path = game.exe.parent / "OptiScaler.ini"
    ini_path.write_text("[User]\nCustom=keep me\n", encoding="utf-8")
    def factory(ui):
        ctx = native_ctx(world, fetcher, dep, [game])
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([game])
        return ctx
    window, worker = ui_window(factory)
    window.confirm_prompt = lambda text: True
    window.state.set_draft(game.key, "frame_generation", "dmfg:120")
    window._render_games()
    window.config.apply.click()
    finish(qtbot, window)
    state = GameState.load(game.exe.parent)
    assert state.options["dmfg_target"] == 120
    assert ini.Ini(ini.read_text(ini_path)).get("User", "Custom") == "keep me"
    assert state.ini.backup and (game.exe.parent / state.ini.backup).is_file()
    window.config.restore.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is None
    assert ini.Ini(ini.read_text(ini_path)).get("User", "Custom") == "keep me"


def test_production_adapter_preview_builds_but_requires_activation(nat, tmp_path):
    from xemfg.core.windows.beta import WindowsProductionAdapter
    from xemfg.core.ops.apply import Request
    from xemfg.core.host import GameWritesBlocked
    world, manifest, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    before = snap(game.install_dir)
    ctx = native_ctx(world, fetcher, None, [game])
    adapter = WindowsProductionAdapter(ctx, game=game)
    plan, review = adapter.prepare(game, Request(fsr4="nightly"))
    assert not review.production_locked and "not runtime" in review.estimate
    assert not review.blockers
    with pytest.raises(GameWritesBlocked):
        adapter.execute(plan)  # production activation is explicit
    assert plan is not None and plan.staged
    assert snap(game.install_dir) == before


def test_retained_fsr4_is_a_valid_apply_choice(nat, tmp_path):
    from xemfg.core.backends.xemfg import UPSCALER_DLL
    from xemfg.gui.contracts import ChoiceOption
    from xemfg.gui.production import game_fsr4_options

    world, _, fetcher, dep, _ = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    choices = (ChoiceOption("official", "AMD official", default=True),)
    assert game_fsr4_options(ctx, game, choices) == choices
    ctx.state = lambda _: SimpleNamespace(files={UPSCALER_DLL: SimpleNamespace(action="kept")})
    kept = game_fsr4_options(ctx, game, choices)
    assert len(kept) == 1 and kept[0].value == "keep" and kept[0].default
    assert game_fsr4_options(ctx, game, ()) == ()


def test_worker_close_during_preview_never_writes(nat, tmp_path, ui_window, qtbot):
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    before = snap(game.install_dir)
    def close_during_confirm(text):
        window.close()
        return True
    window.confirm_prompt = close_during_confirm
    window.config.apply.click()
    qtbot.waitUntil(lambda: window._stopped, timeout=10000)
    assert snap(game.install_dir) == before


def test_execution_failure_rolls_back_and_shows_error(nat, tmp_path, ui_window, qtbot, monkeypatch):
    from xemfg.core.plan import Plan
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    before = snap(game.install_dir)
    real = Plan._do
    calls = []
    def fail(self, op, journal, undo, **kwargs):
        calls.append(op)
        if len(calls) == 3:
            raise OSError("injected fixture write failure")
        return real(self, op, journal, undo, **kwargs)
    monkeypatch.setattr(Plan, "_do", fail)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    assert len(calls) >= 3
    assert snap(game.install_dir) == before
    assert "injected fixture write failure" in window.status_left.text()
    assert not window.state.selected.optiscaler.installed
    from xemfg.gui.review_dialog import ReviewDialog
    dialog = next(dialog for dialog in window.findChildren(ReviewDialog) if dialog.isVisible())
    assert dialog.windowTitle() == "XeMFG Helper error"
    assert "injected fixture write failure" in dialog.review.technical
    dialog.close()


def test_review_error_releases_worker_and_keeps_game_untouched(nat, tmp_path, ui_window, qtbot):
    from xemfg.gui.review_dialog import ReviewDialog

    window, _, game, _ = native_window(nat, tmp_path, ui_window)
    before = snap(game.install_dir)

    def unavailable(_message):
        raise RuntimeError("injected review failure")

    window.confirm_prompt = unavailable
    window.config.apply.click()
    finish(qtbot, window)
    assert snap(game.install_dir) == before
    assert "injected review failure" in window.status_left.text()
    dialog = next(dialog for dialog in window.findChildren(ReviewDialog) if dialog.isVisible())
    assert dialog.windowTitle() == "XeMFG Helper error"
    dialog.close()
    assert window.config.apply.isEnabled()


def test_real_preview_dialog_is_scrollable_and_cancel_is_safe(nat, tmp_path, ui_window, qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit
    window, worker, game, ev = native_window(nat, tmp_path, ui_window)
    before = snap(game.install_dir)
    seen = []
    timer = QTimer(window)
    def cancel_preview():
        dialog = QApplication.activeModalWidget()
        if dialog is not None and dialog.windowTitle().startswith("Set Up XeMFG for"):
            text = dialog.findChild(QPlainTextEdit)
            seen.append((text.isReadOnly(), text.toPlainText()))
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
            timer.stop()
    timer.timeout.connect(cancel_preview)
    timer.start(10)
    try:
        window.config.apply.click()
        finish(qtbot, window)
    finally:
        timer.stop()
    assert seen and seen[0][0] and "Set Up XeMFG for" in seen[0][1]
    assert snap(game.install_dir) == before
