"""GOG installed-game discovery (read-only).

Primary records
---------------
* ``HKLM\\SOFTWARE\\WOW6432Node\\GOG.com\\Games\\<id>`` (and the 64-bit and
  per-user equivalents) with ``path``, ``exe``, ``gameName``, ``gameId``,
  ``workingDir`` and ``dependson`` values.  This is the install record written
  by GOG's offline installers and by Galaxy.
* ``goggame-<id>.info`` inside the install folder.  GOG writes one JSON file
  per installed product; its ``playTasks`` list names the real game executable.
  Lutris reads the same files (``lutris/util/gog.py``).

``C:\\ProgramData\\GOG.com\\Galaxy\\storage\\galaxy-2.0.db`` is Galaxy's SQLite
database.  Its schema is undocumented and not needed here, so it is deliberately
not opened; the registry and ``.info`` records above cover installed games.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from . import nonsteam_fs
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind
from .nonsteam_registry import HKCU, HKLM, RegistryReader

_GOG_KEYS = (
    (HKLM, r"SOFTWARE\WOW6432Node\GOG.com\Games"),
    (HKLM, r"SOFTWARE\GOG.com\Games"),
    (HKCU, r"Software\GOG.com\Games"),
)
_GOG_REFERENCE = "GOG installer/Galaxy registry record; goggame-<id>.info (Lutris util/gog.py)"


def _info_files(install: Path, gameid: str, limits: Limits) -> list[Path]:
    if gameid:
        exact = install / f"goggame-{gameid}.info"
        try:
            if exact.is_file() and not nonsteam_fs.is_reparse_point(exact):
                return [exact]
        except OSError:
            pass
        return []
    try:
        items = nonsteam_fs.scandir_items(install, limits)
    except OSError:
        return []
    files = [
        item.path
        for item in items
        if item.is_file and item.name.casefold().startswith("goggame-") and item.name.casefold().endswith(".info")
    ]
    files.sort(key=lambda path: path.name.casefold())
    return files[:4]


def _from_info(path: Path, install: Path, limits: Limits) -> tuple[str, Path | None]:
    data = nonsteam_fs.read_json_limited(path, limits.max_manifest_bytes)
    if not isinstance(data, dict):
        return "", None
    title = str(data.get("name") or "")
    tasks = [task for task in (data.get("playTasks") or []) if isinstance(task, dict)]
    tasks = [
        task
        for task in tasks
        if str(task.get("type") or "").casefold() == "filetask"
        and str(task.get("category") or "game").casefold() == "game"
    ]
    primary = next((task for task in tasks if task.get("isPrimary")), tasks[0] if tasks else None)
    if primary is None or not primary.get("path"):
        return title, None
    value = str(primary.get("path") or "")
    exe = nonsteam_fs.resolve_manifest_exe(install, value)
    try:
        if exe is not None and exe.is_file() and exe.suffix.lower() == ".exe":
            return title, exe
    except (OSError, ValueError):
        pass
    return title, None


def _registry_exe(values: Mapping[str, object], install: Path) -> Path | None:
    value = values.get("exe")
    if not value:
        return None
    text = nonsteam_fs.clean_path(value)
    if not text or "\x00" in text:
        return None
    try:
        raw = Path(text)
    except (OSError, ValueError):
        return None
    if raw.is_absolute():
        exe = nonsteam_fs.resolve_manifest_exe(install, value)
    else:
        working = install
        if values.get("workingdir"):
            candidate = nonsteam_fs.validate_install_dir(values.get("workingdir"))
            if candidate is not None:
                working = candidate
        exe = nonsteam_fs.resolve_manifest_exe(working, value)
    try:
        return exe if exe is not None and exe.is_file() and exe.suffix.lower() == ".exe" else None
    except (OSError, ValueError):
        return None


def _is_dlc(values: Mapping[str, object]) -> bool:
    value = str(values.get("dependson") or "").strip()
    return bool(value and value != "0")


def discover(
    reader: RegistryReader | None,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[Candidate]:
    limits = limits or Limits()
    if reader is None:
        return []
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for hive, key_path in _GOG_KEYS:
        subkeys = reader.subkeys(hive, key_path, limit=limits.max_registry_entries)
        if getattr(subkeys, "truncated", False) and truncations is not None:
            truncations.append(
                f"{hive}\\{key_path}: GOG registry enumeration truncated at the configured bound"
            )
        for subkey, values in subkeys:
            if _is_dlc(values):
                continue
            install = nonsteam_fs.validate_install_dir(values.get("path"))
            if install is None or not install.is_dir():
                continue
            gameid = str(values.get("gameid") or subkey).strip()
            identity = f"{hive.casefold()}:{gameid.casefold()}:{nonsteam_fs.canonical_path(install)}"
            if identity in seen:
                continue
            seen.add(identity)

            title = str(values.get("gamename") or "")
            exe = _registry_exe(values, install)
            manifest: Path | None = None
            for info in _info_files(install, gameid, limits):
                info_title, info_exe = _from_info(info, install, limits)
                title = title or info_title
                if info_exe is not None:
                    exe = info_exe
                    manifest = info
                    break
            choice = nonsteam_fs.choose_exe(install, limits, exe)
            if choice.exe is None and not choice.candidates:
                continue
            evidence = [Evidence(
                kind=RecordKind.REGISTRY,
                location=f"{hive}\\{key_path}\\{subkey}",
                detail=f"GOG game id {gameid}",
                documented=False,
                reference=_GOG_REFERENCE,
            )]
            if manifest is not None:
                evidence.append(Evidence(
                    kind=RecordKind.MANIFEST,
                    location=str(manifest),
                    detail="goggame playTasks",
                    documented=False,
                    reference=_GOG_REFERENCE,
                ))
            candidates.append(Candidate(
                source=NonSteamSource.GOG,
                key=f"gog:{gameid}",
                title=title or install.name,
                install_dir=install,
                exe=choice.exe,
                exe_candidates=list(choice.candidates),
                exe_reason=choice.reason,
                record=RecordKind.MANIFEST if manifest is not None else RecordKind.REGISTRY,
                evidence=evidence,
            ))
    return candidates
