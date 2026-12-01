"""Regressions for the reviewed launcher-consent, rollback, recovery and ownership defects."""
from __future__ import annotations

import json

import pytest

from xemfg.core import plan as plan_mod
from xemfg.core.launchers.control import CommandResult
from xemfg.core.launchers.session import LauncherError
from xemfg.core.ops import apply, install as install_ops, launch
from xemfg.core.ops.run import run_plans
from xemfg.core.plan import PlanError, RollbackError
from xemfg.core.state import GameState

from fakes import FakeCommands, FakeProcessTable, TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def test_clean_repair_declined_launcher_consent_mutates_nothing(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    (root / "dxgi.dll").unlink()
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["launch_arguments"] = ""
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
    before = GameState.load(root).to_dict()
    procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=False)
    result = install_ops.repair(ctx, g, clean=True, yes=True)
    assert not result.ok and "cancelled" in result.message
    assert not (root / "dxgi.dll").exists()  # the uninstall never ran
    assert world.faugus_entry("g")["launch_arguments"] == ""
    assert GameState.load(root).to_dict() == before
    assert not [c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]


def test_clean_repair_rechecks_the_preview_before_closing_the_launcher(env, tmp_path, monkeypatch):
    from xemfg.core.launchers.session import LauncherChanged

    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    (root / "dxgi.dll").unlink()
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["launch_arguments"] = 'WINEDLLOVERRIDES="dxgi=b"'
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
    procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)

    def consent_then_change(_ctx, _session):
        data = json.loads((world.faugus_data / "games.json").read_text())
        data[0]["launch_arguments"] = 'WINEDLLOVERRIDES="dxgi=disabled"'
        (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
        return True

    monkeypatch.setattr(install_ops, "confirm_launcher_shutdown", consent_then_change)
    with pytest.raises(LauncherChanged, match="changed while it was open"):
        install_ops.repair(ctx, g, clean=True, yes=True)
    assert not (root / "dxgi.dll").exists()
    assert world.faugus_entry("g")["launch_arguments"] == 'WINEDLLOVERRIDES="dxgi=disabled"'
    assert not [c for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)]


def test_rollback_refuses_to_overwrite_a_reopened_launcher(env):
    from pathlib import Path

    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    g = ctx.resolve("500")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    world.launch_opts["500"] = "-changed"
    world.write_steam()
    prep = apply.build(ctx, g, apply.Request(mode="repair"))
    before_backups = set(ctx.paths.backups_dir.glob("localconfig.vdf*"))

    def fail_after():
        procs.add_steam()  # someone opened Steam between the write and the rollback
        raise RuntimeError("later step failed")

    prep.plan.after.append(fail_after)
    with pytest.raises(RollbackError) as caught:
        prep.plan.execute()
    assert "incomplete" in str(caught.value)
    assert Path(caught.value.journal).is_dir()
    assert set(ctx.paths.backups_dir.glob("localconfig.vdf*")) - before_backups
    assert world.steam_launch_options("500").startswith('WINEDLLOVERRIDES="dxgi=n,b" %command%')


def test_rollback_refuses_to_erase_a_concurrent_config_edit(env):
    from pathlib import Path

    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    g = ctx.resolve("500")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    world.launch_opts["500"] = "-changed"
    world.write_steam()
    prep = apply.build(ctx, g, apply.Request(mode="repair"))

    def edit_then_fail():
        world.localconfig_path.write_text(world.localconfig_path.read_text().replace(
            "-changed", "-changed-plus-someone-else"))
        raise RuntimeError("later step failed")

    prep.plan.after.append(edit_then_fail)
    with pytest.raises(RollbackError) as caught:
        prep.plan.execute()
    assert Path(caught.value.journal).is_dir()
    assert "-changed-plus-someone-else" in world.localconfig_path.read_text()


def test_legacy_recovery_rechecks_steam_before_every_write(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-a")
    world.steam_game("501", "Two", TIER_FILES["native"], launch_options="-b")
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    for appid in ("500", "501"):
        install_ops.install(ctx, ctx.resolve(appid), apply.Request(), yes=True)
    world.launch_opts.update({"500": "-a", "501": "-b"})
    world.write_steam()
    for appid in ("500", "501"):
        ctx.registry.steam_queue[appid] = {
            "options": 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
            "key": f"steam:{appid}", "title": appid, "queued_at": "x"}
    ctx.registry.save()

    from xemfg.core.launchers import steam_writer
    real = steam_writer.write_launch_options
    writes = []

    def write_then_start_steam(*a, **kw):
        writes.append(a[1])
        real(*a, **kw)
        procs.add_steam()  # Steam starts after the first reconstructed write

    monkeypatch.setattr(steam_writer, "write_launch_options", write_then_start_steam)
    done = launch.apply_queued(ctx, yes=True)
    assert writes == ["500"]
    assert world.steam_launch_options("500") == 'WINEDLLOVERRIDES="dxgi=n,b" %command% -a'
    assert world.steam_launch_options("501") == "-b"
    assert set(ctx.registry.steam_queue) == {"501"}
    assert any("Steam started" in message for message in done)


def test_legacy_recovery_keeps_orphaned_entries_for_review(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    ctx.registry.steam_queue["500"] = {"options": "-anything", "key": "steam:500",
                                       "title": "One", "queued_at": "x"}
    ctx.registry.save()
    done = launch.apply_queued(ctx, yes=True)
    assert set(ctx.registry.steam_queue) == {"500"}
    assert any("no registered install" in message for message in done)


def test_foreign_steam_session_blocks_the_write(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    procs.add(["/usr/bin/steam"], uid=9999)
    ctx = make_ctx(world, f, processes=procs)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    with pytest.raises(LauncherError, match="another steam process"):
        run_plans(ctx, [prep.plan], yes=True)
    assert world.steam_launch_options("500") == "-dx12"
    assert ctx.fake_commands.calls == []


def test_same_user_in_another_login_session_blocks_the_write(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    procs.add(["/usr/bin/steam"], session=7)
    ctx = make_ctx(world, f, processes=procs)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    with pytest.raises(LauncherError, match="another steam process"):
        run_plans(ctx, [prep.plan], yes=True)
    assert world.steam_launch_options("500") == "-dx12"


def test_flatpak_faugus_hidden_behind_a_host_executable_is_not_closed(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True, flatpak=True, exe="/usr/bin/python3")
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    with pytest.raises(LauncherError, match="Flatpak"):
        run_plans(ctx, [prep.plan], yes=True)
    assert ctx.fake_commands.calls == []


def test_steam_with_only_helper_processes_is_not_closed(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add(["/usr/bin/steamwebhelper"])
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    with pytest.raises(LauncherError, match="main Steam session"):
        run_plans(ctx, [prep.plan], yes=True)
    assert ctx.fake_commands.calls == []


def test_faugus_bus_owner_must_match_the_verified_process(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)

    class WrongOwner(FakeCommands):
        def _dbus_reply(self, argv):
            if argv[-1] == "io.github.Faugus.faugus-launcher.Tray":
                return CommandResult(tuple(argv), 0, "(':1.99999',)\n", "")
            return super()._dbus_reply(argv)

    commands = WrongOwner(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    with pytest.raises(LauncherError, match="owned by pid"):
        run_plans(ctx, [prep.plan], yes=True)
    assert not [c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]


def test_faugus_without_the_quit_method_is_left_running(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)

    class NoQuit(FakeCommands):
        def run(self, argv, timeout=None):
            if list(argv)[1:2] == ["introspect"]:
                self.calls.append(list(argv))
                return CommandResult(tuple(argv), 0, "interface io.github.Faugus.Tray {\n}\n", "")
            return super().run(argv, timeout)

    commands = NoQuit(procs)
    ctx = make_ctx(world, f, processes=procs, commands=commands, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    with pytest.raises(LauncherError, match="does not expose"):
        run_plans(ctx, [prep.plan], yes=True)
    assert not [c for c in commands.calls if any(a.endswith("Tray.Quit") for a in c)]


def test_steam_accounts_without_an_app_entry_are_ambiguous(env):
    from xemfg.core import vdf

    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    world.launch_opts.pop("500", None)
    world.write_steam()  # no account has an entry for app 500
    for account in ("99998", "99999"):
        cfg = world.steam_root / f"userdata/{account}/config"
        cfg.mkdir(parents=True)
        (cfg / "localconfig.vdf").write_text(vdf.dumps(
            {"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": {
                "10": {"LastPlayed": "1"}}}}}}}))
    ctx = make_ctx(world, f)
    with pytest.raises(LauncherError, match="will not guess"):
        apply.build(ctx, ctx.resolve("500"), apply.Request())


def test_steam_account_without_an_app_entry_uses_the_verified_current_login(env):
    from xemfg.core import vdf

    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"])
    world.launch_opts.pop("500", None)
    world.write_steam()
    for account in ("99998", "99999"):
        cfg = world.steam_root / f"userdata/{account}/config"
        cfg.mkdir(parents=True)
        (cfg / "localconfig.vdf").write_text(vdf.dumps(
            {"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": {
                "10": {"LastPlayed": "1"}}}}}}}))
    steamid = str(76561197960265728 + 99999)
    world.steam_root.joinpath("config").mkdir(parents=True, exist_ok=True)
    (world.steam_root / "config/loginusers.vdf").write_text(vdf.dumps(
        {"users": {steamid: {"MostRecent": "1"}}}))
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert prep.plan.launch_changes[0].target.account == "99999"


def test_batch_install_aborts_when_the_rebuilt_launch_change_differs(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-before")
    ctx = make_ctx(world, f)
    real = apply.build
    calls = {"n": 0}

    def build_then_flush(ctx_, game, req, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # the rebuild after the preview sees a new launch text
            world.launch_opts["500"] = "-after-the-preview"
            world.write_steam()
        return real(ctx_, game, req, **kw)

    monkeypatch.setattr(install_ops.apply, "build", build_then_flush)
    results = install_ops.install_batch(ctx, [ctx.resolve("500")], apply.Request(), yes=True)
    assert len(results) == 1 and not results[0].ok
    assert "changed since the preview" in results[0].message
    assert not (world.steam_root / "steamapps/common/One/dxgi.dll").exists()
    assert world.steam_launch_options("500") == "-after-the-preview"


def test_direct_plan_execution_without_a_session_fails_closed(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    prep.plan.launcher_session = None
    with pytest.raises(PlanError, match="launcher session"):
        prep.plan.execute()
    assert world.steam_launch_options("500") == "-dx12"
    assert not (world.steam_root / "steamapps/common/One/dxgi.dll").exists()


@pytest.mark.parametrize('runner', ['run_plans', 'execute_plans'])
def test_batch_runner_preserves_empty_plan_positions(env, tmp_path, runner):
    from xemfg.core.ops import run
    from xemfg.core.plan import Plan

    world, m, f = env
    ctx = make_ctx(world, f)
    empty = Plan('nothing to change')
    write = Plan('repair second game')
    dest = tmp_path / 'repaired'
    write.write(dest, b'fixed')
    execute = getattr(run, runner)
    kwargs = {'yes': True} if runner == 'run_plans' else {}
    assert execute(ctx, [empty, write, empty], **kwargs) == [False, True, False]
    assert dest.read_bytes() == b'fixed'
    assert execute(ctx, [empty, empty], **kwargs) == [False, False]
    assert ctx.fake_commands.calls == []


def test_batch_repair_attributes_results_to_the_correct_game(env, monkeypatch):
    from xemfg.core.plan import Plan

    world, m, f = env
    world.steam_game('500', 'One', TIER_FILES['native'])
    world.steam_game('501', 'Two', TIER_FILES['native'])
    ctx = make_ctx(world, f)
    games = [ctx.resolve('500'), ctx.resolve('501')]
    for g in games:
        install_ops.install(ctx, g, apply.Request(), yes=True)
    second = games[1].exe.parent / 'dxgi.dll'
    second.unlink()
    real = apply.build

    def build(ctx_, game, req, **kw):
        prep = real(ctx_, game, req, **kw)
        if game.key == games[0].key:
            prep.plan = Plan('nothing to repair')
        return prep

    monkeypatch.setattr(install_ops.apply, 'build', build)
    results = install_ops.repair_batch(ctx, games, yes=True)
    assert [(r.game.key, r.ok, r.message) for r in results] == [
        (games[0].key, True, 'nothing to repair'),
        (games[1].key, True, 'repaired')]
    assert second.is_file()


@pytest.mark.parametrize('identity', [{'uid': 9999}, {'session': 7}])
@pytest.mark.parametrize('timing', ['before_recovery', 'during_confirmation'])
def test_legacy_recovery_refuses_foreign_steam_sessions(env, monkeypatch, identity, timing):
    from xemfg.core.ops.common import OpError

    world, m, f = env
    world.steam_game('500', 'One', TIER_FILES['native'], launch_options='-original')
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    install_ops.install(ctx, ctx.resolve('500'), apply.Request(), yes=True)
    world.launch_opts['500'] = '-original'
    world.write_steam()
    ctx.registry.steam_queue['500'] = {
        'options': 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
        'key': 'steam:500', 'title': 'One', 'queued_at': 'x'}
    ctx.registry.save()
    before = world.localconfig_path.read_bytes()
    if timing == 'before_recovery':
        procs.add(['/usr/bin/steam'], **identity)
        with pytest.raises(OpError, match='Steam is still running'):
            launch.apply_queued(ctx, yes=True)
    else:
        def confirm(_message):
            procs.add(['/usr/bin/steam'], **identity)
            return True
        monkeypatch.setattr(ctx.ui, 'confirm', confirm)
        done = launch.apply_queued(ctx)
        assert any('kept for review' in message for message in done)
    assert world.localconfig_path.read_bytes() == before
    assert set(ctx.registry.steam_queue) == {'500'}
    assert ctx.fake_commands.calls == []


def test_later_batch_item_does_not_erase_an_external_registry_edit(env, tmp_path, monkeypatch):
    from xemfg.core.state import GameState

    world, m, f = env
    roots = [world.faugus_game('a', 'Alpha', tmp_path / 'A', TIER_FILES['native']),
             world.faugus_game('b', 'Beta', tmp_path / 'B', TIER_FILES['native'])]
    ctx = make_ctx(world, f)
    games = [ctx.resolve('a'), ctx.resolve('b')]
    for game in games:
        assert install_ops.install(ctx, game, apply.Request(), yes=True).ok
    m.current = 't2'
    m.set_latest_from('t2')
    m.save(world.paths.manifest_file)
    ctx.reload_manifest()

    real_do = plan_mod.Plan._do
    injected = {'done': False}

    def do_then_edit(self, op, jfile, undo):
        real_do(self, op, jfile, undo)
        if not injected['done'] and op.kind in ('copy', 'write') and op.dest.is_relative_to(roots[1]):
            injected['done'] = True  # an external writer adds a queue entry mid-operation
            data = json.loads(world.paths.registry_file.read_text())
            data.setdefault('steam_queue', {})['external'] = {
                'options': '-external', 'key': 'faugus:b', 'title': 'external', 'queued_at': 'x'}
            world.paths.registry_file.write_text(json.dumps(data, indent=2))

    monkeypatch.setattr(plan_mod.Plan, '_do', do_then_edit)
    results = install_ops.update_batch(ctx, games, yes=True)

    assert injected['done']
    assert results[0].ok
    assert not results[1].ok
    data = json.loads(world.paths.registry_file.read_text())
    assert data['steam_queue']['external']['options'] == '-external'
    assert GameState.load(roots[1]).set == 't1'  # the failed item rolled its files back
    assert any('registry.json changed since the plan was built' in message for message in ctx.ui.messages)


def test_registry_rollback_keeps_newer_external_bytes(env, tmp_path):
    world, m, f = env
    root = world.faugus_game('g', 'Game', tmp_path / 'G', TIER_FILES['native'])
    ctx = make_ctx(world, f)
    g = ctx.resolve('g')
    assert install_ops.install(ctx, g, apply.Request(), yes=True).ok
    (root / 'dxgi.dll').unlink()
    prep = apply.build(ctx, g, apply.Request(mode='repair'))

    def edit_then_fail():
        data = json.loads(world.paths.registry_file.read_text())
        data.setdefault('steam_queue', {})['external'] = {
            'options': '-external', 'key': 'faugus:g', 'title': 'external', 'queued_at': 'x'}
        world.paths.registry_file.write_text(json.dumps(data, indent=2))
        raise RuntimeError('later step failed')

    prep.plan.after.append(edit_then_fail)
    with pytest.raises(RollbackError) as caught:
        prep.plan.execute()

    assert 'incomplete' in str(caught.value)
    data = json.loads(world.paths.registry_file.read_text())
    assert data['steam_queue']['external']['options'] == '-external'
    assert not (root / 'dxgi.dll').exists()  # the game files were still rolled back


def test_legacy_steam_recovery_preserves_unrelated_non_utf8_bytes(env):
    from xemfg.core.launchers import steam_writer

    world, m, f = env
    world.steam_game('500', 'One', TIER_FILES['native'], launch_options='-a')
    ctx = make_ctx(world, f)
    assert install_ops.install(ctx, ctx.resolve('500'), apply.Request(), yes=True).ok
    world.launch_opts['500'] = '-a'
    world.write_steam()
    config = world.localconfig_path
    config.write_bytes(b'// unrelated \xff byte\n' + config.read_bytes())
    ctx.registry.steam_queue['500'] = {
        'options': 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
        'key': 'steam:500', 'title': 'One', 'queued_at': 'x'}
    ctx.registry.save()

    done = launch.apply_queued(ctx, yes=True)

    assert any('dxgi=n,b' in message for message in done)
    after = config.read_bytes()
    assert b'\xff' in after
    assert b'\xef\xbf\xbd' not in after  # no replaced byte was written back
    assert steam_writer.read_launch_options(config, '500') == \
        'WINEDLLOVERRIDES="dxgi=n,b" %command% -a'
    assert set(ctx.registry.steam_queue) == set()
