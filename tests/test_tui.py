from xemfg.core.config import Config
from xemfg.core.context import Context
from xemfg.core.plan import Plan, TextChange
from xemfg.core.state import GameState
from xemfg.tui.app import CustomDirectoriesScreen, PickScreen, PlanScreen, XemfgApp

from fakes import FakeClock, FakeCommands, FakeProcessTable, TIER_FILES, make_pe
from fakeset import default_gpus, default_sysfs, make_ctx, setup_sets


def factory(world, fetcher):
    def make(ui):
        from fakes import fake_runtime

        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), **fake_runtime(world.tmp))

    return make


def launcher_factory(world, fetcher, procs, commands):
    def make(ui):
        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), processes=procs,
                       commands=commands, clock=FakeClock())

    return make


async def wait_for_plan_titled(app, pilot, needle, tries=400):
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, PlanScreen) and needle in app.screen.title_text:
            return app.screen
    raise AssertionError(f"no PlanScreen containing {needle!r}; log: "
                         + " || ".join(l.text for l in app.query_one("#log").lines[-5:]))


def plan_mounted(screen) -> bool:
    """A PlanScreen is the current screen before its buttons exist; wait for compose()."""
    return len(screen.query("#cancel")) > 0 and (not screen.apply_label or len(screen.query("#ok")) > 0)


async def dismiss_picks_until_plan(app, pilot, tries=400):
    """Answer any FSR4/proxy pickers until the plan preview appears."""
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, PlanScreen) and plan_mounted(app.screen):
            return app.screen
        if isinstance(app.screen, PickScreen):
            await pilot.press("enter")
    raise AssertionError(f"no PlanScreen; log: " + " || ".join(l.text for l in app.query_one("#log").lines[-5:]))


async def wait_for_screen(app, pilot, kind, tries=200):
    """Wait until a modal is shown (a worker may be blocked waiting for it, so do not wait for workers)."""
    for _ in range(tries):
        await pilot.pause(0.02)
        if isinstance(app.screen, kind) and (kind is not PlanScreen or plan_mounted(app.screen)):
            return app.screen
    raise AssertionError(f"no {kind.__name__}; log: " + " || ".join(l.text for l in app.query_one("#log").lines[-5:]))


async def settle(app, pilot):
    for _ in range(20):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        if not any(w.is_running for w in app.workers):
            return


async def test_tui_library_and_batch_install(world, tmp_path):
    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["upscaler"])
    world.faugus_game("c", "Gamma", tmp_path / "C", TIER_FILES["nothing"])
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        t = app.query_one("#library-table")
        assert t.row_count == 3
        assert "could not reach upstream" in str(app.query_one("#updates-text").render())
        await pilot.click("#select-native")
        assert app.selected == {"faugus:a"}
        await pilot.click("#install-selected")
        pick = await wait_for_screen(app, pilot, PickScreen)  # one game: which FSR4 DLL
        assert pick.options[0].startswith("* newest official | 4.1.2.9000")
        assert any("cyboman 4.1.2l-lossy" in o and "WARNING" in o for o in pick.options)
        await pilot.press("enter")  # the default
        await wait_for_screen(app, pilot, PlanScreen)
        await pilot.click("#ok")
        await settle(app, pilot)
        assert GameState.load(tmp_path / "A").set == "t1"
        assert GameState.load(tmp_path / "B") is None
        it = app.query_one("#installed-table")
        assert it.row_count == 1
        assert GameState.load(tmp_path / "A").components["fsr4"]["version"] == "4.1.2.9000"
        # swap the FSR4 DLL from the Installed tab
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        await pilot.click("#fsr4-swap")
        pick = await wait_for_screen(app, pilot, PickScreen)
        row = next(i for i, o in enumerate(pick.options) if "cyboman exact |" in o)
        for _ in range(row):
            await pilot.press("down")
        await pilot.press("enter")
        await wait_for_screen(app, pilot, PlanScreen)
        await pilot.click("#ok")
        await settle(app, pilot)
        assert GameState.load(tmp_path / "A").components["fsr4"]["variant"] == "exact"
        # uninstall from the Installed tab
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        await pilot.click("#uninstall")
        await settle(app, pilot)
        assert isinstance(app.screen, PlanScreen), " || ".join([l.text for l in app.query_one("#log").lines][-5:] + [str(app.query_one("#uninstall").region), str(app.query_one("#installed-table").row_count)])
        await pilot.click("#ok")
        await settle(app, pilot)
        assert GameState.load(tmp_path / "A") is None


async def test_tui_manages_custom_directories_and_rescans(world, tmp_path):
    _, fetcher = setup_sets(world)
    first = tmp_path / "Custom [One]"
    second = tmp_path / "Custom Two"
    world._files(first / "Collection/First Game", {"bin/x64/FirstGame.exe": make_pe()})
    world._files(second / "Second Game", {"SecondGame.exe": make_pe()})
    app = XemfgApp(factory(world, fetcher))
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(app, pilot)
        await pilot.click("#custom-directories")
        screen = await wait_for_screen(app, pilot, CustomDirectoriesScreen)
        roots = screen.query_one("#custom-roots")
        entry = screen.query_one("#custom-root-path")
        assert roots.row_count == 0
        assert screen.query_one("#remove-custom-root").disabled
        entry.value = str(tmp_path / "Missing")
        await pilot.press("enter")
        assert "Cannot open directory" in str(screen.query_one("#custom-root-message").render())

        entry.value = str(first)
        await pilot.press("enter")
        await settle(app, pilot)
        assert roots.row_count == 1 and roots.get_row_at(0)[0].plain == str(first)
        assert {row.game.title for row in app.rows.values()} == {"First Game"}

        entry.value = str(second)
        await pilot.click("#add-custom-root")
        await settle(app, pilot)
        assert {row.game.title for row in app.rows.values()} == {"First Game", "Second Game"}
        assert Config.load(world.paths.config_file).roots == [str(first), str(second)]

        roots.move_cursor(row=0)
        await pilot.click("#remove-custom-root")
        await settle(app, pilot)
        assert {row.game.title for row in app.rows.values()} == {"Second Game"}
        assert Config.load(world.paths.config_file).roots == [str(second)]
        await pilot.press("escape")
        assert not isinstance(app.screen, CustomDirectoriesScreen)


async def test_fsr4_picker_fits_short_list(world):
    _, fetcher = setup_sets(world)
    app = XemfgApp(factory(world, fetcher))
    async with app.run_test(size=(100, 30)) as pilot:
        await settle(app, pilot)
        pick = PickScreen("FSR4 DLL for Alpha (* = default)", ["Official", "Game DLL"])
        await app.push_screen(pick)
        await pilot.pause()

        dialog = pick.query_one("#dialog")
        table = pick.query_one("#pick")
        buttons = pick.query_one("#dialog-buttons")
        assert table.max_scroll_y == 0
        assert table.region.bottom == buttons.region.y
        assert buttons.region.bottom == dialog.content_region.bottom


async def test_repair_preview_wraps_long_diff_lines(world):
    _, fetcher = setup_sets(world)
    app = XemfgApp(factory(world, fetcher))
    plan = Plan("Repair", texts=[TextChange("OptiScaler.ini", "-old\n+Setting=" + "x" * 150)])
    async with app.run_test(size=(48, 14)) as pilot:
        await settle(app, pilot)
        report = app.plan_report(plan)
        preview = PlanScreen("Repair?", report)
        await app.push_screen(preview)
        await pilot.pause()

        body = preview.query_one("#dialog-body")
        assert body.max_scroll_x == 0
        assert body.max_scroll_y > 0
        assert report.plain.endswith("+Setting=" + "x" * 150)
        assert preview.query_one("#dialog").content_region.contains_region(preview.query_one("#ok").region)


async def test_fsr4_picker_keeps_cancel_visible_and_scrolls_after_terminal_resize(world):
    _, fetcher = setup_sets(world)
    app = XemfgApp(factory(world, fetcher))
    title = "FSR4 DLL for A Game With a Long Name (* = default)"
    options = [f"Build {i} | amd_fidelityfx_upscaler_dx12.dll" for i in range(40)]
    selected = []

    async with app.run_test(size=(100, 30)) as pilot:
        await settle(app, pilot)
        pick = PickScreen(title, options)
        await app.push_screen(pick, selected.append)
        await pilot.resize_terminal(42, 10)
        await pilot.pause()

        dialog = pick.query_one("#dialog")
        table = pick.query_one("#pick")
        cancel = pick.query_one("#cancel")
        assert pick.region.contains_region(dialog.region)
        assert dialog.content_region.contains_region(cancel.region)
        assert table.region.bottom <= cancel.region.y
        assert table.scrollable_content_region.height > table.header_height
        assert table.max_scroll_y > 0

        await pilot.press("ctrl+end")
        assert table.scroll_y > 0
        await pilot.press("enter")
        assert selected == [39]

        await app.push_screen(PickScreen(title, options), selected.append)
        await pilot.click("#cancel")
        assert selected == [39, None]


async def test_tui_banner_shows_new_and_broken(world, tmp_path):
    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
    world.faugus_game("n", "Newcomer", tmp_path / "N", TIER_FILES["native"])
    from xemfg.core.ops import apply, install as ops
    from fakeset import make_ctx
    ctx = make_ctx(world, f)
    ops.install(ctx, ctx.resolve("Alpha"), apply.Request(), yes=True)
    (tmp_path / "A/dxgi.dll").unlink()
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        banner = str(app.query_one("#banner").render())
        assert "Newcomer" in banner and "Alpha" in banner
        assert not app.query_one("#banner").has_class("hidden")


async def test_tui_asks_for_a_free_proxy_name(world, tmp_path):
    from fakes import RESHADE_DLL

    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", {**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL})
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#select-native")
        await pilot.click("#install-selected")
        await wait_for_screen(app, pilot, PickScreen)  # FSR4 DLL
        await pilot.press("enter")
        pick = await wait_for_screen(app, pilot, PickScreen)  # the proxy name
        assert "dxgi.dll already belongs to ReShade" in pick.prompt and pick.options[0] == "winmm.dll"
        await pilot.press("down", "enter")
        await wait_for_screen(app, pilot, PlanScreen)
        await pilot.click("#ok")
        await settle(app, pilot)
    assert (tmp_path / "A/version.dll").exists() and (tmp_path / "A/dxgi.dll").read_bytes() == RESHADE_DLL


async def test_tui_install_aborts_when_the_launch_preview_changed(world, tmp_path):
    import json

    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#select-native")
        await pilot.click("#install-selected")
        await wait_for_screen(app, pilot, PickScreen)  # FSR4 DLL
        await pilot.press("enter")
        await wait_for_screen(app, pilot, PlanScreen)
        data = json.loads((world.faugus_data / "games.json").read_text())
        data[0]["launch_arguments"] = "-changed-after-preview"
        (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
        await pilot.click("#ok")
        await settle(app, pilot)
        log = " ".join(line.text for line in app.query_one("#log").lines)
    assert GameState.load(tmp_path / "A") is None
    assert "changed since the preview" in log
    assert not (tmp_path / "A/dxgi.dll").exists()


async def test_selected_row_checkbox_renders(world, tmp_path):
    """DataTable parses str cells as markup, so '[x]' rendered as an empty cell."""
    from textual.widgets._data_table import default_cell_formatter

    def shown(t, key):
        return default_cell_formatter(t.get_cell(key, "sel")).plain

    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        t = app.query_one("#library-table")
        assert shown(t, "faugus:a") == "[ ]"
        t.focus()
        await pilot.press("space")  # toggle: update_cell
        assert app.selected == {"faugus:a"}
        assert shown(t, "faugus:a") == "[✓]"
        await pilot.press("space")
        assert shown(t, "faugus:a") == "[ ]"
        await pilot.click("#select-native")  # full refresh: add_row
        assert shown(t, "faugus:a") == "[✓]"


async def test_bottom_pane_shows_highlighted_games_full_notes(world, tmp_path):
    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["upscaler"])
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(100, 30)) as pilot:
        await settle(app, pilot)
        t = app.query_one("#library-table")
        assert "notes" not in [str(c.label) for c in t.columns.values()]
        log, box = app.query_one("#log"), app.query_one("#details")
        assert not log.display  # no messages yet: no empty log box

        def pane():
            return str(app.query_one("#notes").render())

        # a long note with brackets: shown whole, not cut or parsed as markup
        beta = app.ctx.compat(app.rows["faugus:b"].game)
        long = "[x] " + "a very long note that would never fit in a table column " * 3 + "[/] end"
        beta.flags.append(long)
        assert box.display and box.border_title == "Alpha"  # Alpha is first and highlighted
        assert "Native FG · game ships FSR frame generation" in pane()
        t.focus()
        await pilot.press("down")  # the pane follows the cursor
        await pilot.pause()
        assert box.border_title == "Beta"
        lines = pane().split("\n")
        assert lines[0].split() [:3] == ["Tier", "Upscaler", "only"] and beta.reasons[0] in lines[0]
        assert any(ln.startswith("Input") and "Upscaler" in ln for ln in lines)
        assert any(ln.startswith("Launcher") and "faugus" in ln for ln in lines)
        for note in beta.warnings + beta.flags:
            assert "• " + note in lines
        await pilot.press("up")
        await pilot.pause()
        assert long not in pane()

        app.post_log("hello")
        await pilot.pause()
        assert log.display and box.display  # the log appears under the details
        await pilot.click("#--content-tab-updates")
        await pilot.pause()
        assert not box.display  # no table on this tab


async def test_library_rows_order_dim_and_hide(world, tmp_path):
    from fakes import make_pe

    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["upscaler"])
    world.faugus_game("z", "Zulu", tmp_path / "Z", TIER_FILES["native"])
    world.faugus_game("old", "Aardvark", tmp_path / "O", {}, exe_bytes=make_pe(0x14C, size=4096))
    world.faugus_game("ac", "Anticheat " + "Long Title " * 8, tmp_path / "AC",
                      {**TIER_FILES["native"], "EasyAntiCheat/x.txt": b"x"})
    app = XemfgApp(factory(world, f))
    async with app.run_test(size=(100, 30)) as pilot:
        await settle(app, pilot)
        t = app.query_one("#library-table")
        keys = [r.key.value for r in t.ordered_rows]
        assert keys[:2] == ["faugus:z", "faugus:a"]  # compatible first, then the rest
        assert set(keys[2:]) == {"faugus:old", "faugus:ac"}
        assert t.get_cell("faugus:old", "sel") == ""  # cannot be selected: no checkbox
        assert str(t.get_cell("faugus:old", "tier")) == "✗ 32-bit exe"
        assert str(t.get_cell("faugus:ac", "tier")) == "✗ anti-cheat"
        assert t.max_scroll_x == 0  # columns fit the panel: no horizontal scrollbar at 100 columns
        assert not app.query_one("#progress").display  # nothing running
        await pilot.press("h")
        assert [r.key.value for r in t.ordered_rows] == ["faugus:z", "faugus:a"]
        assert "2 hidden" in str(t.border_title)
        await pilot.press("h")
        assert t.row_count == 4


async def test_tui_install_rejects_a_launcher_replaced_during_consent(world, tmp_path):
    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_factory(world, f, procs, commands))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#select-native")
        await pilot.click("#install-selected")
        await dismiss_picks_until_plan(app, pilot)
        # the preview snapshot covered the original tray; replace it while the modal is open
        procs.remove_launcher("faugus")
        procs.add_faugus(tray_only=True)
        app.screen.query_one("#ok").press()
        await settle(app, pilot)
        log = " ".join(line.text for line in app.query_one("#log").lines)
    assert "changed after you approved" in log
    assert not [c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert commands.spawns == []
    assert GameState.load(tmp_path / "A") is None and GameState.load(tmp_path / "B") is None
    assert not (tmp_path / "A/dxgi.dll").exists() and not (tmp_path / "B/dxgi.dll").exists()


async def test_tui_single_plan_rejects_a_launcher_replaced_during_consent(world, tmp_path):
    import json

    m, f = setup_sets(world)
    root = world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    from xemfg.core.ops import apply, install as install_ops

    assert install_ops.install(ctx, ctx.resolve("a"), apply.Request(), yes=True).ok
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["launch_arguments"] = ""  # the repair preview must re-add the managed override
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))

    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_factory(world, f, procs, commands))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#--content-tab-installed")
        await settle(app, pilot)
        await pilot.click("#repair")
        await wait_for_screen(app, pilot, PlanScreen)
        procs.remove_launcher("faugus")
        procs.add_faugus(tray_only=True)
        await pilot.click("#ok")
        await settle(app, pilot)
        log = " ".join(line.text for line in app.query_one("#log").lines)
    assert "changed after you approved" in log
    assert not [c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert commands.spawns == []
    assert world.faugus_entry("a")["launch_arguments"] == ""
    assert (root / "dxgi.dll").is_file()  # the install is intact and untouched


async def test_tui_launcher_opening_after_preview_gets_a_fresh_confirmation(world, tmp_path):
    m, f = setup_sets(world)
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)  # no launcher at preview time
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_factory(world, f, procs, commands))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#select-native")
        await pilot.click("#install-selected")
        first = await dismiss_picks_until_plan(app, pilot)
        assert first.apply_label == "Apply"  # the preview did not promise a close
        procs.add_faugus(tray_only=True)  # appeared after the preview
        await pilot.click("#ok")
        late = await wait_for_plan_titled(app, pilot, "Close the launcher")
        assert "is running" in late.text
        await pilot.click("#ok")
        await settle(app, pilot)
    assert len([c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    assert commands.spawns == [["/usr/bin/faugus-launcher", "--hide"]]
    assert GameState.load(tmp_path / "A") is not None


async def test_tui_late_launcher_replaced_during_fresh_confirmation(world, tmp_path):
    m, f = setup_sets(world)
    root = world.faugus_game('a', 'Alpha', tmp_path / 'A', TIER_FILES['native'])
    procs = FakeProcessTable(world.tmp)
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_factory(world, f, procs, commands))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click('#select-native')
        await pilot.click('#install-selected')
        first = await dismiss_picks_until_plan(app, pilot)
        assert first.apply_label == 'Apply'
        procs.add_faugus(tray_only=True)
        await pilot.click('#ok')
        await wait_for_plan_titled(app, pilot, 'Close the launcher')
        procs.remove_launcher('faugus')
        procs.add_faugus(tray_only=True)
        await pilot.click('#ok')
        await settle(app, pilot)
        log = ' '.join(line.text for line in app.query_one('#log').lines)
        assert 'changed after you approved' in log
    assert commands.calls == [] and commands.spawns == []
    assert GameState.load(root) is None
    assert not (root / 'dxgi.dll').exists()
    assert world.faugus_entry('a')['launch_arguments'] == ''


async def test_tui_batch_rebuild_failure_does_not_restart_unused_launcher(world, tmp_path, monkeypatch):
    from xemfg.core.ops import apply
    from xemfg.core.ops.common import OpError
    m, f = setup_sets(world)
    steam_root = world.steam_game('500', 'Steam Game', TIER_FILES['native'])
    faugus_root = world.faugus_game('a', 'Faugus Game', tmp_path / 'A', TIER_FILES['native'])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_factory(world, f, procs, commands))
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click('#select-native')
        await pilot.click('#install-selected')
        await dismiss_picks_until_plan(app, pilot)
        real = apply.build
        def rebuild(ctx, game, req, **kwargs):
            if game.key == 'faugus:a':
                raise OpError('injected Faugus rebuild failure')
            return real(ctx, game, req, **kwargs)
        monkeypatch.setattr(apply, 'build', rebuild)
        assert app.screen.apply_label, str(app.screen.text)
        app.screen.query_one('#ok').press()
        await settle(app, pilot)
    assert commands.calls.count(['/usr/bin/steam', '-shutdown']) == 1
    assert commands.spawns == [['/usr/bin/steam']]
    assert not any(any(a.endswith('Tray.Quit') for a in cmd) for cmd in commands.calls)
    assert GameState.load(steam_root) is not None
    assert GameState.load(faugus_root) is None
    assert world.faugus_entry('a')['launch_arguments'] == ''
