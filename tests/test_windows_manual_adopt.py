"""Focused Windows coverage for recognizing and adopting an existing manual XeMFG setup.

The fixture files are the real fake-set hashes used by the native Windows tests, with an
unrelated ASI loader, a user plugin and a user INI beside them. Detection and GUI status are
read-only; adoption is exercised through the existing staged Plan/native gate.
"""
from __future__ import annotations

import sys

import pytest

from xemfg.core import ini
from xemfg.core.discovery.steam import SteamInstall
from xemfg.core.ops import adopt, health, uninstall
from xemfg.core.ops import install as ops
from xemfg.core.ops.common import OpError
from xemfg.core.plan import PlanError
from xemfg.core.state import GameState
from xemfg.core.windows.deploy import NativeTestDeployment
from xemfg.gui import production

from fakes import ASI_LOADER_DLL
from test_windows_dll_loading import known
from test_windows_native_deployment import Evidence, native_ctx, native_sets, snap, standalone

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="native Win32 checks need Windows")


@pytest.fixture
def nat(world, tmp_path):
    NativeTestDeployment.mark_fixture(tmp_path)
    m, fetcher = native_sets(world)
    ev = Evidence()
    steam = SteamInstall(world.steam_root, [world.steam_root])
    dep = NativeTestDeployment([tmp_path], process_source=ev.source(), known_dlls=known("kernel32.dll"),
                               steam_installs=[steam])
    return world, m, fetcher, dep, ev


CUSTOM_INI = (
    b"[FrameGen]\r\nEnabled = true\r\nFGInput = FSRFG\r\nFGOutput = XeFG\r\n\r\n"
    b"[XeFG]\r\nDynamicMFG = true\r\nFramerateTargetDMFG = 169\r\n\r\n"
    b"[User]\r\nCustom = keep me\r\n\r\n[Plugins]\r\nLoadAsiPlugins = true\r\n"
)
CUSTOM_PLUGIN = b"MZ a custom user ASI plugin, never XeMFG's"


def manual_files(sets, *, plugin=None, fsr4="4.1.2l-exact", ini_bytes=CUSTOM_INI):
    t1 = sets.get("t1")
    files = {
        # Game-side evidence so the real compatibility scan reaches the manual setup.
        "amd_fidelityfx_dx12.dll": b"ffx",
        "nvngx_dlss.dll": b"dlss",
        "dxgi.dll": t1.raw["opti"],
        "OptiScaler/plugins/MFGUnlocker.asi": t1.raw["mfgu_dll"],
        "OptiScaler/amd_fidelityfx_upscaler_dx12.dll": t1.raw["cy"][fsr4],
        "OptiScaler/plugins/Custom.asi": CUSTOM_PLUGIN,
        "dinput8.dll": ASI_LOADER_DLL,
        "OptiScaler.ini": ini_bytes,
    }
    if plugin is not None:
        files["OptiScaler/plugins/MFGUnlocker.asi"] = plugin
    return files


@pytest.fixture
def manual(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Manual", manual_files(m))
    ctx = native_ctx(world, fetcher, dep, [game])
    return world, m, fetcher, dep, ev, game, ctx


def status(ctx, game, *, fsr4=()):
    report = ctx.compat(game)
    ready = True
    dmfg = production.frame_generation_options(production.default_target(ctx))
    inputs = production.input_options(report, ready)
    current, managed, enabled = production.game_configuration(ctx, game, report, dmfg, inputs, fsr4)
    compatibility = production.game_compatibility(ctx, game, report, manual_xemfg=managed.manual_xemfg)
    return report, current, managed, enabled, compatibility


def test_recognizes_known_pair_and_reports_live_values(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    report, current, managed, enabled, compatibility = status(
        ctx, game, fsr4=(production.ChoiceOption("exact-l", "Exact lossy"),))

    assert report.optiscaler_proxy == "dxgi.dll"
    u = health.inspect_unmanaged(ctx, game)
    assert (u.set_match, u.plugin_set, u.matches_set) == ("t1", "t1", "t1")
    assert u.fsr4_variant[2] == "4.1.2l-exact"
    assert managed.installed is False and managed.manual_xemfg and managed.adoptable
    assert managed.set_id == "t1" and "Manual XeMFG setup recognized" in managed.summary
    assert current.frame_generation == "dmfg:169" and current.fg_input == "FSRFG"
    assert current.fsr4 == "exact-l"
    assert any("installed manually" in e.text and "Adopt existing setup" in e.next_step
               for e in compatibility.evidence)
    # The generic OptiScaler warning is not used for a recognized pair.
    assert not any(e.kind == "warning" and "outside XeMFG Helper" in e.text
                   for e in compatibility.evidence)


def test_unknown_plugin_and_asi_only_stay_unmanaged(manual, tmp_path):
    world, m, fetcher, dep, ev, game, ctx = manual
    game2 = standalone(tmp_path, "UnknownPlugin", manual_files(m, plugin=b"MZ not from any set"))
    ctx2 = native_ctx(world, fetcher, dep, [game2])
    u = health.inspect_unmanaged(ctx2, game2)
    assert u.matches_set is None and "not a known pair" in " ".join(u.notes)
    _, _, state, _, _ = status(ctx2, game2)
    assert not state.manual_xemfg and not state.adoptable
    assert "not recognized as a XeMFG setup" in state.summary
    with pytest.raises(OpError, match="do not match a known set"):
        adopt.build_adopt(ctx2, game2)

    asi_only = standalone(tmp_path, "AsiOnly", {"dinput8.dll": ASI_LOADER_DLL, **{
        "OptiScaler.ini": CUSTOM_INI}})
    ctx3 = native_ctx(world, fetcher, dep, [asi_only])
    assert health.inspect_unmanaged(ctx3, asi_only) is None
    _, _, state3, _, _ = status(ctx3, asi_only)
    assert state3.summary == "Not installed" and not state3.adoptable


def test_shared_plugin_hash_is_not_ambiguous_when_proxy_pins_one_set(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    t1_hash = dict(m.sets["t1"].mfgu.inner_sha256)
    m.components["mfgu"][m.pairings["t2"].mfgu].inner_sha256 = t1_hash
    ctx._manifest = m
    u = health.inspect_unmanaged(ctx, game)
    assert u.set_match == "t1" and u.plugin_set == "t1" and u.plugin_sets == ("t1", "t2")
    assert u.matches_set == "t1"
    assert any("shared by sets t1, t2" in n for n in u.notes)


def test_adoption_preview_and_write_are_metadata_only(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    before = snap(game.install_dir)
    plan = adopt.build_adopt(ctx, game)
    rendered = plan.render()
    assert "no original DLL backup is assumed" in rendered
    assert "not marked for deletion" in rendered
    assert "uninstall leaves those pre-existing files" in rendered
    assert not [o for o in plan.ops if o.kind in ("copy", "write", "delete")]
    assert {p for p in plan.after_targets} == {GameState.path(game.exe.parent), world.paths.registry_file}

    with dep.activated():
        plan.execute()

    after = {k: v for k, v in snap(game.install_dir).items() if not k.startswith(".xemfg")}
    assert after == {k: v for k, v in before.items() if not k.startswith(".xemfg")}
    st = GameState.load(game.exe.parent)
    assert st.adopted and st.set == "t1"
    assert st.ini.created is False and st.ini.backup is None
    assert st.ini.original["FrameGen"]["FGInput"] == "FSRFG"
    assert st.options["dmfg_target"] == 169 and st.options["fg_input"] == "FSRFG"
    assert set(st.files) == {"dxgi.dll", "OptiScaler/plugins/MFGUnlocker.asi",
                             "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"}
    assert all(mf.action == "kept" for mf in st.files.values())
    assert "OptiScaler/plugins/Custom.asi" not in st.files and "dinput8.dll" not in st.files

    # A repeated scan now sees the managed state, not a second adoptable manual setup.
    ctx._compat.clear()
    _, _, state, _, _ = status(ctx, game)
    assert state.installed and not state.manual_xemfg and not state.adoptable


def test_changed_file_between_preview_and_confirm_is_refused(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    plan = adopt.build_adopt(ctx, game)
    game.exe.parent.joinpath("dxgi.dll").write_bytes(b"changed during confirmation")
    with dep.activated(), pytest.raises(PlanError):
        plan.execute()
    assert not GameState.path(game.exe.parent).exists()


def test_existing_state_between_preview_and_confirm_is_refused(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    plan = adopt.build_adopt(ctx, game)
    with dep.activated():
        GameState(game.key, game.title, "t1", {}).save(game.exe.parent)
    with dep.activated(), pytest.raises(PlanError):
        plan.execute()
    assert GameState.load(game.exe.parent).adopted is False


def test_update_then_restore_keeps_user_files_and_restores_backups(manual):
    world, m, fetcher, dep, ev, game, ctx = manual
    original_proxy = (game.exe.parent / "dxgi.dll").read_bytes()
    original_plugin = (game.exe.parent / "OptiScaler/plugins/MFGUnlocker.asi").read_bytes()
    ini_before = (game.exe.parent / "OptiScaler.ini").read_bytes()

    plan = adopt.build_adopt(ctx, game)
    with dep.activated():
        plan.execute()
        m.current = "t2"
        m.save(world.paths.manifest_file)
        ctx.reload_manifest()
        assert ops.update(ctx, game, yes=True).ok

    st = GameState.load(game.exe.parent)
    proxy = st.files["dxgi.dll"]
    assert proxy.action == "replaced" and proxy.backup
    assert (game.exe.parent / proxy.backup).read_bytes() == original_proxy
    assert (game.exe.parent / "dinput8.dll").read_bytes() == ASI_LOADER_DLL
    assert (game.exe.parent / "OptiScaler/plugins/Custom.asi").read_bytes() == CUSTOM_PLUGIN
    assert ini.Ini(ini.read_text(game.exe.parent / "OptiScaler.ini")).get("User", "Custom") == "keep me"

    with dep.activated():
        assert uninstall.uninstall(ctx, game, yes=True)

    assert not GameState.path(game.exe.parent).exists()
    assert (game.exe.parent / "dxgi.dll").read_bytes() == original_proxy
    assert (game.exe.parent / "OptiScaler/plugins/MFGUnlocker.asi").read_bytes() == original_plugin
    assert (game.exe.parent / "dinput8.dll").read_bytes() == ASI_LOADER_DLL
    assert (game.exe.parent / "OptiScaler/plugins/Custom.asi").read_bytes() == CUSTOM_PLUGIN
    restored = ini.Ini(ini.read_text(game.exe.parent / "OptiScaler.ini"))
    assert restored.get("User", "Custom") == "keep me"
    assert restored.get("FrameGen", "FGInput") == "FSRFG"
    assert restored.get("XeFG", "FramerateTargetDMFG") == "169"
    # The custom values are never discarded, even though update added other managed keys.
    assert b"[User]" in ini_before and b"Custom = keep me" in ini_before


def test_gui_status_adopt_cancel_and_confirm(manual, qtbot):
    pytest.importorskip("pytestqt")
    from PySide6.QtWidgets import QApplication

    from xemfg.gui.core_worker import CoreWorker
    from xemfg.gui.main_window import MainWindow
    from xemfg.gui import theme

    world, m, fetcher, dep, ev, game, ctx = manual
    theme.apply(QApplication.instance())
    # A setup the person restored earlier is not taken over again by automatic import; the
    # explicit, confirmed Adopt existing setup remains the way to manage it again.
    from xemfg.core.registry import Entry
    ctx.registry.entries[game.key] = Entry(
        key=game.key, title=game.title, source="root", exe=str(game.exe), exe_dir=str(game.exe.parent),
        exe_sha256=None, set="t1", options={}, files={}, status="removed")
    with dep.activated():
        ctx.registry.save()
    windows = []

    def factory(ui):
        made = native_ctx(world, fetcher, dep, [game])
        made.ui = ui
        from xemfg.core.discovery.library import Library
        made.library = lambda **kwargs: Library([game])
        return made

    worker = CoreWorker(factory)
    window = MainWindow(worker=worker, native_frame=False)
    windows.append(window)
    window.show()
    qtbot.waitUntil(lambda: not window._auto_scan_pending and not window._jobs and window.phase != "loading",
                    timeout=15000)
    window.table.select_key(game.key)
    window.state.select(game.key)
    window._refresh_selected()
    selected = window.state.selected
    assert selected.optiscaler.manual_xemfg and selected.optiscaler.adoptable
    assert selected.optiscaler.import_status == "unsupported"
    assert "restored earlier" in selected.optiscaler.detail
    assert window.state.snapshot.imported == ()
    assert not window.config.adopt.isHidden() and window.config.adopt.isEnabled()
    assert selected.current.frame_generation == "dmfg:169"
    assert any(o.value == "dmfg:169" for o in selected.frame_generation_options)

    before = snap(game.install_dir)
    prompts = []
    window.confirm_prompt = lambda text: prompts.append(text) or False
    window.config.adopt.click()
    qtbot.waitUntil(lambda: not window._jobs and window.phase != "loading", timeout=15000)
    assert "Adopt existing setup" in prompts[0]
    assert "no original DLL backup is assumed" in prompts[0]
    assert snap(game.install_dir) == before

    window.confirm_prompt = lambda text: prompts.append(text) or True
    window.config.adopt.click()
    qtbot.waitUntil(lambda: not window._jobs and window.phase != "loading", timeout=15000)
    assert GameState.load(game.exe.parent) is not None
    after = {k: v for k, v in snap(game.install_dir).items() if not k.startswith(".xemfg")}
    assert after == {k: v for k, v in before.items() if not k.startswith(".xemfg")}
    window.close()
    qtbot.waitUntil(lambda: window._stopped, timeout=15000)
