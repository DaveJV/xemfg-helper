from __future__ import annotations

import json
from pathlib import Path

from xemfg.core.windows import (
    nonsteam_battlenet,
    nonsteam_ea,
    nonsteam_epic,
    nonsteam_gog,
    nonsteam_ubisoft,
)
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


def write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def epic_manifest(env: WindowsEnv, name: str, data: dict) -> Path:
    return write(env.program_data / "Epic/EpicGamesLauncher/Data/Manifests" / name, json.dumps(data))


def test_epic_uses_the_item_manifest_and_its_launch_executable(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Games/Epic Game"
    write(install / "bin/EpicGame.exe", b"x" * 1000)
    manifest = epic_manifest(env, "Epic.item", {
        "AppName": "EpicApp",
        "DisplayName": "Epic Game",
        "InstallLocation": str(install),
        "LaunchExecutable": "bin/EpicGame.exe",
        "AppCategories": ["games"],
        "CatalogNamespace": "ns",
        "CatalogItemId": "cid",
    })

    candidates = nonsteam_epic.discover(MemoryRegistry(), env, Limits())

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source is NonSteamSource.EPIC
    assert candidate.key == "epic:EpicApp"
    assert candidate.title == "Epic Game"
    assert candidate.exe == install / "bin/EpicGame.exe"
    assert candidate.record is RecordKind.MANIFEST
    assert candidate.compat is CompatState.UNCHECKED
    assert candidate.evidence[0].location == str(manifest)
    assert candidate.evidence[0].documented is False


def test_epic_skips_dlc_plugins_incomplete_installs_and_missing_folders(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Games/Valid"
    write(install / "Valid.exe", b"x" * 1000)
    epic_manifest(env, "valid.item", {
        "AppName": "Valid", "DisplayName": "Valid", "InstallLocation": str(install), "AppCategories": ["games"],
    })
    epic_manifest(env, "dlc.item", {
        "AppName": "Dlc", "MainGameAppName": "Base", "InstallLocation": str(install),
    })
    epic_manifest(env, "plugin.item", {
        "AppName": "Plugin", "InstallLocation": str(install), "AppCategories": ["plugins"],
    })
    epic_manifest(env, "incomplete.item", {
        "AppName": "Incomplete", "InstallLocation": str(install), "bIsIncompleteInstall": True,
    })
    epic_manifest(env, "missing.item", {
        "AppName": "Missing", "InstallLocation": str(tmp_path / "does-not-exist"), "AppCategories": ["games"],
    })

    candidates = nonsteam_epic.discover(MemoryRegistry(), env, Limits())

    assert [candidate.key for candidate in candidates] == ["epic:Valid"]


def test_epic_uses_launcher_installed_dat_when_a_manifest_location_is_stale(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Games/Recovered"
    write(install / "Recovered.exe", b"x" * 1000)
    write(env.program_data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat", json.dumps({
        "InstallationList": [{"AppName": "Recovered", "InstallLocation": str(install)}],
    }))
    epic_manifest(env, "recovered.item", {
        "AppName": "Recovered", "DisplayName": "Recovered", "InstallLocation": str(tmp_path / "stale"),
        "AppCategories": ["games"],
    })

    candidates = nonsteam_epic.discover(MemoryRegistry(), env, Limits())

    assert len(candidates) == 1
    assert candidates[0].install_dir == install
    assert candidates[0].exe == install / "Recovered.exe"


def test_epic_reads_appdatapath_from_the_launcher_registry(tmp_path):
    env = make_env(tmp_path)
    data_dir = tmp_path / "CustomEpicData"
    install = tmp_path / "Games/Custom"
    write(install / "Custom.exe", b"x" * 1000)
    write(data_dir / "Manifests/custom.item", json.dumps({
        "AppName": "Custom", "DisplayName": "Custom", "InstallLocation": str(install),
        "LaunchExecutable": "Custom.exe", "AppCategories": ["games"],
    }))
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\Epic Games\EpicGamesLauncher", {"AppDataPath": str(data_dir)})

    candidates = nonsteam_epic.discover(reader, env, Limits())

    assert [candidate.key for candidate in candidates] == ["epic:Custom"]


def test_gog_prefers_the_goggame_info_play_task_over_the_registry_exe(tmp_path):
    install = tmp_path / "GOG Game"
    write(install / "bin/Game.exe", b"x" * 1000)
    write(install / "goggame-123.info", json.dumps({
        "name": "GOG Game",
        "playTasks": [
            {"type": "FileTask", "category": "game", "path": "bin/Game.exe", "isPrimary": True},
            {"type": "FileTask", "category": "game", "path": "other.exe"},
        ],
    }))
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\123", {
        "gameid": "123", "gamename": "GOG Game", "path": str(install), "exe": "missing.exe",
    })

    candidates = nonsteam_gog.discover(reader, Limits())

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source is NonSteamSource.GOG
    assert candidate.key == "gog:123"
    assert candidate.exe == install / "bin/Game.exe"
    assert candidate.record is RecordKind.MANIFEST
    assert any(evidence.location.endswith("goggame-123.info") for evidence in candidate.evidence)


def test_gog_skips_dlc_and_missing_install_folders(tmp_path):
    install = tmp_path / "GOG Game"
    write(install / "Game.exe", b"x" * 1000)
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\1", {
        "gameid": "1", "gamename": "Base", "path": str(install), "exe": "Game.exe",
    })
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\2", {
        "gameid": "2", "gamename": "DLC", "path": str(install), "dependson": "1",
    })
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\3", {
        "gameid": "3", "gamename": "Gone", "path": str(tmp_path / "gone"),
    })

    candidates = nonsteam_gog.discover(reader, Limits())

    assert [candidate.key for candidate in candidates] == ["gog:1"]


def test_ubisoft_reads_installdir_and_the_uplay_uninstall_title(tmp_path):
    install = tmp_path / "Ubisoft Game"
    write(install / "bin/Game.exe", b"x" * 1000)
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs\555", {"InstallDir": str(install)})
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Uplay Install 555",
               {"DisplayName": "Ubisoft Game"})

    candidates = nonsteam_ubisoft.discover(reader, Limits())

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source is NonSteamSource.UBISOFT
    assert candidate.key == "ubisoft:555"
    assert candidate.title == "Ubisoft Game"
    assert candidate.exe == install / "bin/Game.exe"
    assert candidate.record is RecordKind.REGISTRY


def test_battlenet_uses_uninstall_uid_records_and_skips_the_client(tmp_path):
    install = tmp_path / "Diablo IV"
    write(install / "Diablo IV.exe", b"x" * 1000)
    reader = MemoryRegistry()
    uninstall = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    reader.add(HKLM, uninstall + r"\Diablo IV", {
        "DisplayName": "Diablo IV",
        "InstallLocation": str(install),
        "UninstallString": r'"C:\ProgramData\Battle.net\Agent\Agent.exe" --uid=fen',
    })
    reader.add(HKLM, uninstall + r"\Battle.net", {
        "DisplayName": "Battle.net",
        "InstallLocation": str(tmp_path / "Battle.net"),
        "UninstallString": r'"C:\ProgramData\Battle.net\Agent\Agent.exe" --uid=battle.net',
    })
    reader.add(HKLM, uninstall + r"\Unrelated", {
        "DisplayName": "Unrelated",
        "InstallLocation": str(install),
        "UninstallString": r'"C:\Other\uninstall.exe" --uid=other',
    })

    candidates = nonsteam_battlenet.discover(reader, Limits())

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source is NonSteamSource.BATTLENET
    assert candidate.key == "battlenet:fen"
    assert candidate.title == "Diablo IV"
    assert candidate.exe == install / "Diablo IV.exe"


def test_ea_reads_installerdata_and_rejects_infrastructure_and_bad_xml(tmp_path):
    install = tmp_path / "EA Game"
    write(install / "bin/Game.exe", b"x" * 1000)
    write(install / "__Installer/installerdata.xml", """<?xml version="1.0" encoding="utf-8"?>
<DiPManifest>
  <contentIDs><contentID>ea-content-1</contentID></contentIDs>
  <gameTitles><gameTitle locale="en_US">EA Game</gameTitle></gameTitles>
  <runtime><launcher><trial>false</trial>
    <filePath>[HKEY_LOCAL_MACHINE\\SOFTWARE\\EA Games\\Game]\\bin\\Game.exe</filePath>
    <parameters>-arg</parameters>
  </launcher></runtime>
</DiPManifest>""")

    infra = tmp_path / "EA Desktop"
    write(infra / "__Installer/installerdata.xml", """<DiPManifest>
  <contentIDs><contentID>ea-app</contentID></contentIDs>
  <gameTitles><gameTitle locale="en_US">EA app</gameTitle></gameTitles>
</DiPManifest>""")

    broken = tmp_path / "Broken EA"
    write(broken / "__Installer/installerdata.xml", "<not-xml")

    reader = MemoryRegistry()
    uninstall = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    reader.add(HKLM, uninstall + r"\EA Game", {"DisplayName": "EA Game", "InstallLocation": str(install)})
    reader.add(HKLM, uninstall + r"\EA app", {"DisplayName": "EA app", "InstallLocation": str(infra)})
    reader.add(HKLM, uninstall + r"\Broken", {"DisplayName": "Broken", "InstallLocation": str(broken)})

    candidates = nonsteam_ea.discover(reader, Limits())

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source is NonSteamSource.EA
    assert candidate.key == "ea:ea-content-1"
    assert candidate.title == "EA Game"
    assert candidate.exe == install / "bin/Game.exe"
    assert candidate.record is RecordKind.MANIFEST
    assert candidate.compat is CompatState.UNCHECKED
