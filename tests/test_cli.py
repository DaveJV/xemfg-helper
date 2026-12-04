import json

from typer.testing import CliRunner

from xemfg import cli
from xemfg.core.config import Config
from xemfg.core.context import Context
from xemfg.core.state import GameState

from fakes import ASI_LOADER_DLL, TIER_FILES, fake_runtime, make_pe, symlink_or_skip
from fakeset import default_gpus, default_sysfs, setup_sets

runner = CliRunner()


def patch(monkeypatch, world, fetcher):
    runtime = fake_runtime(world.tmp)

    def default(ui):
        return Context(world.paths, world.locations(), ui, lambda: fetcher,
                       steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                       sysfs=default_sysfs(world), _gpus=default_gpus(world), **runtime)
    monkeypatch.setattr(Context, "default", staticmethod(default))


def test_cli_flow(world, tmp_path, monkeypatch):
    m, f = setup_sets(world)
    world.faugus_game("ff16", "FINAL FANTASY XVI", tmp_path / "FF", {**TIER_FILES["native"], "dinput8.dll": ASI_LOADER_DLL},
                      launch_arguments='WINEDLLOVERRIDES="dinput8=n,b"')
    world.steam_game("9", "Eac Game", {**TIER_FILES["native"], "EasyAntiCheat/x": b""})
    patch(monkeypatch, world, f)
    r = runner.invoke(cli.app, ["scan"])
    assert r.exit_code == 0 and "Native FG" in r.output and "anti-cheat" in r.output
    r = runner.invoke(cli.app, ["install", "ff16", "--dry-run"])
    assert r.exit_code == 0 and "would download" in r.output
    assert not (tmp_path / "FF/dxgi.dll").exists()
    r = runner.invoke(cli.app, ["install", "eac"])
    assert r.exit_code == 1 and "anti-cheat" in r.output
    r = runner.invoke(cli.app, ["install", "ff16", "--yes"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "FF/dxgi.dll").exists()
    assert json.loads((world.faugus_data / "games.json").read_text())[0]["launch_arguments"] == \
        'WINEDLLOVERRIDES="dinput8,dxgi=n,b"'
    r = runner.invoke(cli.app, ["list"])
    assert "FINAL FANTASY XVI" in r.output and "ok" in r.output
    r = runner.invoke(cli.app, ["status", "ff16"])
    assert "files" in r.output and "match the recorded hashes" in r.output
    r = runner.invoke(cli.app, ["launch-opts", "ff16"])
    assert 'WINEDLLOVERRIDES="dxgi=n,b" %command%' in r.output
    r = runner.invoke(cli.app, ["doctor"])
    assert "all installs healthy" in r.output
    r = runner.invoke(cli.app, ["uninstall", "ff16"], input="n\n")
    assert (tmp_path / "FF/dxgi.dll").exists()  # not confirmed (no tty) -> nothing removed
    r = runner.invoke(cli.app, ["uninstall", "ff16", "--yes"])
    assert r.exit_code == 0 and not (tmp_path / "FF/dxgi.dll").exists()


def test_cli_custom_directories_rescan_and_preserve_installs(world, tmp_path, monkeypatch):
    _, fetcher = setup_sets(world)
    patch(monkeypatch, world, fetcher)
    root = tmp_path / "Extra [Drive]"
    game = root / "Library/Standalone"
    exe = game / "bin/x64/Standalone.exe"
    world._files(exe.parent, {exe.name: make_pe(), **TIER_FILES["native"]})
    other = tmp_path / "Another Library"
    other.mkdir()
    alias = tmp_path / "Alias"
    symlink_or_skip(alias, root, target_is_directory=True)

    def config(command, *args):
        return runner.invoke(cli.app, ["config", command, *map(str, args)])

    assert "No custom directories" in config("list-roots").output
    result = config("add-root", tmp_path / "Unavailable")
    assert result.exit_code == 1 and "Cannot open directory" in result.output
    result = config("add-root", root)
    assert result.exit_code == 0 and "1 game(s) from custom directories." in result.output
    assert "already registered" in config("add-root", alias).output
    assert config("add-root", other).exit_code == 0
    assert config("list-roots").output.splitlines() == [str(root), str(other)]
    assert Config.load(world.paths.config_file).roots == [str(root), str(other)]
    key = f"root:{game}"
    result = runner.invoke(cli.app, ["install", key, "--yes"])
    assert result.exit_code == 0, result.output
    assert GameState.load(exe.parent).game_key == key
    registry = world.paths.registry_file.read_bytes()

    result = config("remove-root", alias)
    assert result.exit_code == 0 and "0 game(s) from custom directories." in result.output
    assert config("list-roots").output.splitlines() == [str(other)]
    assert "Standalone" not in runner.invoke(cli.app, ["scan"]).output
    assert world.paths.registry_file.read_bytes() == registry
    assert (exe.parent / "dxgi.dll").is_file()
    result = runner.invoke(cli.app, ["status", key])
    assert result.exit_code == 0 and "match the recorded hashes" in result.output
    other.rmdir()
    assert config("remove-root", other).exit_code == 0
    assert Config.load(world.paths.config_file).roots == []


def test_version_option_reports_the_project_version():
    from typer.testing import CliRunner

    from xemfg.cli import app
    from xemfg.version import project_version

    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"XeMFG Helper {project_version()}"
