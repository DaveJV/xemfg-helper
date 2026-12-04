"""Epic Games Launcher installed-game discovery (read-only).

Primary records
---------------
* ``%PROGRAMDATA%\\Epic\\EpicGamesLauncher\\Data\\Manifests\\*.item``
  One JSON manifest per installed app.  Playnite's Epic library reads the same
  files (``EpicLauncher.GetInstalledManifests``).
* ``HKLM\\SOFTWARE\\WOW6432Node\\Epic Games\\EpicGamesLauncher`` value
  ``AppDataPath``, when present, points at the launcher's data folder.
* ``%PROGRAMDATA%\\Epic\\UnrealEngineLauncher\\LauncherInstalled.dat`` is a
  second JSON list of installed app names and locations.  Epic's own format is
  not published; Playnite treats the per-app manifests as primary and this list
  as a fallback for stale manifest locations.

The ``.item`` schema is undocumented by Epic but stable in practice and used by
Playnite and legendary.  Manifests are read, never rewritten.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from . import nonsteam_fs
from .nonsteam_env import WindowsEnv
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind
from .nonsteam_registry import HKLM, RegistryReader

_EPIC_KEY_PATHS = (
    r"SOFTWARE\WOW6432Node\Epic Games\EpicGamesLauncher",
    r"SOFTWARE\Epic Games\EpicGamesLauncher",
)
_EPIC_REFERENCE = "Playnite EpicLibrary/EpicLauncher.cs; legendary installed manifests"
_PLUGIN_CATEGORIES = {"plugins", "plugins/engine"}
_INFRA_CATEGORIES = {"digitalextras"}


def _truthy(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes"}


def _manifest_dir(reader: RegistryReader | None, env: WindowsEnv) -> Path:
    if reader is not None:
        for path in _EPIC_KEY_PATHS:
            value = reader.value(HKLM, path, "AppDataPath")
            data_dir = nonsteam_fs.validate_install_dir(value)
            if data_dir is not None:
                return data_dir if data_dir.name.casefold() == "manifests" else data_dir / "Manifests"
    return env.program_data / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"


def _installed_apps(env: WindowsEnv, limits: Limits) -> dict[str, dict]:
    path = env.program_data / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    data = nonsteam_fs.read_json_limited(path, limits.max_manifest_bytes)
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for entry in data.get("InstallationList") or []:
        if not isinstance(entry, dict):
            continue
        app = str(entry.get("AppName") or "").strip()
        if app:
            out[app.casefold()] = entry
    return out


def _manifest_files(directory: Path, limits: Limits) -> tuple[list[Path], bool]:
    """Collect at most ``max_manifest_files`` manifests, then sort that bound.

    ``glob()`` materialises and sorts every ``*.item`` file first, so a
    directory larger than the advertised bound still costs a full scan.  This
    walks the directory once, stops at the bound, and reports truncation.
    """
    files: list[Path] = []
    truncated = False
    scanned = 0
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if scanned >= limits.max_entries_per_folder:
                    truncated = True
                    break
                scanned += 1
                if not entry.name.casefold().endswith(".item"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                path = Path(entry.path)
                if nonsteam_fs.is_reparse_point(path):
                    continue
                if len(files) >= limits.max_manifest_files:
                    truncated = True
                    break
                files.append(path)
    except OSError:
        return [], False
    files.sort(key=lambda path: path.name.casefold())
    return files, truncated


def _categories(data: Mapping[str, object]) -> set[str]:
    raw = data.get("AppCategories") or []
    if isinstance(raw, str):
        return {raw.casefold()}
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {str(value).casefold() for value in raw}


def _is_game_manifest(data: Mapping[str, object]) -> bool:
    if _truthy(data.get("bIsIncompleteInstall")):
        return False
    app = str(data.get("AppName") or "").strip()
    main = str(data.get("MainGameAppName") or "").strip()
    if main and main.casefold() != app.casefold():
        return False
    categories = _categories(data)
    if categories & _PLUGIN_CATEGORIES or categories & _INFRA_CATEGORIES:
        return False
    compatible = data.get("CompatibleApps") or []
    if isinstance(compatible, str):
        compatible = [compatible]
    if any(str(value).startswith("UE_") for value in compatible):
        return False
    if categories and "games" not in categories:
        return False
    return bool(app)


def _install_location(data: Mapping[str, object], app_entry: Mapping[str, object] | None) -> Path | None:
    for source in (data.get("InstallLocation"), (app_entry or {}).get("InstallLocation")):
        path = nonsteam_fs.validate_install_dir(source)
        if path is not None and path.is_dir():
            return path
    return None


def _launch_exe(data: Mapping[str, object], install: Path) -> Path | None:
    value = data.get("LaunchExecutable")
    path = nonsteam_fs.resolve_manifest_exe(install, value)
    try:
        return path if path is not None and path.is_file() and path.suffix.lower() == ".exe" else None
    except (OSError, ValueError):
        return None


def discover(
    reader: RegistryReader | None,
    env: WindowsEnv | None = None,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[Candidate]:
    env = env or WindowsEnv.default()
    limits = limits or Limits()
    manifest_dir = _manifest_dir(reader, env)
    if not manifest_dir.is_dir():
        return []
    manifest_files, truncated = _manifest_files(manifest_dir, limits)
    if truncated and truncations is not None:
        truncations.append(
            f"{manifest_dir}: Epic manifest enumeration truncated at the configured bound"
        )
    app_list = _installed_apps(env, limits)
    candidates: list[Candidate] = []
    for manifest in manifest_files:
        data = nonsteam_fs.read_json_limited(manifest, limits.max_manifest_bytes)
        if not isinstance(data, dict) or not _is_game_manifest(data):
            continue
        app = str(data.get("AppName") or "").strip()
        app_entry = app_list.get(app.casefold())
        install = _install_location(data, app_entry)
        if install is None:
            continue
        preferred = _launch_exe(data, install)
        choice = nonsteam_fs.choose_exe(install, limits, preferred)
        if choice.exe is None and not choice.candidates:
            continue
        title = str(data.get("DisplayName") or install.name or app)
        candidates.append(Candidate(
            source=NonSteamSource.EPIC,
            key=f"epic:{app}",
            title=title,
            install_dir=install,
            exe=choice.exe,
            exe_candidates=list(choice.candidates),
            exe_reason=choice.reason,
            record=RecordKind.MANIFEST,
            evidence=[Evidence(
                kind=RecordKind.MANIFEST,
                location=str(manifest),
                detail=f"AppName={app}",
                documented=False,
                reference=_EPIC_REFERENCE,
            )],
        ))
    return candidates
