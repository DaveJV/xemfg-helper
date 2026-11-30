"""Discover Windows games in the configured custom directories."""
from __future__ import annotations

import os
import re
import stat
from collections import defaultdict
from collections.abc import Callable, Mapping
from pathlib import Path

from ..models import Game, Source
from .exefinder import LIBRARY_DIRS, MAX_DEPTH, SKIP_DIRS, find_exe, is_non_game_exe, is_shipping_exe, rank_exes
from .faugus import PROGRAM_FILES, SKIP_PF_CHILDREN, STORE_GAME_DIRS, SYSTEM_DIRS
from .match import aliases, norm
from .steam import TOOL_NAME_PREFIXES

MAX_GAME_DEPTH = 5
BIN_DIRS = {"bin", "binaries", "win32", "win64", "x86", "x64", "x86_64", "dx11", "dx12", "d3d11", "d3d12",
            "windows_content"}
AUX_DIRS = re.compile(r"^(engine|_?redist|dosdevices|wine|winetools|\.cache|tools|utilities|launcher|bonus)$", re.I)
STORE_DIRS = {parts[0] for parts in STORE_GAME_DIRS}


def _skip_dir(path: Path) -> bool:
    name = path.name
    return bool(SKIP_DIRS.match(name) or AUX_DIRS.match(name)
                or (path.parent.name.lower() == "common" and path.parent.parent.name.lower() == "steamapps"
                    and name.lower().startswith(TOOL_NAME_PREFIXES))
                or (path.parent.name.lower() == "drive_c" and SYSTEM_DIRS.match(name))
                or (path.parent.parent.name.lower() == "drive_c" and PROGRAM_FILES.match(path.parent.name)
                    and name.lower() not in STORE_DIRS and SKIP_PF_CHILDREN.match(name)))


def _install_dir(root: Path, folder: Path, names: list[str]) -> Path:
    """Find the boundary between a library and the files belonging to one install."""
    stems = {norm(Path(name).stem) for name in names}
    parents = [p for p in folder.parents[:MAX_DEPTH] if p.is_relative_to(root)]
    for candidate in reversed(parents):
        if _matches_layout(candidate, folder, stems):
            return candidate
    return folder


def _matches_layout(candidate: Path, folder: Path, stems: set[str]) -> bool:
    if candidate.name.lower() in LIBRARY_DIRS or _skip_dir(candidate):
        return False
    suffix = tuple(part.lower() for part in folder.relative_to(candidate).parts)
    return bool(stems & aliases(candidate.name)
                or suffix[0] in BIN_DIRS
                or suffix[1:3] == ("binaries", "win64")  # Unreal project folder
                or suffix[:2] == ("game", "game")  # bundle with its own runner
                or suffix[:4] == ("game", "prefix", "drive_c", "game"))


def install_ancestors(exe: Path) -> set[Path]:
    """Possible install folders implied by a launcher executable's placement."""
    stems = {norm(exe.stem)}
    return {exe.parent} | {p for p in exe.parents[1:MAX_DEPTH + 1] if _matches_layout(p, exe.parent, stems)}


def _regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _discover_root(root: Path, saved_keys: set[str], saved_exes: dict[Path, tuple[str, bool]],
                   on_error: Callable[[OSError], None]) -> list[Game]:
    folders: dict[Path, list[tuple[Path, list[str]]]] = defaultdict(list)
    # Walking once keeps nested libraries from repeatedly searching the same executable trees.
    for directory, children, files in os.walk(root, onerror=on_error):
        folder = Path(directory)
        depth = len(folder.relative_to(root).parts)
        if depth < MAX_GAME_DEPTH + MAX_DEPTH:
            children[:] = sorted(name for name in children if not _skip_dir(folder / name))
        else:
            children.clear()
        names = [name for name in files if name.lower().endswith(".exe")
                 and (is_shipping_exe(folder, name) or not is_non_game_exe(name))
                 and _regular_file(folder / name)]
        if names:
            install = _install_dir(root, folder, names)
            folders[install].append((folder, names + [f for f in files if f.lower() == "unityplayer.dll"]))

    games = []
    # An unmarked executable folder inside an already identified game belongs to that install.
    # Independently identified child games keep their own boundary.
    unmarked = {
        install for install, entries in folders.items()
        if len(entries) == 1 and entries[0][0] == install
        and not any(name.lower() == "unityplayer.dll" or norm(Path(name).stem) in aliases(install.name)
                    or install / name in saved_exes for name in entries[0][1])
    }
    # A loose executable above several game branches is weak evidence of a game.
    branches: dict[Path, set[str]] = defaultdict(set)
    for install in folders:
        if len(install.relative_to(root).parts) <= MAX_GAME_DEPTH:
            for parent in install.parents:
                if parent in unmarked:
                    branches[parent].add(install.relative_to(parent).parts[0])
    libraries = {parent for parent, children in branches.items() if len(children) > 1}
    for install in sorted(unmarked, key=lambda p: (-len(p.parts), p)):
        parent = next((p for p in install.parents if p in folders or p.name.lower() in LIBRARY_DIRS), None)
        if (install not in libraries and parent is not None and parent in folders
                and parent not in libraries and parent.name.lower() not in LIBRARY_DIRS
                and len(install.relative_to(parent).parts) <= MAX_DEPTH):
            folders[parent].extend(folders.pop(install))

    for install, entries in folders.items():
        if (install in libraries or len(install.relative_to(root).parts) > MAX_GAME_DEPTH
                or install.name.lower() in LIBRARY_DIRS):
            continue
        entries = [(d, files) for d, files in entries if len(d.relative_to(install).parts) <= MAX_DEPTH]
        # Saved keys belong to the recorded executable, even when the original
        # directory is outside this scan or now identifies a different game.
        matched: dict[str, tuple[Path, bool]] = {}
        for directory, files in entries:
            for name in files:
                candidate = directory / name
                if candidate in saved_exes:
                    saved_key, installed = saved_exes[candidate]
                    matched[saved_key] = candidate, installed
        key = f"root:{install}"
        if matched:
            registered = [(saved_key, exe) for saved_key, (exe, installed) in matched.items() if installed]
            key = key if key in matched else next(iter(matched))
            selections = registered or [(key, matched[key][0])]
            reason = "previously installed executable" if registered else "chosen earlier"
            for saved_key, exe in selections:
                games.append(Game(key=saved_key, title=install.name, source=Source.ROOT, install_dir=install,
                                  exe=exe, exe_reason=reason))
            continue

        result = rank_exes(install, entries)
        exe, candidates, reason = result.exe, result.candidates, result.reason
        if not exe and not candidates:
            continue
        if key in saved_keys:
            key = f"root:{exe or min(candidates)}"
            while key in saved_keys:
                key += "/"
        games.append(Game(key=key, title=install.name, source=Source.ROOT, install_dir=install,
                          exe=exe, exe_candidates=candidates, exe_reason=reason))
    return games


def discover(roots: list[str], exe_overrides: dict[str, str] | None = None, *,
             installed_exes: Mapping[str, str] | None = None, errors: list[str] | None = None) -> list[Game]:
    installed_exes = installed_exes or {}
    saved = {key: exe for key, exe in {**(exe_overrides or {}), **installed_exes}.items() if key.startswith("root:")}
    saved_keys: set[str] = set()
    by_exe: dict[Path, tuple[str, bool]] = {}
    for key, exe in saved.items():
        path = Path(os.path.realpath(exe))
        installed = key in installed_exes
        if installed or _regular_file(path):
            saved_keys.add(key)
            if installed or path not in by_exe:
                by_exe[path] = key, installed
    paths: dict[Path, Path] = {}
    for value in roots:
        try:
            root = Path(value).expanduser()
            paths.setdefault(Path(os.path.realpath(root)), root)
        except (ValueError, OSError, RuntimeError) as exc:
            if errors is not None:
                errors.append(f"Custom directory {value}: {exc}")

    games: list[Game] = []
    for real, root in sorted(paths.items()):
        if any(_skip_dir(p) for p in (real, *real.parents)):
            continue
        saved_exes = {root / exe.relative_to(real): identity for exe, identity in by_exe.items()
                      if exe.is_relative_to(real)}

        def on_error(exc: OSError) -> None:
            if errors is not None:
                errors.append(f"Custom directory: {exc}")

        games.extend(_discover_root(root, saved_keys, saved_exes, on_error))
    return games


def game_from_path(path: Path) -> Game | None:
    """A raw path from the command line: an exe, or a folder to search."""
    path = path.expanduser().resolve()
    if path.is_file() and path.suffix.lower() == ".exe":
        return Game(key=f"root:{path.parent}", title=path.parent.name, source=Source.PATH,
                    install_dir=path.parent, exe=path, exe_reason="given on the command line")
    if path.is_dir():
        r = find_exe(path)
        return Game(key=f"root:{path}", title=path.name, source=Source.PATH, install_dir=path,
                    exe=r.exe, exe_candidates=r.candidates, exe_reason=r.reason)
    return None
