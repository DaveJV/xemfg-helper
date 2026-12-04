"""Context: everything an operation needs (paths, config, launchers, network, user interaction).

The CLI and the TUI each build one with their own UI implementation; the core never prints
or prompts directly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Protocol

from . import compat as compat_mod
from . import manifest as manifest_mod
from .cache import SetCache
from .config import Config
from .discovery import library as library_mod
from .discovery import match
from .discovery.roots import game_from_path
from .discovery.steam import steam_running
from .host import (GameWritesBlocked, Host, HostUnsupported, LinuxHost, WriteBlock, current_host,
                   ensure_native_game_writes)
from .launchers.faugus_writer import faugus_running
from .models import CompatReport, Game
from .net import Fetcher
from .plan import FileSnapshot
from .platform import LauncherLocations, Paths
from .registry import Registry


class UI(Protocol):
    def confirm(self, message: str) -> bool: ...
    def pick(self, prompt: str, options: list[str]) -> int | None: ...
    def log(self, message: str) -> None: ...
    def warn(self, message: str) -> None: ...
    def progress(self, label: str, done: int, total: int | None) -> None: ...


class NoGame(LookupError):
    pass


class RootError(ValueError):
    pass


@dataclass
class ScriptedUI:
    """Non-interactive UI: fixed answers. Used by tests and --yes."""

    answer: bool = True
    picks: list[int] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    confirms: list[str] = field(default_factory=list)
    shutdown_answer: bool | None = None

    def confirm(self, message: str) -> bool:
        self.confirms.append(message)
        return self.answer

    def confirm_launcher_shutdown(self, message: str) -> bool:
        self.confirms.append(message)
        if self.shutdown_answer is None:
            self.messages.append("cannot close the launcher without explicit consent: " + message)
            return False
        return self.shutdown_answer

    def pick(self, prompt: str, options: list[str]) -> int | None:
        self.messages.append(f"pick: {prompt} {options}")
        return self.picks.pop(0) if self.picks else None

    def log(self, message: str) -> None:
        self.messages.append(message)

    def warn(self, message: str) -> None:
        self.messages.append("WARN: " + message)

    def progress(self, label: str, done: int, total: int | None) -> None:
        pass


@dataclass
class Context:
    paths: Paths
    locations: LauncherLocations
    ui: UI
    fetcher_factory: Callable[[], Fetcher]
    config: Config | None = None
    steam_running_fn: Callable[[], bool] | None = None
    faugus_running_fn: Callable[[], bool] | None = None
    _manifest: manifest_mod.Manifest | None = None
    _library: library_mod.Library | None = None
    _registry: Registry | None = None
    _registry_snapshot: FileSnapshot | None = None
    _fetcher: Fetcher | None = None
    _compat: dict[str, CompatReport] = field(default_factory=dict)
    # Linux test hook: a fake /sys. Passing it (without `host`) selects a LinuxHost reading it.
    sysfs: Path | None = None
    _gpus: list | None = None
    processes: object | None = None  # launchers.control.ProcessTable (tests replace it)
    commands: object | None = None  # launchers.control.CommandRunner
    clock: object | None = None  # launchers.control.Clock
    # The OS adapter. None: a LinuxHost on `sysfs` when that hook is given, else the process's host.
    host: Host | None = None

    def __post_init__(self):
        if self.host is None:
            if self.sysfs is not None:
                self.host = LinuxHost(sysfs=self.sysfs, processes=self.processes)
            else:
                self.host = current_host(processes=self.processes)
        if self.config is None:
            self.config = Config.load(self.paths.config_file)

    @classmethod
    def default(cls, ui: UI, host: Host | None = None) -> "Context":
        from .net import HttpFetcher

        host = host or current_host()
        return cls(host.paths(), host.launcher_locations(), ui, HttpFetcher, host=host)

    # ---------------------------------------------------------------- host gates
    def game_write_blocks(self, targets: Iterable[Path]) -> list[WriteBlock]:
        """What stops these writes on this host (empty: nothing does). Never writes anything."""
        return list(self.host.write_preflight([Path(t) for t in targets]))

    def require_game_writes(self, targets: Iterable[Path]) -> None:
        """Raise `GameWritesBlocked` unless this host allows writing every target."""
        targets = [Path(t) for t in targets]
        if not targets:
            raise ValueError("require_game_writes needs the paths that would be written")
        blocks = self.game_write_blocks(targets)
        if blocks:
            raise GameWritesBlocked(blocks)

    def bind_native_gate(self, plan, game: Game | None, kind: str, *, profile_only: bool = False):
        """Bind the shared native Windows preflight to a finished plan (no-op on Linux).

        Call it after the plan's last op, staged write and `after_targets` were added: the gate
        fingerprints them. Natively on Windows `Plan.execute` refuses a plan without a gate.
        `profile_only` plans may touch xemfg's own cache/data/config folders only.
        """
        from .host import native_mutation_host

        plan.subject = game
        if not native_mutation_host(self.host):
            return plan
        from .windows.deploy import NativePlanGate, ProfileOnlyGate

        plan.native_gate = ProfileOnlyGate(self, plan) if profile_only else NativePlanGate(self, game, plan, kind)
        return plan

    # ---------------------------------------------------------------- lazy pieces
    @property
    def fetcher(self) -> Fetcher:
        if self._fetcher is None:
            self._fetcher = self.fetcher_factory()
        return self._fetcher

    @property
    def manifest(self) -> manifest_mod.Manifest:
        if self._manifest is None:
            self._manifest = manifest_mod.load(self.paths.manifest_file)
        return self._manifest

    def reload_manifest(self) -> None:
        self._manifest = None

    @property
    def registry(self) -> Registry:
        if self._registry is None:
            from .migrate import upgrade_registry

            snapshot = FileSnapshot.capture(self.paths.registry_file)
            self._registry = upgrade_registry(
                Registry.load(self.paths.registry_file, snapshot=snapshot), self.manifest)
            self._registry_snapshot = snapshot
        return self._registry

    def registry_snapshot_for(self, registry: Registry | None = None, *, read_only: bool = False) -> FileSnapshot:
        """The exact bytes `registry` corresponds to, or refuse a stale in-memory registry.

        A cached registry may predate an external edit. Use the original load snapshot only
        when it still describes this registry, and otherwise accept the current file only when
        its upgraded content is identical. Never serialize stale entries over newer bytes.
        """
        from .migrate import upgrade_registry
        from .plan import StalePlanError

        # Every install, update, repair, uninstall and launch-option change pins the registry
        # here while its plan is built, before any file is touched: refuse on a blocked host or
        # natively on Windows, whatever host a caller injected.
        if not read_only:
            self.require_game_writes([self.paths.registry_file])
            ensure_native_game_writes(self.paths.registry_file)
        reg = self.registry if registry is None else registry
        path = Path(self.paths.registry_file)
        snapshot = self._registry_snapshot
        if snapshot is not None and Path(snapshot.path) == path:
            probe = upgrade_registry(Registry.load(path, snapshot=snapshot), self.manifest)
            if probe == reg:
                current = FileSnapshot.capture(path)
                if (current.present, current.content) != (snapshot.present, snapshot.content):
                    raise StalePlanError(
                        f"{path} changed since the registry was loaded; rebuild the preview")
                return snapshot
        current = FileSnapshot.capture(path)
        disk = upgrade_registry(Registry.load(path, snapshot=current), self.manifest)
        if disk != reg:
            raise StalePlanError(f"{path} changed since the registry was loaded; rebuild the preview")
        return current

    def publish_registry(self, registry: Registry, data: bytes) -> None:
        """Publish the registry only after its exact bytes were persisted."""
        self.require_game_writes([self.paths.registry_file])
        ensure_native_game_writes(self.paths.registry_file)
        self._registry = registry
        self._registry_snapshot = FileSnapshot.from_content(self.paths.registry_file, data)

    def state(self, exe_dir: Path):
        """A game's .xemfg/state.json, upgraded to the current schema in memory (written on the next change)."""
        from .migrate import upgrade_state
        from .state import GameState

        return upgrade_state(GameState.load(exe_dir), self.manifest)

    def library(self, refresh: bool = False, snapshot: bool = False) -> library_mod.Library:
        if self._library is None or refresh:
            installed = None
            if self.config.roots:
                installed = {e.key: e.exe for e in self.registry.active() if e.key.startswith("root:")}
            self._library = library_mod.discover_all(self.locations, self.config, installed_exes=installed, host=self.host)
            self._compat.clear()
            if snapshot:
                library_mod.diff_snapshot(self._library, self.paths.library_snapshot)
        return self._library

    def gpus(self) -> list:
        if self._gpus is None:
            self._gpus = self.host.detect_gpus()
        return self._gpus

    def gpu_selection(self, chosen_slot: str = ""):
        """The GPU games run on (configured, or the only one), with the user's override applied.

        `chosen_slot` is the operation-local PCI pick from `GpuChoice`; it never outlives the operation.
        """
        from .gpu import select

        return select(self.gpus(), chosen_slot or self.config.gpu, self.config.gpu_override,
                      auto=self.host.name == "windows")

    def compat(self, game: Game) -> CompatReport:
        if game.key not in self._compat:
            m = self.manifest
            self._compat[game.key] = compat_mod.analyze(game, m.optiscaler_hashes(), m.cyboman_by_hash())
        return self._compat[game.key]

    def cache(self, xset_or_id) -> SetCache:
        """The download cache for a pairing id or a composed XSet (any mix of component versions)."""
        xs = self.manifest.get(xset_or_id) if isinstance(xset_or_id, str) else xset_or_id

        def prog(done, total):
            self.ui.progress("download", done, total)

        return SetCache(self.paths.cache_dir, xs, self.fetcher, self.ui.log, prog, store=self.store)

    @property
    def store(self):
        from .store import Store

        return Store(self.paths.data_dir / "fsr4")

    def steam_running(self) -> bool:
        if self.steam_running_fn:
            return self.steam_running_fn()
        if not self.host.writes_launch_options:  # only launch-option writes need Steam closed
            raise HostUnsupported(f"checking whether Steam runs is not available on {self.host.name} yet")
        return steam_running(self.library().steam)

    def faugus_running(self) -> bool:
        if self.faugus_running_fn:
            return self.faugus_running_fn()
        if not self.host.writes_launch_options:
            raise HostUnsupported(f"Faugus Launcher is not supported on {self.host.name}")
        return faugus_running()

    def save_config(self) -> None:
        self.config.save(self.paths.config_file)

    def persist_gpu_choice(self, slot: str = "") -> None:
        """Save a slot chosen by a plan that actually ran; dry runs and cancellations never call it."""
        if slot and self.config.gpu != slot:
            self.config.gpu = slot
            self.save_config()

    def add_root(self, directory: str | Path) -> bool:
        root = self._root_path(directory)
        if any(self._root_path(value) == root for value in self.config.roots):
            return False
        try:
            with os.scandir(root):
                pass
        except OSError as e:
            raise RootError(f"Cannot open directory {root}: {e.strerror}") from e
        self._save_roots([*self.config.roots, root])
        return True

    def remove_root(self, directory: str | Path) -> bool:
        root = self._root_path(directory)
        remaining = [value for value in self.config.roots if value != str(directory) and self._root_path(value) != root]
        if remaining == self.config.roots:
            return False
        self._save_roots(remaining)
        return True

    @staticmethod
    def _root_path(directory: str | Path) -> str:
        try:
            return os.path.realpath(Path(directory).expanduser())
        except (ValueError, OSError, RuntimeError) as e:
            raise RootError(f"Invalid directory {directory}: {e}") from e

    def _save_roots(self, roots: list[str]) -> None:
        old = self.config.roots
        self.config.roots = roots
        try:
            self.save_config()
        except OSError as e:
            self.config.roots = old
            raise RootError(f"Cannot save custom directories: {e}") from e
        self._library = None

    # ---------------------------------------------------------------- game resolution
    def installed_game(self, key: str) -> Game | None:
        game = self.library().by_key(key)
        if game is None:
            entry = self.registry.get(key)
            if entry and entry.status == "installed":
                game = game_from_path(Path(entry.exe))
                if game is not None:
                    game.key, game.title = entry.key, entry.title
        return game

    def resolve(self, query: str | None, candidates: list[Game] | None = None, prompt: str = "Which game?") -> Game:
        """Fuzzy name / appid / key / path -> one Game. Opens a picker when ambiguous or no query."""
        games = candidates if candidates is not None else self.library().games
        if query:
            exact = next((g for g in games if g.key == query), None)
            if exact is not None:
                return self.ensure_exe(exact)
            if query.startswith("root:"):
                installed = self.installed_game(query) if candidates is None else None
                if installed is not None:
                    return self.ensure_exe(installed)
                raise NoGame(f"no game matches '{query}'")
        if query and match.looks_like_path(query):
            g = game_from_path(Path(query))
            if g is None:
                raise NoGame(f"no game at {query}")
            return self.ensure_exe(g)
        hits = match.resolve(query, games) if query else list(games)
        if not hits:
            raise NoGame(f"no game matches '{query}'")
        if len(hits) == 1:
            return self.ensure_exe(hits[0])
        idx = self.ui.pick(prompt if not query else f"'{query}' matches several games:",
                           [g.short() for g in hits])
        if idx is None:
            raise NoGame("no game selected")
        return self.ensure_exe(hits[idx])

    def ensure_exe(self, game: Game) -> Game:
        """Ask only on a tie; remember the answer."""
        if game.exe is None and game.exe_candidates:
            idx = self.ui.pick(f"{game.title}: which exe is the game?",
                               [str(p.relative_to(game.install_dir)) if game.install_dir in p.parents else str(p)
                                for p in game.exe_candidates])
            if idx is None:
                raise NoGame(f"{game.title}: no exe chosen")
            game.exe = game.exe_candidates[idx]
            game.exe_reason = "chosen"
            self.config.exe_overrides[game.key] = str(game.exe)
            self.save_config()
            self._compat.pop(game.key, None)
        return game
