"""Bounded, read-only filesystem helpers for Windows game discovery.

The scanner deliberately does not use ``os.walk(followlinks=True)``.  It walks
one directory at a time, never descends into a reparse point (symlink or
junction), and applies depth and entry limits so a selected library root can
never turn into a whole-drive crawl.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ..discovery import exefinder
from .nonsteam_env import WindowsEnv
from .nonsteam_model import Limits

REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

# Folders that hold installers, engine tools, anti-cheat runtimes or launcher
# data rather than a playable game.  Names are compared case-insensitively.
_SKIP_DIR = re.compile(
    r"^(?:"
    r"windows|windowsapps|system32|syswow64|winsxs|servicing|assembly|"
    r"microsoft\.net|\$recycle\.bin|system volume information|recovery|perflogs|"
    r"programdata|appdata|node_modules|\.git|\.svn|\.hg|"
    r"redist|_redist|redistributables?|_redistributables?|_?commonredist|__installer|_installer|installers?|"
    r"directx|vcredist|dotnet|support|easyanticheat|battleye|prereq(?:uisite)?s?|thirdparty|"
    r"tools|utilities|launcher|engine|optiscaler|\.xemfg|_backup.*|_original.*|_crack|"
    r"playnite|openmw[-_ ]setup|momw[-_ ]tools(?:[-_ ][\d.]+)?|"
    r"downloading|workshop|temp|compatdata|shadercache|depotcache|"
    r"proton.*|steam linux runtime.*|steamworks common.*|steamvr.*"
    r")$",
    re.IGNORECASE,
)

_SKIP_ROOT_NAMES = {
    "$recycle.bin",
    "system volume information",
    "recovery",
    "perflogs",
    "windowsapps",
}

# Launcher helpers that the shared executable filter does not name.
_EXTRA_NON_GAME = re.compile(
    r"^(?:uplay|upc)[_-].*loader|(?:^|[_-])loader(?:[_-]|$)|^(?:utility|utilities|tool|tools)$",
    re.IGNORECASE,
)


def canonical_path(path: str | Path) -> str:
    """Stable comparison key: absolute, real, and case-folded on Windows."""
    raw = os.path.expandvars(os.path.expanduser(str(path)))
    try:
        real = os.path.realpath(os.path.abspath(raw))
    except (OSError, RuntimeError, ValueError):
        real = os.path.abspath(raw)
    return os.path.normcase(real)


def clean_path(value: object) -> str:
    """Registry paths are sometimes quoted, padded or environment-relative."""
    text = str(value or "").strip().strip('"').strip()
    try:
        return os.path.normpath(os.path.expandvars(text)) if text else ""
    except (OSError, ValueError):
        return ""


def validate_install_dir(value: object) -> Path | None:
    """Return an absolute launcher install location, or ``None``.

    Blank, relative and malformed launcher values are rejected *before* a
    ``Path`` is built.  ``Path("")`` is ``Path(".")``, which would silently
    turn a missing registry value into the process working directory.
    """
    text = clean_path(value)
    if not text or "\x00" in text:
        return None
    try:
        path = Path(text)
        if not path.is_absolute():
            return None
    except (OSError, ValueError):
        return None
    return path


def is_contained(root: Path, candidate: Path) -> bool:
    """True when ``candidate`` resolves below ``root`` without aliasing.

    Both sides are resolved (so ``..`` and symlinks/junctions cannot escape)
    and every component below ``root`` is checked for a reparse point.
    Nonexistent candidates are rejected because their containment cannot be
    verified.
    """
    try:
        root_abs = Path(os.path.abspath(root))
        candidate_abs = Path(os.path.abspath(candidate))
        root_real = Path(os.path.realpath(root_abs))
        candidate_real = Path(os.path.realpath(candidate_abs))
    except (OSError, RuntimeError, ValueError):
        return False
    try:
        if not candidate_real.is_relative_to(root_real):
            return False
        relative = candidate_abs.relative_to(root_abs)
    except (OSError, ValueError, AttributeError):
        return False
    current = root_abs
    for part in relative.parts:
        current = current / part
        if is_reparse_point(current):
            return False
    return True


def resolve_manifest_exe(install_dir: Path, value: object) -> Path | None:
    """Resolve a manifest executable only when it stays inside the install.

    Absolute and relative manifest values are both accepted, but the result
    must resolve below ``install_dir`` and must not cross a reparse point.
    """
    install_dir = Path(install_dir)
    try:
        if not install_dir.is_absolute():
            return None
    except (OSError, ValueError):
        return None
    text = clean_path(value)
    if not text or "\x00" in text:
        return None
    try:
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = install_dir / candidate
    except (OSError, ValueError):
        return None
    return candidate if is_contained(install_dir, candidate) else None


def is_reparse_point(path: Path) -> bool:
    """True for symlinks and Windows junctions/reparse points.

    Tests can replace this function to simulate a junction on a machine where
    creating one requires privileges.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & REPARSE_POINT) or stat.S_ISLNK(info.st_mode)


def is_skipped_dir(path: Path) -> bool:
    return path.name.casefold() in _SKIP_ROOT_NAMES or bool(_SKIP_DIR.match(path.name))


def read_text_limited(path: Path, max_bytes: int) -> str:
    """Read a manifest with a hard byte cap.  Raises ``OSError``/``ValueError``."""
    with open(path, "rb") as f:
        data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"file is larger than {max_bytes} bytes: {path}")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def read_json_limited(path: Path, max_bytes: int) -> object | None:
    try:
        return json.loads(read_text_limited(path, max_bytes))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


@dataclass(frozen=True)
class DirItem:
    name: str
    path: Path
    is_dir: bool
    is_file: bool


def scandir_items(path: Path, limits: Limits, errors: list[str] | None = None) -> list[DirItem]:
    """Sorted directory entries, skipping reparse points and respecting bounds."""
    items: list[DirItem] = []
    with os.scandir(path) as iterator:
        for index, entry in enumerate(iterator):
            if index >= limits.max_entries_per_folder:
                if errors is not None:
                    errors.append(f"Discovery truncated: entry limit at {path}")
                break
            entry_path = Path(entry.path)
            if is_reparse_point(entry_path):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            items.append(DirItem(entry.name, entry_path, is_dir, is_file))
    items.sort(key=lambda item: item.name.casefold())
    return items


def walk_exe_folders(
    root: Path,
    limits: Limits,
    *,
    max_depth: int | None = None,
    errors: list[str] | None = None,
) -> Iterator[tuple[Path, list[str]]]:
    """Yield ``(folder, files)`` where ``files`` contains plausible game exes.

    ``files`` also carries ``UnityPlayer.dll`` so the shared executable ranker
    can use the same Unity signal as the Linux adapters.  Only folders with at
    least one plausible executable are yielded.
    """
    root = Path(root)
    if not root.is_dir():
        return
    depth_limit = limits.max_depth if max_depth is None else max_depth
    stack: list[tuple[Path, int]] = [(root, 0)]
    visited_folders = 0
    while stack:
        folder, depth = stack.pop()
        try:
            items = scandir_items(folder, limits, errors)
        except OSError as exc:
            if errors is not None:
                errors.append(f"scan skipped {folder}: {exc}")
            continue
        visited_folders += 1
        if visited_folders > limits.max_folders:
            if errors is not None:
                errors.append(f"Discovery truncated: folder limit at {root}")
            return
        files: list[str] = []
        has_exe = False
        for item in items:
            if not item.is_file:
                continue
            low = item.name.lower()
            if low == "unityplayer.dll":
                files.append(item.name)
            elif low.endswith(".exe") and (
                exefinder.is_shipping_exe(folder, item.name) or not exefinder.is_non_game_exe(item.name)
            ) and not _EXTRA_NON_GAME.search(Path(item.name).stem):
                files.append(item.name)
                has_exe = True
        if has_exe:
            yield folder, files
        if depth >= depth_limit:
            if errors is not None and any(item.is_dir and not is_skipped_dir(item.path) for item in items):
                errors.append(f"Discovery truncated: depth limit at {folder}")
            continue
        for item in reversed(items):
            if item.is_dir and not is_skipped_dir(item.path):
                stack.append((item.path, depth + 1))


@dataclass(frozen=True)
class ExeChoice:
    exe: Path | None
    candidates: list[Path]
    reason: str


def choose_exe(install_dir: Path, limits: Limits, preferred: Path | None = None) -> ExeChoice:
    """Use a manifest executable when it exists, otherwise rank bounded candidates.

    Preferred executables are validated centrally: a manifest value may not
    escape ``install_dir`` (``..`` or an absolute path) or traverse a reparse
    point.  Callers that hold raw manifest strings should use
    :func:`resolve_manifest_exe` first.
    """
    install_dir = Path(install_dir)
    try:
        if not install_dir.is_absolute():
            return ExeChoice(None, [], f"install folder is not absolute: {install_dir}")
    except (OSError, ValueError):
        return ExeChoice(None, [], "install folder is malformed")
    if preferred is not None:
        try:
            preferred = Path(preferred)
            if (
                preferred.is_file()
                and preferred.suffix.lower() == ".exe"
                and is_contained(install_dir, preferred)
            ):
                return ExeChoice(preferred, [], "manifest executable")
        except (OSError, ValueError):
            pass
    if not install_dir.is_dir():
        return ExeChoice(None, [], f"folder missing: {install_dir}")
    scan_errors: list[str] = []
    folders = list(walk_exe_folders(install_dir, limits, errors=scan_errors))
    if not folders:
        return ExeChoice(None, [], "; ".join(["no game .exe found", *scan_errors]))
    result = exefinder.rank_exes(install_dir, folders)
    return ExeChoice(result.exe, result.candidates, "; ".join([result.reason, *scan_errors]))


def is_forbidden_root(path: Path, env: WindowsEnv | None = None) -> str | None:
    """Return a reason when selecting ``path`` would mean scanning system data."""
    env = env or WindowsEnv.default()
    candidate = Path(path).expanduser()
    try:
        resolved = Path(os.path.realpath(candidate))
    except (OSError, RuntimeError, ValueError):
        resolved = candidate.absolute()

    if candidate.anchor and str(candidate) == candidate.anchor:
        return "volume roots are not scanned; select a game or library folder"
    if os.name == "nt" and len(str(candidate)) == 2 and str(candidate)[1] == ":":
        return "volume roots are not scanned; select a game or library folder"
    if resolved.parent == resolved:
        return "volume roots are not scanned; select a game or library folder"
    if any(part.casefold() == "windowsapps" for part in resolved.parts):
        return "WindowsApps is protected; its packages are not scanned"
    if resolved.name.casefold() in _SKIP_ROOT_NAMES:
        return "temporary or system folder is not scanned"
    if any(part.casefold() in {"$recycle.bin", "system volume information"} for part in resolved.parts):
        return "temporary or system folder is not scanned"

    special = [env.system_drive, env.system_root, env.program_data, env.user_profile, *env.program_files]
    for protected in special:
        try:
            if resolved == Path(os.path.realpath(protected)):
                return f"system location is not scanned: {protected}"
        except (OSError, RuntimeError, ValueError):
            continue
    try:
        if os.name == "nt" and resolved.is_relative_to(Path(os.path.realpath(env.system_root))):
            return "system location is not scanned: the Windows directory"
    except (OSError, ValueError, AttributeError):
        pass
    return None
