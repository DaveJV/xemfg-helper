"""Actual production adapter on marked fixtures; no production enablement."""
from dataclasses import replace
import pytest

from xemfg.core.windows.beta import WindowsProductionAdapter
from xemfg.core.windows.processes import ProcessInfo, ProcessSnapshot
from xemfg.core.ops.apply import Request
from xemfg.core.host import GameWritesBlocked
from xemfg.core.state import GameState
from xemfg.core.models import Source
from xemfg.core.discovery.library import Library
from xemfg.gui.steamgriddb import SteamGridDBService, MemoryCredentialStore
from test_windows_native_deployment import nat, native_ctx, native_only, standalone, snap
from test_windows_gui_actions import ui_window, finish


def test_production_preview_is_pure_and_cannot_be_executed(nat, tmp_path):
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, None, [game])
    adapter = WindowsProductionAdapter(ctx, game=game)
    ctx.host.deployment = adapter
    before = snap(tmp_path)
    plan, review = adapter.prepare(game, Request(fsr4="nightly"))
    assert plan.staged and not review.production_locked
    assert snap(tmp_path) == before and fetcher.calls == []
    with pytest.raises(GameWritesBlocked):
        adapter.execute(plan)  # not activated
    with adapter.activated(), pytest.raises(Exception):
        adapter.execute(plan)  # a preview-only plan must be rebuilt
    assert snap(tmp_path) == before


def test_actual_adapter_gui_apply_restore(nat, tmp_path, ui_window, qtbot):
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    before = snap(game.install_dir)
    adapters = []
    def factory(ui):
        ctx = native_ctx(world, fetcher, None, [game])
        adapter = WindowsProductionAdapter(ctx, fixture_scope=fixture)
        adapters.append(adapter)
        ctx.host.deployment = adapter
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([game])
        ctx.steamgriddb = SteamGridDBService(world.paths.data_dir / "sgdb.json", world.paths.cache_dir / "art",
                                            credentials=MemoryCredentialStore())
        return ctx
    window, worker = ui_window(factory)
    prompts = []
    window.confirm_prompt = lambda text: prompts.append(text) or True
    window.config.apply.click()
    finish(qtbot, window)
    assert GameState.load(game.exe.parent) is not None, window.status_left.text()
    assert any("closed this game" in p for p in prompts)
    assert window.state.selected.optiscaler.installed
    window.config.restore.click()
    finish(qtbot, window)
    assert snap(game.install_dir) == before, window.status_left.text()
    assert adapters and adapters[0].authorized()


@native_only
def test_production_adapter_gui_preview_cancel_apply_restore(nat, tmp_path, ui_window, qtbot):
    from xemfg.core import ini
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    root = game.install_dir
    (root / "OptiScaler").mkdir()
    (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").write_bytes(b"user FSR4 DLL")
    (root / "OptiScaler.ini").write_text("[Mine]\nTweak=5\n", encoding="utf-8")
    before = snap(root)
    adapters = []

    def factory(ui):
        ctx = native_ctx(world, fetcher, None, [game])
        adapter = WindowsProductionAdapter(ctx, game=game)
        adapters.append(adapter)
        ctx.host.deployment = adapter
        ctx.ui = ui
        ctx.library = lambda **kwargs: Library([game])
        ctx.steamgriddb = SteamGridDBService(world.paths.data_dir / "sgdb.json", world.paths.cache_dir / "art",
                                            credentials=MemoryCredentialStore())
        return ctx

    window, worker = ui_window(factory)
    prompts = []
    window.confirm_prompt = lambda text: prompts.append(text) or False
    window.table.select_key(game.key)
    window.state.select(game.key)
    window._refresh_selected()
    window.config.advanced_toggle.setChecked(True)
    assert window.config.fsr4.count() > 0
    values = [str(window.config.fsr4.itemData(i)) for i in range(window.config.fsr4.count())]
    desired = "official:4.1.1.9000" if "official:4.1.1.9000" in values else "official"
    window.state.set_draft(game.key, "fsr4", desired)
    window._refresh_selected()
    chosen = desired
    assert window.config.apply.isEnabled(), window.status_left.text()
    window.config.apply.click()
    finish(qtbot, window)
    assert snap(root) == before and GameState.load(root) is None
    assert any("Apply configuration" in p for p in prompts), window.status_left.text()

    window.confirm_prompt = lambda text: prompts.append(text) or True
    window.config.apply.click()
    finish(qtbot, window)
    state = GameState.load(root)
    assert state is not None, window.status_left.text()
    assert state.components["fsr4"]["choice"] == chosen
    assert state.ini.backup and (root / state.ini.backup).read_bytes() == before["OptiScaler.ini"]
    original = state.files["OptiScaler/amd_fidelityfx_upscaler_dx12.dll"]
    assert original.action == "replaced" and original.backup
    assert (root / original.backup).read_bytes() == before[r"OptiScaler\amd_fidelityfx_upscaler_dx12.dll"]
    assert ini.Ini(ini.read_text(root / "OptiScaler.ini")).get("Mine", "Tweak") == "5"
    assert window.state.selected.optiscaler.installed
    assert adapters and not adapters[0].test_only

    window.config.restore.click()
    finish(qtbot, window)
    assert GameState.load(root) is None
    after = snap(root)
    assert after[r"OptiScaler\amd_fidelityfx_upscaler_dx12.dll"] == \
        before[r"OptiScaler\amd_fidelityfx_upscaler_dx12.dll"]
    assert "dxgi.dll" not in after
    assert ini.Ini(ini.read_text(root / "OptiScaler.ini")).get("Mine", "Tweak") == "5"
    assert "Restore original files" in prompts[-1]


@native_only
def test_frozen_build_allows_production_activation_but_not_fixtures(nat, tmp_path, monkeypatch):
    from xemfg.core import host as host_mod
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, None, [game])
    adapter = WindowsProductionAdapter(ctx, game=game)
    monkeypatch.setattr(host_mod.sys, "frozen", True, raising=False)
    with adapter.activated():
        assert host_mod.active_native_deployment() is adapter
    with fixture.activated():
        assert host_mod.active_native_deployment() is None


@pytest.mark.parametrize("source", [Source.EPIC, Source.GOG])
def test_uncertain_updater_refuses_only_its_game_class(nat, tmp_path, source):
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, None, [game])
    adapter = WindowsProductionAdapter(ctx, fixture_scope=fixture)
    assert not adapter.assess(game).blockers
    game.source = source
    assert any("updater" in b.lower() for b in adapter.assess(game).blockers)
    game.source = Source.ROOT
    ev.snapshot = ProcessSnapshot([ProcessInfo(24, "EpicGamesLauncher.exe", r"C:\Launcher\EpicGamesLauncher.exe")], complete=True)
    assert not adapter.assess(game).blockers  # unrelated launcher does not block standalone


def test_actual_adapter_rechecks_closed_launcher_and_game(nat, tmp_path):
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, None, [game])
    adapter = WindowsProductionAdapter(ctx, fixture_scope=fixture)
    ctx.host.deployment = adapter
    before = snap(game.install_dir)
    with adapter.activated():
        plan, review = adapter.prepare(game, Request(fsr4="nightly"), preview=False)
        assert not review.blockers
        ev.snapshot = ProcessSnapshot([ProcessInfo(25, "Game.exe", str(game.exe))], complete=True)
        with pytest.raises(GameWritesBlocked):
            adapter.execute(plan)
    assert snap(game.install_dir) == before


def test_meaningful_real_readonly_discovery(nat, tmp_path, monkeypatch):
    from xemfg.core.context import Context
    from xemfg.core.platform import LauncherLocations
    from xemfg.core.host import WindowsHost
    from xemfg.core.windows import steam_locate
    from xemfg.gui.bridge import ReadOnlyContext
    from xemfg.gui.smoke import InspectionUI
    monkeypatch.setattr(steam_locate, "locate_steam", lambda **kw: None)
    world, m, fetcher, fixture, ev = nat
    game = standalone(tmp_path, name="ReadOnlyDiscoveryFixture")
    ctx = Context(world.paths, LauncherLocations(), InspectionUI(), lambda: fetcher, host=WindowsHost())
    ctx.config.roots = [str(game.install_dir)]  # session-only; no config save
    ctx.steamgriddb = SteamGridDBService(world.paths.data_dir / "sgdb.json", world.paths.cache_dir / "art",
                                        credentials=MemoryCredentialStore())
    before = snap(tmp_path)
    report = ReadOnlyContext(lambda ui: ctx, ctx.ui).scan(lambda: None)
    assert len(report.snapshot.games) == 1
    assert report.snapshot.games[0].write_enabled
    found = ctx.library(refresh=False, snapshot=False).games[0]
    adapter = WindowsProductionAdapter(ctx, game=found)
    plan, review = adapter.prepare(found, Request(fsr4="nightly"))
    assert not review.production_locked and plan.staged
    assert snap(tmp_path) == before and fetcher.calls == []
    print("REAL READ-ONLY DISCOVERY: 1 fixture game; live process/registry/GPU readers; "
          f"process={review.readiness.process.state.value}; launcher={review.readiness.launcher.state.value}; "
          "no downloads or writes; production preview ready")
