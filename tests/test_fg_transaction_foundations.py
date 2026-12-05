"""Transaction foundations for the INI-only FG input switch.

These tests cover the opt-in Plan APIs only: staging GameState/Registry serialization (with the
schema 1 migration backup) into the same journal as an INI write, and rejecting stale previews
before any mutation. Existing operations keep using `after` and are not exercised here.
"""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from xemfg.core import plan as plan_mod
from xemfg.core.plan import FileSnapshot, Plan, PlanError, StalePlanError
from xemfg.core.registry import Registry
from xemfg.core.state import GameState

from fakes import symlink_or_skip


INI_BYTES = b"[XeFG]\r\nEnabled=true\r\n"
NEW_INI_BYTES = b"[XeFG]\r\nEnabled=false\r\n"
FIXED_TIME = "2026-01-01T00:00:00"


def state_v1_bytes(**overrides) -> bytes:
    data = {
        "game_key": "faugus:game",
        "title": "Game",
        "set": "set-1",
        "options": {"fg_input": "xefg"},
        "schema": 1,
        "files": {},
        "ini": {},
        "launch": {},
        "history": [],
        "components": {},
        "gpu": {},
        "installed_at": FIXED_TIME,
        "updated_at": FIXED_TIME,
    }
    data.update(overrides)
    return (json.dumps(data, indent=2) + "\n").encode()


def registry_v1_bytes() -> bytes:
    data = {
        "schema": 1,
        "installs": {
            "faugus:game": {
                "key": "faugus:game",
                "title": "Game",
                "source": "faugus",
                "exe": "/games/Game/game.exe",
                "exe_dir": "/games/Game",
                "exe_sha256": None,
                "set": "set-1",
                "options": {"fg_input": "xefg"},
                "files": {},
                "installed_at": FIXED_TIME,
                "updated_at": FIXED_TIME,
            }
        },
        "steam_queue": {},
    }
    return (json.dumps(data, indent=2) + "\n").encode()


def write_v1_state(exe_dir: Path) -> Path:
    path = GameState.path(exe_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(state_v1_bytes())
    return path


def write_v1_registry(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(registry_v1_bytes())
    return path


def new_state(components: dict | None = None) -> GameState:
    state = GameState(game_key="faugus:game", title="Game", set="set-1",
                      options={"fg_input": "xefg"}, installed_at=FIXED_TIME, updated_at=FIXED_TIME)
    state.components = components if components is not None else {"optiscaler": {"version": "v1", "pinned": False}}
    return state


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def env(tmp_path):
    exe = tmp_path / "Game"
    exe.mkdir()
    ini = exe / "OptiScaler.ini"
    ini.write_bytes(INI_BYTES)
    return {
        "root": tmp_path,
        "exe": exe,
        "ini": ini,
        "state": write_v1_state(exe),
        "registry": write_v1_registry(tmp_path / "home/.local/share/xemfg/registry.json"),
        "journal": tmp_path / "journal",
    }


def stage_all(env, state=None, registry=None, ini_bytes: bytes = NEW_INI_BYTES):
    """The API a future INI-only FG input caller is meant to use: INI + state + registry."""
    state = state if state is not None else new_state()
    registry = registry if registry is not None else Registry.load(env["registry"])
    plan = Plan("switch FG input to INI", base=env["exe"])
    plan.expect_current(env["ini"])
    plan.write(env["ini"], ini_bytes)
    plan.stage_state(state, env["exe"])
    plan.stage_registry(registry)
    return plan, state, registry


# ---------------------------------------------------------------- planning and success


def test_planning_is_read_only_and_success_writes_everything(env):
    before = snapshot(env["root"])
    plan, state, registry = stage_all(env)
    assert snapshot(env["root"]) == before  # no read-only planning side effects
    assert state.schema == 1  # in-memory copy is not published before execution
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert not env["registry"].with_name("registry.v1.json").exists()

    plan.execute(env["journal"])

    assert env["ini"].read_bytes() == NEW_INI_BYTES
    state_json = json.loads(env["state"].read_text())
    assert state_json["schema"] == 2
    assert state_json["components"]["optiscaler"]["version"] == "v1"
    assert (env["exe"] / ".xemfg/state.v1.json").read_bytes() == before["Game/.xemfg/state.json"]
    registry_json = json.loads(env["registry"].read_text())
    assert registry_json["schema"] == 2
    assert registry_json["installs"]["faugus:game"]["set"] == "set-1"
    assert env["registry"].with_name("registry.v1.json").read_bytes() == before[
        "home/.local/share/xemfg/registry.json"]
    assert state.schema == 2  # published only after the whole plan committed


def test_staged_serialization_matches_direct_save(env, tmp_path):
    state = GameState.load(env["exe"])
    state.components = {"optiscaler": {"version": "v1", "pinned": False}}
    registry = Registry.load(env["registry"])
    plan = Plan("write metadata", base=env["exe"])
    plan.stage_state(state, env["exe"])
    plan.stage_registry(registry)
    plan.execute(env["journal"])

    other_exe = tmp_path / "Other"
    other_exe.mkdir()
    write_v1_state(other_exe)
    state_copy = copy.deepcopy(state)
    state_copy.schema = 1
    state_copy.save(other_exe)
    assert env["state"].read_bytes() == GameState.path(other_exe).read_bytes()

    other_registry = tmp_path / "other" / "registry.json"
    write_v1_registry(other_registry)
    Registry.load(other_registry).save()
    assert env["registry"].read_bytes() == other_registry.read_bytes()

    assert (env["exe"] / ".xemfg/state.v1.json").read_bytes() == state_v1_bytes()
    assert other_registry.with_name("registry.v1.json").read_bytes() == registry_v1_bytes()


def test_second_write_keeps_the_existing_migration_backup(env):
    stage_all(env)[0].execute(env["journal"])
    backup = env["exe"] / ".xemfg/state.v1.json"
    registry_backup = env["registry"].with_name("registry.v1.json")
    state_backup_bytes = backup.read_bytes()
    registry_backup_bytes = registry_backup.read_bytes()

    plan = Plan("write metadata again", base=env["exe"])
    plan.stage_state(GameState.load(env["exe"]), env["exe"])
    plan.stage_registry(Registry.load(env["registry"]))
    assert all(sw.backup_path is None for sw in plan.staged)
    plan.execute(env["journal"])

    assert backup.read_bytes() == state_backup_bytes
    assert registry_backup.read_bytes() == registry_backup_bytes
    assert json.loads(env["state"].read_text())["schema"] == 2


def test_absent_state_and_registry_are_created_without_backups(env):
    env["state"].unlink()
    env["registry"].unlink()
    plan = Plan("write metadata", base=env["exe"])
    plan.stage_state(new_state(), env["exe"])
    plan.stage_registry(Registry.load(env["registry"]))
    plan.execute(env["journal"])

    assert json.loads(env["state"].read_text())["schema"] == 2
    assert json.loads(env["registry"].read_text())["schema"] == 2
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert not env["registry"].with_name("registry.v1.json").exists()


# ---------------------------------------------------------------- stale previews


def test_stale_ini_rejects_before_any_write(env):
    before = snapshot(env["root"])
    plan, state, _ = stage_all(env)
    env["ini"].write_bytes(INI_BYTES + b"Stale=1\r\n")
    changed = env["ini"].read_bytes()

    with pytest.raises(StalePlanError, match="OptiScaler.ini"):
        plan.execute(env["journal"])

    assert env["ini"].read_bytes() == changed
    assert env["state"].read_bytes() == before["Game/.xemfg/state.json"]
    assert env["registry"].read_bytes() == before["home/.local/share/xemfg/registry.json"]
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert state.schema == 1


def test_stale_state_rejects_before_any_write(env):
    before = snapshot(env["root"])
    plan, state, _ = stage_all(env)
    env["state"].write_bytes(state_v1_bytes(options={"fg_input": "other"}))
    changed = env["state"].read_bytes()

    with pytest.raises(StalePlanError, match="state.json"):
        plan.execute(env["journal"])

    assert env["state"].read_bytes() == changed
    assert env["ini"].read_bytes() == INI_BYTES
    assert env["registry"].read_bytes() == before["home/.local/share/xemfg/registry.json"]
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert state.schema == 1


def test_stale_registry_rejects_before_any_write(env):
    before = snapshot(env["root"])
    plan, state, _ = stage_all(env)
    env["registry"].write_bytes(registry_v1_bytes().replace(b'"set": "set-1"', b'"set": "set-2"'))
    changed = env["registry"].read_bytes()

    with pytest.raises(StalePlanError, match="registry.json"):
        plan.execute(env["journal"])

    assert env["registry"].read_bytes() == changed
    assert env["ini"].read_bytes() == INI_BYTES
    assert env["state"].read_bytes() == before["Game/.xemfg/state.json"]
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert state.schema == 1


def test_stale_migration_backup_rejects_before_any_write(env):
    plan, state, _ = stage_all(env)
    backup = env["exe"] / ".xemfg/state.v1.json"
    backup.write_bytes(b"a backup created after the preview\n")

    with pytest.raises(StalePlanError, match="state.v1.json"):
        plan.execute(env["journal"])

    assert backup.read_bytes() == b"a backup created after the preview\n"
    assert env["ini"].read_bytes() == INI_BYTES
    assert env["state"].read_bytes() == state_v1_bytes()
    assert state.schema == 1


def test_expect_accepts_explicit_content_and_hash(env):
    current = env["ini"].read_bytes()
    plan = Plan("checked", base=env["exe"])
    plan.expect(env["ini"], content=current)
    plan.execute(env["journal"])

    plan = Plan("checked", base=env["exe"])
    plan.expect(env["ini"], sha256=hashlib.sha256(current).hexdigest())
    env["ini"].write_bytes(current + b"Stale=1\r\n")
    with pytest.raises(StalePlanError):
        plan.execute(env["journal"])


# ------------------------------------------------------- explicit load snapshots


def test_snapshot_rejects_change_between_load_and_stage(env):
    source = FileSnapshot.capture(env["state"])
    state = GameState.load(env["exe"], snapshot=source)
    assert state.options["fg_input"] == "xefg"

    env["state"].write_bytes(state_v1_bytes(options={"fg_input": "fsr"}))
    before = snapshot(env["root"])
    plan = Plan("switch FG input to INI", base=env["exe"])
    plan.expect_current(env["ini"])
    plan.write(env["ini"], NEW_INI_BYTES)

    with pytest.raises(StalePlanError, match="state.json"):
        plan.stage_state(state, env["exe"], snapshot=source)

    assert snapshot(env["root"]) == before  # planning/staging wrote nothing
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()


def test_registry_snapshot_rejects_change_between_load_and_stage(env):
    source = FileSnapshot.capture(env["registry"])
    registry = Registry.load(env["registry"], snapshot=source)
    assert registry.get("faugus:game").set == "set-1"
    env["registry"].write_bytes(registry_v1_bytes().replace(b'"set": "set-1"', b'"set": "set-2"'))
    before = snapshot(env["root"])
    plan = Plan("write metadata", base=env["exe"])

    with pytest.raises(StalePlanError, match="registry.json"):
        plan.stage_registry(registry, snapshot=source)

    assert snapshot(env["root"]) == before
    assert not env["registry"].with_name("registry.v1.json").exists()


def test_snapshot_rejects_change_between_stage_and_execute(env):
    state_source = FileSnapshot.capture(env["state"])
    registry_source = FileSnapshot.capture(env["registry"])
    state = GameState.load(env["exe"], snapshot=state_source)
    registry = Registry.load(env["registry"], snapshot=registry_source)
    plan = Plan("switch FG input to INI", base=env["exe"])
    plan.expect_current(env["ini"])
    plan.write(env["ini"], NEW_INI_BYTES)
    plan.stage_state(state, env["exe"], snapshot=state_source)
    plan.stage_registry(registry, snapshot=registry_source)

    env["state"].write_bytes(state_v1_bytes(set="set-2"))
    changed = env["state"].read_bytes()
    with pytest.raises(StalePlanError, match="state.json"):
        plan.execute(env["journal"])

    assert env["state"].read_bytes() == changed
    assert env["ini"].read_bytes() == INI_BYTES
    assert env["registry"].read_bytes() == registry_v1_bytes()
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert state.schema == 1


def test_snapshot_supplies_migration_backup_bytes(env):
    state_source = FileSnapshot.capture(env["state"])
    registry_source = FileSnapshot.capture(env["registry"])
    state = GameState.load(env["exe"], snapshot=state_source)
    state.components = {"optiscaler": {"version": "v1", "pinned": False}}
    registry = Registry.load(env["registry"], snapshot=registry_source)

    plan = Plan("switch FG input to INI", base=env["exe"])
    plan.stage_state(state, env["exe"], snapshot=state_source)
    plan.stage_registry(registry, snapshot=registry_source)
    plan.execute(env["journal"])

    assert (env["exe"] / ".xemfg/state.v1.json").read_bytes() == state_source.content
    assert env["registry"].with_name("registry.v1.json").read_bytes() == registry_source.content


def test_snapshot_absent_is_rejected_when_the_file_appears_before_staging(env):
    env["state"].unlink()
    source = FileSnapshot.absent(env["state"])
    env["state"].write_bytes(state_v1_bytes())
    before = snapshot(env["root"])
    plan = Plan("write metadata", base=env["exe"])

    with pytest.raises(StalePlanError, match="state.json"):
        plan.stage_state(new_state(), env["exe"], snapshot=source)

    assert snapshot(env["root"]) == before


def test_snapshot_absent_stages_a_new_state_without_a_backup(env):
    env["state"].unlink()
    source = FileSnapshot.absent(env["state"])
    plan = Plan("write metadata", base=env["exe"])
    plan.stage_state(new_state(), env["exe"], snapshot=source)
    plan.execute(env["journal"])

    assert json.loads(env["state"].read_text())["schema"] == 2
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()


def test_snapshot_load_uses_the_captured_bytes(env):
    source = FileSnapshot.from_content(env["state"], state_v1_bytes(options={"fg_input": "captured"}))
    state = GameState.load(env["exe"], snapshot=source)
    assert state.options["fg_input"] == "captured"  # not the bytes currently on disk

    registry_source = FileSnapshot.from_content(
        env["registry"], registry_v1_bytes().replace(b'"set": "set-1"', b'"set": "captured"'))
    registry = Registry.load(env["registry"], snapshot=registry_source)
    assert registry.get("faugus:game").set == "captured"


# ---------------------------------------------------------------- symlinks


def test_staged_state_symlink_target_is_rejected_at_staging(env, tmp_path):
    real = tmp_path / "real-state.json"
    real.write_bytes(state_v1_bytes())
    env["state"].unlink()
    symlink_or_skip(env["state"], real)
    source = FileSnapshot.capture(env["state"])
    state = GameState.load(env["exe"], snapshot=source)
    before = snapshot(env["root"])
    plan = Plan("write metadata", base=env["exe"])

    with pytest.raises(PlanError, match="symlink"):
        plan.stage_state(state, env["exe"], snapshot=source)

    assert env["state"].is_symlink() and env["state"].resolve() == real
    assert real.read_bytes() == state_v1_bytes()
    assert snapshot(env["root"]) == before


def test_symlink_appearing_after_staging_is_rejected_before_mutation(env, tmp_path):
    plan, state, _ = stage_all(env)
    real = tmp_path / "real-state.json"
    real.write_bytes(env["state"].read_bytes())
    env["state"].unlink()
    symlink_or_skip(env["state"], real)

    with pytest.raises(PlanError, match="symlink"):
        plan.execute(env["journal"])

    assert env["state"].is_symlink() and env["state"].resolve() == real
    assert real.read_bytes() == state_v1_bytes()
    assert env["ini"].read_bytes() == INI_BYTES
    assert env["registry"].read_bytes() == registry_v1_bytes()
    assert not (env["exe"] / ".xemfg/state.v1.json").exists()
    assert state.schema == 1


def test_staged_backup_symlink_is_rejected_at_staging(env, tmp_path):
    backup = env["exe"] / ".xemfg/state.v1.json"
    target = tmp_path / "dangling-target.json"
    symlink_or_skip(backup, target)
    source = FileSnapshot.capture(env["state"])
    state = GameState.load(env["exe"], snapshot=source)
    state.components = {"optiscaler": {"version": "v1", "pinned": False}}
    plan = Plan("write metadata", base=env["exe"])

    with pytest.raises(PlanError, match="symlink"):
        plan.stage_state(state, env["exe"], snapshot=source)

    # Windows returns the reparse target with an extended-length prefix
    # (\\?\C:\...); compare resolved paths so the check is portable.
    assert backup.is_symlink() and backup.resolve() == target.resolve()
    assert not target.exists()


# ---------------------------------------------------------------- absent files


def test_absent_ini_is_created_and_late_creation_is_stale(tmp_path):
    exe = tmp_path / "Game"
    exe.mkdir()
    ini = exe / "OptiScaler.ini"

    plan = Plan("create ini", base=exe)
    plan.expect_absent(ini)
    plan.write(ini, NEW_INI_BYTES)
    plan.execute(tmp_path / "journal")
    assert ini.read_bytes() == NEW_INI_BYTES

    stale = Plan("create ini", base=exe)
    other = exe / "Other.ini"
    stale.expect_absent(other)
    stale.write(other, NEW_INI_BYTES)
    other.write_bytes(b"appeared\n")
    with pytest.raises(StalePlanError, match="Other.ini"):
        stale.execute(tmp_path / "journal")
    assert other.read_bytes() == b"appeared\n"


# ---------------------------------------------------------------- failures


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4])
def test_failure_at_each_staged_write_restores_ini_state_registry_and_backups(env, monkeypatch, fail_at):
    plan, state, _ = stage_all(env)
    before = snapshot(env["root"])
    real_write = plan_mod.atomic_write_bytes
    calls: list[Path] = []

    def flaky(path, data, **kwargs):
        calls.append(Path(path))
        if len(calls) == fail_at:
            raise OSError("injected staged write failure")
        real_write(path, data, **kwargs)

    monkeypatch.setattr(plan_mod, "atomic_write_bytes", flaky)

    with pytest.raises(OSError, match="injected staged write failure"):
        plan.execute(env["journal"])

    assert len(calls) == fail_at
    assert snapshot(env["root"]) == before
    assert state.schema == 1


def test_failure_in_legacy_after_callback_still_rolls_back_staged_writes(env):
    plan, state, _ = stage_all(env)
    before = snapshot(env["root"])

    def fail():
        raise RuntimeError("after callback failed")

    plan.after.append(fail)
    with pytest.raises(RuntimeError, match="after callback failed"):
        plan.execute(env["journal"])

    assert snapshot(env["root"]) == before
    assert state.schema == 1


def test_empty_and_writes_are_considered(env):
    plain = Plan("nothing")
    assert plain.empty and not plain.destructive
    plan = Plan("metadata", base=env["exe"])
    plan.stage_state(new_state(), env["exe"])
    assert not plan.empty
    assert "state.json" in plan.render()
    assert plan.render().count(str(Path(".xemfg/state.v1.json"))) == 1
