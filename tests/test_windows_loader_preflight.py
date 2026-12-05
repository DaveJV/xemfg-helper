"""The loader is judged before anything is downloaded, and a refusal stays visible with its exact reason."""
from dataclasses import replace

from xemfg.core.discovery.library import Library
from xemfg.core.state import GameState
from xemfg.core.windows.beta import WindowsProductionAdapter
from xemfg.gui import assessment
from xemfg.gui.contracts import BLOCKED, CAUTION, REVIEW, GameChange
from xemfg.gui.details import BLOCKED_NOTE
from xemfg.gui.review_dialog import ReviewDialog
from xemfg.gui.steamgriddb import MemoryCredentialStore, SteamGridDBService
from xemfg.core.windows.processes import ProcessInfo, ProcessSnapshot

from fakes import RESHADE_DLL, TIER_FILES
from test_windows_dll_loading import make_pe
from test_windows_gui_actions import finish, native_window, ui_window  # noqa: F401
from test_windows_native_deployment import nat, native_ctx, snap, standalone  # noqa: F401

NO_LOADER_IMPORT = make_pe(imports=("kernel32.dll",))
EXACT = "no static or delay import of it was found"


def production_window(nat, tmp_path, ui_window, *, loader="", **game_kw):
    """The real production adapter over fixture evidence, as the packaged window runs it."""
    world, _, fetcher, fixture, _ = nat
    game = standalone(tmp_path, **game_kw)

    def factory(ui):
        ctx = native_ctx(world, fetcher, None, [game])
        if loader:
            ctx.config.default_proxy = loader
        ctx.host.deployment = WindowsProductionAdapter(ctx, fixture_scope=fixture)
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([game])
        ctx.steamgriddb = SteamGridDBService(world.paths.data_dir / "sgdb.json", world.paths.cache_dir / "art",
                                             credentials=MemoryCredentialStore())
        return ctx

    window, _ = ui_window(factory)
    return window, game, fetcher


def apply(qtbot, window, answer=True):
    prompts = []
    window.confirm_prompt = lambda message: prompts.append(message) or answer
    window.config.apply.click()
    finish(qtbot, window)
    return prompts


def test_scan_and_apply_refuse_an_unproven_loader_before_any_download(nat, tmp_path, ui_window, qtbot):
    window, game, fetcher = production_window(nat, tmp_path, ui_window, exe=NO_LOADER_IMPORT)
    setup = window.state.selected.setup
    assert setup.state == BLOCKED and "chosen loader" in setup.headline
    assert any(EXACT in line for line in setup.technical)

    # A scan-time setup blocker disables Apply and explains how to recheck.
    assert not window.config.apply.isEnabled()
    assert window.config.note.text() == BLOCKED_NOTE
    before = snap(game.install_dir)
    assert apply(qtbot, window) == []
    window._apply()  # the handler refuses even if invoked without the disabled button
    assert fetcher.calls == []
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    assert "Blocked at the last scan; nothing was changed" in window.status_left.text()

    # The backend gate still refuses a change that bypasses the UI, and its exact reason stays visible.
    window._game_job("apply_game", GameChange(game.key, window.state.draft(game.key)))
    finish(qtbot, window)
    dialog = next(d for d in window.findChildren(ReviewDialog) if d.isVisible())
    assert dialog.review.heading == "Game changes were refused"
    assert EXACT in dialog.review.groups[0].rows[0].label
    dialog.close()
    assert fetcher.calls == []
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None

    window._scan_clicked()  # the exact refusal outlives a scan the user asks for
    finish(qtbot, window)
    report = window._failure_report(game.key)
    assert "Exact reason: proxy dxgi.dll: unknown" in report and EXACT in report
    assert "Exact reason: " in assessment.details_text(window.state.selected, report)
    assert "Last attempt: Nothing was changed" in window.details.status_body.text()


def test_an_engine_dll_import_is_still_not_loader_evidence(nat, tmp_path, ui_window, qtbot):
    files = {**TIER_FILES["native"], "engine.dll": make_pe(imports=("dxgi.dll",))}
    window, game, fetcher = production_window(nat, tmp_path, ui_window, files=files,
                                              exe=make_pe(imports=("kernel32.dll", "engine.dll")))
    setup = window.state.selected.setup
    assert setup.state == BLOCKED and "chosen loader" in setup.headline
    assert not window.config.apply.isEnabled()
    before = snap(game.install_dir)
    window._game_job("apply_game", GameChange(game.key, window.state.draft(game.key)))
    finish(qtbot, window)
    assert fetcher.calls == [] and GameState.load(game.exe.parent) is None
    assert snap(game.install_dir) == before
    dialog = next((d for d in window.findChildren(ReviewDialog) if d.isVisible()), None)
    if dialog is not None:
        dialog.close()


def test_a_configured_loader_the_exe_imports_applies(nat, tmp_path, ui_window, qtbot):
    window, game, fetcher = production_window(nat, tmp_path, ui_window, loader="winmm.dll",
                                              exe=make_pe(imports=("kernel32.dll", "winmm.dll")))
    assert window.state.selected.setup.state == REVIEW
    assert window.config.apply.isEnabled()  # a clean scan keeps the install action available
    assert apply(qtbot, window)
    assert fetcher.calls and (game.exe.parent / "winmm.dll").is_file()
    assert window._failure_for(game.key) == ""


def test_a_taken_default_name_is_not_blocked_while_a_free_name_loads(nat, tmp_path, ui_window, qtbot):
    window, game, _ = production_window(nat, tmp_path, ui_window,
                                        files={**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL},
                                        exe=make_pe(imports=("kernel32.dll", "dxgi.dll", "winmm.dll")))
    setup = window.state.selected.setup
    assert setup.state == CAUTION, setup.technical  # the conflict is a warning, not a blocker
    assert window.config.apply.isEnabled()  # warnings never disable Apply
    assert window.config.note.text() != BLOCKED_NOTE


def test_saving_settings_rescans_and_recovers_a_blocked_game(nat, tmp_path, ui_window, qtbot):
    window, game, _ = production_window(nat, tmp_path, ui_window, loader="dxgi.dll",
                                        exe=make_pe(imports=("kernel32.dll", "winmm.dll")))
    assert window.state.selected.setup.state == BLOCKED
    assert not window.config.apply.isEnabled()

    page = window.settings_page
    page.proxy.setCurrentText("winmm.dll")
    assert page.save.isEnabled()
    page.save.click()
    finish(qtbot, window)

    # The save rescanned with the new default; the blocker cleared and Apply recovered.
    assert window.state.selected.setup.state != BLOCKED
    assert window.config.apply.isEnabled(), window.status_left.text()
    assert "Saved" in window.status_left.text()


def test_managed_blocked_game_disables_apply_but_keeps_restore(nat, tmp_path, ui_window, qtbot):
    window, _, game, ev = native_window(nat, tmp_path, ui_window)
    window.confirm_prompt = lambda text: True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is not None

    ev.snapshot = ProcessSnapshot([ProcessInfo(25, "Game.exe", str(game.exe))], complete=True)
    window._scan_clicked()
    finish(qtbot, window)
    assert window.state.selected.setup.state == BLOCKED
    window.state.set_draft(game.key, "frame_generation", "dmfg:120")
    window._refresh_selected()
    assert not window.config.apply.isEnabled()  # a blocker stops Apply even for a dirty managed game
    assert window.config.note.text() == BLOCKED_NOTE
    assert window.config.restore.isEnabled()  # recovery stays reachable; the gate still checks it

    ev.snapshot = ProcessSnapshot([], complete=True)
    window._scan_clicked()
    finish(qtbot, window)
    assert window.state.selected.setup.state != BLOCKED
    assert window.config.apply.isEnabled()


def test_a_loader_already_in_place_is_not_judged_again(nat, tmp_path, ui_window, qtbot):
    window, game, _ = production_window(nat, tmp_path, ui_window)
    apply(qtbot, window)
    assert GameState.load(game.exe.parent) is not None
    game.exe.write_bytes(NO_LOADER_IMPORT)  # a game update; no loader would be copied by a re-apply
    window._scan_clicked()
    finish(qtbot, window)
    assert window.state.selected.setup.state != BLOCKED, window.state.selected.setup.technical
    window.state.set_draft(game.key, "frame_generation", "dmfg:120")
    prompts = []
    window.confirm_prompt = lambda message: prompts.append(message) or True
    window._game_job("apply_game", GameChange(game.key, window.state.draft(game.key)))
    finish(qtbot, window)
    assert prompts and window._failure_for(game.key) == "", window.status_left.text()
    assert GameState.load(game.exe.parent).options["dmfg_target"] == 120


def test_a_refusal_the_scan_cannot_predict_outranks_a_clean_status(nat, tmp_path, ui_window, qtbot):
    window, game, _ = production_window(nat, tmp_path, ui_window)
    clean = window.state.selected
    clean = replace(clean, readiness=replace(clean.setup, state=REVIEW, headline="No blockers found in the last scan.",
                                             issues=()))
    window.details.show_game(clean, "Nothing was changed: the change was refused.")
    assert window.details.status_title.text() == "Last attempt did not complete"
