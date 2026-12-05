"""Read-only FG visibility, CLI/TUI dispatch, and health handling for FGInput.

The actual switch lives in the separate `core.ops.fginput` workstream; these tests stub that module so
they prove the UI contract without claiming the end-to-end transaction.
"""
from __future__ import annotations

import sys
import types

from typer.testing import CliRunner

from xemfg import cli
from xemfg.core import fginput, fgpreference, ini
from xemfg.core.context import Context, ScriptedUI
from xemfg.core.ops import apply, fgstatus, health, install as ops
from xemfg.core.plan import Plan, TextChange

import fakepe
from fakes import FakeFetcher, TIER_FILES, make_pe
from fakeset import default_gpus, default_sysfs, make_ctx, setup_sets

NVIDIA = 0x10DE


def patched_default(monkeypatch, world, fetcher, **config):
    def default(ui):
        ctx = make_ctx(world, fetcher, ui=ui)
        for key, value in config.items():
            setattr(ctx.config, key, value)
        return ctx

    monkeypatch.setattr(Context, "default", staticmethod(default))


def dlssg_game(world, tmp_path, *, api="vulkan", nvidia=True):
    if nvidia:
        world.add_gpu(1, "0000:03:00.0", NVIDIA, 0x2684, None, driver="nvidia")
    files = {
        "sl.interposer.dll": fakepe.make_dll("2.4.0.0"),
        "sl.dlss_g.dll": fakepe.make_dll("2.4.0.0"),
        "nvngx_dlssg.dll": fakepe.make_dll("310.2.0.0"),
    }
    return world.faugus_game("dlssg", "DLSSG Game", tmp_path / "DLSSG", files,
                             exe_bytes=make_pe(strings=(f"{api}-1.dll".encode() if api != "d3d12" else b"d3d12.dll",)))


def test_read_only_status_uses_physical_adapter_not_fsr4_override(world, tmp_path):
    dlssg_game(world, tmp_path)
    ctx = make_ctx(world, FakeFetcher({}))
    ctx.config.gpu_override = "rdna4"  # must not turn the physical NVIDIA card into AMD
    g = ctx.resolve("DLSSG Game")
    status = fgstatus.build_status(ctx, g)

    assert "NVIDIA" in status.gpu_note
    assert status.decision.fg_input == fginput.DLSSG and status.decision.admitted
    assert status.decision.dlssg_support == fginput.DLSSG_AUTOMATIC
    assert status.pairing.verified
    assert status.compat_fg_input is None
    lines = "\n".join(status.lines())
    assert "recommend  DLSSG (automatic)" in lines
    assert "verified" in lines and "target pairing" in lines
    assert not (g.exe.parent / ".xemfg").exists()
    assert not (g.exe.parent / "OptiScaler.ini").exists()


PAIR = "more than one game-local Streamline pair candidate"


def native_pair_game(world, tmp_path, fg_input=None):
    """A native-FSR game with two Streamline pairs and the given live FGInput."""
    files = {
        **TIER_FILES["native"],
        "nvngx_dlssg.dll": fakepe.make_dll("310.2.0.0"),
        "sl.interposer.dll": fakepe.make_dll("2.4.0.0"),
        "sl.common.dll": fakepe.make_dll("2.4.0.0"),
        "sl.dlss_g.dll": fakepe.make_dll("2.4.0.0"),
        "bin/sl.interposer.dll": fakepe.make_dll("2.4.0.0"),
    }
    if fg_input:
        files["OptiScaler.ini"] = f"[FrameGen]\r\nFGInput={fg_input}\r\n".encode()
    return world.faugus_game("pair", "Pair Game", tmp_path / "Pair", files)


def _flat(text):
    return " ".join(text.split())


def test_cli_warns_about_duplicate_pairs_for_a_live_dlssg_input(world, tmp_path, monkeypatch):
    _, f = setup_sets(world)
    native_pair_game(world, tmp_path, "DLSSG")
    patched_default(monkeypatch, world, f)
    status = _flat(CliRunner().invoke(cli.app, ["status", "pair"]).output)
    assert PAIR in status
    scan = _flat(CliRunner().invoke(cli.app, ["scan"]).output)
    assert PAIR in scan


def test_cli_pair_detail_stays_technical_for_the_native_fsr_input(world, tmp_path, monkeypatch):
    _, f = setup_sets(world)
    native_pair_game(world, tmp_path, "FSRFG")
    patched_default(monkeypatch, world, f)
    assert PAIR not in _flat(CliRunner().invoke(cli.app, ["status", "pair"]).output)
    assert PAIR not in _flat(CliRunner().invoke(cli.app, ["scan"]).output)


async def test_tui_details_warn_about_duplicate_pairs_for_a_live_dlssg_input(world, tmp_path):
    _, f = setup_sets(world)
    native_pair_game(world, tmp_path, "DLSSG")
    from xemfg.tui.app import XemfgApp

    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        details = app.details_for_cursor()
        assert details is not None and PAIR in _flat(details[1].plain)


async def test_tui_pair_detail_stays_technical_for_the_native_fsr_input(world, tmp_path):
    _, f = setup_sets(world)
    native_pair_game(world, tmp_path, "FSRFG")
    from xemfg.tui.app import XemfgApp

    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        details = app.details_for_cursor()
        assert details is not None and PAIR not in _flat(details[1].plain)


def test_cli_fg_input_list_is_read_only_and_shows_evidence(world, tmp_path, monkeypatch):
    dlssg_game(world, tmp_path)
    patched_default(monkeypatch, world, FakeFetcher({}), gpu_override="rdna4")
    root = tmp_path / "DLSSG"
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

    r = CliRunner().invoke(cli.app, ["fg-input", "list", "DLSSG Game"])
    assert r.exit_code == 0, r.output
    assert "NVIDIA" in r.output
    assert "DLSSG" in r.output and "automatic" in r.output
    assert "pairing" in r.output and "verified" in r.output
    assert "not installed" in r.output
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert after == before
    assert not (root / ".xemfg").exists()
    assert not (root / "OptiScaler.ini").exists()
    assert not world.paths.config_file.exists()


def test_live_unmanaged_token_is_visible_and_not_drift(world, tmp_path):
    m, f = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.plan_edit(ini.read_text(path), {"FrameGen": {"FGInput": "Custom"}})[0])

    status = fgstatus.build_status(ctx, g)
    assert status.live_token == "Custom"
    assert status.preference.origin == fgpreference.UNMANAGED
    assert status.preference.unmanaged and status.preference.fg_input is None
    assert "unmanaged" in "\n".join(status.lines())

    h = health.check_entry(ctx, ctx.registry.get(g.key))
    assert h.status == "ok"
    assert not [x for x in h.findings if x.level == "drifted" and "FGInput" in x.message]
    assert any(x.level == "info" and "left unchanged as unmanaged" in x.message for x in h.findings)


def test_recognized_overlay_fginput_change_is_not_drift(world, tmp_path):
    m, f = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("Game")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.plan_edit(ini.read_text(path), {"FrameGen": {"FGInput": "Upscaler"}})[0])
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

    h = health.check_entry(ctx, ctx.registry.get(g.key))
    assert h.status == "ok"
    assert not [x for x in h.findings if x.level == "drifted" and "FGInput" in x.message]
    assert any(x.level == "info" and "recognized change kept" in x.message for x in h.findings)
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def _stub_switch(monkeypatch, *, result=True):
    module = types.ModuleType("xemfg.core.ops.fginput")
    calls = {}

    def switch(ctx, game, choice, dry_run=False, yes=False):
        calls.update(ctx=ctx, game=game, choice=choice, dry_run=dry_run, yes=yes)
        return result

    module.switch = switch
    monkeypatch.setitem(sys.modules, "xemfg.core.ops.fginput", module)
    return calls


def test_cli_fg_input_set_dispatches_to_lazy_switch(world, tmp_path, monkeypatch):
    _, f = setup_sets(world)
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    patched_default(monkeypatch, world, f)
    calls = _stub_switch(monkeypatch)

    r = CliRunner().invoke(cli.app, ["fg-input", "set", "Game", "dlssg", "--dry-run", "--yes"])
    assert r.exit_code == 0, r.output
    assert calls["choice"] == "DLSSG" and calls["dry_run"] is True and calls["yes"] is True
    assert calls["game"].title == "Game"
    assert "would switch to DLSSG" in r.output

    r = CliRunner().invoke(cli.app, ["fg-input", "set", "Game", "auto"])
    assert r.exit_code == 1 and "must be one of" in r.output


def test_cli_install_accepts_dlssg_input(world, tmp_path, monkeypatch):
    _, f = setup_sets(world)
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["dlssg"])
    patched_default(monkeypatch, world, f)
    r = CliRunner().invoke(cli.app, ["install", "Game", "--input", "DLSSG", "--dry-run", "--yes"])
    assert r.exit_code == 0, r.output
    assert "must be" not in r.output


# ------------------------------------------------------------------ TUI dispatch with an explicit stub

def factory(world, fetcher):
    def make(ui):
        from fakes import fake_runtime

        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), **fake_runtime(world.tmp))

    return make


async def wait_for_screen(app, pilot, kind, tries=300):
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, kind):
            return app.screen
    raise AssertionError(f"no {kind.__name__}; log: " + " || ".join(l.text for l in app.query_one("#log").lines[-8:]))


async def settle(app, pilot):
    for _ in range(25):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        if not any(w.is_running for w in app.workers):
            return


def _stub_build_switch(monkeypatch):
    from xemfg.tui.app import PickScreen, PlanScreen

    module = types.ModuleType("xemfg.core.ops.fginput")
    calls = {}

    def build_switch(ctx, game, choice):
        calls.update(ctx=ctx, game=game, choice=choice)
        return Plan(f"switch {game.title} FG input to {choice}", base=game.exe.parent,
                    texts=[TextChange("stub", f"FGInput={choice}")])

    module.build_switch = build_switch
    monkeypatch.setitem(sys.modules, "xemfg.core.ops.fginput", module)
    return calls, PickScreen, PlanScreen


async def test_tui_change_fg_input_uses_picker_and_confirmation(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    assert ops.install(ctx, ctx.resolve("Game"), apply.Request(), yes=True).ok
    calls, PickScreen, PlanScreen = _stub_build_switch(monkeypatch)

    from xemfg.tui.app import XemfgApp

    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        await pilot.click("#fg-input")
        pick = await wait_for_screen(app, pilot, PickScreen)
        assert pick.prompt.startswith("FG input for Game")
        await pilot.press("enter")
        plan = await wait_for_screen(app, pilot, PlanScreen)
        assert "Change FG input for Game" in plan.title_text
        assert calls["game"].title == "Game" and calls["choice"] in fginput.FG_INPUTS
    assert (root / "OptiScaler.ini").is_file()  # the stub plan was not applied


async def test_tui_single_install_offers_evidence_picker_for_dlssg(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    dlssg_game(world, tmp_path)
    from xemfg.core.state import GameState
    from xemfg.tui.app import PickScreen, PlanScreen, XemfgApp

    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#install-selected")
        pick = await wait_for_screen(app, pilot, PickScreen)
        assert pick.prompt.startswith("FG input for DLSSG Game")
        assert any(o.startswith("* DLSSG") for o in pick.options)  # still the evidence-backed default
        await pilot.press("enter")
        # the physical NVIDIA adapter has no FSR4 choices: the plan follows the FG choice directly
        plan = await wait_for_screen(app, pilot, PlanScreen)
        assert "DLSSG" in str(plan.text) and "nightly" in str(plan.text)
        await pilot.click("#ok")
        await settle(app, pilot)
    state = GameState.load(tmp_path / "DLSSG")
    assert state.options["fg_input"] == "DLSSG"
    assert state.components["fsr4"]["kind"] == "nightly"
