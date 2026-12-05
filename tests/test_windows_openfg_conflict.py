"""An existing OpenFG setup is a positive conflict, distinct from missing loader evidence."""
import pytest

from xemfg.core.host import GameWritesBlocked
from xemfg.core.ops import adopt, apply, autoimport, uninstall
from xemfg.core.ops import install as ops
from xemfg.core.ops.common import OpError
from xemfg.core.state import GameState
from xemfg.core.windows.beta import WindowsProductionAdapter
from xemfg.gui.contracts import BLOCKED, BLOCKER, GameChange
from xemfg.gui.review_dialog import ReviewDialog
from xemfg.gui.state import installation_label

from fakes import TIER_FILES
from test_windows_manual_adopt import CUSTOM_INI, manual_files
from test_windows_gui_actions import finish, ui_window  # noqa: F401
from test_windows_loader_preflight import production_window
from test_windows_native_deployment import native_ctx, native_only, nat, snap, standalone  # noqa: F401

OPENFG_FILES = {
    "OpenFgRuntime.dll": b"MZ OpenFG runtime",
    "OpenFG.ini": b"[FrameGen]\nFGOutput=openfg\n",
    "openfg/kernels.bin": b"kernels",
}
CUSTOM_PATH_INI = CUSTOM_INI.replace(b"LoadAsiPlugins = true",
                                     b"LoadAsiPlugins = true\r\nPath = myplugins")
LATE_PATH_INI = b"[Plugins]\r\nLoadAsiPlugins = true\r\nPath = lateplugins\r\n"
LATE_ADOPT_INI = CUSTOM_INI.replace(b"LoadAsiPlugins = true",
                                    b"LoadAsiPlugins = true\r\nPath = lateplugins")
OPENFG_LOCATIONS = ("exe-plugin", "custom-path")


def test_openfg_is_a_blocker_not_missing_loader_evidence(nat, tmp_path, ui_window, qtbot):
    window, game, fetcher = production_window(
        nat, tmp_path, ui_window, files={**TIER_FILES["native"], **OPENFG_FILES})
    selected = window.state.selected
    setup = selected.setup
    assert setup.state == BLOCKED and selected.setup_blocked
    assert "OpenFG" in setup.headline
    assert selected.optiscaler.openfg and installation_label(selected) == "OpenFG setup"
    assert any(i.kind == BLOCKER and "OpenFG" in i.text for i in selected.compatibility.evidence)
    assert not window.config.apply.isEnabled()
    assert fetcher.calls == []

    before = snap(game.install_dir)
    window.confirm_prompt = lambda message: True  # never answer the ordinary apply dialog
    window._game_job("apply_game", GameChange(game.key, window.state.draft(game.key)))
    finish(qtbot, window)

    dialog = next((d for d in window.findChildren(ReviewDialog) if d.isVisible()), None)
    assert dialog is not None, (window._failure_for(game.key), window.status_left.text())
    assert dialog.review.heading == "Game changes were refused"
    assert dialog.confirm_button is None  # a hard blocker never offers Continue
    dialog.close()
    assert fetcher.calls == []
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    assert window.state.selected.optiscaler.installed is False


def test_openfg_plugin_in_optiscaler_plugins_is_detected(nat, tmp_path, ui_window):
    window, _, _ = production_window(
        nat, tmp_path, ui_window,
        files={**TIER_FILES["native"], "OptiScaler/plugins/OpenFG.asi": b"MZ OpenFG plugin"})
    assert window.state.selected.setup_blocked
    assert "OpenFG" in window.state.selected.setup.headline


def test_openfg_plugin_in_exe_directory_plugins_is_detected(nat, tmp_path, ui_window):
    """An official OptiScaler install can keep plugins/ beside the game executable."""
    window, _, _ = production_window(
        nat, tmp_path, ui_window,
        files={**TIER_FILES["native"], "plugins/OpenFG.asi": b"MZ OpenFG plugin"})
    selected = window.state.selected
    assert selected.setup_blocked and "OpenFG" in selected.setup.headline
    assert selected.optiscaler.openfg
    assert not window.config.apply.isEnabled()


def test_openfg_plugin_in_custom_plugins_path_is_detected(nat, tmp_path, ui_window):
    """OptiScaler's [Plugins] Path can move the folder holding OpenFG.asi."""
    window, _, _ = production_window(
        nat, tmp_path, ui_window,
        files={**TIER_FILES["native"], "myplugins/OpenFG.asi": b"MZ OpenFG plugin",
               "OptiScaler.ini": CUSTOM_PATH_INI})
    selected = window.state.selected
    assert selected.setup_blocked and "OpenFG" in selected.setup.headline
    assert selected.optiscaler.openfg
    assert not window.config.apply.isEnabled()


def test_openfg_config_only_is_detected(nat, tmp_path, ui_window):
    window, _, _ = production_window(
        nat, tmp_path, ui_window,
        files={**TIER_FILES["native"], "OptiScaler.ini": b"[FrameGen]\nFGInput=dlssg\nFGOutput=openfg\n"})
    assert window.state.selected.setup_blocked
    assert "OpenFG" in window.state.selected.setup.headline


def production(nat, tmp_path, monkeypatch, files=None):
    """A real production adapter over injected read-only evidence."""
    from xemfg.core.windows import beta
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Late", files)
    ctx = native_ctx(world, fetcher, dep, [game])
    monkeypatch.setattr(beta, "default_source", ev.source)
    monkeypatch.setattr(WindowsProductionAdapter, "known_for", lambda self, exe: dep.known_dlls)
    adapter = WindowsProductionAdapter(ctx, game=game)
    ctx.host.deployment = adapter
    return game, ctx, adapter


def drop_openfg(game, where="runtime"):
    root = game.exe.parent
    if where == "exe-plugin":
        (root / "plugins").mkdir(exist_ok=True)
        (root / "plugins" / "OpenFG.asi").write_bytes(b"MZ OpenFG plugin")
        return
    if where == "custom-path":
        (root / "lateplugins").mkdir(exist_ok=True)
        (root / "lateplugins" / "OpenFG.asi").write_bytes(b"MZ OpenFG plugin")
        return
    (root / "OpenFgRuntime.dll").write_bytes(b"MZ OpenFG runtime")


def with_openfg(where, base):
    files = dict(base)
    if where == "exe-plugin":
        files["plugins/OpenFG.asi"] = b"MZ OpenFG plugin"
    else:
        files["myplugins/OpenFG.asi"] = b"MZ OpenFG plugin"
        files["OptiScaler.ini"] = CUSTOM_PATH_INI
    return files


@native_only
@pytest.mark.parametrize("where", ("runtime", *OPENFG_LOCATIONS))
def test_openfg_arriving_after_the_preview_is_refused(nat, tmp_path, monkeypatch, where):
    files = {**TIER_FILES["native"], "OptiScaler.ini": LATE_PATH_INI} if where == "custom-path" else None
    game, ctx, adapter = production(nat, tmp_path, monkeypatch, files)
    plan, review = adapter.prepare(game, apply.Request(), preview=False)
    assert not review.blockers, review.blockers
    drop_openfg(game, where)
    before = snap(game.install_dir)
    with adapter.activated(), pytest.raises(GameWritesBlocked, match="OpenFG"):
        ops.run_plan(ctx, plan, yes=True)
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None


@native_only
def test_restore_stays_available_when_openfg_arrives_later(nat, tmp_path, monkeypatch):
    game, ctx, adapter = production(nat, tmp_path, monkeypatch)
    original = snap(game.install_dir)
    plan, _ = adapter.prepare(game, apply.Request(), preview=False)
    with adapter.activated():
        assert ops.run_plan(ctx, plan, yes=True)
    drop_openfg(game)
    ctx._compat.clear()
    with adapter.activated():
        assert uninstall.uninstall(ctx, game, yes=True)
    assert GameState.load(game.exe.parent) is None
    after = {k: v for k, v in snap(game.install_dir).items() if not k.startswith(".xemfg")}
    assert after.pop("OpenFgRuntime.dll")
    assert after == {k: v for k, v in original.items() if not k.startswith(".xemfg")}


@native_only
def test_managed_game_with_openfg_displays_openfg_setup_and_keeps_restore(nat, tmp_path, monkeypatch):
    """OpenFG added after a managed install outranks the managed label without losing the record."""
    from xemfg.gui import production as gui
    from xemfg.gui.contracts import Compatibility, GameEntry

    game, ctx, adapter = production(nat, tmp_path, monkeypatch)
    plan, _ = adapter.prepare(game, apply.Request(), preview=False)
    with adapter.activated():
        assert ops.run_plan(ctx, plan, yes=True)
    _, managed, _ = gui.game_configuration(ctx, game, ctx.compat(game), (), (), ())
    assert managed.installed and not managed.openfg

    drop_openfg(game)
    ctx._compat.clear()
    _, status, _ = gui.game_configuration(ctx, game, ctx.compat(game), (), (), ())
    assert status.installed and status.openfg
    assert status.summary.startswith("OpenFG") and "Managed by XeMFG Helper" not in status.summary
    assert status.update == managed.update  # managed metadata is retained for the row
    entry = GameEntry(game.key, game.title, ("DirectX 12",), "Game.exe", str(game.install_dir),
                      Compatibility("native-fg", "Supported"), status)
    assert installation_label(entry) == "OpenFG setup"

    with adapter.activated():
        assert uninstall.uninstall(ctx, game, yes=True)
    assert GameState.load(game.exe.parent) is None


@native_only
def test_openfg_refuses_adoption_and_automatic_import(nat, tmp_path, monkeypatch):
    files = {**manual_files(nat[1]), **OPENFG_FILES}
    game, ctx, _ = production(nat, tmp_path, monkeypatch, files)
    before = snap(game.install_dir)
    found = autoimport.run(ctx, game)
    assert found.status == autoimport.UNSUPPORTED and "OpenFG" in found.reason
    with pytest.raises(OpError, match="OpenFG"):
        adopt.build_adopt(ctx, game)
    from xemfg.gui import production as gui
    _, status, _ = gui.game_configuration(ctx, game, ctx.compat(game), (), (), ())
    assert status.openfg and not status.adoptable
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    assert not nat[0].paths.registry_file.exists()


@native_only
@pytest.mark.parametrize("where", OPENFG_LOCATIONS)
def test_openfg_plugin_locations_refuse_adoption_and_automatic_import(nat, tmp_path, monkeypatch, where):
    files = with_openfg(where, manual_files(nat[1]))
    game, ctx, _ = production(nat, tmp_path, monkeypatch, files)
    before = snap(game.install_dir)
    found = autoimport.run(ctx, game)
    assert found.status == autoimport.UNSUPPORTED and "OpenFG" in found.reason
    with pytest.raises(OpError, match="OpenFG"):
        adopt.build_adopt(ctx, game)
    from xemfg.gui import production as gui
    _, status, _ = gui.game_configuration(ctx, game, ctx.compat(game), (), (), ())
    assert status.openfg and not status.adoptable
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    assert not nat[0].paths.registry_file.exists()


@native_only
@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("where", ("runtime", *OPENFG_LOCATIONS))
def test_openfg_arriving_after_the_adoption_preview_is_refused(nat, tmp_path, monkeypatch, automatic, where):
    files = manual_files(nat[1])
    if where == "custom-path":
        files["OptiScaler.ini"] = LATE_ADOPT_INI
    game, ctx, adapter = production(nat, tmp_path, monkeypatch, files)
    plan = adopt.build_adopt(ctx, game, automatic=automatic)
    drop_openfg(game, where)
    before = snap(game.install_dir)
    with adapter.activated(), pytest.raises(GameWritesBlocked, match="OpenFG"):
        plan.execute(None)
    assert snap(game.install_dir) == before and GameState.load(game.exe.parent) is None
    assert not nat[0].paths.registry_file.exists()
