"""Native Windows deployment through the explicit test-only capability, on marked fixture folders.

Production stays disabled: every test that writes uses `NativeTestDeployment` (injected into the
host *and* activated) on `tmp_path`, which carries the fixture marker. No real game, launcher,
registry value or process is consulted for a decision; process, Steam and KnownDLLs evidence are
fixtures. End-to-end cases need the real Win32 file checks and are skipped elsewhere.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from xemfg.core import host as host_mod
from xemfg.core import ini
from xemfg.core.context import Context, ScriptedUI
from xemfg.core.discovery.library import Library
from xemfg.core.discovery.steam import SteamInstall
from xemfg.core.host import GameWritesBlocked, WindowsHost
from xemfg.core.models import Game, Source
from xemfg.core.ops import apply, components, fginput as fg_ops, fsr4swap, gc as gc_ops, install as ops, uninstall
from xemfg.core.ops.common import OpError
from xemfg.core.plan import Plan, PlanError, StalePlanError
from xemfg.core.platform import LauncherLocations
from xemfg.core.state import GameState
from xemfg.core.windows.deploy import FIXTURE_MARKER, NativeTestDeployment
from xemfg.core.windows.processes import ProcessInfo, ProcessSnapshot, StaticProcessSource

from fakes import RESHADE_DLL, TIER_FILES
from fakeset import _TestManifest, add_officials, default_gpus, make_set, sha
from test_windows_dll_loading import known, make_pe

native_only = pytest.mark.skipif(sys.platform != "win32", reason="native Win32 file-system checks need Windows")

GAME_EXE = make_pe(imports=("dxgi.dll", "kernel32.dll"))


# ------------------------------------------------------------------ fixtures

def native_sets(world):
    """The fake sets, with OptiScaler as a valid 64-bit PE so proxy load evidence is decidable."""
    routes: dict = {}
    sets = [make_set("t1", "2026-11-01", routes), make_set("t2", "2026-11-20", routes)]
    m = _TestManifest("t1")
    for xs in sets:
        opti = make_pe() + b"\0" + xs.raw["opti"]
        del routes[xs.optiscaler.url]
        xs.optiscaler.sha256 = sha(opti)
        routes[xs.optiscaler.url] = opti
        xs.raw["opti"] = opti
        m.add_set(xs)
        m.raws[xs.id] = xs.raw
    m.set_latest_from("t1")
    add_officials(m, routes)
    m.save(world.paths.manifest_file)
    from fakes import FakeFetcher

    return m, FakeFetcher(routes)


class Evidence:
    """Mutable process evidence for one test."""

    def __init__(self):
        self.snapshot = ProcessSnapshot([], complete=True)

    def source(self):
        outer = self

        class _Src(StaticProcessSource):
            def snapshot(self):
                return outer.snapshot

        return _Src(self.snapshot)


@pytest.fixture
def nat(world, tmp_path):
    if sys.platform != "win32":
        pytest.skip("native Win32 file-system checks need Windows")
    NativeTestDeployment.mark_fixture(tmp_path)
    m, fetcher = native_sets(world)
    ev = Evidence()
    steam = SteamInstall(world.steam_root, [world.steam_root])
    dep = NativeTestDeployment([tmp_path], process_source=ev.source(), known_dlls=known("kernel32.dll"),
                               steam_installs=[steam])
    return world, m, fetcher, dep, ev


def native_ctx(world, fetcher, dep, games=()):
    ctx = Context(world.paths, LauncherLocations(), ScriptedUI(), lambda: fetcher,
                  host=WindowsHost(deployment=dep), _gpus=default_gpus(world))
    ctx._library = Library(list(games))
    return ctx


def standalone(tmp_path, name="Native", files=None, exe=GAME_EXE) -> Game:
    root = tmp_path / "games" / name
    root.mkdir(parents=True)
    for rel, data in {"Game.exe": exe, **(TIER_FILES["native"] if files is None else files)}.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return Game(key=f"root:{root}", title=name, source=Source.ROOT, install_dir=root, exe=root / "Game.exe")


def steam_game(world, appid="4242", name="Steamy") -> Game:
    root = world.steam_game(appid, name, TIER_FILES["native"], exe_bytes=GAME_EXE)
    return Game(key=f"steam:{appid}", title=name, source=Source.STEAM, install_dir=root, exe=root / "Game.exe",
                appid=appid, library=world.steam_root)


def set_app_state(world, appid, **fields):
    acf = world.steam_root / "steamapps" / f"appmanifest_{appid}.acf"
    body = "".join(f'\t\t"{k}"\t\t"{v}"\n' for k, v in {"appid": appid, **fields}.items())
    acf.write_text('"AppState"\n{\n' + body + "}\n", encoding="utf-8")


def snap(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def blocks_of(excinfo) -> set[str]:
    return {b.reason for b in excinfo.value.blocks}


# ------------------------------------------------------------------ production stays off (portable)

def test_production_interlock_constant_stays_off():
    assert host_mod.NATIVE_WINDOWS_GAME_WRITES is False
    assert host_mod.active_native_deployment() is None


def test_plan_without_gate_is_refused_natively(tmp_path, monkeypatch):
    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    target = tmp_path / "x.dll"
    plan = Plan("t")
    plan.write(target, b"x")
    with pytest.raises(GameWritesBlocked) as e:
        plan.execute()
    assert blocks_of(e) == {"native-windows-disabled"}
    assert not target.exists()


def test_direct_writes_are_refused_without_an_activated_capability(tmp_path, monkeypatch):
    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    with pytest.raises(GameWritesBlocked):
        host_mod.ensure_native_game_writes(tmp_path / ".xemfg" / "state.json")


def test_capability_refuses_unmarked_or_relative_roots(tmp_path):
    src = StaticProcessSource(ProcessSnapshot())
    with pytest.raises(ValueError):
        NativeTestDeployment([tmp_path], process_source=src, known_dlls=known())
    with pytest.raises(ValueError):
        NativeTestDeployment([Path("relative")], process_source=src, known_dlls=known())
    (tmp_path / FIXTURE_MARKER).write_text("something else", encoding="utf-8")
    with pytest.raises(ValueError):
        NativeTestDeployment([tmp_path], process_source=src, known_dlls=known())


def test_linux_plans_carry_no_native_gate(world, monkeypatch):
    monkeypatch.setattr(host_mod, "native_platform", lambda: "linux")
    from xemfg.core.host import LinuxHost

    ctx = Context(world.paths, LauncherLocations(), ScriptedUI(), lambda: None, host=LinuxHost(), _gpus=[])
    plan = ctx.bind_native_gate(Plan("t"), None, "install")
    assert plan.native_gate is None


# ------------------------------------------------------------------ the gate refuses (native)

@native_only
def test_production_host_refuses_install_before_planning(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    before = snap(g.install_dir)
    ctx = native_ctx(world, f, None, [g])
    with pytest.raises(GameWritesBlocked) as e:
        ops.install(ctx, g, apply.Request(), yes=True)
    assert blocks_of(e) == {"native-windows-disabled"}
    assert snap(g.install_dir) == before


@native_only
def test_injected_but_not_activated_capability_refuses(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    before = snap(g.install_dir)
    ctx = native_ctx(world, f, dep, [g])
    with pytest.raises(GameWritesBlocked):
        ops.install(ctx, g, apply.Request(), yes=True)
    assert snap(g.install_dir) == before


@native_only
def test_activated_capability_without_host_injection_refuses(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    before = snap(g.install_dir)
    ctx = native_ctx(world, f, None, [g])
    with dep.activated(), pytest.raises(GameWritesBlocked):
        ops.install(ctx, g, apply.Request(), yes=True)
    assert snap(g.install_dir) == before


# ------------------------------------------------------------------ full lifecycle (native)

@native_only
def test_install_repair_update_fg_swap_uninstall_lifecycle(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    before = snap(g.install_dir)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        assert prep.plan.launch_changes == [] and prep.plan.launcher_session is None
        assert prep.plan.native_gate is not None
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        root = g.install_dir
        assert sha((root / "dxgi.dll").read_bytes()) == m.get("t1").optiscaler.sha256
        st = GameState.load(root)
        assert st.launch.target is None and st.launch.dll == "" and st.launch.env == {}
        reg = json.loads(world.paths.registry_file.read_text())
        assert reg["installs"][g.key]["status"] == "installed"
        assert not any(world.steam_root.rglob("localconfig.vdf.*"))  # no launcher config was touched

        # repair: nothing to change
        assert ops.repair(ctx, g, yes=True).ok

        # FG input: INI-only, keeps every other key
        text = ini.read_text(root / "OptiScaler.ini")
        assert fg_ops.switch(ctx, g, "FSRFG30", yes=True)
        new = ini.read_text(root / "OptiScaler.ini")
        assert ini.Ini(new).get("FrameGen", "FGInput") == "FSRFG30"
        assert ini.Ini(new).get("XeFG", "FramerateTargetDMFG") == ini.Ini(text).get("XeFG", "FramerateTargetDMFG")

        # FSR4 swap to the nightly's own DLL
        res = fsr4swap.swap(ctx, [g], "nightly", yes=True)
        assert res and res[0].ok, res

        # update to t2 (component versions)
        assert ops.update(ctx, g, set_id="t2", yes=True).ok
        assert (root / "OptiScaler/new_in_t2.dll").exists()

        # pin: a direct metadata write, authorized only inside the fixture
        components.pin(ctx, g, ["optiscaler"])

        assert uninstall.uninstall(ctx, g, yes=True)
    assert snap(g.install_dir) == before


@native_only
def test_steam_game_installs_without_launch_options(nat):
    world, m, f, dep, ev = nat
    g = steam_game(world)
    cfg_before = {p: p.read_bytes() for p in world.steam_root.rglob("*.vdf")}
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert {p: p.read_bytes() for p in world.steam_root.rglob("*.vdf")} == cfg_before


@native_only
@pytest.mark.parametrize("fields,reason", [
    ({"StateFlags": "1030"}, "launcher-updating"),  # update required + running
    ({"StateFlags": "4", "BytesToDownload": "100", "BytesDownloaded": "10"}, "launcher-updating"),
    ({"StateFlags": "4", "BytesToDownload": "100"}, "launcher-updating"),  # incomplete counter pair
    ({"StateFlags": str(4 | (1 << 30))}, "launcher-updating"),  # unknown flag bit
    ({"StateFlags": "68"}, "game-running"),  # fully installed + app running
])
def test_steam_app_state_must_be_stable(nat, fields, reason):
    world, m, f, dep, ev = nat
    g = steam_game(world)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        set_app_state(world, g.appid, **fields)
        before = snap(g.install_dir)
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert reason in blocks_of(e)
    assert snap(g.install_dir) == before


@native_only
def test_standalone_game_needs_no_steam(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    dep.steam_installs.clear()
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok


# ------------------------------------------------------------------ evidence blocks (native)

def _prepared(nat_tuple, tmp_path, **kw):
    world, m, f, dep, ev = nat_tuple
    g = standalone(tmp_path, **kw)
    ctx = native_ctx(world, f, dep, [g])
    return world, dep, ev, g, ctx


@native_only
@pytest.mark.parametrize("make", [
    lambda g: ProcessSnapshot([ProcessInfo(10, "Game.exe", image_path=str(g.exe))]),
    lambda g: ProcessSnapshot([], complete=False, error="enumeration failed"),
    lambda g: ProcessSnapshot([ProcessInfo(11, "Game.exe", image_path=None, status="access_denied")]),
])
def test_running_or_unknown_game_blocks_every_write(nat, tmp_path, make):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        before, reg_before = snap(g.install_dir), snap(world.paths.data_dir)
        ev.snapshot = make(g)
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert blocks_of(e) == {"game-running"}
    assert snap(g.install_dir) == before and snap(world.paths.data_dir) == reg_before


@native_only
def test_running_store_launcher_blocks_non_steam_game(nat, tmp_path):
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    g.source = Source.EPIC
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        ev.snapshot = ProcessSnapshot([ProcessInfo(5, "EpicGamesLauncher.exe", image_path=r"C:\x\Epic.exe")])
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
        assert blocks_of(e) == {"launcher-updating"}
        ev.snapshot = ProcessSnapshot([])
        assert ops.run_plan(ctx, apply.build(ctx, g, apply.Request()).plan, yes=True)


@native_only
def test_anticheat_is_blocked_even_with_the_override(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path, files={**TIER_FILES["native"],
                                                             "EasyAntiCheat/EasyAntiCheat_x64.dll": b"eac"})
    before = snap(g.install_dir)
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request(allow_anticheat=True))
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert "anti-cheat" in blocks_of(e)
    assert snap(g.install_dir) == before


@native_only
@pytest.mark.parametrize("exe,knowns", [
    (GAME_EXE, ("kernel32.dll", "dxgi.dll")),  # KnownDLL: always from System32
    (make_pe(imports=("dxgi.dll",), bits=32), ("kernel32.dll",)),  # 32-bit game, 64-bit proxy
    (b"MZ not a pe", ("kernel32.dll",)),  # unreadable executable evidence
])
def test_proxy_load_evidence_is_rechecked_before_mutation(nat, tmp_path, exe, knowns):
    """The preview saw a loadable proxy; the evidence at execution time decides."""
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        dep.known_dlls = known(*knowns)
        g.exe.write_bytes(exe)
        before = snap(g.install_dir)
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert "proxy-load" in blocks_of(e)
    assert snap(g.install_dir) == before


@native_only
def test_openfg_is_blocked_at_the_native_gate(nat, tmp_path):
    """A separate OpenFG runtime is a conflict, not missing loader evidence."""
    world, dep, ev, g, ctx = _prepared(
        nat, tmp_path, files={**TIER_FILES["native"], "OpenFgRuntime.dll": b"MZ OpenFG runtime"})
    before = snap(g.install_dir)
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert "openfg-conflict" in blocks_of(e)
    assert snap(g.install_dir) == before


@native_only
def test_a_missing_direct_import_does_not_refuse_the_write_gate(nat, tmp_path):
    """Absence of a direct import is a warning: the name can still load dynamically or as a
    dependency of another module, so the gate proceeds instead of refusing after a download."""
    world, m, f, dep, ev = nat
    g = standalone(tmp_path)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        g.exe.write_bytes(make_pe(imports=("kernel32.dll",)))  # valid game exe, no direct import
        assert ops.run_plan(ctx, prep.plan, yes=True)
    assert (g.install_dir / "dxgi.dll").is_file()
    assert GameState.load(g.exe.parent) is not None


@native_only
def test_foreign_proxy_planted_after_preview_is_preserved(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        (g.install_dir / "dxgi.dll").write_bytes(RESHADE_DLL)
        before = snap(g.install_dir)
        with pytest.raises((GameWritesBlocked, StalePlanError)):
            ops.run_plan(ctx, prep.plan, yes=True)
    assert snap(g.install_dir) == before
    assert (g.install_dir / "dxgi.dll").read_bytes() == RESHADE_DLL


@native_only
def test_user_ini_edit_after_preview_makes_the_plan_stale(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        prep = apply.build(ctx, g, apply.Request(mode="repair", reset_ini=True))
        ip = g.install_dir / "OptiScaler.ini"
        ip.write_bytes(ip.read_bytes() + b"; user edit\r\n")
        before = snap(g.install_dir)
        assert prep.plan.ops
        with pytest.raises(StalePlanError):
            ops.run_plan(ctx, prep.plan, yes=True)
    assert snap(g.install_dir) == before


@native_only
def test_hard_linked_target_is_refused(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    user_ini = g.install_dir / "OptiScaler.ini"
    user_ini.write_bytes(b"[FrameGen]\r\nFGInput=auto\r\n")
    os.link(user_ini, tmp_path / "elsewhere.ini")
    before = snap(g.install_dir)
    with dep.activated():
        try:
            prep = apply.build(ctx, g, apply.Request())
        except OpError as x:
            pytest.fail(f"refused before the gate: {x}")
        with pytest.raises(GameWritesBlocked) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert any("hard link" in b.detail for b in e.value.blocks)
    assert snap(g.install_dir) == before


@native_only
def test_junction_alias_is_refused(nat, tmp_path):
    import _winapi

    world, m, f, dep, ev = nat
    real = standalone(tmp_path, name="Real")
    alias = tmp_path / "games" / "Alias"
    _winapi.CreateJunction(str(real.install_dir), str(alias))
    g = Game(key=f"root:{alias}", title="Alias", source=Source.ROOT, install_dir=alias, exe=alias / "Game.exe")
    before = snap(real.install_dir)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated(), pytest.raises(GameWritesBlocked) as e:
        ops.install(ctx, g, apply.Request(), yes=True)
    assert blocks_of(e) & {"reparse-point"}
    assert snap(real.install_dir) == before


@native_only
def test_targets_outside_the_fixture_are_refused(nat, tmp_path, world):
    w, m, f, dep, ev = nat
    inner = NativeTestDeployment.mark_fixture(tmp_path / "games")
    narrow = NativeTestDeployment([inner], process_source=ev.source(), known_dlls=known("kernel32.dll"))
    g = standalone(tmp_path)
    before = snap(g.install_dir)
    ctx = native_ctx(w, f, narrow, [g])
    with narrow.activated(), pytest.raises(GameWritesBlocked) as e:
        ops.install(ctx, g, apply.Request(), yes=True)
    assert "fixture-scope" in blocks_of(e)  # the registry lives in the profile, outside it
    assert snap(g.install_dir) == before


@native_only
def test_paths_at_max_path_are_refused(nat, tmp_path):
    world, m, f, dep, ev = nat
    deep = "d" * max(1, 250 - len(str(tmp_path / "games")) - 20)
    g = standalone(tmp_path, name=deep)
    before = snap(g.install_dir)
    ctx = native_ctx(world, f, dep, [g])
    with dep.activated(), pytest.raises(GameWritesBlocked) as e:
        ops.install(ctx, g, apply.Request(), yes=True)
    assert "path-too-long" in blocks_of(e)
    assert snap(g.install_dir) == before


# ------------------------------------------------------------------ transaction integrity (native)

@native_only
def test_postcopy_verification_failure_rolls_back_exactly(nat, tmp_path, monkeypatch):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    (g.install_dir / "OptiScaler.ini").write_bytes(b"[FrameGen]\r\nFGInput=auto\r\n")
    before, reg_before = snap(g.install_dir), snap(world.paths.data_dir)
    import shutil as real_shutil
    from xemfg.core import plan as plan_mod

    real_copy2 = real_shutil.copy2
    calls = {"n": 0}

    def corrupting_copy2(src, dst, *a, **k):
        out = real_copy2(src, dst, *a, **k)
        calls["n"] += 1
        if calls["n"] == 4 and Path(dst).name.endswith(".dll"):
            Path(dst).write_bytes(b"torn")
        return out

    with dep.activated():
        prep = apply.build(ctx, g, apply.Request())
        monkeypatch.setattr(plan_mod.shutil, "copy2", corrupting_copy2)
        with pytest.raises(PlanError):
            ops.run_plan(ctx, prep.plan, yes=True)
    assert snap(g.install_dir) == before
    assert snap(world.paths.data_dir) == reg_before


@native_only
def test_tampered_journal_is_not_restored_and_is_kept(nat, tmp_path, monkeypatch):
    from xemfg.core.plan import RollbackError
    from xemfg.core.windows import deploy

    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    ini_path = g.install_dir / "OptiScaler.ini"
    ini_path.write_bytes(b"[FrameGen]\r\nFGInput=auto\r\n")
    original = ini_path.read_bytes()
    real_after = deploy.NativePlanGate.after_op

    def tamper_then_fail(self, o):
        real_after(self, o)
        if o.dest == ini_path:
            hits = [j for j in g.install_dir.joinpath(".xemfg").rglob("*")
                    if j.is_file() and "xemfg-txn-" in str(j) and j.read_bytes() == original]
            assert hits, "the INI was journaled before it was replaced"
            for j in hits:
                j.write_bytes(b"tampered")
            raise PlanError("injected failure")

    with dep.activated():
        g.install_dir.joinpath(".xemfg").mkdir()
        prep = apply.build(ctx, g, apply.Request())
        assert any(o.dest == ini_path for o in prep.plan.ops)
        monkeypatch.setattr(deploy.NativePlanGate, "after_op", tamper_then_fail)
        with pytest.raises(RollbackError) as e:
            ops.run_plan(ctx, prep.plan, yes=True)
    assert e.value.journal.exists()  # kept for manual recovery
    assert ini_path.read_bytes() != b"tampered"  # altered journal bytes were never restored


# ------------------------------------------------------------------ cross-host state (native)

@native_only
def test_state_from_a_proton_host_is_never_changed_natively(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        st = GameState.load(g.install_dir)
        st.launch.target, st.launch.dll, st.launch.written = "steam", "dxgi", "WINEDLLOVERRIDES=dxgi=n,b %command%"
        st.save(g.install_dir)
        before = snap(g.install_dir)
        with pytest.raises(GameWritesBlocked) as e:
            ops.repair(ctx, g, reset_ini=True, yes=True)
        assert "cross-host" in blocks_of(e)
        with pytest.raises(OpError):
            uninstall.uninstall(ctx, g, yes=True)
        with pytest.raises(GameWritesBlocked):
            fsr4swap.swap(ctx, [g], "nightly", yes=True)
    assert snap(g.install_dir) == before


# ------------------------------------------------------------------ gc stays in xemfg's profile

@native_only
def test_gc_never_touches_game_folders_natively(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        stray = g.install_dir / ".xemfg" / "backups" / "old" / "x.dll"
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"x")
        res = gc_ops.build_gc(ctx)
        assert all(not str(o.dest).startswith(str(g.install_dir)) for o in res.plan.ops)
    assert stray.exists()


# ------------------------------------------------------------------ clean repair and adopt (native)

@native_only
def test_clean_repair_runs_both_gated_phases(nat, tmp_path):
    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        before = snap(g.install_dir)
        assert ops.repair(ctx, g, clean=True, yes=True).ok
        after = {k: v for k, v in snap(g.install_dir).items() if not k.startswith(".xemfg")}
        assert after == {k: v for k, v in before.items() if not k.startswith(".xemfg")}


@native_only
def test_clean_repair_reinstall_refusal_restores_the_uninstall(nat, tmp_path, monkeypatch):
    from xemfg.core.windows import deploy

    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        before = snap(g.install_dir)
        real = deploy.NativePlanGate.before_mutation

        def refuse_reinstall(self, staged, journal_root):
            if self.kind == "install":
                ev.snapshot = ProcessSnapshot([ProcessInfo(9, "Game.exe", image_path=str(g.exe))])
            return real(self, staged, journal_root)

        monkeypatch.setattr(deploy.NativePlanGate, "before_mutation", refuse_reinstall)
        with pytest.raises(GameWritesBlocked):
            ops.repair(ctx, g, clean=True, yes=True)
    assert snap(g.install_dir) == before


@native_only
def test_adopt_declares_and_gates_its_metadata_writes(nat, tmp_path):
    import shutil

    from xemfg.core.ops import adopt

    world, dep, ev, g, ctx = _prepared(nat, tmp_path)
    with dep.activated():
        assert ops.install(ctx, g, apply.Request(), yes=True).ok
        shutil.rmtree(g.install_dir / ".xemfg")
        ctx._compat.clear()
        try:
            plan = adopt.build_adopt(ctx, g)
        except OpError as e:
            pytest.skip(f"fixture install is not adoptable: {e}")
        assert plan.native_gate is not None and len(plan.after_targets) == 2
        ev.snapshot = ProcessSnapshot([], complete=False)
        with pytest.raises(GameWritesBlocked):
            ops.run_plan(ctx, plan, yes=True)
        assert not GameState.path(g.install_dir).exists()
        ev.snapshot = ProcessSnapshot([])
        assert ops.run_plan(ctx, adopt.build_adopt(ctx, g), yes=True)
        st = GameState.load(g.install_dir)
        assert st.adopted and st.launch.target is None
