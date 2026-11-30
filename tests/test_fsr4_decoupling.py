"""FSR4 choices are decoupled from the selected physical GPU: AMD keeps official defaults, everything else
falls back to the bundled nightly (or a DLL already in the slot), and explicit choices are never guessed."""
import json

import pytest

from xemfg.core import fsr4choice as fc
from xemfg.core import gpu, ini
from xemfg.core.config import Config
from xemfg.core.context import ScriptedUI
from xemfg.core.ops import apply, fsr4swap, install as ops
from xemfg.core.ops.common import OpError
from xemfg.core.ops.fsr4status import report

from fakes import TIER_FILES
from fakeset import make_ctx, official_bytes, setup_sets

UP = "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"
AMD = 0x1002
NVIDIA = 0x10DE
INTEL = 0x8086


def slot(root):
    return (root / UP).read_bytes() if (root / UP).exists() else None


def state(root):
    return json.loads((root / ".xemfg/state.json").read_text())


def fsr_keys(root):
    i = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    return i.get("FSR", "Fsr4GpuSupport"), i.get("FSR", "Fsr4Model")


def game(world, tmp_path, name="Game", files=None):
    return world.faugus_game(name.lower(), name, tmp_path / name, files or TIER_FILES["native"])


def labels(options):
    return [str(o.choice) for o in options.options]


# ------------------------------------------------------------------ physical vendor, not an AMD profile

@pytest.mark.parametrize("vendor,device,driver,name", [
    (NVIDIA, 0x2684, "nvidia", "NVIDIA"),
    (INTEL, 0x56A0, "i915", "Intel"),
])
def test_non_amd_implicit_default_is_the_bundled_nightly(world, tmp_path, vendor, device, driver, name):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", vendor, device, None, driver=driver)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert slot(root) and state(root)["components"]["fsr4"]["kind"] == "nightly"
    assert fsr_keys(root) == ("auto", "auto")  # Fsr4GpuSupport/Fsr4Model auto
    assert state(root)["options"]["gpu_profile"] == ""
    assert ctx.config.gpu == ""  # nothing was persisted for an implicit default
    assert "FSR4 DLL: the DLL that comes with the OptiScaler nightly" in apply.build(
        ctx, g, apply.Request(), dry_run=True).plan.render()

    for choice in ("official", "cyboman:exact"):
        with pytest.raises(OpError, match=rf"{name} .* is not an AMD GPU"):
            ops.install(ctx, g, apply.Request(fsr4=choice, fsr4_explicit=True), yes=True)
    assert state(root)["components"]["fsr4"]["kind"] == "nightly"
    assert ops.install(ctx, g, apply.Request(fsr4="nightly", fsr4_explicit=True), yes=True).ok


def test_unsupported_amd_implicit_default_is_the_bundled_nightly(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x73BF, (10, 1, 10), driver="amdgpu")  # Navi 10: no FSR4
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert state(root)["components"]["fsr4"]["kind"] == "nightly"
    assert fsr_keys(root) == ("auto", "auto")
    for choice in ("official", "cyboman:exact"):
        with pytest.raises(OpError, match="no FSR4|not offered"):
            ops.install(ctx, g, apply.Request(fsr4=choice, fsr4_explicit=True), yes=True)


def test_explicit_choice_older_official_for_the_wrong_model_fails(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x73BF, (10, 3, 0))  # RX 6800: RDNA2 model
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    with pytest.raises(OpError, match="does not fit"):
        ops.install(ctx, g, apply.Request(fsr4="official:4.1.1.9000", fsr4_explicit=True), yes=True)
    assert slot(root) is None


# ------------------------------------------------------------------ a pre-existing slot DLL is preferred

def test_non_amd_implicit_default_keeps_a_pre_existing_dll(world, tmp_path):
    m, f = setup_sets(world)
    mine = b"MZ an upscaler DLL that was in OptiScaler's slot"
    root = game(world, tmp_path, files={**TIER_FILES["native"], UP: mine})
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    prep = apply.build(ctx, g, apply.Request(), dry_run=True)
    assert any("keeping the DLL already in OptiScaler's FSR4 slot" in n for n in prep.plan.notes)
    assert slot(root) == mine
    assert ctx.config.gpu == ""

    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert slot(root) == mine
    assert state(root)["components"]["fsr4"]["kind"] == "kept"
    assert fsr_keys(root) == ("auto", "auto")
    # an explicit official choice is still refused, not forced over the user's DLL
    with pytest.raises(OpError, match="not an AMD GPU"):
        ops.install(ctx, g, apply.Request(fsr4="official", fsr4_explicit=True), yes=True)
    assert slot(root) == mine


# ------------------------------------------------------------------ hybrid cards and a stale configured slot

def test_hybrid_selection_uses_the_configured_pci_slot(world, tmp_path):
    m, f = setup_sets(world)
    root_n = game(world, tmp_path, "Nvidia Game")
    root_a = game(world, tmp_path, "Amd Game")
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")  # 780M
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)

    ctx.config.gpu = "0000:03:00.0"  # the NVIDIA dGPU
    g = ctx.resolve("Nvidia Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert state(root_n)["components"]["fsr4"]["kind"] == "nightly"
    assert state(root_n)["gpu"]["slot"] == "0000:03:00.0"
    assert state(root_n)["options"]["gpu_profile"] == ""

    ctx.config.gpu = "0000:05:00.0"  # the AMD iGPU
    g = ctx.resolve("Amd Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert slot(root_a) == official_bytes("4.1.2.9000", "dx12")
    assert state(root_a)["gpu"]["slot"] == "0000:05:00.0"
    assert state(root_a)["options"]["gpu_profile"] == "rdna3-igpu"
    assert fsr_keys(root_a) == ("4", "3")  # Lite on the 780M, unchanged from before


def test_stale_configured_slot_stays_unresolved(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:09:00.0"  # recorded earlier, card is gone

    sel = ctx.gpu_selection()
    assert sel.gpu is None and sel.stale and not sel.needs_choice
    assert "not present any more" in sel.reason

    assert ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=True).ok
    assert state(root)["components"]["fsr4"]["kind"] == "nightly"
    assert ctx.config.gpu == "0000:09:00.0"  # not replaced by another card
    assert not any("Which GPU do your games run on?" in x for x in ctx.ui.messages)

    with pytest.raises(OpError, match="not present any more"):
        ops.install(ctx, ctx.resolve("Game"), apply.Request(fsr4="official", fsr4_explicit=True), yes=True)


# ------------------------------------------------------------------ operation-local GPU choice

def test_dry_run_and_cancellation_do_not_save_the_gpu_choice(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")

    ui = ScriptedUI(picks=[0])
    ctx = make_ctx(world, f, ui=ui)
    ops.install(ctx, ctx.resolve("Game"), apply.Request(), dry_run=True, yes=True)
    assert ctx.config.gpu == ""
    assert not any("Which GPU do your games run on?" in x for x in ui.messages[1:])

    ui = ScriptedUI(answer=False, picks=[0])
    ctx = make_ctx(world, f, ui=ui)
    assert not ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=False).ok
    assert ctx.config.gpu == ""
    assert not (root / ".xemfg/state.json").exists()


def test_cancelled_gpu_pick_aborts_and_writes_nothing(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f, ui=ScriptedUI(picks=[]))  # no GPU chosen
    with pytest.raises(OpError, match="GPUs: pick the one games run on"):
        ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=True)
    assert ctx.config.gpu == ""
    assert not (root / ".xemfg/state.json").exists()


def test_picker_prompt_can_select_a_non_amd_card_without_forcing_amd(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ui = ScriptedUI(picks=[1])  # the NVIDIA dGPU
    ctx = make_ctx(world, f, ui=ui)
    assert ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=True).ok
    assert state(root)["components"]["fsr4"]["kind"] == "nightly"
    assert state(root)["gpu"]["slot"] == "0000:03:00.0"
    assert state(root)["options"]["gpu_profile"] == ""
    assert ctx.config.gpu == "0000:03:00.0"  # persisted only after the plan ran
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 1


def test_preview_and_execution_share_one_gpu_prompt(world, tmp_path):
    m, f = setup_sets(world)
    roots = [game(world, tmp_path, x.upper()) for x in ("a", "b")]
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")

    seeded = make_ctx(world, f)
    seeded.config.gpu = "0000:05:00.0"  # in memory only: the config file stays empty
    for x in ("A", "B"):
        assert ops.install(seeded, seeded.resolve(x), apply.Request(), yes=True).ok
    assert not (world.paths.config_file).exists()

    # a dry run picks once and writes nothing
    ui = ScriptedUI(picks=[0])
    ctx = make_ctx(world, f, ui=ui)
    games = [ctx.resolve(x) for x in ("A", "B")]
    assert all(r.ok for r in fsr4swap.swap(ctx, games, "official", dry_run=True, yes=True))
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 1
    assert ctx.config.gpu == ""

    # cancelling after the preview also writes nothing
    ui = ScriptedUI(answer=False, picks=[0])
    ctx = make_ctx(world, f, ui=ui)
    games = [ctx.resolve(x) for x in ("A", "B")]
    assert all(not r.ok for r in fsr4swap.swap(ctx, games, "official", yes=False))
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 1
    assert ctx.config.gpu == ""

    # executing saves the operation-local pick, still after a single prompt
    ui = ScriptedUI(picks=[0])
    ctx = make_ctx(world, f, ui=ui)
    games = [ctx.resolve(x) for x in ("A", "B")]
    assert all(r.ok for r in fsr4swap.swap(ctx, games, "official", yes=False))
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 1
    assert ctx.config.gpu == "0000:05:00.0"
    assert Config.load(world.paths.config_file).gpu == "0000:05:00.0"
    assert all(slot(r) == official_bytes("4.1.2.9000", "dx12") for r in roots)

    # completion ends the operation: a later install must not reuse its in-memory pick
    root_c = game(world, tmp_path, "C Game")
    ctx.config.gpu = ""  # pretend this new operation starts with no recorded pick
    ui.picks.append(1)
    ctx.library(refresh=True)
    assert ops.install(ctx, ctx.resolve("C Game"), apply.Request(), yes=True).ok
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 2
    assert state(root_c)["gpu"]["slot"] == "0000:03:00.0"
    assert ctx.config.gpu == "0000:03:00.0"


# ------------------------------------------------------------------ recorded choices survive maintenance

def test_recorded_choice_survives_maintenance_on_another_gpu(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    ops.install(ctx, g, apply.Request(fsr4="official:4.1.1.9000", fsr4_explicit=True), yes=True)
    before = state(root)

    # the user now selects a different, non-AMD card: maintenance keeps the recorded FSR4 choice
    world.add_gpu(0, "0000:09:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:09:00.0"
    # re-running install is maintenance: the recorded choice and profile are kept, not re-guessed
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert state(root)["components"]["fsr4"]["choice"] == "official:4.1.1.9000"
    assert state(root)["options"]["gpu_profile"] == "rdna3"
    assert ops.repair(ctx, g, yes=True).ok
    after = state(root)
    assert slot(root) == official_bytes("4.1.1.9000", "dx12")
    assert after["components"]["fsr4"]["kind"] == "official"
    assert after["components"]["fsr4"]["choice"] == "official:4.1.1.9000"
    assert after["options"]["fsr4"] == before["options"]["fsr4"]
    assert after["options"]["gpu_profile"] == "rdna3"
    assert fsr_keys(root) == ("2", "1")  # still the recorded profile's keys
    assert after["gpu"]["profile"] != "rdna3"  # physical card is recorded separately from the override


# ------------------------------------------------------------------ overrides are not the physical vendor

def test_profile_override_is_separate_from_a_non_amd_card(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    ctx.config.gpu_override = "rdna3"  # explicit: treat this card as RDNA 3 for FSR4
    g = ctx.resolve("Game")
    sel = ctx.gpu_selection()
    assert sel.gpu.vendor == "NVIDIA" and sel.gpu.amd is False
    assert sel.gpu.profile.key == "rdna3"

    assert ops.install(ctx, g, apply.Request(fsr4="official", fsr4_explicit=True), yes=True).ok
    assert slot(root) == official_bytes("4.1.2.9000", "dx12")
    assert state(root)["options"]["gpu_profile"] == "rdna3"
    assert fsr_keys(root) == ("2", "1")


# ------------------------------------------------------------------ the picker always offers the nightly

def test_picker_offers_nightly_with_auto_keys(world, tmp_path):
    m, f = setup_sets(world)
    game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f)
    o = fsr4swap.options_for(ctx, ctx.resolve("Game"), for_install=True)
    night = next(x for x in o.options if x.choice.kind == "nightly")
    assert not night.default and o.options[0].default  # AMD official default is unchanged
    assert "Fsr4GpuSupport/Fsr4Model auto" in night.tradeoff
    assert fc.ini_keys(fc.Choice("nightly"), gpu.PROFILES["rdna3"]) == {
        "Fsr4GpuSupport": "auto", "Fsr4Model": "auto"}


def test_picker_on_non_amd_defaults_to_nightly(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    o = fsr4swap.options_for(ctx, ctx.resolve("Game"), for_install=True)
    assert labels(o) == ["nightly"]
    assert o.options[0].default
    assert any("no FSR4" in x for x in o.excluded)
    assert fc.ini_keys(fc.Choice("nightly"), None) == {"Fsr4GpuSupport": "auto", "Fsr4Model": "auto"}
    assert ctx.config.gpu == ""  # merely listing choices writes nothing


def test_status_reports_nightly_on_non_amd(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    ops.install(ctx, g, apply.Request(), yes=True)
    rep = report(ctx, g)
    assert rep.apis[0].verdict == "wrong-gpu"
    assert "no FSR4" in rep.apis[0].message
    assert rep.apis[0].runtime.source in ("none", "optiscaler")


def test_cli_list_and_set_on_non_amd(world, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from xemfg import cli
    from xemfg.core.context import Context

    m, f = setup_sets(world)
    game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    monkeypatch.setattr(Context, "default", staticmethod(lambda ui: make_ctx(world, f, ui=ui)))
    run = CliRunner().invoke

    assert run(cli.app, ["install", "Game", "--yes"]).exit_code == 0
    r = run(cli.app, ["fsr4", "list", "Game"])
    assert r.exit_code == 0, r.output
    assert "nightly" in r.output and "NVIDIA" in r.output and "Unavailable on this GPU" in r.output
    r = run(cli.app, ["fsr4", "set", "Game", "official", "--yes"])
    assert "not changed" in r.output and "not an AMD GPU" in r.output


# ------------------------------------------------------------------ operation scoping and request semantics

def test_gpu_pick_from_a_dry_run_does_not_leak_to_a_later_game(world, tmp_path):
    m, f = setup_sets(world)
    root_a = game(world, tmp_path, "A Game")
    root_b = game(world, tmp_path, "B Game")
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")

    ui = ScriptedUI(picks=[1, 0])
    ctx = make_ctx(world, f, ui=ui)
    ops.install(ctx, ctx.resolve("A Game"), apply.Request(), dry_run=True, yes=True)
    assert ctx.config.gpu == ""

    assert ops.install(ctx, ctx.resolve("B Game"), apply.Request(), yes=True).ok
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 2
    assert state(root_b)["gpu"]["slot"] == "0000:05:00.0"
    assert ctx.config.gpu == "0000:05:00.0"
    assert slot(root_a) is None


def test_gpu_pick_from_a_cancelled_plan_does_not_leak_to_a_later_game(world, tmp_path):
    m, f = setup_sets(world)
    root_a = game(world, tmp_path, "A Game")
    root_b = game(world, tmp_path, "B Game")
    world.add_gpu(0, "0000:05:00.0", AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")

    ui = ScriptedUI(answer=False, picks=[1])
    ctx = make_ctx(world, f, ui=ui)
    assert not ops.install(ctx, ctx.resolve("A Game"), apply.Request(), yes=False).ok
    assert ctx.config.gpu == ""

    ui.answer = True
    ui.picks.append(0)
    assert ops.install(ctx, ctx.resolve("B Game"), apply.Request(), yes=True).ok
    assert sum("Which GPU do your games run on?" in x for x in ui.messages) == 2
    assert state(root_b)["gpu"]["slot"] == "0000:05:00.0"
    assert ctx.config.gpu == "0000:05:00.0"
    assert not (root_a / ".xemfg/state.json").exists()


def test_explicit_fsr4_update_uses_the_current_gpu_and_rejects_incompatible(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(fsr4="official:4.1.1.9000", fsr4_explicit=True), yes=True).ok

    world.add_gpu(0, "0000:09:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:09:00.0"
    with pytest.raises(OpError, match="not an AMD GPU"):
        ops.update(ctx, g, yes=True, only=["fsr4"])
    assert state(root)["components"]["fsr4"]["choice"] == "official:4.1.1.9000"


def test_explicit_fsr4_rollback_uses_the_current_gpu_and_rejects_incompatible(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(fsr4="official:4.1.1.9000", fsr4_explicit=True), yes=True).ok
    assert fsr4swap.swap(ctx, [g], "official:4.1.2.9000", yes=True)[0].ok

    world.add_gpu(0, "0000:09:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:09:00.0"
    with pytest.raises(OpError, match="not an AMD GPU"):
        ops.rollback(ctx, g, component="fsr4", yes=True)
    assert state(root)["components"]["fsr4"]["choice"] == "official:4.1.2.9000"


def test_explicit_fsr4_update_uses_the_current_supported_profile(world, tmp_path):
    m, f = setup_sets(world)
    root = game(world, tmp_path)
    world.add_gpu(1, "0000:03:00.0", AMD, 0x744C, (12, 0, 1), driver="amdgpu")  # RX 9070: FP8
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(fsr4="official:4.1.0.9000", fsr4_explicit=True), yes=True).ok
    assert state(root)["options"]["gpu_profile"] == "rdna4" and fsr_keys(root) == ("auto", "0")

    world.add_gpu(0, "0000:05:00.0", AMD, 0x7480, (11, 0, 2), driver="amdgpu")  # RX 7600: INT8
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:05:00.0"
    assert ops.update(ctx, g, yes=True, only=["fsr4"]).ok
    assert state(root)["components"]["fsr4"]["choice"] == "official:4.1.2.9000"
    assert state(root)["options"]["gpu_profile"] == "rdna3"
    assert fsr_keys(root) == ("2", "1")
