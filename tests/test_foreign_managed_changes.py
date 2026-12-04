"""Reapply must refuse to overwrite managed files another program changed."""
import pytest

from xemfg.core import fsutil
from xemfg.core.context import ScriptedUI
from xemfg.core.ops import apply, install as ops
from xemfg.core.ops.common import ConflictError
from xemfg.core.state import GameState

from fakes import TIER_FILES
from fakeset import make_ctx, official_bytes, setup_sets


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def installed(world, tmp_path):
    m, f = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    game = ctx.resolve("Game")
    assert ops.install(ctx, game, apply.Request(), yes=True).ok
    return world, m, f, ctx, game, root


def use_set(world, ctx, m, set_id):
    m.current = set_id
    m.set_latest_from(set_id)
    m.save(world.paths.manifest_file)
    ctx.reload_manifest()


def test_changed_plugin_is_refused_even_when_equal_to_the_new_source(installed):
    world, m, f, ctx, game, root = installed
    plugin = root / "OptiScaler/plugins/MFGUnlocker.asi"
    desired = m.get("t2").raw["mfgu_dll"]
    plugin.write_bytes(desired)  # same bytes the update wants, but not the recorded install
    before = snapshot(root)
    use_set(world, ctx, m, "t2")

    with pytest.raises(ConflictError, match=r"MFGUnlocker\.asi changed since xemfg installed it"):
        ops.update(ctx, game, yes=True)

    assert snapshot(root) == before
    assert plugin.read_bytes() == desired
    assert GameState.load(root).set == "t1"


def test_changed_managed_proxy_is_refused_and_preserved(installed):
    world, m, f, ctx, game, root = installed
    proxy = root / "dxgi.dll"
    desired = m.get("t2").raw["opti"]
    proxy.write_bytes(desired)
    before = snapshot(root)
    use_set(world, ctx, m, "t2")

    with pytest.raises(ConflictError, match=r"dxgi\.dll changed since xemfg installed it"):
        ops.update(ctx, game, yes=True)

    assert snapshot(root) == before
    assert proxy.read_bytes() == desired


def test_changed_fsr4_slot_is_refused_even_when_it_is_the_requested_dll(installed):
    world, m, f, ctx, game, root = installed
    slot = root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"
    desired = official_bytes("4.1.1.9000", "dx12")
    slot.write_bytes(desired)
    before = snapshot(root)

    with pytest.raises(ConflictError, match=r"amd_fidelityfx_upscaler_dx12\.dll changed since xemfg"):
        ops.install(ctx, game, apply.Request(fsr4="official:4.1.1.9000", fsr4_explicit=True), yes=True)

    assert snapshot(root) == before
    assert slot.read_bytes() == desired


def test_unchanged_managed_files_still_update_and_repair(installed):
    world, m, f, ctx, game, root = installed
    plugin = root / "OptiScaler/plugins/MFGUnlocker.asi"
    proxy = root / "dxgi.dll"

    assert ops.repair(ctx, game, yes=True).ok
    assert fsutil.sha256_file(proxy) == m.get("t1").optiscaler.sha256
    assert plugin.read_bytes() == m.get("t1").raw["mfgu_dll"]

    use_set(world, ctx, m, "t2")
    assert ops.update(ctx, game, yes=True).ok
    assert fsutil.sha256_file(proxy) == m.get("t2").optiscaler.sha256
    assert plugin.read_bytes() == m.get("t2").raw["mfgu_dll"]
    state = GameState.load(root)
    assert state.set == "t2" and state.previous_sets == ["t1"]


def test_cancelled_install_writes_no_game_files_or_state(world, tmp_path):
    m, f = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    before = snapshot(root)
    ui = ScriptedUI(answer=False)
    ctx = make_ctx(world, f, ui=ui)

    result = ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=False)

    assert not result.ok
    assert ui.confirms
    assert snapshot(root) == before
    assert not (root / ".xemfg").exists()
