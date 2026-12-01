"""Launcher session regressions: process control, consent, freshness and legacy recovery."""
from __future__ import annotations

import json

import pytest

from xemfg.core import vdf
from xemfg.core.launchers import faugus_writer, steam_writer
from xemfg.core.launchers.session import LauncherChanged, LauncherError, LauncherTimeout
from xemfg.core.ops import apply, install as ops, launch, uninstall
from xemfg.core.ops.run import run_plans
from xemfg.core.state import GameState

from fakes import FakeCommands, FakeProcessTable, TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def _steam_plan(world, fetcher, appid="500", **ctx_kw):
    ctx = make_ctx(world, fetcher, **ctx_kw)
    g = ctx.resolve(appid)
    return ctx, apply.build(ctx, g, apply.Request())


def test_steam_batch_closes_once_reopens_once(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    world.steam_game("501", "Two", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    games = [ctx.resolve("500"), ctx.resolve("501")]
    results = ops.install_batch(ctx, games, apply.Request(), yes=True)
    assert all(r.ok for r in results)
    cmds = ctx.fake_commands.calls
    assert cmds.count(["/usr/bin/steam", "-shutdown"]) == 1
    assert cmds.count(["/usr/bin/steam"]) == 1
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    assert world.steam_launch_options("501") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    assert any("account 12345" in c for c in ctx.ui.confirms)


def test_steam_without_consent_leaves_launcher_and_config_alone(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx, prep = _steam_plan(world, f, processes=procs)  # shutdown_answer is None
    assert run_plans(ctx, [prep.plan], yes=True) == [False]
    assert ctx.fake_commands.calls == []
    assert world.steam_launch_options("500") == "-dx12"
    assert not world.paths.registry_file.exists()


def test_faugus_tray_uses_quit_and_reopens_hidden(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    tray, _ = procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    quit_calls = [c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert len(quit_calls) == 1
    assert quit_calls[0][-1] == "io.github.Faugus.Tray.Quit"
    assert quit_calls[0][quit_calls[0].index("--dest") + 1] == f":1.{tray.pid}"
    assert ["/usr/bin/faugus-launcher", "--hide"] in ctx.fake_commands.calls
    assert "dxgi=n,b" in world.faugus_entry("g")["launch_arguments"]


def test_faugus_standalone_ui_uses_the_gtk_quit_action(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add(["/usr/bin/python3", "-m", "faugus.launcher"])
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    call = [c for c in ctx.fake_commands.calls if any("org.gtk.Actions.Activate" in a for a in c)][0]
    assert call[-3:] == ["quit", "[]", "{}"]
    assert ["/usr/bin/faugus-launcher"] in ctx.fake_commands.calls


def test_known_game_running_refuses_to_close(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    procs.add_runner(cwd=root)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    with pytest.raises(LauncherError, match="game runner|game process"):
        run_plans(ctx, [prep.plan], yes=True)
    assert not [c for c in ctx.fake_commands.calls if "Tray.Quit" in c]
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_close_timeout_is_bounded_and_reports_retry(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    commands = FakeCommands(procs, close_works=False)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    with pytest.raises(LauncherTimeout, match="retry"):
        run_plans(ctx, [prep.plan], yes=True)
    assert [c for c in commands.calls if c == ["/usr/bin/steam", "-shutdown"]]
    assert commands.opened() == []


def test_unrelated_edits_flushed_on_exit_are_preserved(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx, prep = _steam_plan(world, f, processes=procs, shutdown_answer=True)
    # simulate Steam flushing an unrelated setting on exit
    raw = world.localconfig_path.read_text()
    world.localconfig_path.write_text(raw.replace('"LastPlayed"\t\t"1"', '"LastPlayed"\t\t"999"'))
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    text = world.localconfig_path.read_text()
    assert '"LastPlayed"\t\t"999"' in text
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command% -dx12'


def test_material_launch_change_aborts_and_reopens(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options='WINEDLLOVERRIDES="dxgi=b" -dx12')
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx, prep = _steam_plan(world, f, processes=procs, shutdown_answer=True)
    # user changed the very override xemfg manages while the launcher was open
    raw = world.localconfig_path.read_text()
    world.localconfig_path.write_text(raw.replace('WINEDLLOVERRIDES=\\"dxgi=b\\"', 'WINEDLLOVERRIDES=\\"dxgi=n\\"'))
    with pytest.raises(LauncherChanged, match="changed while it was open"):
        run_plans(ctx, [prep.plan], yes=True)
    assert 'WINEDLLOVERRIDES=\\"dxgi=n\\"' in world.localconfig_path.read_text()
    assert ["/usr/bin/steam"] in ctx.fake_commands.calls  # closed, then reopened safely


def test_launcher_opened_after_preview_is_not_closed_by_direct_execute(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx, prep = _steam_plan(world, f, processes=procs)
    procs.add_steam()  # appeared after the preview
    with pytest.raises(LauncherError, match="Close and reopen"):
        prep.plan.execute()
    assert world.steam_launch_options("500") in (None, "")
    assert ctx.fake_commands.calls == []


def test_steam_account_is_pinned_instead_of_userdata_order(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    prep.plan.execute()
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    # a second, newer account appears with the same game; the recorded account must still win
    other = world.steam_root / "userdata/99999/config"
    other.mkdir(parents=True)
    other.joinpath("localconfig.vdf").write_text(vdf.dumps(
        {"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": {
            "500": {"LastPlayed": "1", "LaunchOptions": "-old"}}}}}}}))
    import os, time
    os.utime(other / "localconfig.vdf", (time.time() + 100, time.time() + 100))
    world.localconfig_path.write_text(world.localconfig_path.read_text().replace(
        'WINEDLLOVERRIDES=\\"dxgi=n,b\\" %command%', '-broken'))
    prep2 = apply.build(ctx, prep.game, apply.Request(mode="repair"))
    assert prep2.plan.launch_changes[0].target.account == "12345"
    prep2.plan.execute()
    assert world.steam_launch_options("500").startswith('WINEDLLOVERRIDES="dxgi=n,b" %command%')
    assert '"-old"' in (other / "localconfig.vdf").read_text()


def test_ambiguous_steam_account_refuses_to_guess(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-one")
    other = world.steam_root / "userdata/99999/config"
    other.mkdir(parents=True)
    other.joinpath("localconfig.vdf").write_text(vdf.dumps(
        {"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": {
            "500": {"LastPlayed": "1", "LaunchOptions": "-old"}}}}}}}))
    ctx = make_ctx(world, f)
    with pytest.raises(LauncherError, match="several Steam accounts"):
        apply.build(ctx, ctx.resolve("500"), apply.Request())


def test_replaced_faugus_entry_aborts_without_writing(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    ctx, prep = None, None
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["path"] = str(tmp_path / "elsewhere/Game.exe")
    (world.faugus_data / "games.json").write_text(json.dumps(data))
    with pytest.raises(LauncherChanged, match="points somewhere else"):
        run_plans(ctx, [prep.plan], yes=True)
    assert ["/usr/bin/faugus-launcher", "--hide"] in ctx.fake_commands.calls


def test_legacy_queue_is_recovered_only_after_verified_write(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    ops.install(ctx, ctx.resolve("500"), apply.Request(), yes=True)
    # 0.3.0 queued this while Steam was open and never wrote it; the queued text is now stale.
    world.launch_opts["500"] = "-dx12"
    world.write_steam()
    ctx.registry.steam_queue["500"] = {"options": 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
                                       "key": "steam:500", "title": "One", "queued_at": "x"}
    ctx.registry.save()
    done = launch.apply_queued(ctx, yes=True)
    assert any("One:" in d for d in done)
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command% -dx12'
    assert "-stale" not in world.steam_launch_options("500")
    assert ctx.registry.steam_queue == {}


def test_uninstall_without_launch_change_keeps_legacy_queue(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    ops.install(ctx, ctx.resolve("g"), apply.Request(), yes=True)
    state = GameState.load(root)
    state.launch.target = None  # a game with no launcher entry
    state.save(root)
    ctx.registry.steam_queue["g"] = {"options": "keep-me", "key": "faugus:g", "title": "Game"}
    ctx.registry.save()
    uninstall.uninstall(ctx, ctx.resolve("g"), yes=True)
    assert ctx.registry.steam_queue["g"]["options"] == "keep-me"


def test_no_launch_option_operation_never_touches_launchers(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    g = ctx.resolve("g")
    ops.install(ctx, g, apply.Request(), yes=True)
    before = len(ctx.fake_commands.calls)
    # repair with nothing to change must not close or reopen the launcher
    ops.repair(ctx, g, yes=True)
    assert ctx.fake_commands.calls == ctx.fake_commands.calls[:before]


def test_byte_preserving_edits_keep_unrelated_text():
    raw = vdf.dumps({"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": {
        "500": {"LastPlayed": "1", "LaunchOptions": "-old"}}}}}}})
    edited = steam_writer.edit_launch_options(raw, "500", "-new")
    assert '"LastPlayed"\t\t"1"' in edited and '"-new"' in edited
    assert vdf.loads(edited)["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]["500"]["LaunchOptions"] == "-new"

    games = json.dumps([{"gameid": "g", "title": "Game", "launch_arguments": "old",
                         "game_arguments": "--keep", "extra": {"nested": True}}], indent=4)
    edited = faugus_writer.edit_launch_args(games, "g", "new")
    data = json.loads(edited)
    assert data[0]["launch_arguments"] == "new"
    assert data[0]["game_arguments"] == "--keep" and data[0]["extra"] == {"nested": True}
    assert '"nested": true' in edited


def test_uninstall_closes_and_reopens_once(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    ops.install(ctx, ctx.resolve("g"), apply.Request(), yes=True)
    before = len(ctx.fake_commands.calls)
    procs.add_faugus(tray_only=True)
    assert uninstall.uninstall(ctx, ctx.resolve("g"), yes=True)
    calls = ctx.fake_commands.calls[before:]
    assert sum(1 for c in calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_dry_run_with_running_launcher_never_closes(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx, prep = _steam_plan(world, f, processes=procs)  # no shutdown consent needed for a dry run
    assert run_plans(ctx, [prep.plan], dry_run=True) == [False]
    assert ctx.fake_commands.calls == []
    assert world.steam_launch_options("500") is None


def test_flatpak_launcher_is_not_closed_with_native_commands(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam(flatpak=True)
    ctx, prep = _steam_plan(world, f, processes=procs, shutdown_answer=True)
    with pytest.raises(LauncherError, match="Flatpak"):
        run_plans(ctx, [prep.plan], yes=True)
    assert ctx.fake_commands.calls == []


def test_backup_daemon_is_not_closed_or_treated_as_the_ui(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add(["/usr/bin/python3", "-m", "faugus.backup_daemon", "--daemon"])
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    assert ctx.fake_commands.calls == []  # no UI to close; the daemon is untouched
    assert any("backup_daemon" in " ".join(p.argv) for p in procs.procs)


def test_reopen_failure_is_reported_but_changes_stand(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()

    class ReopenFails(FakeCommands):
        def spawn(self, argv):
            self.calls.append(list(argv))
            self.spawns.append(list(argv))
            from xemfg.core.launchers.control import CommandResult
            return CommandResult(tuple(argv), 1, "", "boom")

    commands = ReopenFails(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    assert any("could not be reopened" in m for m in ctx.ui.messages)


def test_already_reopened_launcher_is_not_opened_again(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx, prep = _steam_plan(world, f, processes=procs, shutdown_answer=True)
    session = prep.plan.launcher_session
    session._closed["steam"] = __import__("xemfg.core.launchers.session", fromlist=["_Closed"])._Closed(
        "steam", ["/usr/bin/steam"])
    procs.add_steam()  # someone opened Steam while the operation was running
    session.finish(True)
    assert ctx.fake_commands.calls == []


def test_faugus_launch_arguments_is_added_byte_preservingly_when_missing():
    games = json.dumps([{"gameid": "g", "title": "Game", "game_arguments": "--keep"}], indent=4)
    edited = faugus_writer.edit_launch_args(games, "g", 'WINEDLLOVERRIDES="dxgi=n,b"')
    data = json.loads(edited)
    assert data[0]["launch_arguments"] == 'WINEDLLOVERRIDES="dxgi=n,b"'
    assert data[0]["game_arguments"] == "--keep"


def test_clean_repair_is_one_operation_and_reopens_once(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    ops.install(ctx, ctx.resolve("g"), apply.Request(), yes=True)
    # drift both the managed file and the launch override, then keep Faugus open
    (root / "dxgi.dll").unlink()
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["launch_arguments"] = ""
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
    procs.add_faugus(tray_only=True)
    before = len(ctx.fake_commands.calls)
    r = ops.repair(ctx, ctx.resolve("g"), clean=True, yes=True)
    assert r.ok
    calls = ctx.fake_commands.calls[before:]
    assert sum(1 for c in calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
    assert (root / "dxgi.dll").is_file()
    assert 'dxgi=n,b' in world.faugus_entry("g")["launch_arguments"]


def test_clean_repair_restores_the_original_install_when_phase_two_fails(env, tmp_path, monkeypatch):
    from xemfg.core.ops import install as install_ops

    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    ops.install(ctx, g, apply.Request(), yes=True)
    original = (root / "dxgi.dll").read_bytes()
    real = apply.build
    calls = {"n": 0}

    def fail_second(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("phase two failed")
        return real(*a, **kw)

    monkeypatch.setattr(install_ops.apply, "build", fail_second)
    with pytest.raises(RuntimeError, match="phase two failed"):
        install_ops.repair(ctx, g, clean=True, yes=True)
    assert (root / "dxgi.dll").read_bytes() == original
    assert GameState.load(root) is not None


def test_swap_uses_the_same_launcher_session(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    g = ctx.resolve("g")
    ops.install(ctx, g, apply.Request(), yes=True)
    procs.add_faugus(tray_only=True)
    from xemfg.core.ops import fsr4swap

    before = len(ctx.fake_commands.calls)
    results = fsr4swap.swap(ctx, [g], "nightly", yes=True)
    assert results and results[0].ok
    # the DLL changes, but the launch override does not: the open launcher is left alone
    assert ctx.fake_commands.calls == ctx.fake_commands.calls[:before]


def test_repair_batch_uses_one_launcher_session(env, tmp_path):
    world, m, f = env
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    games = [ctx.resolve("a"), ctx.resolve("b")]
    for g in games:
        ops.install(ctx, g, apply.Request(), yes=True)
    # make both need a repair
    for g in games:
        (g.exe.parent / "dxgi.dll").unlink()
    data = json.loads((world.faugus_data / "games.json").read_text())
    for entry in data:
        entry["launch_arguments"] = ""
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
    procs.add_faugus(tray_only=True)
    before = len(ctx.fake_commands.calls)
    results = ops.repair_batch(ctx, games, yes=True)
    assert all(r.ok for r in results)
    calls = ctx.fake_commands.calls[before:]
    assert sum(1 for c in calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1
