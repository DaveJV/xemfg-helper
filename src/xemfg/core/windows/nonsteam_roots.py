"""Bounded discovery inside folders the user selected.

This is the launcher-independent path: it works on any drive and for a
standalone game, with no Steam, Epic, GOG, Ubisoft, EA or Battle.net install.
The root list itself remains the existing user configuration; this module only
reads it and returns candidates.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ..discovery import exefinder
from . import nonsteam_fs
from .nonsteam_env import WindowsEnv
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind

# Folders that sit between the game root and its executable.
_CLIMB_DIRS = {
    "bin",
    "binaries",
    "win32",
    "win64",
    "x86",
    "x64",
    "x86_64",
    "dx11",
    "dx12",
    "d3d11",
    "d3d12",
    "windows_content",
}
_MAX_BOUNDARY_CLIMB = 3
# Shipping binaries of one title (campaign/MP components) are near-identical builds. Below this
# size the same-name test is too weak for tools, demos and unrelated small programs.
_MIN_COMPONENT_BYTES = 64 * 1024 * 1024


@dataclass
class RootScanResult:
    candidates: list[Candidate] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _should_climb(folder: Path) -> bool:
    name = folder.name.casefold()
    parent = folder.parent.name.casefold()
    if name in _CLIMB_DIRS:
        return True
    if name in {"win32", "win64"} and parent == "binaries":
        return True
    if name == "binaries" and parent != "engine":
        return True
    return name == "game" and parent == "game"


def _install_boundary(root: Path, folder: Path) -> Path:
    current = folder
    for _ in range(_MAX_BOUNDARY_CLIMB):
        if current == root:
            break
        parent = current.parent
        try:
            if not parent.is_relative_to(root):
                break
        except (OSError, ValueError):
            break
        if not _should_climb(current):
            break
        current = parent
    return current


def _has_shipping_exe(items: list[tuple[Path, list[str]]]) -> bool:
    return any(name.lower().endswith("-shipping.exe") for _, files in items for name in files)


def _merge_unreal_packaging_roots(entries: dict[Path, list[tuple[Path, list[str]]]]) -> None:
    """Fold a repack's nested Unreal project into its packaging folder.

    FitGirl-style repacks put a small bootstrap executable in the outer folder and the real
    ``Binaries/Win64/*-Shipping.exe`` one level down, next to an ``Engine`` directory. Both
    folders look like installs to a plain walk, which used to produce two games for one title.
    Only that exact shape is merged; unrelated or separately installed games stay separate.
    """
    for install in list(entries):
        parent = install.parent
        if (parent in entries and _has_shipping_exe(entries[install])
                and (parent / "Engine").is_dir()):
            entries[parent].extend(entries.pop(install))


def _merge_nested_build_components(candidates: list[Candidate],
                                   preserve_keys: Iterable[str] = ()) -> list[Candidate]:
    """Fold a same-build campaign/MP executable into its enclosing game install.

    Only a nested candidate whose chosen exe is a near-identical-sized sibling of the enclosing
    install's exe, sharing a name token, is folded. That is the Call of Duty style layout
    (``cod.exe`` plus ``sp26/sp26-cod.exe``); a different game, a smaller demo or a tool stays
    separate. An explicit executable choice for the nested key always preserves it.
    """
    preserved = {str(key).casefold() for key in preserve_keys}
    by_dir = {candidate.install_dir: candidate for candidate in candidates}
    removed: set[str] = set()
    for child in candidates:
        if child.key.casefold() in preserved or child.exe is None:
            continue
        parent = None
        for ancestor in child.install_dir.parents:
            found = by_dir.get(ancestor)
            if found is not None and found.exe is not None:
                parent = found
                break
        if parent is None:
            continue
        try:
            if not child.install_dir.is_relative_to(parent.install_dir):
                continue
            child_size, parent_size = child.exe.stat().st_size, parent.exe.stat().st_size
        except (OSError, ValueError):
            continue
        if min(child_size, parent_size) < _MIN_COMPONENT_BYTES:
            continue
        if abs(child_size - parent_size) > exefinder.TIE_RATIO * max(child_size, parent_size):
            continue
        child_tokens = {t for t in re.split(r"[^a-z0-9]+", child.exe.stem.casefold()) if t}
        parent_tokens = {t for t in re.split(r"[^a-z0-9]+", parent.exe.stem.casefold()) if t}
        if not child_tokens & parent_tokens:
            continue
        removed.add(child.key.casefold())
    return [candidate for candidate in candidates if candidate.key.casefold() not in removed]


def _scan_one(root: Path, limits: Limits, errors: list[str] | None = None,
              preserve_keys: Iterable[str] = ()) -> list[Candidate]:
    entries: dict[Path, list[tuple[Path, list[str]]]] = {}
    for folder, files in nonsteam_fs.walk_exe_folders(root, limits, errors=errors):
        install = _install_boundary(root, folder)
        entries.setdefault(install, []).append((folder, files))
    _merge_unreal_packaging_roots(entries)

    candidates: list[Candidate] = []
    for install in sorted(entries, key=lambda path: (len(path.parts), str(path).casefold())):
        result = exefinder.rank_exes(install, entries[install])
        if result.exe is None and not result.candidates:
            continue
        candidates.append(Candidate(
            source=NonSteamSource.ROOT,
            key=f"root:{install}",
            title=install.name or root.name,
            install_dir=install,
            exe=result.exe,
            exe_candidates=list(result.candidates),
            exe_reason=result.reason,
            record=RecordKind.FOLDER,
            evidence=[Evidence(
                kind=RecordKind.FOLDER,
                location=str(install),
                detail="user-selected library or single-game folder",
                documented=True,
                reference="existing xemfg custom roots; no launcher required",
            )],
        ))
    return _merge_nested_build_components(candidates, preserve_keys)


def _dedupe(candidates: list[Candidate]) -> list[Candidate]:
    """Overlapping roots (a library and one game inside it) must not duplicate a key."""
    by_key: dict[str, Candidate] = {}
    for candidate in candidates:
        by_key.setdefault(candidate.key.casefold(), candidate)
    return sorted(by_key.values(), key=lambda candidate: candidate.title.casefold())


def scan_roots(
    roots: Iterable[str | Path],
    limits: Limits | None = None,
    env: WindowsEnv | None = None,
    *,
    preserve_keys: Iterable[str] = (),
) -> RootScanResult:
    """Scan each unique, allowed user root once.

    Missing folders, volume roots and system locations are reported as errors.
    Reparse points are skipped rather than followed, so aliases cannot create
    loops or duplicate the same installation.
    """
    limits = limits or Limits()
    env = env or WindowsEnv.default()
    if isinstance(roots, (str, Path)):
        roots = [roots]
    result = RootScanResult()
    seen: set[str] = set()
    for value in roots:
        try:
            root = Path(value).expanduser()
        except (TypeError, ValueError) as exc:
            result.errors.append(f"Custom directory {value!r}: {exc}")
            continue
        try:
            key = nonsteam_fs.canonical_path(root)
        except (OSError, RuntimeError, ValueError) as exc:
            result.errors.append(f"Custom directory {root}: {exc}")
            continue
        if key in seen:
            continue
        seen.add(key)
        if not root.is_absolute():
            result.errors.append(f"Custom directory {root}: select an absolute path")
            continue
        if not root.is_dir():
            result.errors.append(f"Custom directory {root}: folder missing")
            continue
        reason = nonsteam_fs.is_forbidden_root(root, env)
        if reason:
            result.errors.append(f"Custom directory {root}: {reason}")
            continue
        try:
            result.candidates.extend(_scan_one(root, limits, result.errors, preserve_keys))
        except (OSError, RuntimeError, ValueError) as exc:
            result.errors.append(f"Custom directory {root}: {exc}")
    result.candidates = _dedupe(result.candidates)
    return result
