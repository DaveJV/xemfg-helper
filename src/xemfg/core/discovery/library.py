"""Merge all discovery sources and track which games are new since the last scan."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..fsutil import read_json, write_json
from ..models import Game, Source
from . import faugus, roots, steam


@dataclass
class Library:
    games: list[Game]
    new_keys: set[str] = field(default_factory=set)
    removed: list[dict] = field(default_factory=list)  # games in the last snapshot but gone now
    steam: steam.SteamInstall | None = None
    faugus: faugus.FaugusInstall | None = None
    errors: list[str] = field(default_factory=list)

    def by_key(self, key: str) -> Game | None:
        return next((g for g in self.games if g.key == key), None)

    @property
    def new_games(self) -> list[Game]:
        return [g for g in self.games if g.key in self.new_keys]


def _identity(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path.absolute()


def discover_all(locations, config, walk_prefixes: bool = True, *,
                 installed_exes: Mapping[str, str] | None = None, host=None) -> Library:
    if host is not None and host.name == "windows":
        return discover_windows(locations, config)
    games: list[Game] = []
    errors: list[str] = []
    st = steam.find_steam(locations.steam_roots)
    fa = faugus.find_faugus(locations.faugus_data, locations.faugus_config)
    if st:
        try:
            games += steam.discover(st, config.exe_overrides)
        except Exception as e:  # keep going with the other launchers
            errors.append(f"Steam: {e}")
    if fa:
        try:
            games += faugus.discover(fa, config.exe_overrides, walk_prefixes)
        except Exception as e:
            errors.append(f"Faugus: {e}")
    games += roots.discover(config.roots, config.exe_overrides, installed_exes=installed_exes, errors=errors)
    # Keep both launchers' entries for a shared game. Custom paths yield to launcher
    # and prefix entries, including when the launcher points to a different binary in the install.
    seen: set[Path] = set()
    custom_keys: set[str] = set()
    covered_dirs: set[Path] = set()
    covered_exes: set[Path] = set()
    out = []
    for g in games:
        identity = _identity(g.exe or g.install_dir)
        directory = _identity(g.install_dir)
        exes = {_identity(path) for path in ([g.exe] if g.exe else g.exe_candidates)}
        inferred = set().union(*(roots.install_ancestors(exe) for exe in exes))
        if g.source == Source.FAUGUS_PREFIX and identity in seen:
            continue
        if g.source == Source.ROOT:
            registered = installed_exes is not None and g.key in installed_exes
            if g.key in custom_keys or exes & covered_exes:
                continue
            # Distinct registered binaries can share an installation directory.
            if not registered and (directory in covered_dirs or inferred & covered_dirs):
                continue
            custom_keys.add(g.key)
        seen.add(identity)
        covered_dirs.add(directory)
        covered_exes.update(exes)
        if g.source != Source.ROOT:
            covered_dirs.update(inferred)
        out.append(g)
    out.sort(key=lambda g: g.title.lower())
    return Library(out, steam=st, faugus=fa, errors=errors)


def diff_snapshot(lib: Library, snapshot: Path, update: bool = True) -> None:
    """Fill lib.new_keys / lib.removed by comparing with the previous scan's snapshot.

    The snapshot is xemfg's own cache file; no game or launcher file is touched.
    The very first scan marks nothing as new.
    """
    prev = read_json(snapshot, None)
    current = {g.key: {"title": g.title, "exe": str(g.exe) if g.exe else None} for g in lib.games}
    if prev is not None:
        old = prev.get("games", {})
        lib.new_keys = {k for k in current if k not in old}
        lib.removed = [dict(v, key=k) for k, v in old.items() if k not in current]
    if update:
        write_json(snapshot, {"games": current})


def discover_windows(locations, config) -> Library:
    """Read-only native library; Steam is optional and never supplies Proton options."""
    from ..windows.steam_locate import locate_steam, path_key
    from ..windows.nonsteam_discover import discover_nonsteam

    errors = []
    games = []
    try:
        located = locate_steam(extra=locations.steam_roots)
    except Exception as exc:
        located = None
        errors.append(f"Steam location: {exc}")
    st = located.install if located else None
    if located:
        errors.extend(located.warnings)
        try:
            games.extend(steam.discover(st, config.exe_overrides, native=True))
        except Exception as exc:
            errors.append(f"Steam: {exc}")
    result = discover_nonsteam(roots=config.roots, preserve_keys=config.exe_overrides.keys())
    errors.extend(result.errors)
    errors.extend(f"Discovery truncated: {item}" for item in result.truncations)
    covered = {path_key(g.install_dir) for g in games}
    keys = {g.key.casefold() for g in games}
    for c in result.candidates:
        if "Discovery truncated:" in c.exe_reason:
            errors.append(f"{c.title}: {c.exe_reason}")
        if c.key.casefold() in keys or path_key(c.install_dir) in covered:
            continue
        g = Game(c.key, c.title, Source(c.source.value), c.install_dir,
                 c.exe, list(c.exe_candidates), c.exe_reason)
        override = config.exe_overrides.get(g.key)
        if override and Path(override).is_file():
            g.exe, g.exe_reason = Path(override), "chosen earlier"
        games.append(g)
        keys.add(g.key.casefold())
    return Library(sorted(games, key=lambda g: g.title.casefold()), steam=st, errors=errors)
