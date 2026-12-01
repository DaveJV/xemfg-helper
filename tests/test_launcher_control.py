"""Process classification, consent-bound identities and graceful reopen control."""
from __future__ import annotations

import pytest

from xemfg.core.launchers.control import (
    CommandResult,
    faugus_instances,
    faugus_process_kind_of,
    foreign_launcher_processes,
    is_flatpak_process,
    steam_instances,
    steam_process_kind,
)
from xemfg.core.launchers.session import LauncherChanged, LauncherError
from xemfg.core.ops import apply
from xemfg.core.ops.run import execute_plans, launcher_consent_session, run_plans

from fakes import FakeCommands, FakeProcessTable, TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def test_empty_argv_process_is_never_misclassified(world):
    procs = FakeProcessTable(world.tmp)
    empty = procs.add([])
    steam = procs.add_steam()
    tray, _ = procs.add_faugus(tray_only=True)
    foreign = procs.add([], uid=9999)

    assert steam_process_kind(empty) is None
    assert faugus_process_kind_of(empty) is None
    assert is_flatpak_process(empty) is False
    assert [i.pid for i in steam_instances(procs)] == [steam.pid]
    assert [i.pid for i in faugus_instances(procs)] == [tray.pid]
    # The unclassifiable empty-argv processes never look like a foreign launcher either.
    assert foreign_launcher_processes(procs, "steam") == []
    assert foreign_launcher_processes(procs, "faugus") == []
    assert foreign.pid not in {i.pid for i in steam_instances(procs)}


def test_faugus_game_started_during_dbus_probes_blocks_quit(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    injected = {"game": False}

    class GameStartsDuringProbes(FakeCommands):
        def run(self, argv, timeout=None):
            if list(argv)[1:2] == ["introspect"] and not injected["game"]:
                injected["game"] = True
                procs.add_runner(cwd=root)
            return super().run(argv, timeout)

    commands = GameStartsDuringProbes(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    with pytest.raises(LauncherError, match="game"):
        run_plans(ctx, [prep.plan], yes=True)
    assert injected["game"]
    assert not [c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_replacement_steam_instance_is_not_closed_on_old_consent(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    original = procs.add_steam()
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    session = prep.plan.launcher_session
    assert session.needs_close()
    session.approve()

    procs.remove_launcher("steam")
    replacement = procs.add_steam()
    assert replacement.pid != original.pid
    with pytest.raises(LauncherChanged, match="changed after you approved"):
        session.close()
    assert [p.pid for p in procs.list()] == [replacement.pid]
    assert [c for c in ctx.fake_commands.calls if c == ["/usr/bin/steam", "-shutdown"]] == []
    assert world.steam_launch_options("500") is None


def test_reopen_uses_one_non_killing_spawn_and_confirms_long_lived_launcher(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    commands = FakeCommands(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]

    assert commands.spawns == [["/usr/bin/steam"]]
    # Reopen went through spawn, never the blocking/killing run path.
    assert commands.calls.count(["/usr/bin/steam"]) == 1
    assert any(i.kind == "steam" for i in steam_instances(procs))
    assert "reopened steam" in ctx.ui.messages
    # A second finish must never open another copy.
    prep.plan.launcher_session.finish(True)
    assert commands.spawns == [["/usr/bin/steam"]]


def test_reopen_spawn_failure_warns_without_claiming_success(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()

    class ReopenFails(FakeCommands):
        def spawn(self, argv):
            argv = list(argv)
            self.calls.append(argv)
            self.spawns.append(argv)
            return CommandResult(tuple(argv), 127, "", "/usr/bin/steam not found")

    commands = ReopenFails(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    assert any("WARN:" in msg and "could not be reopened" in msg for msg in ctx.ui.messages)
    assert "reopened steam" not in ctx.ui.messages


def test_reopen_unconfirmed_is_a_separate_warning(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()

    class SilentSpawn(FakeCommands):
        def spawn(self, argv):
            argv = list(argv)
            self.calls.append(argv)
            self.spawns.append(argv)
            return CommandResult(tuple(argv), 0)  # accepted, but the launcher never appears

    commands = SilentSpawn(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert run_plans(ctx, [prep.plan], yes=True) == [True]
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command%'
    assert commands.spawns == [["/usr/bin/steam"]]
    assert any("WARN:" in msg and "could not confirm" in msg for msg in ctx.ui.messages)
    assert "reopened steam" not in ctx.ui.messages


def test_consent_snapshot_survives_install_rebuild(env, tmp_path):
    """The TUI rebuilds install plans after consent; the preview snapshot must still bind."""
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    preview = apply.build(ctx, ctx.resolve("g"), apply.Request())
    session = launcher_consent_session(ctx, [preview.plan])
    assert session is not None and session.needs_close()

    rebuilt = apply.build(ctx, ctx.resolve("g"), apply.Request())
    rebuilt.plan.launcher_session = session
    procs.remove_launcher("faugus")
    procs.add_faugus(tray_only=True)  # a replacement during the confirmation modal

    with pytest.raises(LauncherChanged, match="changed after you approved"):
        execute_plans(ctx, [rebuilt.plan], approved=True)
    assert not [c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert ctx.fake_commands.spawns == []
    assert not (root / "dxgi.dll").exists()
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_late_launcher_is_not_preapproved(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=False)
    preview = apply.build(ctx, ctx.resolve("g"), apply.Request())
    session = launcher_consent_session(ctx, [preview.plan])
    assert session is not None and not session.needs_close()

    procs.add_faugus(tray_only=True)  # appeared after the preview
    assert execute_plans(ctx, [preview.plan], approved=False) == [False]
    assert "cancelled: the launcher was left open" in ctx.ui.messages
    assert not [c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]
    assert ctx.fake_commands.spawns == []
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_late_launcher_gets_a_fresh_confirmation(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    preview = apply.build(ctx, ctx.resolve("g"), apply.Request())
    session = launcher_consent_session(ctx, [preview.plan])
    assert session is not None and not session.needs_close()

    procs.add_faugus(tray_only=True)
    assert execute_plans(ctx, [preview.plan], approved=False) == [True]
    assert len([c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]) == 1
    assert ctx.fake_commands.spawns == [["/usr/bin/faugus-launcher", "--hide"]]
    assert "dxgi=n,b" in world.faugus_entry("g")["launch_arguments"]


@pytest.mark.parametrize('launcher', ['steam', 'faugus'])
def test_late_replacement_during_fresh_confirmation_is_rejected(env, tmp_path, monkeypatch, launcher):
    world, m, f = env
    if launcher == 'steam':
        root = world.steam_game('500', 'One', TIER_FILES['native'])
        key = '500'
    else:
        root = world.faugus_game('g', 'Game', tmp_path / 'G', TIER_FILES['native'])
        key = 'g'
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    preview = apply.build(ctx, ctx.resolve(key), apply.Request())
    session = launcher_consent_session(ctx, [preview.plan])
    assert session is not None and not session.needs_close()
    add = procs.add_steam if launcher == 'steam' else lambda: procs.add_faugus(tray_only=True)
    add()
    def replace_during_confirmation(_message):
        procs.remove_launcher(launcher)
        add()
        return True
    monkeypatch.setattr(ctx.ui, 'confirm_launcher_shutdown', replace_during_confirmation)
    with pytest.raises(LauncherChanged, match='changed after you approved'):
        execute_plans(ctx, [preview.plan], approved=False)
    assert ctx.fake_commands.calls == []
    assert ctx.fake_commands.spawns == []
    assert not (root / 'dxgi.dll').exists()
    if launcher == 'steam':
        assert world.steam_launch_options(key) is None
    else:
        assert world.faugus_entry(key)['launch_arguments'] == ''


def test_journal_creation_failure_reopens_launcher(env, monkeypatch):
    from xemfg.core import plan
    world, m, f = env
    root = world.steam_game('500', 'One', TIER_FILES['native'])
    procs = FakeProcessTable(world.tmp)
    procs.add_steam()
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve('500'), apply.Request())
    def fail_journal(*args, **kwargs):
        raise OSError('injected journal failure')
    monkeypatch.setattr(plan.tempfile, 'mkdtemp', fail_journal)
    with pytest.raises(OSError, match='injected journal failure'):
        run_plans(ctx, [prep.plan], yes=True)
    assert ctx.fake_commands.calls.count(['/usr/bin/steam', '-shutdown']) == 1
    assert ctx.fake_commands.spawns == [['/usr/bin/steam']]
    assert steam_instances(procs)
    assert not (root / 'dxgi.dll').exists()
    assert world.steam_launch_options('500') is None
