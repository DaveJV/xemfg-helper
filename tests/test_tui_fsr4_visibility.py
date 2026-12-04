"""The TUI's FSR4 controls follow the resolved physical adapter, not an AMD iGPU or a profile override."""
from __future__ import annotations

import pytest

from xemfg.core import fsr4
from xemfg.core.config import Config
from xemfg.core.context import Context
from xemfg.core.ops import apply, fsr4swap
from xemfg.core.ops import install as ops
from xemfg.core.state import GameState
from xemfg.tui.app import PickScreen, PlanScreen, XemfgApp

from fakes import TIER_FILES
from fakeset import default_gpus, default_sysfs, make_ctx, setup_sets

AMD = 0x1002
NVIDIA = 0x10DE
INTEL = 0x8086
RDNA3 = (11, 0, 2)
SLOT_IGPU = "0000:05:00.0"
SLOT_DGPU = "0000:03:00.0"
UPSCALER = "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"


def factory(world, fetcher, **config):
    def make(ui):
        from fakes import fake_runtime

        ctx = Context(world.paths, world.locations(), ui, lambda: fetcher,
                      steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                      sysfs=default_sysfs(world), _gpus=default_gpus(world), **fake_runtime(world.tmp))
        for key, value in config.items():
            setattr(ctx.config, key, value)
        return ctx

    return make


def game(world, tmp_path, name="Game", files=None):
    return world.faugus_game(name.lower(), name, tmp_path / name, files or TIER_FILES["native"])


def no_official_factory(world, fetcher, **config):
    """The real manifest machinery, with every official DLL removed so only cyboman can fit."""
    make = factory(world, fetcher, **config)

    def build(ui):
        ctx = make(ui)
        ctx.manifest.components["fsr4_official"] = {}
        return ctx

    return build


def record_cyboman(world, fetcher, tmp_path, name):
    """Install a game for real, then swap it to cyboman exact (the picked release is recorded in its state)."""
    root = game(world, tmp_path, name)
    ctx = make_ctx(world, fetcher)
    g = ctx.resolve(name)
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    result = fsr4swap.swap(ctx, [g], "cyboman:exact", yes=True)
    assert result[0].ok, result[0].message
    return root


def current_release(manifest, current, latest_cyboman):
    manifest.current = current
    manifest.set_latest_from(current)
    manifest.latest["cyboman"] = latest_cyboman
    return manifest


def drop_cyboman_family(manifest, release, family="rx7000"):
    manifest.components["cyboman"][release].families.pop(family)
    return manifest


def pick_index(options, needle):
    return next(i for i, option in enumerate(options) if needle in option)


def plan_mounted(screen) -> bool:
    """A PlanScreen is the current screen before its buttons exist; wait for compose()."""
    return len(screen.query("#cancel")) > 0 and (not screen.apply_label or len(screen.query("#ok")) > 0)


async def wait_for_screen(app, pilot, kind, tries=300):
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, kind) and (kind is not PlanScreen or plan_mounted(app.screen)):
            return app.screen
    raise AssertionError(f"no {kind.__name__}; log: " + " || ".join(l.text for l in app.query_one("#log").lines[-8:]))


async def wait_for_plan_without_picker(app, pilot, tries=300):
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, PickScreen):
            raise AssertionError(f"unexpected picker: {app.screen.prompt}")
        if isinstance(app.screen, PlanScreen) and plan_mounted(app.screen):
            return app.screen
    raise AssertionError("no PlanScreen; log: " + " || ".join(l.text for l in app.query_one("#log").lines[-8:]))


async def settle(app, pilot):
    for _ in range(25):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        if not any(w.is_running for w in app.workers):
            return


async def installed_action_visible(app, pilot) -> bool:
    for _ in range(200):  # dismiss() removes the modal a cycle after the click
        if not isinstance(app.screen, (PickScreen, PlanScreen)):
            break
        await pilot.pause(0.02)
    await pilot.click("#--content-tab-installed")
    await settle(app, pilot)
    return app.query_one("#fsr4-swap").display


async def test_supported_amd_keeps_the_picker_and_installed_action(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display  # no installed game is selected yet
        await pilot.click("#install-selected")
        pick = await wait_for_screen(app, pilot, PickScreen)
        assert pick.prompt.startswith("FSR4 DLL for Game")
        assert any("newest official" in o for o in pick.options)
        assert any("cyboman" in o for o in pick.options)
        await pilot.press("enter")
        plan = await wait_for_screen(app, pilot, PlanScreen)
        assert "official 4.1.2.9000" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "official"
    assert state.options["gpu_profile"] == "rdna3"


@pytest.mark.parametrize("vendor,driver,label", [
    (NVIDIA, "nvidia", "NVIDIA"),
    (INTEL, "i915", "Intel"),
])
async def test_non_amd_install_skips_the_picker_and_hides_the_action(world, tmp_path, vendor, driver, label):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, vendor, 0x2684, None, driver=driver)
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)
        assert f"{label} " in str(plan.text)
        assert "bundled OptiScaler nightly" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "nightly"
    assert state.options["gpu_profile"] == ""
    assert Config.load(world.paths.config_file).gpu == ""  # a single adapter is not persisted


async def test_a_profile_override_does_not_expose_the_picker_on_a_non_amd_card(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f, gpu_override="rdna3"))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)  # the physical card is still NVIDIA
        assert "official 4.1.2.9000" in str(plan.text)  # the explicit override still picks its DLL
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "official"
    assert state.options["gpu_profile"] == "rdna3"


@pytest.mark.parametrize("slot,picker,kind,profile", [
    (SLOT_IGPU, True, "official", "rdna3-igpu"),
    (SLOT_DGPU, False, "nightly", ""),
])
async def test_hybrid_uses_the_selected_render_adapter(world, tmp_path, slot, picker, kind, profile):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")  # Radeon 780M
    world.add_gpu(1, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f, gpu=slot))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display  # the Installed action needs an installed row
        await pilot.click("#install-selected")
        if picker:
            picked = await wait_for_screen(app, pilot, PickScreen)
            assert picked.prompt.startswith("FSR4 DLL for Game")
            await pilot.press("enter")
            plan = await wait_for_screen(app, pilot, PlanScreen)
        else:
            plan = await wait_for_plan_without_picker(app, pilot)
        text = str(plan.text)
        assert ("official 4.1.2.9000" in text) is picker
        assert ("bundled OptiScaler nightly" in text) is not picker
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot) is picker
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == kind
    assert state.options["gpu_profile"] == profile


async def test_first_mixed_install_cancel_persists_nothing_then_amd_choice_refreshes_visibility(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    world.add_gpu(1, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display  # unresolved hybrid: no adapter assumed

        await pilot.click("#install-selected")
        gpu_pick = await wait_for_screen(app, pilot, PickScreen)
        assert gpu_pick.prompt == "Which GPU do your games run on?"
        assert len(gpu_pick.options) == 2
        await pilot.press("escape")
        await settle(app, pilot)
        assert not isinstance(app.screen, PlanScreen)
        assert app.ctx.config.gpu == ""
        assert not world.paths.config_file.exists()
        assert not (root / ".xemfg/state.json").exists()
        assert not app.query_one("#fsr4-swap").display

        # the next operation asks again, then reuses that one GPU answer for its plan
        await pilot.click("#install-selected")
        gpu_pick = await wait_for_screen(app, pilot, PickScreen)
        assert gpu_pick.prompt == "Which GPU do your games run on?"
        await pilot.press("down", "enter")  # the AMD iGPU
        fsr_pick = await wait_for_screen(app, pilot, PickScreen)
        assert fsr_pick.prompt.startswith("FSR4 DLL for Game")  # not a second GPU question
        await pilot.press("enter")
        await wait_for_screen(app, pilot, PlanScreen)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)
    assert Config.load(world.paths.config_file).gpu == SLOT_IGPU
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "official"
    assert state.options["gpu_profile"] == "rdna3-igpu"


async def test_cancelling_fsr4_after_a_gpu_choice_persists_nothing(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    world.add_gpu(1, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#install-selected")
        gpu_pick = await wait_for_screen(app, pilot, PickScreen)
        await pilot.press("down", "enter")  # the AMD iGPU: the FSR4 picker follows
        fsr_pick = await wait_for_screen(app, pilot, PickScreen)
        assert fsr_pick.prompt.startswith("FSR4 DLL for Game")
        await pilot.press("escape")
        await settle(app, pilot)
        assert app.ctx.config.gpu == ""
        assert not world.paths.config_file.exists()
        assert not (root / ".xemfg/state.json").exists()
        assert not app.query_one("#fsr4-swap").display


async def test_first_mixed_install_nvidia_choice_is_saved_and_keeps_the_action_hidden(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    world.add_gpu(1, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#install-selected")
        gpu_pick = await wait_for_screen(app, pilot, PickScreen)
        assert gpu_pick.prompt == "Which GPU do your games run on?"
        await pilot.press("enter")  # the NVIDIA card (card0)
        plan = await wait_for_plan_without_picker(app, pilot)
        assert "nightly" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    assert Config.load(world.paths.config_file).gpu == SLOT_DGPU
    assert GameState.load(root).components["fsr4"]["kind"] == "nightly"


async def test_mixed_dry_run_gpu_choice_is_not_persisted(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    world.add_gpu(1, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#dry-selected")
        gpu_pick = await wait_for_screen(app, pilot, PickScreen)
        assert gpu_pick.prompt == "Which GPU do your games run on?"
        await pilot.press("enter")
        plan = await wait_for_screen(app, pilot, PlanScreen)
        assert plan.title_text == "Dry run (nothing is written)"
        await pilot.click("#cancel")
        await settle(app, pilot)
        assert app.ctx.config.gpu == ""
        assert not world.paths.config_file.exists()
        assert not (root / ".xemfg/state.json").exists()
        assert not app.query_one("#fsr4-swap").display


@pytest.mark.parametrize("gc", [None, (11, 7, 0), (10, 1, 10)],
                         ids=["no-ip-discovery", "unknown-gc", "navi10-no-fsr4"])
async def test_unknown_or_unsupported_amd_does_not_assume_a_picker(world, tmp_path, gc):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x1234, gc)
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)
        assert "nightly" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "nightly"
    assert state.options["gpu_profile"] == ""


async def test_supported_amd_without_a_fitting_dll_skips_the_picker(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")  # 780M: no fake igpu archive
    root = game(world, tmp_path)
    monkeypatch.setattr(fsr4, "OFFICIAL", ())  # no catalogued official DLL fits either

    def no_choices(ui):
        ctx = factory(world, f)(ui)
        ctx.manifest.components["fsr4_official"] = {}
        return ctx

    app = XemfgApp(no_choices)
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)  # no pointless FSR4 modal
        assert "bundled OptiScaler nightly" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "nightly"
    assert state.options["gpu_profile"] == ""


async def test_stale_gpu_selection_is_not_replaced_and_hides_the_action(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3, boot_vga=False)
    root = game(world, tmp_path)
    app = XemfgApp(factory(world, f, gpu="0000:09:00.0"))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)  # stale is not ambiguous: no picker
        assert "nightly" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    assert app.ctx.config.gpu == "0000:09:00.0"
    assert GameState.load(root).components["fsr4"]["kind"] == "nightly"


async def test_stale_visible_action_is_guarded_when_invoked(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(0, SLOT_IGPU, AMD, 0x15BF, (11, 0, 1), driver="amdgpu")
    game(world, tmp_path, "Game")
    setup_ctx = make_ctx(world, f)
    g = setup_ctx.resolve("Game")
    assert ops.install(setup_ctx, g, apply.Request(), yes=True).ok
    world.add_gpu(1, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    app = XemfgApp(factory(world, f, gpu=SLOT_IGPU))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)
        app.ctx.config.gpu = SLOT_DGPU  # the button has not refreshed yet
        await pilot.click("#fsr4-swap")
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        assert not isinstance(app.screen, (PickScreen, PlanScreen))
        assert any("need an AMD render GPU" in line.text for line in app.query_one("#log").lines)


async def test_non_amd_install_keeps_a_user_supplied_dll_without_the_picker(world, tmp_path):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, NVIDIA, 0x2684, None, driver="nvidia")
    mine = b"MZ an upscaler DLL the user put into OptiScaler's slot"
    root = game(world, tmp_path, files={**TIER_FILES["native"], UPSCALER: mine})
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#install-selected")
        plan = await wait_for_plan_without_picker(app, pilot)
        assert "keeping the DLL already in OptiScaler's FSR4 slot" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
    assert (root / UPSCALER).read_bytes() == mine
    state = GameState.load(root)
    assert state.components["fsr4"]["kind"] == "kept"
    assert state.options["gpu_profile"] == ""


async def test_recorded_release_keeps_the_action_when_the_newest_lacks_the_archive(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    record_cyboman(world, f, tmp_path, "Alpha")  # current t1: the state records dll-t1
    drop_cyboman_family(m, "dll-t2")  # the newest release now has no rx7000 archive
    current_release(m, "t1", "dll-t2")
    m.save(world.paths.manifest_file)
    monkeypatch.setattr(fsr4, "OFFICIAL", ())  # only cyboman can fit either release

    app = XemfgApp(no_official_factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)  # the recorded dll-t1 archive is eligible
        await pilot.click("#fsr4-swap")
        pick = await wait_for_screen(app, pilot, PickScreen)
        assert pick.prompt.startswith("FSR4 DLL for Alpha")
        assert any("cyboman exact |" in option for option in pick.options)
        await pilot.press("escape")
        await settle(app, pilot)
        assert not isinstance(app.screen, PlanScreen)


async def test_recorded_missing_archive_hides_the_action_and_fresh_install_uses_the_newest(
        world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    fresh_root = game(world, tmp_path, "Fresh")
    current_release(m, "t2", "dll-t2")
    m.save(world.paths.manifest_file)
    record_cyboman(world, f, tmp_path, "Recorded")  # current t2: the state records dll-t2
    drop_cyboman_family(m, "dll-t2")  # recorded dll-t2 no longer fits
    current_release(m, "t1", "dll-t1")  # but the newest release still does
    m.save(world.paths.manifest_file)
    monkeypatch.setattr(fsr4, "OFFICIAL", ())

    app = XemfgApp(no_official_factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert not await installed_action_visible(app, pilot)
        button = app.query_one("#fsr4-swap")
        button.display = True  # a click against a stale button must recheck the game's recorded release
        await pilot.pause()
        await pilot.click("#fsr4-swap")
        await settle(app, pilot)
        assert not button.display
        assert not isinstance(app.screen, (PickScreen, PlanScreen))
        assert any("need an AMD render GPU" in line.text for line in app.query_one("#log").lines)

        await pilot.click("#--content-tab-library")
        await settle(app, pilot)
        key = next(key for key, row in app.rows.items() if row.game.title == "Fresh")
        app.selected = {key}
        await pilot.click("#install-selected")
        pick = await wait_for_screen(app, pilot, PickScreen)  # install targets dll-t1, not the recorded dll-t2
        assert pick.prompt.startswith("FSR4 DLL for Fresh")
        index = pick_index(pick.options, "cyboman exact |")
        for _ in range(index):
            await pilot.press("down")
        await pilot.press("enter")
        plan = await wait_for_screen(app, pilot, PlanScreen)
        assert "cyboman exact" in str(plan.text)
        app.screen.query_one("#ok").press()
        await pilot.pause()
        await settle(app, pilot)
    state = GameState.load(fresh_root)
    assert state.components["fsr4"]["kind"] == "cyboman"
    assert state.components["fsr4"]["version"] == "dll-t1"


async def test_switching_installed_rows_uses_each_games_recorded_release(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    record_cyboman(world, f, tmp_path, "Alpha")  # dll-t1: eligible while it is recorded
    current_release(m, "t2", "dll-t2")
    m.save(world.paths.manifest_file)
    record_cyboman(world, f, tmp_path, "Beta")  # dll-t2: its family is removed next
    drop_cyboman_family(m, "dll-t2")
    current_release(m, "t1", "dll-t2")  # the newest is still the ineligible one
    m.save(world.paths.manifest_file)
    monkeypatch.setattr(fsr4, "OFFICIAL", ())

    app = XemfgApp(no_official_factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        table = app.query_one("#installed-table")
        assert [table.get_row_at(i)[0].plain for i in range(table.row_count)] == ["Alpha", "Beta"]
        button = app.query_one("#fsr4-swap")

        table.move_cursor(row=0)
        await pilot.pause()
        assert button.display
        table.move_cursor(row=1)
        await pilot.pause()
        assert not button.display

        await pilot.click("#--content-tab-library")
        await settle(app, pilot)
        table.move_cursor(row=0)  # the Installed pane is hidden, but its selection still drives the action
        await pilot.pause()
        assert button.display
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        assert button.display

        app.refresh_installed_table()
        await pilot.pause()
        assert button.display


async def test_missing_state_and_manifest_errors_are_handled_without_crashing(world, tmp_path, monkeypatch):
    from xemfg.core.manifest import ManifestError

    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    root = game(world, tmp_path)
    setup_ctx = make_ctx(world, f)
    g = setup_ctx.resolve("Game")
    assert ops.install(setup_ctx, g, apply.Request(), yes=True).ok
    (root / ".xemfg/state.json").unlink()  # the registry still lists it, but there is no recorded release
    monkeypatch.setattr(fsr4, "OFFICIAL", ())

    app = XemfgApp(no_official_factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)  # no state falls back to the newest release, like options_for
        button = app.query_one("#fsr4-swap")

        def broken_compose(versions):
            raise ManifestError("broken manifest")

        monkeypatch.setattr(app.ctx.manifest, "compose", broken_compose)
        await pilot.click("#fsr4-swap")
        await settle(app, pilot)
        assert not button.display
        assert not isinstance(app.screen, (PickScreen, PlanScreen))
        assert any("need an AMD render GPU" in line.text for line in app.query_one("#log").lines)



async def test_official_dll_cannot_bypass_recorded_release_validation(world, tmp_path):
    from xemfg.core.manifest import ManifestError

    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    root = record_cyboman(world, f, tmp_path, "Game")
    before = (root / ".xemfg/state.json").read_bytes()
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)
        assert fsr4.newest_official(app.ctx.gpu_selection().gpu.profile, manifest=app.ctx.manifest)
        # The recorded release disappears; the latest release and official DLL remain available.
        app.ctx.manifest.latest["cyboman"] = "dll-t2"
        app.ctx.manifest.components["cyboman"].pop("dll-t1")
        assert fsr4.newest_official(app.ctx.gpu_selection().gpu.profile, manifest=app.ctx.manifest)
        with pytest.raises(ManifestError, match="unknown cyboman version"):
            fsr4swap.options_for(app.ctx, app.ctx.resolve("Game"))
        await pilot.click("#fsr4-swap")  # recheck the stale visible button
        await settle(app, pilot)
        assert not app.query_one("#fsr4-swap").display
        assert not isinstance(app.screen, (PickScreen, PlanScreen))
        app.refresh_installed_table()
        await pilot.pause()
        assert not app.query_one("#fsr4-swap").display
    assert (root / ".xemfg/state.json").read_bytes() == before


async def test_swap_manifest_error_after_visibility_check_is_logged(world, tmp_path, monkeypatch):
    from xemfg.core.manifest import ManifestError

    m, f = setup_sets(world)
    world.add_gpu(1, SLOT_DGPU, AMD, 0x7480, RDNA3)
    root = record_cyboman(world, f, tmp_path, "Game")
    before = (root / ".xemfg/state.json").read_bytes()
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        assert await installed_action_visible(app, pilot)

        def failed_pick(*args, **kwargs):
            raise ManifestError("manifest changed before picker")

        monkeypatch.setattr(fsr4swap, "pick", failed_pick)
        await pilot.click("#fsr4-swap")
        await settle(app, pilot)
        assert not isinstance(app.screen, (PickScreen, PlanScreen))
        assert any("manifest changed before picker" in line.text for line in app.query_one("#log").lines)
    assert (root / ".xemfg/state.json").read_bytes() == before
