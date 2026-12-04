"""Automatic import of verified existing XeMFG setups on native Windows.

Every case uses explicit disposable fixture folders, the fake-set hashes and the marked native
test deployment. Nothing here reads a real library, profile or registry.
"""
from __future__ import annotations

import json
import sys

import pytest

from xemfg.core import ini
from xemfg.core.ops import adopt, autoimport, uninstall
from xemfg.core.ops import install as ops
from xemfg.core.plan import Plan
from xemfg.core.state import GameState
from xemfg.core.windows.processes import ProcessInfo, ProcessSnapshot

from fakes import ASI_LOADER_DLL
from test_windows_manual_adopt import CUSTOM_INI, CUSTOM_PLUGIN, manual_files, nat  # noqa: F401
from test_windows_native_deployment import native_ctx, snap, standalone

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="native Win32 checks need Windows")


def ini_with(**replace):
    text = CUSTOM_INI.decode()
    for old, new in replace.items():
        text = text.replace(old, new)
    return text.encode()


def make(nat, tmp_path, name="Manual", **kw):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, name, manual_files(m, **kw))
    return game, native_ctx(world, fetcher, dep, [game])


def outside_state(root):
    return {k: v for k, v in snap(root).items() if not k.startswith(".xemfg")}


def registry_bytes(world):
    p = world.paths.registry_file
    return p.read_bytes() if p.exists() else None


# ------------------------------------------------------------------ known pair, inherited values

def test_known_pair_is_imported_with_live_values_and_metadata_only(nat, tmp_path):
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    before = snap(game.install_dir)

    result = autoimport.run(ctx, game)

    assert result.status == autoimport.IMPORTED, result.reason
    assert result.inherited.fg_input == "FSRFG" and result.inherited.target == "169"
    assert result.inherited.fsr4_variant == "4.1.2l-exact" and result.inherited.proxy == "dxgi.dll"
    # Only .xemfg/state.json appeared in the game folder; every original byte is unchanged.
    after = snap(game.install_dir)
    assert set(after) - set(before) == {".xemfg\\state.json"}
    assert outside_state(game.install_dir) == before
    st = GameState.load(game.exe.parent)
    assert st.adopted and st.set == "t1"
    assert st.options["fg_input"] == "FSRFG" and st.options["dmfg_target"] == 169
    assert st.options["fsr4"] == "exact-l" and st.options["proxy"] == "dxgi.dll"
    assert all(mf.action == "kept" and mf.backup is None for mf in st.files.values())
    assert set(st.files) == {"dxgi.dll", "OptiScaler/plugins/MFGUnlocker.asi",
                             "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"}
    assert st.ini.created is False and st.ini.backup is None
    # Recorded keys are exactly the live ones; nothing missing is invented with a default.
    live = ini.Ini(ini.read_text(game.exe.parent / "OptiScaler.ini"))
    for sec, kv in st.ini.keys.items():
        for k, v in kv.items():
            assert live.get(sec, k) == v
            assert st.ini.original[sec][k] == v
    assert "FSR" not in st.ini.keys  # the fixture INI has no [FSR] keys; none were fabricated
    from xemfg.core.registry import Registry
    entry = Registry.load(world.paths.registry_file).get(game.key)
    assert entry.adopted is True and entry.status == "installed" and entry.set == "t1"


def test_nondefault_target_and_owner_like_example_are_inherited_exactly(nat, tmp_path):
    # Owner example shape: FSRFG, a whole-number target and Cyboman 4.1.2 Lite Exact.
    game, ctx = make(nat, tmp_path, "Cyberpunk 2077",
                     ini_bytes=ini_with(**{"FramerateTargetDMFG = 169": "FramerateTargetDMFG = 157"}))
    assert autoimport.run(ctx, game).status == autoimport.IMPORTED
    st = GameState.load(game.exe.parent)
    assert st.options["dmfg_target"] == 157 and st.ini.keys["XeFG"]["FramerateTargetDMFG"] == "157"
    assert st.options["fsr4"] == "exact-l"


def test_repeat_scan_is_a_noop(nat, tmp_path):
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    assert autoimport.run(ctx, game).status == autoimport.IMPORTED
    state_bytes = GameState.path(game.exe.parent).read_bytes()
    reg = registry_bytes(world)
    again = autoimport.run(ctx, game)
    assert again.status == autoimport.NONE and again.reason == "already managed"
    assert GameState.path(game.exe.parent).read_bytes() == state_bytes
    assert registry_bytes(world) == reg


# ------------------------------------------------------------------ unsupported live values stay visible

@pytest.mark.parametrize("replace, shown", [
    ({"FGInput = FSRFG": "FGInput = MagicFG"}, "[FrameGen] FGInput = 'MagicFG'"),
    ({"FGInput = FSRFG\r\n": ""}, "[FrameGen] FGInput is missing"),
    ({"FramerateTargetDMFG = 169": "FramerateTargetDMFG = 171.5"}, "FramerateTargetDMFG = '171.5'"),
    ({"FramerateTargetDMFG = 169": "FramerateTargetDMFG = auto"}, "FramerateTargetDMFG = 'auto'"),
    ({"FramerateTargetDMFG = 169": "FramerateTargetDMFG = 0"}, "FramerateTargetDMFG = '0'"),
    ({"DynamicMFG = true": "DynamicMFG = false"}, "[XeFG] DynamicMFG = 'false'"),
    ({"FGOutput = XeFG": "FGOutput = FSRFG"}, "[FrameGen] FGOutput = 'FSRFG'"),
    ({"LoadAsiPlugins = true": "LoadAsiPlugins = false"}, "[Plugins] LoadAsiPlugins = 'false'"),
])
def test_unsupported_live_values_are_never_coerced_or_written(nat, tmp_path, replace, shown):
    world = nat[0]
    game, ctx = make(nat, tmp_path, ini_bytes=ini_with(**replace))
    before = snap(game.install_dir)
    result = autoimport.run(ctx, game)
    assert result.status == autoimport.UNSUPPORTED
    assert any(shown in u for u in result.unsupported), result.unsupported
    assert result.recognized  # the inherited setup is still shown
    assert snap(game.install_dir) == before
    assert registry_bytes(world) is None
    with pytest.raises(adopt.OpError):
        adopt.build_adopt(ctx, game, automatic=True)


def test_unrecognized_fsr4_dll_is_not_claimed(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    files = manual_files(m)
    files["OptiScaler/amd_fidelityfx_upscaler_dx12.dll"] = b"MZ someone else's upscaler"
    game = standalone(tmp_path, "OwnDll", files)
    ctx = native_ctx(world, fetcher, dep, [game])
    before = snap(game.install_dir)
    result = autoimport.run(ctx, game)
    assert result.status == autoimport.UNSUPPORTED and "not a recognized FSR4 build" in result.reason
    assert snap(game.install_dir) == before


def test_unknown_stock_and_generic_asi_stay_unmanaged(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    unknown = standalone(tmp_path, "UnknownPlugin", manual_files(m, plugin=b"MZ not from any set"))
    stock = manual_files(m)
    stock["dxgi.dll"] = b"MZ stock OptiScaler, not a dashdogy build"
    stock_game = standalone(tmp_path, "Stock", stock)
    asi = standalone(tmp_path, "AsiOnly", {"dinput8.dll": ASI_LOADER_DLL, "OptiScaler.ini": CUSTOM_INI})
    for game in (unknown, stock_game, asi):
        ctx = native_ctx(world, fetcher, dep, [game])
        before = snap(game.install_dir)
        assert autoimport.run(ctx, game).status == autoimport.NONE
        assert snap(game.install_dir) == before
    assert registry_bytes(world) is None


# ------------------------------------------------------------------ conflicts and external changes

def test_existing_state_and_records_are_never_overwritten(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game, ctx = make(nat, tmp_path)
    with dep.activated():
        GameState(game.key, game.title, "t1", {}).save(game.exe.parent)
    original = GameState.path(game.exe.parent).read_bytes()
    assert autoimport.run(ctx, game).status == autoimport.NONE
    assert GameState.path(game.exe.parent).read_bytes() == original

    # A non-empty .xemfg (for example an interrupted transaction) is not touched.
    game2, ctx2 = make(nat, tmp_path, "Journal")
    (game2.exe.parent / ".xemfg").mkdir()
    (game2.exe.parent / ".xemfg" / "xemfg-txn-1").mkdir()
    r = autoimport.run(ctx2, game2)
    assert r.status == autoimport.UNSUPPORTED and "interrupted" in r.reason
    assert not GameState.path(game2.exe.parent).exists()


def test_registry_conflict_without_state_is_refused(nat, tmp_path):
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    reg = ctx.registry
    from xemfg.core.registry import Entry
    reg.entries[game.key] = Entry(key=game.key, title=game.title, source="root", exe=str(game.exe),
                                  exe_dir=str(game.exe.parent), exe_sha256=None, set="t2", options={},
                                  files={})
    with nat[3].activated():
        reg.save()
    ctx._registry = None
    before = registry_bytes(world)
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.UNSUPPORTED and "install record already exists" in r.reason
    assert registry_bytes(world) == before and not GameState.path(game.exe.parent).exists()


def test_file_changed_after_build_is_deferred_and_nothing_written(nat, tmp_path, monkeypatch):
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    real = adopt.build_adopt

    def racing(c, g, **kw):
        plan = real(c, g, **kw)
        (g.exe.parent / "dxgi.dll").write_bytes(b"changed by someone else")
        return plan

    monkeypatch.setattr(adopt, "build_adopt", racing)
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.DEFERRED
    assert not GameState.path(game.exe.parent).exists() and registry_bytes(world) is None


def test_proxy_replaced_after_recognition_is_never_registered(nat, tmp_path, monkeypatch):
    # Construction-window regression: the proxy is replaced immediately after the builder's
    # recognition returns. The recorded hash and the freshness check must stay the verified
    # bytes, so the replacement is refused instead of becoming the accepted expected value.
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    real = adopt.inspect_unmanaged

    def changed(c, g):
        found = real(c, g)
        (g.exe.parent / "dxgi.dll").write_bytes(b"MZ unknown external replacement")
        return found

    monkeypatch.setattr(adopt, "inspect_unmanaged", changed)
    result = autoimport.run(ctx, game)
    assert result.status != autoimport.IMPORTED, "unknown replacement was automatically registered"
    assert not GameState.path(game.exe.parent).exists() and registry_bytes(world) is None


def test_state_created_during_staging_is_not_overwritten(nat, tmp_path, monkeypatch):
    # Construction-window regression: a valid record owned by someone else appears just before
    # staging. The absent-state expectation from the initial decision must refuse it.
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    real = Plan.stage_state
    external = GameState(game.key, "EXTERNAL OWNER", "t2", {}, schema=2).to_dict()

    def changed(plan, state, exe_dir, **kw):
        p = GameState.path(exe_dir)
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(external), encoding="utf-8")
        return real(plan, state, exe_dir, **kw)

    monkeypatch.setattr(Plan, "stage_state", changed)
    result = autoimport.run(ctx, game)
    assert json.loads(GameState.path(game.exe.parent).read_text()) == external, \
        "concurrently created state was overwritten"
    assert result.status == autoimport.DEFERRED
    assert registry_bytes(world) is None


def test_running_game_defers_then_next_scan_imports(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game, ctx = make(nat, tmp_path)
    before = snap(game.install_dir)
    ev.snapshot = ProcessSnapshot([ProcessInfo(10, "Game.exe", image_path=str(game.exe))])
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.DEFERRED and r.recognized and r.reason
    assert snap(game.install_dir) == before and registry_bytes(world) is None

    ev.snapshot = ProcessSnapshot([])
    assert autoimport.run(ctx, game).status == autoimport.IMPORTED


def test_anticheat_defers_without_writing(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    files = manual_files(m)
    files["EasyAntiCheat/EasyAntiCheat_x64.dll"] = b"eac"
    game = standalone(tmp_path, "Protected", files)
    ctx = native_ctx(world, fetcher, dep, [game])
    before = snap(game.install_dir)
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.DEFERRED and "anti-cheat" in r.reason
    assert snap(game.install_dir) == before and registry_bytes(world) is None


def test_allowlist_rejects_anything_beyond_metadata(nat, tmp_path, monkeypatch):
    world = nat[0]
    game, ctx = make(nat, tmp_path)
    plan = adopt.build_adopt(ctx, game, automatic=True)
    assert autoimport.metadata_only(ctx, game, plan) == []
    real = adopt.build_adopt

    def broader(c, g, **kw):
        p = real(c, g, **kw)
        p.write(g.exe.parent / "OptiScaler.ini", b"[FrameGen]\r\nFGInput=DLSSG\r\n")
        return p

    monkeypatch.setattr(adopt, "build_adopt", broader)
    before = snap(game.install_dir)
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.UNSUPPORTED and "metadata-only" in r.reason
    assert snap(game.install_dir) == before and registry_bytes(world) is None


def test_linux_host_never_imports_automatically(nat, tmp_path):
    from xemfg.core.host import LinuxHost
    game, ctx = make(nat, tmp_path)
    ctx.host = LinuxHost()
    assert autoimport.assess(ctx, game).status == autoimport.NONE


# ------------------------------------------------------------------ backups, restore and reimport

def test_update_restore_keep_originals_and_restore_is_not_silently_reimported(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game, ctx = make(nat, tmp_path)
    exe_dir = game.exe.parent
    originals = snap(game.install_dir)
    assert autoimport.run(ctx, game).status == autoimport.IMPORTED

    with dep.activated():
        m.current = "t2"
        m.save(world.paths.manifest_file)
        ctx.reload_manifest()
        assert ops.update(ctx, game, yes=True).ok
    st = GameState.load(exe_dir)
    proxy = st.files["dxgi.dll"]
    assert proxy.action == "replaced" and (exe_dir / proxy.backup).read_bytes() == originals["dxgi.dll"]
    assert (exe_dir / "OptiScaler/plugins/Custom.asi").read_bytes() == CUSTOM_PLUGIN
    assert (exe_dir / "dinput8.dll").read_bytes() == ASI_LOADER_DLL

    with dep.activated():
        assert uninstall.uninstall(ctx, game, yes=True)
    for rel in ("dxgi.dll", "OptiScaler/plugins/MFGUnlocker.asi",
                "OptiScaler/amd_fidelityfx_upscaler_dx12.dll", "dinput8.dll", "OptiScaler/plugins/Custom.asi"):
        assert (exe_dir / rel).read_bytes() == originals[rel.replace("/", "\\")], rel
    restored = ini.Ini(ini.read_text(exe_dir / "OptiScaler.ini"))
    assert restored.get("User", "Custom") == "keep me" and restored.get("FrameGen", "FGInput") == "FSRFG"

    # The person restored it: the next scan shows it but does not take it over again.
    ctx._compat.clear()
    ctx.reload_manifest()
    r = autoimport.run(ctx, game)
    assert r.status == autoimport.UNSUPPORTED and "restored earlier" in r.reason
    assert not GameState.path(exe_dir).exists()


def test_restore_right_after_import_changes_no_game_bytes(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game, ctx = make(nat, tmp_path)
    before = snap(game.install_dir)
    assert autoimport.run(ctx, game).status == autoimport.IMPORTED
    with dep.activated():
        assert uninstall.uninstall(ctx, game, yes=True)
    assert outside_state(game.install_dir) == before
    assert not GameState.path(game.exe.parent).exists()


# ------------------------------------------------------------------ production GUI scan

def _window(qtbot, world, fetcher, dep, game):
    from PySide6.QtWidgets import QApplication

    from xemfg.core.discovery.library import Library
    from xemfg.gui import theme
    from xemfg.gui.core_worker import CoreWorker
    from xemfg.gui.main_window import MainWindow

    theme.apply(QApplication.instance())

    def factory(ui):
        made = native_ctx(world, fetcher, dep, [game])
        made.ui = ui
        made.library = lambda **kwargs: Library([game])
        return made

    window = MainWindow(worker=CoreWorker(factory), native_frame=False)
    prompts = []
    window.confirm_prompt = lambda text: prompts.append(text) or False
    window.show()
    qtbot.waitUntil(lambda: not window._auto_scan_pending and not window._jobs and window.phase != "loading",
                    timeout=15000)
    return window, prompts


def _close(qtbot, window):
    window.close()
    qtbot.waitUntil(lambda: window._stopped, timeout=15000)


def test_gui_scan_imports_without_prompt_and_shows_count(nat, tmp_path, qtbot):
    pytest.importorskip("pytestqt")
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Cyberpunk 2077", manual_files(m))
    before = snap(game.install_dir)
    window, prompts = _window(qtbot, world, fetcher, dep, game)
    try:
        assert prompts == []
        snapshot = window.state.snapshot
        assert snapshot.imported == ("Cyberpunk 2077",) and snapshot.deferred == ()
        entry = snapshot.games[0]
        assert entry.optiscaler.installed and entry.optiscaler.import_status == "imported"
        assert "existing setup imported" in entry.optiscaler.summary
        assert "Imported existing setup: 1" in window.status_left.text()
        assert entry.current.frame_generation == "dmfg:169" and entry.current.fg_input == "FSRFG"
        assert outside_state(game.install_dir) == before
    finally:
        _close(qtbot, window)


def test_gui_scan_defers_read_only_while_game_runs(nat, tmp_path, qtbot):
    pytest.importorskip("pytestqt")
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path, "Running", manual_files(m))
    ev.snapshot = ProcessSnapshot([ProcessInfo(10, "Game.exe", image_path=str(game.exe))])
    before = snap(game.install_dir)
    window, prompts = _window(qtbot, world, fetcher, dep, game)
    try:
        assert prompts == []
        snapshot = window.state.snapshot
        entry = snapshot.games[0]
        assert snapshot.deferred == ("Running",) and snapshot.imported == ()
        assert not entry.optiscaler.installed and entry.optiscaler.import_status == "deferred"
        assert entry.optiscaler.manual_xemfg and not entry.optiscaler.adoptable
        assert "import deferred" in entry.optiscaler.summary and "Waiting:" in entry.optiscaler.detail
        assert entry.write_enabled is False  # read-only, no false managed state
        assert entry.current.frame_generation == "dmfg:169"  # inherited setup still shown
        assert "Import waiting: 1" in window.status_left.text()
        assert snap(game.install_dir) == before and registry_bytes(world) is None
    finally:
        _close(qtbot, window)
