import json

import pytest

from xemfg.core import ini
from xemfg.core.ops import apply, install as ops, uninstall
from xemfg.core.ops.common import ConflictError, OpError
from xemfg.core.state import GameState

from fakes import ASI_LOADER_DLL, RESHADE_DLL, TIER_FILES
from fakeset import STOCK_INI, official_bytes, setup_sets, make_ctx, sha


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_install_faugus_native_fg(env, tmp_path, monkeypatch):
    from xemfg.core.display import Display

    # The default target follows the configured display (95% of 180 Hz = 171).
    # Pin it so a 60 Hz headless host does not turn this into 57 and the test
    # keeps checking the Faugus install rather than the host's screen.
    monkeypatch.setattr("xemfg.core.display.displays", lambda: (Display("Test", 180, None, primary=True),))
    world, m, f = env
    root = world.faugus_game("ff16", "FINAL FANTASY XVI", tmp_path / "FF16", TIER_FILES["native"],
                             launch_arguments='PROTON_DISABLE_NVAPI=1\nWINEDLLOVERRIDES="dinput8=n,b"')
    world._files(root, {"dinput8.dll": ASI_LOADER_DLL})
    before = snapshot(root)
    ctx = make_ctx(world, f)
    g = ctx.resolve("ff16")
    r = ops.install(ctx, g, apply.Request(), yes=True)
    assert r.ok
    t1 = m.get("t1")
    assert sha((root / "dxgi.dll").read_bytes()) == t1.optiscaler.sha256
    assert (root / "OptiScaler/plugins/MFGUnlocker.asi").read_bytes() == t1.raw["mfgu_dll"]
    # the default FSR4 DLL: the newest official one for the GPU (an RX 7600 here), Vulkan copy included
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == official_bytes("4.1.2.9000", "dx12")
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_vk.dll").read_bytes() == official_bytes("4.1.2.9000", "vk")
    assert not (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll.orig").exists()
    text = ini.read_text(root / "OptiScaler.ini")
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    i = ini.Ini(text)
    assert i.get("FrameGen", "FGInput") == "FSRFG" and i.get("FrameGen", "FGOutput") == "XeFG"
    assert i.get("XeFG", "FramerateTargetDMFG") == "171" and i.get("DLSSG", "FramerateTargetDMFG") == "auto"
    assert i.get("Plugins", "LoadAsiPlugins") == "true" and i.get("Spoofing", "Dxgi") == "false"
    assert i.get("FSR", "Fsr4GpuSupport") == "2" and i.get("FSR", "Fsr4Model") == "1"  # RDNA 3: INT8
    assert i.get("FSR", "Fsr4EnableWatermark") == "auto"
    assert world.faugus_entry("ff16")["launch_arguments"] == \
        'PROTON_DISABLE_NVAPI=1\nWINEDLLOVERRIDES="dinput8,dxgi=n,b"'
    assert (root / "dinput8.dll").read_bytes() == ASI_LOADER_DLL  # other mod untouched
    st = GameState.load(root)
    assert st.set == "t1" and st.files["dxgi.dll"].action == "added" and st.ini.created
    reg = json.loads(world.paths.registry_file.read_text())
    e = reg["installs"]["faugus:ff16"]
    assert e["status"] == "installed" and e["set"] == "t1" and e["options"]["proxy"] == "dxgi.dll"
    assert e["runner"] == "proton-cachyos" and e["exe_sha256"]

    # reinstall: nothing to change
    prep = apply.build(ctx, g, apply.Request())
    assert prep.plan.ops == [] and prep.plan.texts == []

    # uninstall restores the folder exactly and removes only our override
    assert uninstall.uninstall(ctx, g, yes=True)
    assert snapshot(root) == before
    assert world.faugus_entry("ff16")["launch_arguments"] == 'PROTON_DISABLE_NVAPI=1\nWINEDLLOVERRIDES="dinput8=n,b"'
    reg = json.loads(world.paths.registry_file.read_text())
    assert reg["installs"]["faugus:ff16"]["status"] == "removed"


def test_dry_run_writes_nothing(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    before = snapshot(world.home)
    ctx = make_ctx(world, f)
    r = ops.install(ctx, ctx.resolve("Game"), apply.Request(), dry_run=True)
    assert r.ok
    assert snapshot(world.home) == before
    assert not world.paths.cache_dir.exists() or not any(world.paths.cache_dir.rglob("*.zip"))
    assert any("would download" in m for m in ctx.ui.messages)


def test_existing_ini_edited_and_restored(env, tmp_path):
    world, m, f = env
    mine = STOCK_INI.replace("Dxgi=auto", "Dxgi=true").replace("[Plugins]", "[Mine]\r\nTweak=5\r\n\r\n[Plugins]")
    root = world.faugus_game("g", "Game", tmp_path / "G", {**TIER_FILES["upscaler"], "OptiScaler.ini": mine.encode()})
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    ops.install(ctx, g, apply.Request(), yes=True)
    i = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert i.get("FrameGen", "FGInput") == "Upscaler"
    assert i.get("Spoofing", "Dxgi") == "true"  # user's non-auto value kept (Upscaler input anyway)
    assert i.get("Mine", "Tweak") == "5"
    uninstall.uninstall(ctx, g, yes=True)
    assert ini.read_text(root / "OptiScaler.ini") == mine


def test_conflict_refusal_suggests_free_proxy(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", {**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL})
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    with pytest.raises(ConflictError) as e:
        apply.build(ctx, g, apply.Request())
    assert "ReShade" in str(e.value) and "--proxy winmm.dll" in str(e.value)
    assert (root / "dxgi.dll").read_bytes() == RESHADE_DLL
    ops.install(ctx, g, apply.Request(proxy="winmm.dll"), yes=True)
    assert (root / "dxgi.dll").read_bytes() == RESHADE_DLL
    assert 'winmm=n,b' in world.faugus_entry("g")["launch_arguments"]


def test_incompatible_and_dlssg_refused(env, tmp_path):
    world, m, f = env
    world.faugus_game("a", "AcGame", tmp_path / "A", {**TIER_FILES["native"], "EasyAntiCheat/x": b""})
    world.faugus_game("b", "SlGame", tmp_path / "B", TIER_FILES["dlssg"])
    ctx = make_ctx(world, f)
    with pytest.raises(OpError, match="anti-cheat"):
        apply.build(ctx, ctx.resolve("AcGame"), apply.Request())
    prep = apply.build(ctx, ctx.resolve("AcGame"), apply.Request(allow_anticheat=True))
    assert any("ANTI-CHEAT OVERRIDE" in w for w in prep.plan.warnings)
    with pytest.raises(OpError, match="DLSS FG only"):
        apply.build(ctx, ctx.resolve("SlGame"), apply.Request())


def test_steam_running_closes_and_reopens_after_consent(env):
    world, m, f = env
    world.steam_game("500", "Steamy", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f, steam_running=True, shutdown_answer=True)
    g = ctx.resolve("500")
    ops.install(ctx, g, apply.Request(), yes=True)
    calls = ctx.fake_commands.calls
    assert ["/usr/bin/steam", "-shutdown"] in calls
    assert ["/usr/bin/steam"] in calls
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command% -dx12'
    assert "steam_queue" not in json.loads(world.paths.registry_file.read_text()) or \
        json.loads(world.paths.registry_file.read_text())["steam_queue"] == {}


def test_steam_running_without_consent_writes_nothing(env):
    world, m, f = env
    world.steam_game("500", "Steamy", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f, steam_running=True)  # shutdown_answer defaults to None: no consent
    g = ctx.resolve("500")
    ops.install(ctx, g, apply.Request(), yes=True)
    assert world.steam_launch_options("500") == "-dx12"
    assert ctx.fake_commands.calls == []
    assert not world.paths.registry_file.exists()


def test_steam_closed_writes_directly(env):
    world, m, f = env
    world.steam_game("500", "Steamy", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    ops.install(ctx, ctx.resolve("500"), apply.Request(), yes=True)
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'


def test_batch_install_all_compatible(env, tmp_path):
    world, m, f = env
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native30"])
    world.faugus_game("c", "Gamma", tmp_path / "C", TIER_FILES["upscaler"])
    world.faugus_game("d", "Delta", tmp_path / "D", {**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL})
    ctx = make_ctx(world, f)
    games = ops.compatible_games(ctx)
    assert sorted(g.title for g in games) == ["Alpha", "Beta", "Delta"]
    res = {r.game.title: r for r in ops.install_batch(ctx, games, apply.Request())}
    assert res["Alpha"].ok and res["Beta"].ok
    # ReShade holds dxgi.dll in Delta: a batch takes the first free name, and the plan said so
    assert res["Delta"].ok and (tmp_path / "D/dxgi.dll").read_bytes() == RESHADE_DLL
    assert (tmp_path / "D/winmm.dll").exists()
    assert any("dxgi.dll belongs to ReShade, so OptiScaler goes in as winmm.dll" in x for x in ctx.ui.messages)
    assert ini.Ini(ini.read_text(tmp_path / "B/OptiScaler.ini")).get("FrameGen", "FGInput") == "FSRFG30"
    assert ctx.ui.confirms == ["Install XeMFG into 3 game(s)?"]


def test_update_then_rollback(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    ops.install(ctx, g, apply.Request(fsr4="cyboman:exact-l"), yes=True)
    assert (root / "OptiScaler/only_in_t1.dll").exists()
    # user tweak outside xemfg keys survives
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("[DLSSG]\r\nFramerateTargetDMFG=auto", "[DLSSG]\r\nFramerateTargetDMFG=99"))
    m.current = "t2"
    m.set_latest_from("t2")  # what `manifest refresh` does
    m.save(world.paths.manifest_file)
    ctx.reload_manifest()
    r = ops.update(ctx, g, yes=True)
    assert r.ok and r.message == ("nightly nightly-t1 -> nightly-t2; optiscaler mfgu-t1 -> mfgu-t2; "
                                  "mfgu v-t1 -> v-t2; cyboman dll-t1 -> dll-t2")
    t2 = m.get("t2")
    assert sha((root / "dxgi.dll").read_bytes()) == t2.optiscaler.sha256
    assert (root / "OptiScaler/new_in_t2.dll").exists() and not (root / "OptiScaler/only_in_t1.dll").exists()
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == t2.raw["cy"]["4.1.2l-exact"]
    st = GameState.load(root)
    assert st.set == "t2" and st.previous_sets == ["t1"]
    reg = json.loads(world.paths.registry_file.read_text())["installs"]["faugus:g"]
    assert reg["set"] == "t2" and reg["previous_sets"] == ["t1"]
    r = ops.rollback(ctx, g, yes=True)
    assert r.message == ("nightly nightly-t2 -> nightly-t1; optiscaler mfgu-t2 -> mfgu-t1; "
                         "mfgu v-t2 -> v-t1; cyboman dll-t2 -> dll-t1")
    assert sha((root / "dxgi.dll").read_bytes()) == m.get("t1").optiscaler.sha256
    assert (root / "OptiScaler/only_in_t1.dll").exists() and not (root / "OptiScaler/new_in_t2.dll").exists()
    assert ini.Ini(ini.read_text(path)).get("DLSSG", "FramerateTargetDMFG") == "99"


def test_update_batch_reports_current_games_when_another_updates(env, tmp_path):
    world, m, f = env
    roots = [world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"]),
             world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])]
    ctx = make_ctx(world, f)
    games = [ctx.resolve("a"), ctx.resolve("b")]
    for game in games:
        assert ops.install(ctx, game, apply.Request(), yes=True).ok
    m.current = "t2"
    m.set_latest_from("t2")
    m.save(world.paths.manifest_file)
    ctx.reload_manifest()
    assert ops.update(ctx, games[0], yes=True).ok  # Alpha is current; Beta stays on t1

    results = ops.update_batch(ctx, games, yes=True)

    assert len(results) == 2
    assert results[0].ok and results[0].message == "up to date"
    assert results[1].ok and "nightly nightly-t1 -> nightly-t2" in results[1].message
    assert GameState.load(roots[0]).set == "t2"
    assert GameState.load(roots[1]).set == "t2"


def test_keeps_existing_cyboman_unless_told(env, tmp_path):
    world, m, f = env
    existing = b"x 4.1.2l-lossy-r3-cyboman someone-elses"
    root = world.faugus_game("g", "Game", tmp_path / "G", {**TIER_FILES["native"],
                             "OptiScaler/amd_fidelityfx_upscaler_dx12.dll": existing})
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    ops.install(ctx, g, apply.Request(), yes=True)
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == existing
    assert json.loads((root / ".xemfg/state.json").read_text())["components"]["fsr4"]["kind"] == "kept"
    with pytest.raises(OpError, match="--replace-kept"):  # never replaced without asking for it
        ops.install(ctx, g, apply.Request(fsr4="exact", fsr4_explicit=True), yes=True)
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == existing
    ops.install(ctx, g, apply.Request(fsr4="exact", fsr4_explicit=True, replace_kept=True), yes=True)
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == m.get("t1").raw["cy"]["exact"]
    uninstall.uninstall(ctx, g, yes=True)
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == existing


def test_hash_mismatch_aborts_and_deletes(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    f.routes[m.get("t1").optiscaler.url] = b"tampered"
    ctx = make_ctx(world, f)
    from xemfg.core.cache import HashMismatch
    with pytest.raises(HashMismatch):
        ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=True)
    assert not (root / "dxgi.dll").exists()
    assert not list(world.paths.cache_dir.rglob("OptiScaler-mfgu.dll"))


def test_proxy_taken_asks_for_a_free_name(env, tmp_path):
    from fakes import ASI_LOADER_DLL, SPECIALK_DLL
    from xemfg.core.context import ScriptedUI

    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", {**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL,
                                                          "winmm.dll": ASI_LOADER_DLL})
    ui = ScriptedUI(picks=[1])  # free names: version.dll, dbghelp.dll, ... -> the second one
    ctx = make_ctx(world, f, ui=ui)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    prompt = next(x for x in ui.messages if x.startswith("pick: dxgi.dll already belongs to ReShade"))
    assert "winmm.dll (Ultimate ASI Loader)" in prompt and "'version.dll', 'dbghelp.dll'" in prompt
    assert (root / "dbghelp.dll").exists() and (root / "dxgi.dll").read_bytes() == RESHADE_DLL
    assert (root / "winmm.dll").read_bytes() == ASI_LOADER_DLL
    assert "dbghelp=n,b" in world.faugus_entry("g")["launch_arguments"]
    assert json.loads((root / ".xemfg/state.json").read_text())["options"]["proxy"] == "dbghelp.dll"

    # an explicit --proxy that is taken is refused, with every free name
    root2 = world.faugus_game("h", "Other", tmp_path / "H", {**TIER_FILES["native"], "dxgi.dll": SPECIALK_DLL})
    ctx.library(refresh=True)
    with pytest.raises(ConflictError) as e:
        apply.build(ctx, ctx.resolve("Other"), apply.Request(proxy="dxgi.dll"))
    assert "Special K" in str(e.value) and "winmm.dll, version.dll, dbghelp.dll, d3d12.dll" in str(e.value)
    assert (root2 / "dxgi.dll").read_bytes() == SPECIALK_DLL


def test_every_name_taken(env, tmp_path):
    from xemfg.core.platform import PROXY_NAMES

    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", {**TIER_FILES["native"], **{n: RESHADE_DLL for n in PROXY_NAMES}})
    ctx = make_ctx(world, f)
    with pytest.raises(ConflictError, match="Every name OptiScaler can use is taken"):
        apply.build(ctx, ctx.resolve("Game"), apply.Request(auto_proxy=True))
