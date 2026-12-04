"""Launcher-neutral native discovery integration; all providers are fake."""
from types import SimpleNamespace

from xemfg.core.config import Config
from xemfg.core.discovery import library
from xemfg.core.host import WindowsHost
from xemfg.core.models import Game, Source
from xemfg.core.platform import LauncherLocations
from xemfg.core.windows.nonsteam_discover import NonSteamDiscovery
from xemfg.core.windows.nonsteam_model import Candidate, NonSteamSource


def test_no_steam_roots_overrides_and_truncation(monkeypatch, tmp_path):
    from xemfg.core.windows import steam_locate, nonsteam_discover
    exe = tmp_path / "chosen.exe"
    exe.write_bytes(b"fixture")
    candidate = Candidate(NonSteamSource.ROOT, "root:stable", "Standalone", tmp_path)
    monkeypatch.setattr(steam_locate, "locate_steam", lambda **kw: None)
    def discover(**kwargs):
        assert kwargs["roots"] == [str(tmp_path)]
        return NonSteamDiscovery([candidate], [], ["registry cap"])
    monkeypatch.setattr(nonsteam_discover, "discover_nonsteam", discover)
    config = Config(roots=[str(tmp_path)], exe_overrides={candidate.key: str(exe)})
    result = library.discover_all(LauncherLocations(), config, host=WindowsHost())
    assert result.games[0].key == candidate.key
    assert result.games[0].exe == exe
    assert result.games[0].launch_target is None
    assert result.errors == ["Discovery truncated: registry cap"]


def test_steam_native_and_root_dedup(monkeypatch, tmp_path):
    from xemfg.core.windows import steam_locate, nonsteam_discover
    install = SimpleNamespace()
    monkeypatch.setattr(steam_locate, "locate_steam", lambda **kw: SimpleNamespace(install=install, warnings=()))
    def steam_discover(st, overrides, *, native):
        assert st is install and native is True
        return [Game("steam:1", "Steam game", Source.STEAM, tmp_path)]
    monkeypatch.setattr(library.steam, "discover", steam_discover)
    monkeypatch.setattr(nonsteam_discover, "discover_nonsteam", lambda **kw: NonSteamDiscovery([
        Candidate(NonSteamSource.ROOT, "root:duplicate", "Duplicate", tmp_path)]))
    result = library.discover_all(LauncherLocations(), Config(), host=WindowsHost())
    assert [g.key for g in result.games] == ["steam:1"]


def test_native_host_always_blocks_ini(tmp_path):
    host = WindowsHost()
    assert host.writes_launch_options is False
    assert host.write_preflight([tmp_path / "OptiScaler.ini"])[0].reason == "native-windows-disabled"
