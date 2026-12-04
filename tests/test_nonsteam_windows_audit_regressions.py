"""Regression tests for Sol audit findings 2, 3 and 5.

The fixtures reproduce the audited cases directly:

* finding 2: an Epic ``LaunchExecutable`` that escapes its install folder;
* finding 3: a launcher record with a blank/relative install location must not
  fall back to the process working directory;
* finding 5: registry attempt/value enumeration and Epic manifest enumeration
  are bounded and report truncation.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

try:
    import winreg
except ImportError:  # pragma: no cover - POSIX
    winreg = None  # type: ignore[assignment]

from xemfg.core.windows import (
    nonsteam_battlenet,
    nonsteam_ea,
    nonsteam_epic,
    nonsteam_fs,
    nonsteam_gog,
    nonsteam_registry,
    nonsteam_ubisoft,
)
from xemfg.core.windows.nonsteam_env import WindowsEnv
from xemfg.core.windows.nonsteam_model import Limits
from xemfg.core.windows.nonsteam_registry import (
    HKLM,
    MemoryRegistry,
    read_uninstall_entries,
)

_UNINSTALL = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"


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


def write(path: Path, data: bytes | str = b"x" * 1000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def epic_manifest(env: WindowsEnv, name: str, data: dict) -> Path:
    return write(
        env.program_data / "Epic/EpicGamesLauncher/Data/Manifests" / name,
        json.dumps(data),
    )


def _installerdata(folder: Path, executable: str) -> None:
    write(folder / "__Installer/installerdata.xml", f"""<DiPManifest>
  <contentIDs><contentID>repro-content</contentID></contentIDs>
  <gameTitles><gameTitle locale="en_US">Repro Game</gameTitle></gameTitles>
  <runtime><launcher><trial>false</trial>
    <filePath>{executable}</filePath>
  </launcher></runtime>
</DiPManifest>""")


def test_epic_launch_executable_cannot_escape_the_install_folder(tmp_path):
    env = make_env(tmp_path)
    install = tmp_path / "Epic Game"
    write(install / "Game.exe")
    outside = write(tmp_path / "outside.exe")
    epic_manifest(env, "repro.item", {
        "AppName": "Repro",
        "DisplayName": "Repro",
        "InstallLocation": str(install),
        "LaunchExecutable": "../outside.exe",
        "AppCategories": ["games"],
    })

    candidates = nonsteam_epic.discover(MemoryRegistry(), env, Limits())

    assert len(candidates) == 1
    assert candidates[0].exe == install / "Game.exe"
    assert candidates[0].exe != outside

    # The central chooser also rejects a preferred path supplied directly.
    choice = nonsteam_fs.choose_exe(install, Limits(), outside)
    assert choice.exe == install / "Game.exe"


def test_epic_preferred_executable_cannot_traverse_a_reparse_point(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    install = tmp_path / "Epic Game"
    write(install / "Game.exe")
    linked = install / "linked"
    write(linked / "Linked.exe")
    epic_manifest(env, "repro.item", {
        "AppName": "Repro",
        "DisplayName": "Repro",
        "InstallLocation": str(install),
        "LaunchExecutable": "linked/Linked.exe",
        "AppCategories": ["games"],
    })

    original = nonsteam_fs.is_reparse_point
    monkeypatch.setattr(
        nonsteam_fs,
        "is_reparse_point",
        lambda path: str(path).casefold() == str(linked).casefold() or original(path),
    )

    candidates = nonsteam_epic.discover(MemoryRegistry(), env, Limits())

    assert candidates[0].exe == install / "Game.exe"
    assert candidates[0].exe != linked / "Linked.exe"


@pytest.mark.parametrize("value", ["", ".", "relative-folder"])
def test_all_launcher_readers_reject_blank_or_relative_install_locations(
    tmp_path, monkeypatch, value
):
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "Unrelated.exe")
    _installerdata(tmp_path, r"[HKEY_LOCAL_MACHINE\SOFTWARE\EA Games\Repro]\Unrelated.exe")

    gog = MemoryRegistry()
    gog.add(HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games\123", {
        "gameid": "123", "gamename": "Missing Install", "path": value,
    })
    assert nonsteam_gog.discover(gog, Limits()) == []

    ubisoft = MemoryRegistry()
    ubisoft.add(HKLM, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs\555", {
        "InstallDir": value,
    })
    assert nonsteam_ubisoft.discover(ubisoft, Limits()) == []

    battlenet = MemoryRegistry()
    battlenet.add(HKLM, _UNINSTALL + r"\Diablo IV", {
        "DisplayName": "Diablo IV",
        "InstallLocation": value,
        "UninstallString": r'"C:\ProgramData\Battle.net\Agent\Agent.exe" --uid=fen',
    })
    assert nonsteam_battlenet.discover(battlenet, Limits()) == []

    ea = MemoryRegistry()
    ea.add(HKLM, _UNINSTALL + r"\EA Game", {"DisplayName": "EA Game", "InstallLocation": value})
    assert nonsteam_ea.discover(ea, Limits()) == []

    env = make_env(tmp_path)
    epic_manifest(env, "repro.item", {
        "AppName": "Repro",
        "DisplayName": "Repro",
        "InstallLocation": value,
        "LaunchExecutable": "Unrelated.exe",
        "AppCategories": ["games"],
    })
    assert nonsteam_epic.discover(MemoryRegistry(), env, Limits()) == []


class _FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.mark.skipif(winreg is None or os.name != "nt", reason="uses the Windows registry module")
def test_win32_registry_caps_attempts_when_children_cannot_be_opened(monkeypatch):
    parent = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    attempts = {"count": 0}

    def fake_open(self, hive, path):
        return _FakeKey() if path.rstrip("\\").casefold() == parent.casefold() else None

    def fake_enum_key(key, index):
        attempts["count"] += 1
        return f"child{index}"

    monkeypatch.setattr(nonsteam_registry.Win32Registry, "_open", fake_open)
    monkeypatch.setattr(winreg, "EnumKey", fake_enum_key)

    result = nonsteam_registry.Win32Registry().subkeys(HKLM, parent, limit=5)

    assert result == []
    assert result.truncated is True
    assert attempts["count"] == 20  # 4 attempts per advertised result


@pytest.mark.skipif(winreg is None or os.name != "nt", reason="uses the Windows registry module")
def test_win32_registry_caps_values_per_key(monkeypatch):
    parent = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    enum_key_calls = {"count": 0}

    def fake_open(self, hive, path):
        return _FakeKey()

    def fake_enum_key(key, index):
        if index >= 5:
            raise OSError(259, "No more data is available")
        enum_key_calls["count"] += 1
        return f"child{index}"

    def fake_enum_value(key, index):
        return f"value{index}", index, 1

    monkeypatch.setattr(nonsteam_registry.Win32Registry, "_open", fake_open)
    monkeypatch.setattr(winreg, "EnumKey", fake_enum_key)
    monkeypatch.setattr(winreg, "EnumValue", fake_enum_value)

    result = nonsteam_registry.Win32Registry().subkeys(HKLM, parent, limit=5)

    assert len(result) == 5
    assert all(len(values) == nonsteam_registry._MAX_VALUE_ATTEMPTS for _, values in result)
    assert result.truncated is True


def test_registry_result_bound_reports_truncation():
    reader = MemoryRegistry()
    for index in range(12):
        reader.add(HKLM, _UNINSTALL + rf"\App{index}", {"DisplayName": str(index)})

    notes: list[str] = []
    entries = read_uninstall_entries(reader, Limits(max_registry_entries=5), truncations=notes)

    assert len(entries) == 5
    assert any("truncated" in note for note in notes)


def test_epic_manifest_enumeration_is_bounded_before_sorting(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    install = tmp_path / "Epic Game"
    write(install / "Game.exe")
    for index in range(10):
        epic_manifest(env, f"{index:02d}.item", {
            "AppName": f"Repro{index}",
            "DisplayName": f"Repro{index}",
            "InstallLocation": str(install),
            "LaunchExecutable": "Game.exe",
            "AppCategories": ["games"],
        })

    read_paths: list[Path] = []
    original = nonsteam_fs.read_json_limited

    def counting(path: Path, max_bytes: int):
        read_paths.append(Path(path))
        return original(path, max_bytes)

    monkeypatch.setattr(nonsteam_fs, "read_json_limited", counting)
    notes: list[str] = []

    candidates = nonsteam_epic.discover(
        MemoryRegistry(),
        env,
        Limits(max_manifest_files=2),
        truncations=notes,
    )

    manifest_reads = [path for path in read_paths if path.suffix == ".item"]
    assert len(candidates) == 2
    assert len(manifest_reads) == 2
    assert any("truncated" in note for note in notes)
