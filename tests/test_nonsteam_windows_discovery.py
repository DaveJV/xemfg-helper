from __future__ import annotations

import json
from pathlib import Path

from xemfg.core.windows import discover_nonsteam
from xemfg.core.windows.nonsteam_env import WindowsEnv
from xemfg.core.windows.nonsteam_model import (
    CompatState,
    Limits,
    NonSteamSource,
    RecordKind,
)
from xemfg.core.windows.nonsteam_registry import HKLM, MemoryRegistry


def make_env(tmp_path: Path) -> WindowsEnv:
    return WindowsEnv(
        program_data=tmp_path / "ProgramData",
        local_app_data=tmp_path / "LocalAppData",
        app_data=tmp_path / "AppData",
        user_profile=tmp_path / "User",
        system_drive=tmp_path / "C",
        system_root=tmp_path / "C/Windows",
        program_files=(tmp_path / "C/Program Files",),
    )


def write(path: Path, data: bytes = b"x" * 1000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_launcher_evidence_wins_over_the_same_install_found_by_a_root(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "GOG Game"
    write(install / "Game.exe")
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\9", {
        "gameid": "9", "gamename": "GOG Game", "path": str(install), "exe": "Game.exe",
    })

    discovery = discover_nonsteam(reader=reader, env=env, limits=Limits(), roots=[install])

    assert len(discovery.candidates) == 1
    candidate = discovery.candidates[0]
    assert candidate.source is NonSteamSource.GOG
    assert candidate.record is RecordKind.REGISTRY
    assert candidate.compat is CompatState.UNCHECKED
    assert candidate.discovered_only is True


def test_roots_work_without_any_launcher_record(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Standalone"
    write(root / "bin/Standalone.exe")

    discovery = discover_nonsteam(reader=MemoryRegistry(), env=env, limits=Limits(), roots=[root])

    assert len(discovery.candidates) == 1
    candidate = discovery.candidates[0]
    assert candidate.source is NonSteamSource.ROOT
    assert candidate.install_dir == root
    assert discovery.by_key(candidate.key) is candidate
    assert discovery.by_source()[NonSteamSource.ROOT] == [candidate]


def test_epic_evidence_wins_over_a_root_hit_of_the_same_folder(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Epic Game"
    write(install / "EpicGame.exe")
    manifest_dir = env.program_data / "Epic/EpicGamesLauncher/Data/Manifests"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "epic.item").write_text(json.dumps({
        "AppName": "Epic",
        "DisplayName": "Epic Game",
        "InstallLocation": str(install),
        "LaunchExecutable": "EpicGame.exe",
        "AppCategories": ["games"],
    }), encoding="utf-8")

    discovery = discover_nonsteam(reader=MemoryRegistry(), env=env, limits=Limits(), roots=[install])

    assert len(discovery.candidates) == 1
    assert discovery.candidates[0].source is NonSteamSource.EPIC
    assert discovery.candidates[0].record is RecordKind.MANIFEST


def test_one_broken_launcher_does_not_hide_the_others(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Epic Game"
    write(install / "EpicGame.exe")
    manifest_dir = env.program_data / "Epic/EpicGamesLauncher/Data/Manifests"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "epic.item").write_text(json.dumps({
        "AppName": "Epic",
        "DisplayName": "Epic Game",
        "InstallLocation": str(install),
        "LaunchExecutable": "EpicGame.exe",
        "AppCategories": ["games"],
    }), encoding="utf-8")

    class BrokenGog(MemoryRegistry):
        def subkeys(self, hive, path, *, limit=5_000):
            if "GOG.com" in path:
                raise OSError("simulated broken GOG key")
            return super().subkeys(hive, path, limit=limit)

    discovery = discover_nonsteam(reader=BrokenGog(), env=env, limits=Limits())

    assert [candidate.source for candidate in discovery.candidates] == [NonSteamSource.EPIC]
    assert any(error.startswith("GOG:") for error in discovery.errors)


def test_opennr_host_executables_are_not_candidates_and_a_real_launcher_stays(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Bridgehead"
    write(install / "Bridgehead.exe", b"x" * 2000)
    write(install / "x86/OptiScalerDx9Host.exe", b"x" * 90000)
    write(install / "OptiScaler64/OptiScalerDx9Host.exe", b"x" * 90000)
    write(install / "amd-nr-host64.exe", b"x" * 90000)
    other = tmp_path / "Hostage"
    write(other / "Hostage.exe")

    discovery = discover_nonsteam(reader=MemoryRegistry(), env=env, limits=Limits(), roots=[tmp_path])

    chosen = {candidate.install_dir: candidate.exe for candidate in discovery.candidates}
    assert chosen == {install: install / "Bridgehead.exe", other: other / "Hostage.exe"}
