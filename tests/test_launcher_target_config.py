"""Regressions for launcher target identity and byte-preserving launch config edits."""
from __future__ import annotations

import json

import pytest

from xemfg.core import vdf
from xemfg.core.launchers import faugus_writer, steam_writer
from xemfg.core.launchers.session import LauncherChanged, LauncherError, target_for
from xemfg.core.ops import apply, install as ops
from xemfg.core.ops.run import run_plans
from xemfg.core.state import GameState

from fakes import TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture
def env(world):
    m, fetcher = setup_sets(world)
    return world, m, fetcher


def _steam_config(world, account: str, apps: dict | None = None):
    cfg = world.steam_root / f"userdata/{account}/config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "localconfig.vdf").write_text(vdf.dumps(
        {"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": apps or {"10": {"LastPlayed": "1"}}}}}}}))
    return cfg


def _current_login(world, account: str):
    steamid = str(76561197960265728 + int(account))
    config = world.steam_root / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "loginusers.vdf").write_text(vdf.dumps(
        {"users": {steamid: {"MostRecent": "1"}}}))


# ---------------------------------------------------------------- VDF editing

def test_steam_edit_keeps_one_launchoptions_when_another_key_follows():
    raw = (
        '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
        '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"500"\n\t\t\t\t\t{\n'
        '\t\t\t\t\t\t"LaunchOptions"\t\t"-old"\n'
        '\t\t\t\t\t\t"LastPlayed"\t\t"1"\n'
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')
    edited = steam_writer.edit_launch_options(raw, "500", "-new")
    assert edited.count('"LaunchOptions"') == 1
    assert '"LastPlayed"\t\t"1"' in edited
    assert vdf.loads(edited)["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]["500"] == {
        "LaunchOptions": "-new", "LastPlayed": "1"}


def test_steam_edit_rejects_duplicate_launchoptions():
    raw = (
        '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
        '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"500"\n\t\t\t\t\t{\n'
        '\t\t\t\t\t\t"LaunchOptions"\t\t"-old"\n'
        '\t\t\t\t\t\t"LaunchOptions"\t\t"-dup"\n'
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')
    with pytest.raises(steam_writer.SteamWriteError, match="more than once"):
        steam_writer.edit_launch_options(raw, "500", "-new")


def test_faugus_compact_insertion_is_valid_and_preserves_the_rest():
    raw = '[{"gameid":"g","title":"Game","game_arguments":"-x"}]'
    edited = faugus_writer.edit_launch_args(raw, "g", "new")
    assert edited == '[{"gameid":"g","title":"Game","game_arguments":"-x","launch_arguments": "new"}]'
    assert json.loads(edited)[0] == {
        "gameid": "g", "title": "Game", "game_arguments": "-x", "launch_arguments": "new"}


def test_faugus_compact_replacement_changes_only_the_value_bytes():
    raw = '[{"gameid":"g","launch_arguments":"old","title":"Game","game_arguments":"-x"}]'
    assert faugus_writer.edit_launch_args(raw, "g", "new") == raw.replace('"old"', '"new"')


# ---------------------------------------------------------------- Steam targets

def test_new_install_prefers_the_verified_current_login_over_stale_app_ownership(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-stale")
    _steam_config(world, "99999")
    _current_login(world, "99999")
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    assert prep.plan.launch_changes[0].target.account == "99999"


def test_maintenance_honors_the_recorded_account_when_the_login_moved(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    g = ctx.resolve("500")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    _steam_config(world, "99999", {"500": {"LastPlayed": "1", "LaunchOptions": "-other"}})
    _current_login(world, "99999")
    world.launch_opts["500"] = "-changed"
    world.write_steam()
    prep = apply.build(make_ctx(world, f), g, apply.Request(mode="repair"))
    assert prep.plan.launch_changes[0].target.account == "12345"
    assert prep.plan.launch_changes[0].target.variant == "native"


def test_maintenance_refuses_a_changed_recorded_steam_variant(env):
    world, m, f = env
    root = world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    g = ctx.resolve("500")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    state = GameState.load(root)
    state.launch.variant = "flatpak"
    state.save(root)
    with pytest.raises(LauncherError, match="changed from flatpak to native"):
        apply.build(make_ctx(world, f), g, apply.Request(mode="repair"))


# ---------------------------------------------------------------- Faugus targets

def test_faugus_reused_entry_id_is_refused(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    recorded = GameState.load(root).launch
    games = json.loads((world.faugus_data / "games.json").read_text())
    games[0]["path"] = str(tmp_path / "Reused" / "Game.exe")
    games[0]["prefix"] = str(tmp_path / "Reused" / "prefix")
    (world.faugus_data / "games.json").write_text(json.dumps(games, indent=4))
    with pytest.raises(LauncherError, match="different program"):
        target_for(make_ctx(world, f), g, recorded)


def test_faugus_entry_with_a_different_recorded_prefix_is_refused(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    recorded = GameState.load(root).launch
    games = json.loads((world.faugus_data / "games.json").read_text())
    games[0]["prefix"] = str(tmp_path / "OtherPrefix")
    (world.faugus_data / "games.json").write_text(json.dumps(games, indent=4))
    with pytest.raises(LauncherError, match="different prefix"):
        target_for(make_ctx(world, f), g, recorded)


def test_faugus_maintenance_refuses_a_changed_recorded_variant(env, tmp_path):
    world, m, f = env
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, f)
    g = ctx.resolve("g")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    state = GameState.load(root)
    state.launch.variant = "flatpak"
    state.save(root)
    with pytest.raises(LauncherError, match="changed from flatpak to native"):
        target_for(make_ctx(world, f), g, state.launch)


# ---------------------------------------------------------------- write freshness

def test_stage_derives_validation_and_edit_from_one_byte_snapshot(env, monkeypatch):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    prep = apply.build(ctx, ctx.resolve("500"), apply.Request())
    change = prep.plan.launch_changes[0]

    def wrong_file_read(*_a, **_kw):
        return "-read-from-a-second-snapshot"

    monkeypatch.setattr(steam_writer, "read_launch_options", wrong_file_read)
    prepared = prep.plan.launcher_session._stage_change(change)
    assert prepared.current == "-dx12"
    assert b'"LaunchOptions"' in prepared.write.data
    assert b"-dx12" in prepared.write.data


def test_proxy_move_rejects_an_old_override_edited_while_the_launcher_was_open(env):
    world, m, f = env
    world.steam_game("500", "One", TIER_FILES["native"], launch_options="-dx12")
    ctx = make_ctx(world, f)
    g = ctx.resolve("500")
    assert ops.install(ctx, g, apply.Request(), yes=True).ok
    prep = apply.build(ctx, g, apply.Request(proxy="dinput8.dll", mode="update"))
    world.launch_opts["500"] = 'WINEDLLOVERRIDES="dxgi=b" -dx12'
    world.write_steam()
    with pytest.raises(LauncherChanged, match="changed while it was open"):
        run_plans(ctx, [prep.plan], yes=True)
    assert 'WINEDLLOVERRIDES=\\"dxgi=b\\" -dx12' in world.localconfig_path.read_text()


@pytest.mark.parametrize('field,first,second', [
    ('path', '/old', '/new'),
    ('prefix', '/old-prefix', '/new-prefix'),
    ('gameid', 'other', 'g'),
    ('launch_arguments', 'old', 'new'),
])
def test_faugus_duplicate_entry_fields_are_rejected(field, first, second):
    members = [] if field == 'gameid' else ['"gameid":"g"']
    members += [json.dumps(field) + ':' + json.dumps(v) for v in (first, second)]
    raw = '[{' + ','.join(members) + '}]'
    with pytest.raises(faugus_writer.FaugusWriteError, match='duplicate'):
        faugus_writer.parse_entry_identity(raw, 'g')
    with pytest.raises(faugus_writer.FaugusWriteError, match='duplicate'):
        faugus_writer.edit_launch_args(raw, 'g', 'replacement')


def test_faugus_escaped_duplicate_identity_key_is_rejected():
    raw = r'[{"gameid":"g","path":"/old","\u0070ath":"/new"}]'
    with pytest.raises(faugus_writer.FaugusWriteError, match='duplicate'):
        faugus_writer.parse_entry_identity(raw, 'g')
    with pytest.raises(faugus_writer.FaugusWriteError, match='duplicate'):
        faugus_writer.edit_launch_args(raw, 'g', 'replacement')
