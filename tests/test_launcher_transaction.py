"""One journal for game files, launch config, state, registry and the legacy queue.

These tests inject failures at each staged write and at journal creation, and cover the
guards around rollback when a launcher or a newer config appears meanwhile.
"""
from __future__ import annotations

import json

import pytest

from xemfg.core import plan as plan_mod
from xemfg.core.gpu import GpuChoice
from xemfg.core.launchers import steam_writer
from xemfg.core.launchers.session import LauncherChanged
from xemfg.core.ops import apply, install as install_ops, launch, uninstall
from xemfg.core.ops.common import OpError
from xemfg.core.ops.run import run_plans
from xemfg.core.launchers.session import LauncherError
from xemfg.core.plan import Plan, RollbackError, StalePlanError
from xemfg.core.registry import Registry
from xemfg.core.state import GameState

from fakes import FakeProcessTable, TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def faugus_bytes(world) -> bytes:
    return (world.faugus_data / "games.json").read_bytes()


def registry_bytes(world) -> bytes | None:
    path = world.paths.registry_file
    return path.read_bytes() if path.exists() else None


def test_failed_install_restores_game_launch_state_registry_and_queue(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    # A legacy queue entry must be journaled with the install, not dropped early.
    ctx.registry.steam_queue["g"] = {"options": "queued", "key": "faugus:g", "title": "Game"}
    ctx.registry.save()

    before_root = tree(root)
    before_launch = faugus_bytes(world)
    before_registry = registry_bytes(world)
    real_write = plan_mod.atomic_write_bytes
    calls = []

    def fail_on(index):
        def flaky(path, data, **kwargs):
            calls.append(path)
            if len(calls) == index:
                raise OSError("injected staged write failure")
            real_write(path, data, **kwargs)

        return flaky

    # state.json, registry.json, launch config (no schema 1 backup on a fresh install)
    for fail_at in (1, 2, 3):
        calls.clear()
        monkeypatch.setattr(plan_mod, "atomic_write_bytes", fail_on(fail_at))
        with pytest.raises(OSError, match="injected staged write failure"):
            install_ops.install(ctx, g, apply.Request(), yes=True)

        assert tree(root) == before_root
        assert faugus_bytes(world) == before_launch
        assert registry_bytes(world) == before_registry
        assert GameState.load(root) is None
        assert ctx.registry.get("faugus:g") is None
        assert ctx.registry.steam_queue["g"]["options"] == "queued"


def test_successful_install_publishes_state_and_registry_only_after_verification(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    prep = apply.build(ctx, g, apply.Request())
    assert [sw.path for sw in prep.plan.staged][0] == GameState.path(root)
    assert prep.plan.staged[-1].path == world.paths.registry_file

    real_write = plan_mod.atomic_write_bytes

    def fail_before_launch(path, data, **kwargs):
        if path.name == "games.json":
            raise OSError("injected launch write failure")
        real_write(path, data, **kwargs)

    monkeypatch.setattr(plan_mod, "atomic_write_bytes", fail_before_launch)
    with pytest.raises(OSError, match="injected launch write failure"):
        prep.plan.execute()

    assert GameState.load(root) is None
    assert ctx.registry.get("faugus:g") is None
    assert not (root / "dxgi.dll").exists()
    assert world.faugus_entry("g")["launch_arguments"] == ""


def test_cache_and_preference_failures_do_not_undo_a_committed_install(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    gpu = ctx.gpu_selection().gpu
    assert gpu is not None
    ctx.config.gpu = ""

    monkeypatch.setattr(apply, "_keep_in_store", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("store broke")))

    def no_preference(_slot=""):
        raise OSError("config is read-only")

    monkeypatch.setattr(ctx, "persist_gpu_choice", no_preference)

    result = install_ops.install(ctx, g, apply.Request(gpu_choice=GpuChoice(gpu.slot)), yes=True)
    assert result.ok
    assert (root / "dxgi.dll").is_file()
    assert GameState.load(root) is not None
    assert ctx.registry.get("faugus:g").status == "installed"
    assert ctx.config.gpu == ""
    assert any("could not keep a copy" in message for message in ctx.ui.messages)
    assert any("could not save the GPU choice" in message for message in ctx.ui.messages)


def test_batch_merges_each_plan_into_the_published_registry(env, tmp_path):
    world, m, f = env
    world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    games = [ctx.resolve("a"), ctx.resolve("b")]

    results = install_ops.install_batch(ctx, games, apply.Request(), yes=True)

    assert all(r.ok for r in results)
    disk = Registry.load(world.paths.registry_file)
    assert disk.get("faugus:a").status == "installed"
    assert disk.get("faugus:b").status == "installed"
    assert set(ctx.registry.entries) == {"faugus:a", "faugus:b"}


def test_journal_creation_failure_reopens_the_launcher_and_writes_nothing(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    procs = FakeProcessTable(world.tmp)
    procs.add_faugus(tray_only=True)
    ctx = make_ctx(world, f, processes=procs, shutdown_answer=True)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())
    before_root = tree(root)
    before_launch = faugus_bytes(world)

    real_mkdtemp = plan_mod.tempfile.mkdtemp

    def no_journal(*a, **kw):
        if str(kw.get("prefix", "")).startswith("xemfg-txn-") or (
                a and "xemfg-txn-" in str(a[0])):
            raise OSError("cannot create journal")
        return real_mkdtemp(*a, **kw)

    monkeypatch.setattr(plan_mod.tempfile, "mkdtemp", no_journal)
    with pytest.raises(OSError, match="cannot create journal"):
        run_plans(ctx, [prep.plan], yes=True)

    assert tree(root) == before_root
    assert faugus_bytes(world) == before_launch
    assert GameState.load(root) is None
    assert not world.paths.registry_file.exists()
    assert sum(1 for c in ctx.fake_commands.calls if any(a.endswith("Tray.Quit") for a in c)) == 1
    assert ctx.fake_commands.calls.count(["/usr/bin/faugus-launcher", "--hide"]) == 1


def test_rollback_refuses_a_foreign_launcher_and_keeps_the_journal(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    procs = FakeProcessTable(world.tmp)
    ctx = make_ctx(world, f, processes=procs)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())

    def fail_after():
        procs.add(["/usr/bin/steam"], uid=9999)
        raise RuntimeError("later step failed")

    prep.plan.after.append(fail_after)
    with pytest.raises(RollbackError) as caught:
        prep.plan.execute()

    assert "incomplete" in str(caught.value)
    assert caught.value.journal.is_dir()
    assert world.steam_launch_options("500").startswith('WINEDLLOVERRIDES="dxgi=n,b" %command%')


def test_rollback_refuses_newer_faugus_bytes_and_keeps_the_journal(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("g"), apply.Request())

    def edit_then_fail():
        data = json.loads((world.faugus_data / "games.json").read_text())
        data[0]["launch_arguments"] = 'WINEDLLOVERRIDES="dxgi=disabled"'
        (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
        raise RuntimeError("later step failed")

    prep.plan.after.append(edit_then_fail)
    with pytest.raises(RollbackError) as caught:
        prep.plan.execute()

    assert caught.value.journal.is_dir()
    assert world.faugus_entry("g")["launch_arguments"] == 'WINEDLLOVERRIDES="dxgi=disabled"'


def test_clean_repair_checks_the_net_edit_when_the_launcher_is_already_closed(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    (root / "dxgi.dll").unlink()
    data = json.loads((world.faugus_data / "games.json").read_text())
    data[0]["launch_arguments"] = ""
    (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
    before_state = GameState.load(root).to_dict()

    def confirm_then_change(_message):
        data = json.loads((world.faugus_data / "games.json").read_text())
        data[0]["launch_arguments"] = 'WINEDLLOVERRIDES="dxgi=disabled"'
        (world.faugus_data / "games.json").write_text(json.dumps(data, indent=4))
        return True

    monkeypatch.setattr(ctx.ui, "confirm", confirm_then_change)
    with pytest.raises(LauncherChanged, match="changed"):
        install_ops.repair(ctx, g, clean=True, yes=False)

    assert not (root / "dxgi.dll").exists()  # the uninstall never ran
    assert world.faugus_entry("g")["launch_arguments"] == 'WINEDLLOVERRIDES="dxgi=disabled"'
    assert GameState.load(root).to_dict() == before_state


def test_clean_repair_dry_run_downloads_nothing(env, tmp_path):
    world, m, f = env
    world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    m.current = "t2"
    m.save(world.paths.manifest_file)
    ctx.reload_manifest()
    f.calls.clear()

    result = install_ops.repair(ctx, g, clean=True, dry_run=True, yes=True)
    assert result.ok
    assert f.calls == []


def test_uninstall_fails_closed_when_the_recorded_target_cannot_resolve(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    ctx.registry.steam_queue["500"] = {"options": "keep-me", "key": "faugus:g", "title": "Game"}
    ctx.registry.save()
    before_registry = registry_bytes(world)

    world.faugus_entries = []
    world.write_faugus()

    with pytest.raises(OpError, match="cannot resolve"):
        uninstall.uninstall(ctx, g, yes=True)

    assert tree(root)  # game files and state are still there
    assert GameState.load(root) is not None
    assert registry_bytes(world) == before_registry
    assert Registry.load(world.paths.registry_file).get("faugus:g").status == "installed"
    assert Registry.load(world.paths.registry_file).steam_queue["500"]["options"] == "keep-me"


def test_failed_uninstall_registry_write_restores_deleted_files_and_launch_config(env, tmp_path, monkeypatch):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    install_ops.install(ctx, g, apply.Request(), yes=True)
    before_root = tree(root)
    before_launch = faugus_bytes(world)
    before_registry = registry_bytes(world)
    plan = uninstall.build_uninstall(ctx, g)
    real_write = plan_mod.atomic_write_bytes
    calls = []

    def fail_registry(path, data, **kwargs):
        calls.append(path)
        if path == world.paths.registry_file:
            raise OSError("injected registry failure")
        real_write(path, data, **kwargs)

    monkeypatch.setattr(plan_mod, "atomic_write_bytes", fail_registry)
    with pytest.raises(OSError, match="injected registry failure"):
        plan.execute(root / ".xemfg")

    assert tree(root) == before_root
    assert faugus_bytes(world) == before_launch
    assert registry_bytes(world) == before_registry
    assert ctx.registry.get("faugus:g").status == "installed"


def test_batch_refuses_an_external_registry_edit_between_items(env, tmp_path):
    world, m, f = env
    root_a = world.faugus_game("a", "Alpha", tmp_path / "A", TIER_FILES["native"])
    root_b = world.faugus_game("b", "Beta", tmp_path / "B", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    first = apply.build(ctx, ctx.resolve("a"), apply.Request())
    second = apply.build(ctx, ctx.resolve("b"), apply.Request())
    first.plan.execute()

    external = (json.dumps({"schema": 2, "installs": {"external": {}}, "steam_queue": {}},
                           indent=2) + "\n").encode()
    world.paths.registry_file.write_bytes(external)
    with pytest.raises(StalePlanError, match="changed"):
        second.plan.execute()

    assert world.paths.registry_file.read_bytes() == external
    assert (root_a / "dxgi.dll").is_file()  # the earlier successful item is kept
    assert not (root_b / "dxgi.dll").exists()
    assert set(ctx.registry.entries) == {"faugus:a"}


def test_stale_registry_cache_is_refused_before_staging(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    assert ctx.registry.entries == {}  # load while the registry file is absent
    external = b'{"schema": 2, "installs": {}, "steam_queue": {}}\n'
    world.paths.registry_file.parent.mkdir(parents=True, exist_ok=True)
    world.paths.registry_file.write_bytes(external)

    with pytest.raises(StalePlanError, match="changed"):
        apply.build(ctx, ctx.resolve("g"), apply.Request())

    assert world.paths.registry_file.read_bytes() == external
    assert not (root / "dxgi.dll").exists()
    assert not (root / ".xemfg/state.json").exists()


def test_failed_queue_persistence_keeps_an_already_applied_entry(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    install_ops.install(ctx, ctx.resolve("500"), apply.Request(), yes=True)
    ctx.registry.steam_queue["500"] = {
        "options": 'WINEDLLOVERRIDES="dxgi=n,b" %command% -dx12',
        "key": "steam:500", "title": "One", "queued_at": "x"}
    ctx.registry.save()
    before = registry_bytes(world)

    def fail_save(_self):
        raise OSError("injected registry save failure")

    monkeypatch.setattr(Registry, "save", fail_save)
    done = launch.apply_queued(ctx, yes=True)

    assert "500" in ctx.registry.steam_queue
    assert registry_bytes(world) == before
    assert any("could not update the queue" in message for message in done)
    assert not any("already applied" in message for message in done)


def test_failed_queue_persistence_after_a_verified_write_is_reported(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    install_ops.install(ctx, ctx.resolve("500"), apply.Request(), yes=True)
    world.launch_opts["500"] = "-dx12"  # the managed override is gone, so a write is needed
    world.write_steam()
    ctx.registry.steam_queue["500"] = {
        "options": 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
        "key": "steam:500", "title": "One", "queued_at": "x"}
    ctx.registry.save()
    before = registry_bytes(world)

    def fail_save(_self):
        raise OSError("injected registry save failure")

    monkeypatch.setattr(Registry, "save", fail_save)
    done = launch.apply_queued(ctx, yes=True)

    assert "500" in ctx.registry.steam_queue
    assert registry_bytes(world) == before
    assert world.steam_launch_options("500").startswith('WINEDLLOVERRIDES="dxgi=n,b" %command%')
    assert any("could not be updated" in message for message in done)
    assert not any(message.endswith("-dx12") for message in done)


def test_legacy_recovery_keeps_the_queue_when_the_written_value_does_not_verify(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    install_ops.install(ctx, ctx.resolve("500"), apply.Request(), yes=True)
    world.launch_opts["500"] = "-dx12"
    world.write_steam()
    ctx.registry.steam_queue["500"] = {
        "options": 'WINEDLLOVERRIDES="dxgi=n,b" %command% -stale',
        "key": "steam:500", "title": "One", "queued_at": "x"}
    ctx.registry.save()
    real = steam_writer.write_launch_options

    def write_wrong_value(localconfig, appid, value, backups_dir):
        real(localconfig, appid, value + " -wrong", backups_dir)

    monkeypatch.setattr(steam_writer, "write_launch_options", write_wrong_value)
    done = launch.apply_queued(ctx, yes=True)

    assert set(ctx.registry.steam_queue) == {"500"}
    assert any("did not verify" in message for message in done)
    assert world.steam_launch_options("500") == "-dx12"  # the unverified write was undone
    assert Registry.load(world.paths.registry_file).steam_queue["500"]["options"].endswith("-stale")


def test_batch_stops_after_incomplete_rollback(env, tmp_path, monkeypatch):
    world, m, f = env
    ctx = make_ctx(world, f)
    first, second = Plan("first"), Plan("second")
    first.write(tmp_path / "first", b"one")
    second.write(tmp_path / "second", b"two")

    def fail_incompletely(*_a, **_kw):
        raise RollbackError("injected failure", tmp_path / "journal", [OSError("restore failed")])

    monkeypatch.setattr(first, "execute", fail_incompletely)
    assert run_plans(ctx, [first, second], yes=True) == [False, False]
    assert not (tmp_path / "second").exists()
    assert any("remaining installs were not changed" in message for message in ctx.ui.messages)



def test_staged_registry_rechecks_after_temp_creation(tmp_path, monkeypatch):
    """An edit during preparation of the replacement must not be overwritten."""
    from xemfg.core import fsutil
    from xemfg.core.plan import StagedWrite

    path = tmp_path / "registry.json"
    original = b'{"old": true}'
    external = b'{"external": true}'
    path.write_bytes(original)
    plan = Plan("replace registry")
    plan.stage(StagedWrite(path, b'{"new": true}'))
    mkstemp = fsutil.tempfile.mkstemp

    def create_then_edit(*args, **kwargs):
        result = mkstemp(*args, **kwargs)
        if kwargs.get("prefix") == ".registry.json.":
            path.write_bytes(external)
        return result

    monkeypatch.setattr(fsutil.tempfile, "mkstemp", create_then_edit)
    with pytest.raises(StalePlanError, match="changed"):
        plan.execute(tmp_path)
    assert path.read_bytes() == external
    assert not list(tmp_path.glob(".registry.json.*.tmp"))


def test_staged_registry_rollback_rechecks_after_restore_preparation(tmp_path, monkeypatch):
    """An edit during restore preparation must survive, with the journal retained."""
    from pathlib import Path
    from xemfg.core import fsutil
    from xemfg.core.plan import StagedWrite

    path = tmp_path / "registry.json"
    original = b'{"old": true}'
    written = b'{"new": true}'
    external = b'{"external": true}'
    path.write_bytes(original)
    plan = Plan("replace registry")
    plan.stage(StagedWrite(path, written))
    rolling_back = False

    def fail_after_write():
        nonlocal rolling_back
        assert path.read_bytes() == written
        rolling_back = True
        raise RuntimeError("injected later failure")

    plan.after.append(fail_after_write)
    copy2 = plan_mod.shutil.copy2
    mkstemp = fsutil.tempfile.mkstemp

    def copy_then_edit(src, dst, *args, **kwargs):
        # Exercise the former direct journal-copy restore as well.
        if rolling_back and Path(dst) == path:
            path.write_bytes(external)
        return copy2(src, dst, *args, **kwargs)

    def create_then_edit(*args, **kwargs):
        result = mkstemp(*args, **kwargs)
        if rolling_back and kwargs.get("prefix") == ".registry.json.":
            path.write_bytes(external)
        return result

    monkeypatch.setattr(plan_mod.shutil, "copy2", copy_then_edit)
    monkeypatch.setattr(fsutil.tempfile, "mkstemp", create_then_edit)
    with pytest.raises(RollbackError) as caught:
        plan.execute(tmp_path)
    assert path.read_bytes() == external
    assert (caught.value.journal / "staged-0").read_bytes() == original
    assert not list(tmp_path.glob(".registry.json.*.tmp"))
