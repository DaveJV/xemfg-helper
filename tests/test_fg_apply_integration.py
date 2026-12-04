"""End-to-end install/maintenance integration for GPU-aware FG input and scoped spoof ownership."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from xemfg.core import ini, manifest as manifest_mod
from xemfg.core.models import Tier
from xemfg.core.ops import apply, install as ops, uninstall
from xemfg.core.ops.adopt import build_adopt
from xemfg.core.ops.common import OpError
from xemfg.core.ops import fsr4swap
from xemfg.core.ops.run import run_plan
from xemfg.core.state import GameState

from fakepe import make_dll
from fakes import TIER_FILES
from fakeset import STOCK_INI, make_ctx, setup_sets

AMD = 0x1002
NVIDIA = 0x10DE

DLSSG_FILES = {
    "nvngx_dlssg.dll": make_dll("310.2.0.0", b"dlssg"),
    "sl.interposer.dll": make_dll("2.4.0.0", b"sl"),
    "sl.common.dll": make_dll("2.4.0.0", b"common"),
    "sl.dlss_g.dll": make_dll("2.4.0.0", b"plugin"),
}


@pytest.fixture
def env(world):
    m, f = setup_sets(world)
    return world, m, f


@pytest.fixture
def verified(env, monkeypatch):
    """Use this test manifest as the trusted bundled pairing for the digest comparison."""
    _, m, _ = env
    monkeypatch.setattr(manifest_mod, "bundled_text", lambda: m.dumps())
    return m


def add_gpu(world, vendor=AMD, gc=(11, 0, 2), driver="amdgpu"):
    world.add_gpu(1, "0000:03:00.0", vendor, 0x7480 if vendor == AMD else 0x2684,
                  gc if vendor == AMD else None, driver=driver)


def game(world, tmp_path, files=None, name="Game"):
    return world.faugus_game(name.lower(), name, tmp_path / name, files or DLSSG_FILES)


def ini_at(root: Path) -> ini.Ini:
    return ini.Ini(ini.read_text(root / "OptiScaler.ini"))


def test_verified_amd_dlssg_single_install_is_automatic(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    root = game(world, tmp_path)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    prep = apply.build(ctx, g, apply.Request())
    assert prep.opts.fg_input == "DLSSG"
    assert any("FG input: DLSSG" in n for n in prep.plan.notes)
    assert ctx.compat(g).tier == Tier.DLSSG_ONLY  # native batch promotion stays deferred
    assert g not in ops.compatible_games(ctx)

    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    i = ini_at(root)
    assert i.get("FrameGen", "FGInput") == "DLSSG"
    assert i.get("Spoofing", "Dxgi") == "false"
    assert i.get("Spoofing", "StreamlineSpoofing") == "true"
    assert i.get("Spoofing", "SpoofHAGS") in (None, "auto")
    st = GameState.load(root)
    assert st.options["fg_input"] == "DLSSG"
    assert st.ini.keys["FrameGen"]["FGInput"] == "DLSSG"
    owned = {(r["section"], r["key"]): r for r in st.ini.spoof_ownership}
    assert set(owned) == {("Spoofing", "Dxgi"), ("Spoofing", "StreamlineSpoofing")}
    assert owned[("Spoofing", "Dxgi")]["original"] == "auto"
    assert owned[("Spoofing", "Dxgi")]["last_write"] == "false"
    assert owned[("Spoofing", "StreamlineSpoofing")]["original"] is None


def test_verified_nvidia_dlssg_only_sets_dxgi(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, NVIDIA, driver="nvidia")
    root = game(world, tmp_path)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    i = ini_at(root)
    assert i.get("FrameGen", "FGInput") == "DLSSG"
    assert i.get("Spoofing", "Dxgi") == "false"
    assert i.get("Spoofing", "StreamlineSpoofing") in (None, "auto")
    assert i.get("Spoofing", "SpoofHAGS") in (None, "auto")


def test_unverified_pairing_needs_an_explicit_manual_dlssg_and_adds_no_spoof_keys(env, tmp_path):
    world, m, f = env  # no bundled_text patch: t1 is not a verified bundled pairing
    add_gpu(world, AMD)
    root = game(world, tmp_path)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")

    with pytest.raises(OpError, match="DLSS FG only"):
        apply.build(ctx, g, apply.Request())
    prep = apply.build(ctx, g, apply.Request(fg_input="DLSSG"))
    assert prep.opts.fg_input == "DLSSG"
    assert any("manual" in w.lower() or "not verified" in w.lower() for w in prep.plan.warnings)
    assert ops.install(ctx, g, apply.Request(fg_input="DLSSG"), yes=True).ok
    i = ini_at(root)
    assert i.get("FrameGen", "FGInput") == "DLSSG"
    assert i.get("Spoofing", "Dxgi") == "false"  # the fresh-install AMD default, not a DLSSG proposal
    assert i.get("Spoofing", "StreamlineSpoofing") in (None, "auto")


def test_live_input_precedence_and_unknown_preservation(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"

    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Upscaler"))
    assert ops.repair(ctx, g, yes=True).ok
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Upscaler"
    st = GameState.load(root)
    assert st.options["fg_input"] == "Upscaler"
    assert st.ini.keys["FrameGen"]["FGInput"] == "Upscaler"

    # Recognized casing is canonicalised for decisions but never rewritten on disk.
    ini.write_text(path, ini.read_text(path).replace("FGInput=Upscaler", "FGInput=upscaler"))
    assert ops.repair(ctx, g, yes=True).ok
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "upscaler"

    ini.write_text(path, ini.read_text(path).replace("FGInput=upscaler", "FGInput=Custom"))
    assert ops.repair(ctx, g, yes=True).ok
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Custom"
    st = GameState.load(root)
    assert st.options["fg_input"] == "Upscaler"  # unknown never becomes a recorded recommendation
    assert st.ini.keys.get("FrameGen", {}).get("FGInput") in (None, "Upscaler")

    with pytest.raises(OpError, match="not supported"):
        ops.repair(ctx, g, reset_ini=True, yes=True)
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Custom"


def test_clean_repair_blocks_unknown_live_token_before_uninstall(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Custom"))
    state_before = (root / ".xemfg/state.json").read_bytes()

    with pytest.raises(OpError, match="not supported"):
        ops.repair(ctx, g, clean=True, yes=True)
    assert (root / ".xemfg/state.json").read_bytes() == state_before
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Custom"
    assert (root / "dxgi.dll").exists()


def test_clean_repair_with_explicit_input_unblocks_unknown_live(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Custom"))

    assert ops.repair(ctx, g, clean=True, yes=True, fg_input="Upscaler").ok
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Upscaler"
    assert GameState.load(root).options["fg_input"] == "Upscaler"


def test_explicit_supported_input_unblocks_reset(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Custom"))

    prep = apply.build(ctx, g, apply.Request(mode="repair", reset_ini=True, fg_input="Upscaler"))
    assert prep.opts.fg_input == "Upscaler"
    prep.plan.execute()
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Upscaler"
    assert GameState.load(root).options["fg_input"] == "Upscaler"


def test_integration_does_not_bypass_trusted_pairing_digests(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    game(world, tmp_path)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    versions = ctx.manifest.versions_of(ctx.manifest.current)
    ctx.manifest.components["optiscaler"][versions["optiscaler"]].sha256 = "a" * 64
    with pytest.raises(OpError, match="DLSS FG only"):
        apply.build(ctx, g, apply.Request())


def test_missing_fginput_is_repaired_from_the_recorded_choice(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    i = ini.Ini(ini.read_text(path))
    i.remove("FrameGen", "FGInput")
    ini.write_text(path, i.text())

    assert ops.repair(ctx, g, yes=True).ok
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "FSRFG"


def test_fsr4_swap_preserves_unknown_live_and_spoof_ownership(env, tmp_path, verified):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(fsr4="cyboman:exact-l"), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Custom"))
    before_owned = GameState.load(root).ini.spoof_ownership

    prep = fsr4swap.build_swap(ctx, g, "nightly")
    prep.plan.execute()
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Custom"
    st = GameState.load(root)
    assert st.options["fg_input"] == "FSRFG"
    assert st.ini.keys["FrameGen"]["FGInput"] == "FSRFG"
    assert st.ini.spoof_ownership == before_owned


def test_route_exit_restores_scoped_spoof_keys(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    # Existing INI so the install does not create the file and uninstall can restore it.
    files = {**DLSSG_FILES, "OptiScaler.ini": STOCK_INI.encode()}
    root = game(world, tmp_path, files)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    assert ini.Ini(ini.read_text(path)).get("Spoofing", "StreamlineSpoofing") == "true"

    # The game is now kept on the Upscaler input: the DLSSG route and its scoped keys are obsolete.
    i = ini.Ini(ini.read_text(path))
    i.set("FrameGen", "FGInput", "Upscaler")
    ini.write_text(path, i.text())
    assert ops.repair(ctx, g, yes=True).ok
    i = ini.Ini(ini.read_text(path))
    assert i.get("FrameGen", "FGInput") == "Upscaler"
    assert i.get("Spoofing", "Dxgi") == "auto"
    assert i.get("Spoofing", "StreamlineSpoofing") is None
    assert GameState.load(root).ini.spoof_ownership == []


def test_user_spoof_edit_releases_ownership_on_route_exit(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    files = {**DLSSG_FILES, "OptiScaler.ini": STOCK_INI.encode()}
    root = game(world, tmp_path, files)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    i = ini.Ini(ini.read_text(path))
    i.set("Spoofing", "Dxgi", "true")
    i.set("FrameGen", "FGInput", "Upscaler")
    ini.write_text(path, i.text())

    prep = apply.build(ctx, g, apply.Request(mode="repair"))
    assert any("ownership released" in w for w in prep.plan.warnings)
    prep.plan.execute()
    i = ini.Ini(ini.read_text(path))
    assert i.get("Spoofing", "Dxgi") == "true"  # the user's edit is preserved
    assert i.get("Spoofing", "StreamlineSpoofing") is None
    assert GameState.load(root).ini.spoof_ownership == []


def test_uninstall_restores_scoped_spoof_keys(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    files = {**DLSSG_FILES, "OptiScaler.ini": STOCK_INI.encode()}
    root = game(world, tmp_path, files)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    assert "StreamlineSpoofing=true" in ini.read_text(path)
    assert uninstall.uninstall(ctx, g, yes=True)
    assert ini.read_text(path) == STOCK_INI


def test_batch_uses_one_gpu_choice_and_keeps_dlssg_decisions(env, tmp_path, verified):
    world, m, f = env
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2))
    world.add_gpu(2, "0000:05:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    a = game(world, tmp_path, name="Alpha")
    b = game(world, tmp_path, name="Beta")
    ctx = make_ctx(world, f)
    ui = ctx.ui
    ui.picks = [0]  # AMD for the whole operation
    results = ops.install_batch(ctx, [ctx.resolve("Alpha"), ctx.resolve("Beta")], apply.Request(), yes=True)
    assert all(r.ok for r in results)
    assert sum(1 for m in ui.messages if m.startswith("pick:")) == 1
    for root in (a, b):
        i = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
        assert i.get("FrameGen", "FGInput") == "DLSSG"
        assert i.get("Spoofing", "StreamlineSpoofing") == "true"


def test_fsr_upscaler_games_do_not_prompt_for_an_ambiguous_gpu(env, tmp_path):
    world, m, f = env
    world.add_gpu(1, "0000:03:00.0", AMD, 0x7480, (11, 0, 2))
    world.add_gpu(2, "0000:05:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    # The FSR4 choice is independent; nightly needs no GPU profile, so FG should not prompt either.
    assert ops.install(ctx, ctx.resolve("Native"),
                       apply.Request(fsr4="nightly", fsr4_explicit=True), yes=True).ok
    assert not any(x.startswith("pick:") for x in ctx.ui.messages)


def test_stale_gpu_slot_never_guesses_dlssg(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    game(world, tmp_path)
    ctx = make_ctx(world, f)
    ctx.config.gpu = "0000:99:00.0"  # configured but gone
    g = ctx.resolve("Game")
    with pytest.raises(OpError, match="DLSS FG only"):
        apply.build(ctx, g, apply.Request())
    assert not any(x.startswith("pick:") for x in ctx.ui.messages)


def test_profile_transition_restores_obsolete_spoof_keys(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    files = {**DLSSG_FILES, "OptiScaler.ini": STOCK_INI.encode()}
    root = game(world, tmp_path, files)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    assert ini.Ini(ini.read_text(path)).get("Spoofing", "StreamlineSpoofing") == "true"

    # The physical adapter changes to NVIDIA while the same DLSSG route stays selected.
    ctx.gpus()[0].vendor_id = NVIDIA
    ctx.gpus()[0].driver = "nvidia"
    assert ops.repair(ctx, g, yes=True).ok
    i = ini.Ini(ini.read_text(path))
    assert i.get("Spoofing", "Dxgi") == "false"
    assert i.get("Spoofing", "StreamlineSpoofing") is None
    owned = {(r["section"], r["key"]): r for r in GameState.load(root).ini.spoof_ownership}
    assert set(owned) == {("Spoofing", "Dxgi")}


def test_stale_gpu_on_maintenance_keeps_existing_spoof_keys_without_guessing(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    files = {**DLSSG_FILES, "OptiScaler.ini": STOCK_INI.encode()}
    root = game(world, tmp_path, files)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    ctx.config.gpu = "0000:99:00.0"  # stale slot: do not fall through to another adapter

    prep = apply.build(ctx, g, apply.Request(mode="repair"))
    assert any("physical vendor" in w for w in prep.plan.warnings)
    assert not any(x.startswith("pick:") for x in ctx.ui.messages)
    prep.plan.execute()
    after = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert after.get("Spoofing", "StreamlineSpoofing") == "true"  # no new recipe, no restore
    assert after.get("Spoofing", "Dxgi") == "false"
    assert len(GameState.load(root).ini.spoof_ownership) == 2


def test_unsupported_explicit_dlssg_is_a_hard_gate(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    game(world, tmp_path, TIER_FILES["upscaler"], name="NoFg")
    ctx = make_ctx(world, f)
    with pytest.raises(OpError, match="not supported"):
        apply.build(ctx, ctx.resolve("NoFg"), apply.Request(fg_input="DLSSG"))


def test_clean_repair_reinstalls_verified_dlssg(env, tmp_path, verified):
    world, m, f = env
    add_gpu(world, AMD)
    game(world, tmp_path)
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    assert ops.repair(ctx, g, clean=True, yes=True).ok
    i = ini_at(tmp_path / "Game")
    assert i.get("FrameGen", "FGInput") == "DLSSG"
    assert i.get("Spoofing", "StreamlineSpoofing") == "true"
    assert GameState.load(tmp_path / "Game").options["fg_input"] == "DLSSG"


def test_adopt_preserves_unknown_live_without_recording_it(env, tmp_path, verified):
    import shutil

    world, m, f = env
    add_gpu(world, AMD)
    root = game(world, tmp_path, TIER_FILES["native"], name="Managed")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Managed")
    assert ops.install(ctx, g, apply.Request(fsr4="cyboman:exact-l"), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=Custom"))
    shutil.rmtree(root / ".xemfg")
    ctx._compat.clear()

    plan = build_adopt(ctx, g)
    assert any("adopted as unmanaged" in w for w in plan.warnings)
    run_plan(ctx, plan, yes=True)
    st = GameState.load(root)
    assert st.options["fg_input"] == "FSRFG"  # a supported value, never the unknown token
    assert st.ini.keys.get("FrameGen", {}).get("FGInput") is None
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "Custom"




def test_fsr4_swap_repairs_missing_fginput(env, tmp_path):
    world, m, f = env
    root = game(world, tmp_path, TIER_FILES["native"], name="Native")
    ctx = make_ctx(world, f)
    g = ctx.resolve("Native")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    i = ini_at(root)
    i.remove("FrameGen", "FGInput")
    ini.write_text(path, i.text())
    fsr4swap.build_swap(ctx, g, "nightly").plan.execute()
    assert ini_at(root).get("FrameGen", "FGInput") == "FSRFG"
