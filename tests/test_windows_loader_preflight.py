"""The loader is judged before anything is downloaded, and a refusal stays visible with its exact reason."""
from dataclasses import replace

from xemfg.core.discovery.library import Library
from xemfg.core.state import GameState
from xemfg.core.windows.beta import WindowsProductionAdapter
from xemfg.gui import assessment
from xemfg.gui.contracts import BLOCKED, REVIEW, GameChange
from xemfg.gui.review_dialog import ReviewDialog
from xemfg.gui.steamgriddb import MemoryCredentialStore, SteamGridDBService

from fakes import RESHADE_DLL, TIER_FILES
from test_windows_dll_loading import make_pe
from test_windows_gui_actions import finish, ui_window  # noqa: F401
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

    before = snap(game.install_dir)
    assert apply(qtbot, window) == []
    assert fetcher.calls == []
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    dialog = next(d for d in window.findChildren(ReviewDialog) if d.isVisible())
    assert dialog.review.heading == "Game changes were refused"
    assert EXACT in dialog.review.groups[0].rows[0].label
    dialog.close()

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
    assert window.state.selected.setup.state == BLOCKED
    assert apply(qtbot, window) == []
    assert fetcher.calls == [] and GameState.load(game.exe.parent) is None


def test_a_configured_loader_the_exe_imports_applies(nat, tmp_path, ui_window, qtbot):
    window, game, fetcher = production_window(nat, tmp_path, ui_window, loader="winmm.dll",
                                              exe=make_pe(imports=("kernel32.dll", "winmm.dll")))
    assert window.state.selected.setup.state != BLOCKED
    assert apply(qtbot, window)
    assert fetcher.calls and (game.exe.parent / "winmm.dll").is_file()
    assert window._failure_for(game.key) == ""


def test_a_taken_default_name_is_not_blocked_while_a_free_name_loads(nat, tmp_path, ui_window, qtbot):
    window, game, _ = production_window(nat, tmp_path, ui_window,
                                        files={**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL},
                                        exe=make_pe(imports=("kernel32.dll", "dxgi.dll", "winmm.dll")))
    assert window.state.selected.setup.state != BLOCKED, window.state.selected.setup.technical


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
