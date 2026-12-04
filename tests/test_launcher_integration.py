"""Actual CLI and TUI entrypoints through the launcher session, with fake process control."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from xemfg import cli
from xemfg.core.context import Context
from xemfg.core.launchers.session import LauncherError
from xemfg.core.ops import apply, components, install as install_ops
from xemfg.core.state import GameState
from xemfg.tui.app import PlanScreen, XemfgApp

from fakes import FakeClock, FakeCommands, FakeProcessTable, TIER_FILES
from fakeset import default_gpus, default_sysfs, make_ctx, setup_sets

runner = CliRunner()


def cli_context(monkeypatch, world, fetcher, procs, commands):
    def default(ui):
        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), processes=procs,
                       commands=commands, clock=FakeClock())

    monkeypatch.setattr(Context, "default", staticmethod(default))


def launcher_context(world, fetcher, procs, commands):
    def make(ui):
        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), processes=procs,
                       commands=commands, clock=FakeClock())

    return make


def allow_shutdown(monkeypatch, answer=True):
    seen = []

    def ask(_self, message):
        seen.append(message)
        return answer

    monkeypatch.setattr(cli.TerminalUI, "confirm_launcher_shutdown", ask)
    return seen


def install_two_faugus(world, fetcher, tmp_path):
    ctx = make_ctx(world, fetcher)
    roots = [world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"]),
             world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])]
    games = [ctx.resolve("a"), ctx.resolve("b")]
    for game in games:
        assert install_ops.install(ctx, game, apply.Request(), yes=True).ok
    return ctx, roots, games


def clear_launch_arguments(world):
    data = json.loads((world.faugus_data / "games.json").read_text())
    for entry in data:
        entry["launch_arguments"] = ""
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))


def test_cli_install_closes_and_reopens_steam_once(monkeypatch, world):
    _m, fetcher = setup_sets(world)
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    prompts = allow_shutdown(monkeypatch)

    result = runner.invoke(cli.app, ["install", "500", "--yes"])

    assert result.exit_code == 0, result.output
    assert prompts and "Steam (account 12345)" in prompts[0]
    assert commands.calls.count(["/usr/bin/steam", "-shutdown"]) == 1
    assert commands.spawns == [["/usr/bin/steam"]]
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'


def test_cli_yes_is_not_consent_to_close_a_launcher(monkeypatch, world, tmp_path):
    _m, fetcher = setup_sets(world)
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)

    result = runner.invoke(cli.app, ["install", "g", "--yes"])

    assert result.exit_code == 1
    assert "Close the launcher yourself" in " ".join(result.output.split())
    assert commands.calls == [] and commands.spawns == []
    assert world.faugus_entry("g")["launch_arguments"] == ""
    assert GameState.load(tmp_path / "G") is None


def test_cli_declined_launcher_consent_writes_nothing(monkeypatch, world, tmp_path):
    _m, fetcher = setup_sets(world)
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    allow_shutdown(monkeypatch, answer=False)

    result = runner.invoke(cli.app, ["install", "g", "--yes"])

    assert result.exit_code == 0, result.output
    assert commands.calls == [] and commands.spawns == []
    assert world.faugus_entry("g")["launch_arguments"] == ""
    assert not (tmp_path / "G/dxgi.dll").exists()


def test_cli_dry_run_with_a_running_launcher_never_closes_it(monkeypatch, world):
    _m, fetcher = setup_sets(world)
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)

    result = runner.invoke(cli.app, ["install", "500", "--yes", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert commands.calls == [] and commands.spawns == []
    assert world.steam_launch_options("500") is None


def test_cli_repair_all_clean_uses_one_launcher_session(monkeypatch, world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    for root in roots:
        (root / "dxgi.dll").unlink()
    clear_launch_arguments(world)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    prompts = allow_shutdown(monkeypatch)

    result = runner.invoke(cli.app, ["repair", "--all", "--clean", "--yes"])

    assert result.exit_code == 0, result.output
    assert prompts and "Faugus Launcher" in prompts[0]
    assert sum(1 for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    for root, game in zip(roots, games):
        assert (root / "dxgi.dll").is_file()
        assert GameState.load(root).set == m.current
        assert "dxgi=n,b" in world.faugus_entry(game.gameid)["launch_arguments"]
    lines = [line for line in result.output.splitlines() if ": clean reinstall" in line]
    assert lines == ["Alpha: clean reinstall", "Beta: clean reinstall"]


def test_cli_repair_all_clean_stops_when_launcher_safety_is_lost(monkeypatch, world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    clear_launch_arguments(world)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    allow_shutdown(monkeypatch, answer=True)

    real = install_ops.execute_plans
    calls = {"n": 0}

    def fail_first(ctx_, plans, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise LauncherError("injected launcher safety failure")
        return real(ctx_, plans, **kwargs)

    monkeypatch.setattr(install_ops, "execute_plans", fail_first)

    result = runner.invoke(cli.app, ["repair", "--all", "--clean", "--yes"])

    assert result.exit_code == 0, result.output
    assert "injected launcher safety failure" in result.output
    assert "not run: an earlier clean repair stopped the batch" in result.output
    assert sum(1 for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    # The first game was restored by its uninstall journal; the second was left untouched.
    assert GameState.load(roots[0]) is not None
    assert GameState.load(roots[1]) is not None
    assert world.faugus_entry("a")["launch_arguments"] == ""
    assert world.faugus_entry("b")["launch_arguments"] == ""


def test_cli_update_all_uses_one_launcher_session(monkeypatch, world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    clear_launch_arguments(world)
    m.current = "t2"
    m.save(world.paths.manifest_file)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    prompts = allow_shutdown(monkeypatch)

    result = runner.invoke(cli.app, ["update", "--all", "--no-refresh", "--yes"])

    assert result.exit_code == 0, result.output
    assert prompts and "Faugus Launcher" in prompts[0]
    assert sum(1 for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    for root, game in zip(roots, games):
        assert GameState.load(root).set == "t2"
        assert "dxgi=n,b" in world.faugus_entry(game.gameid)["launch_arguments"]


def test_cli_update_named_games_uses_one_launcher_session(monkeypatch, world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    clear_launch_arguments(world)
    m.current = "t2"
    m.save(world.paths.manifest_file)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    prompts = allow_shutdown(monkeypatch)

    result = runner.invoke(cli.app, ["update", "a", "b", "--no-refresh", "--yes"])

    assert result.exit_code == 0, result.output
    assert len(prompts) == 1 and "Faugus Launcher" in prompts[0]
    assert sum(1 for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    for root, game in zip(roots, games):
        assert GameState.load(root).set == "t2"
        assert "dxgi=n,b" in world.faugus_entry(game.gameid)["launch_arguments"]


def test_cli_update_all_rebuild_mismatch_aborts_before_closing(monkeypatch, world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    clear_launch_arguments(world)
    m.current = "t2"
    m.save(world.paths.manifest_file)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    cli_context(monkeypatch, world, fetcher, procs, commands)
    allow_shutdown(monkeypatch, answer=True)

    real = components.plan_update
    seen: dict[str, int] = {}

    def build_then_change(ctx_, game, *args, **kwargs):
        seen[game.key] = seen.get(game.key, 0) + 1
        if game.key == "faugus:a" and seen[game.key] == 2:  # the rebuild after the preview
            data = json.loads((world.faugus_data / "games.json").read_text())
            data[0]["launch_arguments"] = "-changed-after-preview"
            (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
        return real(ctx_, game, *args, **kwargs)

    monkeypatch.setattr(components, "plan_update", build_then_change)

    result = runner.invoke(cli.app, ["update", "--all", "--no-refresh", "--yes"])

    assert result.exit_code == 0, result.output
    assert "changed since the preview" in result.output
    assert "not run: another game's preview changed" in result.output
    assert commands.calls == [] and commands.spawns == []
    assert world.faugus_entry("a")["launch_arguments"] == "-changed-after-preview"
    assert world.faugus_entry("b")["launch_arguments"] == ""


async def settle(app, pilot):
    for _ in range(20):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        if not any(w.is_running for w in app.workers):
            return


async def wait_for_plan(app, pilot, needle, tries=400):
    for _ in range(tries):
        await pilot.pause(0.02)
        if (isinstance(app.screen, PlanScreen) and needle in app.screen.title_text
                and app.screen.is_mounted and app.screen.query("#ok")):
            return app.screen
    raise AssertionError(f"no PlanScreen containing {needle!r}")


async def test_tui_update_all_rebuilds_and_shares_one_launcher_session(world, tmp_path):
    m, fetcher = setup_sets(world)
    ctx, roots, games = install_two_faugus(world, fetcher, tmp_path)
    clear_launch_arguments(world)
    m.current = "t2"
    m.save(world.paths.manifest_file)
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    commands = FakeCommands(procs)
    app = XemfgApp(launcher_context(world, fetcher, procs, commands))

    async with app.run_test(size=(160, 50)) as pilot:
        await settle(app, pilot)
        await pilot.click("#--content-tab-updates")
        await pilot.click("#update-all")
        plan = await wait_for_plan(app, pilot, "Update 2 install(s)?")
        assert plan.apply_label == "Close launcher and apply"
        await pilot.click("#ok")
        await settle(app, pilot)
        log = " ".join(line.text for line in app.query_one("#log").lines)

    assert "update failed" not in log
    assert sum(1 for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    for root, game in zip(roots, games):
        assert GameState.load(root).set == "t2"
        assert "dxgi=n,b" in world.faugus_entry(game.gameid)["launch_arguments"]
