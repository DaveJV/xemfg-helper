"""The loader warning is non-blocking, real collisions still refuse, and the scan stays honest."""
from dataclasses import replace

from xemfg.core.discovery.library import Library
from xemfg.core.state import GameState
from xemfg.core.windows.beta import WindowsProductionAdapter
from xemfg.core.windows.dll_loading import KnownDlls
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


def test_a_loader_the_exe_does_not_import_is_diagnostic_and_still_installs(nat, tmp_path, ui_window, qtbot):
    """A name the executable does not import directly is compatibility detail only: it neither
    decides eligibility nor appears as a user-facing warning, because the name can still load
    dynamically or as a dependency of another module."""
    window, game, fetcher = production_window(nat, tmp_path, ui_window, exe=NO_LOADER_IMPORT)
    setup = window.state.selected.setup
    assert setup.state == REVIEW and not window.state.selected.setup_blocked
    assert EXACT not in setup.headline
    assert not any(EXACT in issue.text for issue in setup.issues)
    assert any("Loader check:" in line and EXACT in line for line in setup.technical)
    assert window.config.apply.isEnabled()
    assert window.config.note.text() != BLOCKED_NOTE

    assert apply(qtbot, window)  # the ordinary confirmation, not a refusal
    assert fetcher.calls and (game.exe.parent / "dxgi.dll").is_file()
    assert GameState.load(game.exe.parent) is not None
    assert window._failure_for(game.key) == ""
    assert not any(d.isVisible() for d in window.findChildren(ReviewDialog))


def test_an_engine_dll_import_is_still_not_loader_evidence(nat, tmp_path, ui_window, qtbot):
    files = {**TIER_FILES["native"], "engine.dll": make_pe(imports=("dxgi.dll",))}
    window, game, fetcher = production_window(nat, tmp_path, ui_window, files=files,
                                              exe=make_pe(imports=("kernel32.dll", "engine.dll")))
    setup = window.state.selected.setup
    # Only the executable's own imports count as evidence; the engine DLL's import is not a
    # direct reference. That stays diagnostic detail and does not refuse an otherwise safe install.
    assert setup.state == REVIEW and EXACT not in setup.headline
    assert any(EXACT in line for line in setup.technical)
    assert window.config.apply.isEnabled()
    assert apply(qtbot, window)
    assert (game.exe.parent / "dxgi.dll").is_file()
    assert GameState.load(game.exe.parent) is not None


def test_a_known_dll_loader_conflict_still_blocks_and_disables_apply(nat, tmp_path, ui_window, qtbot,
                                                                     monkeypatch):
    from xemfg.core.windows import readiness as ready
    known = KnownDlls(frozenset({"dxgi.dll"}), frozenset(), True, "")
    view = ready.KnownDllsView(64, "injected", known)
    monkeypatch.setattr(ready, "read_known_dlls_view", lambda bits, winreg=None: view)
    nat[3].known_dlls = known  # the apply-side gate reads the fixture evidence
    window, game, fetcher = production_window(nat, tmp_path, ui_window)
    setup = window.state.selected.setup
    assert setup.state == BLOCKED and "chosen loader" in setup.headline
    assert not window.config.apply.isEnabled()
    assert window.config.note.text() == BLOCKED_NOTE

    before = snap(game.install_dir)
    window.confirm_prompt = lambda message: True  # never open the modal confirm dialog
    window._game_job("apply_game", GameChange(game.key, window.state.draft(game.key)))
    finish(qtbot, window)
    dialog = next((d for d in window.findChildren(ReviewDialog) if d.isVisible()), None)
    assert dialog is not None, (window._failure_for(game.key), window.status_left.text())
    assert dialog.review.heading == "Game changes were refused"
    dialog.close()
    assert fetcher.calls == []
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None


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
    assert setup.state == CAUTION, setup.technical  # the ownership conflict is a warning, not a blocker
    assert any("already used by" in issue.text for issue in setup.issues)  # ownership stays user-facing
    assert window.config.apply.isEnabled()  # warnings never disable Apply
    assert window.config.note.text() != BLOCKED_NOTE


def test_saving_settings_rescans_and_recovers_a_blocked_game(nat, tmp_path, ui_window, qtbot,
                                                             monkeypatch):
    from xemfg.core.windows import beta as beta_mod
    ev = nat[4]
    monkeypatch.setattr(beta_mod, "default_source", ev.source)
    window, game, _ = production_window(nat, tmp_path, ui_window)
    ev.snapshot = ProcessSnapshot([ProcessInfo(25, "Game.exe", image_path=str(game.exe))], complete=True)
    window._scan_clicked()
    finish(qtbot, window)
    assert window.state.selected.setup.state == BLOCKED, window.state.selected.setup.technical
    assert not window.config.apply.isEnabled()

    ev.snapshot = ProcessSnapshot([], complete=True)
    page = window.settings_page
    page.proxy.setCurrentText("winmm.dll")
    assert page.save.isEnabled()
    page.save.click()
    finish(qtbot, window)

    # The save rescanned after the game closed; the blocker cleared and Apply recovered.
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
