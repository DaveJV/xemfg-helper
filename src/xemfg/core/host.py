"""The operating system xemfg runs on, behind one injectable interface.

`Context` holds a `Host`. `LinuxHost` wraps the Linux code that already existed (sysfs, /proc,
XDG paths, Steam and Faugus locations), so Linux behaves exactly as before. `WindowsHost` is a
read-only adapter for Steam location, process evidence and DLL load evidence.
Native GPU enumeration preserves incomplete diagnostics; driver FSR inspection remains unavailable.

Independently of the injected host, `ensure_native_game_writes` stops direct game state writes
while the process runs on Windows. Game plans are additionally gated by
`windows.deploy.NativePlanGate` (bound by `Context.bind_native_gate`). A production GUI plan
passes only inside the explicitly activated, confirmed `windows.beta.WindowsProductionAdapter`
scope; the separate test-only `windows.deploy.NativeTestDeployment` remains limited to marked
fixture folders and is unavailable in frozen builds.

The contract is launcher-neutral. No member requires Steam or any other launcher: custom
directories and standalone games (`Config.roots`, a path given by the user) never go through
`launcher_locations()`, and an empty `LauncherLocations` is a valid answer. Process and write
checks take the game's own paths (`roots`, `targets`), never a launcher.
"""
from __future__ import annotations

import sys
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from .plan import PlanError
from .platform import (LauncherLocations, Paths, linux_launcher_locations, linux_paths, linux_process_running,
                       windows_paths)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .fsr4 import DriverFsr
    from .gpu import Gpu
    from .launchers.control import ProcessInfo, ProcessTable
    from .models import Game

HostName = Literal["linux", "windows"]

# Why a write was refused. "native-windows-disabled" is the WS0 interlock; the other reasons are
# what the Windows write guard will report once it lands.
WriteBlockReason = Literal["native-windows-disabled", "game-running", "in-use", "read-only", "reparse-point",
                           "protected-location", "no-write-access", "launcher-updating",
                           # native deployment gate (windows/deploy.py); never dropped or merged
                           "unverifiable", "invalid-path", "outside-root", "path-too-long", "anti-cheat",
                           "proxy-load", "foreign-proxy", "launch-options", "cross-host", "fixture-scope"]

# Native Windows game changes stay disabled until the per-target safety gates (running game,
# in-use files, read-only, reparse points, protected locations, KnownDLLs) are wired into every
# operation. Flip this only together with that integration.
NATIVE_WINDOWS_GAME_WRITES = False

NATIVE_WINDOWS_DISABLED = ("changing games is not available on Windows yet: the Windows safety checks "
                           "are not finished, so xemfg refuses to install, update, repair or uninstall")


# The explicitly activated test-only native deployment capability (windows/deploy.py), if any.
# Production code never sets it; NATIVE_WINDOWS_GAME_WRITES stays False independently.
_ACTIVE_NATIVE_DEPLOYMENT: ContextVar[object | None] = ContextVar("xemfg_native_deployment", default=None)


def active_native_deployment() -> object | None:
    import sys

    dep = _ACTIVE_NATIVE_DEPLOYMENT.get()
    if getattr(sys, "frozen", False) and getattr(dep, "test_only", True):
        return None  # packaged candidates cannot activate the test-only fixture capability
    return dep


class HostUnsupported(RuntimeError):
    """The current host cannot answer this safely yet. Callers must treat it as a refusal."""


@dataclass(frozen=True)
class WriteBlock:
    path: Path
    reason: WriteBlockReason
    detail: str


class GameWritesBlocked(HostUnsupported, PlanError):
    """A game change was refused before anything was written."""

    def __init__(self, blocks: list[WriteBlock]):
        self.blocks = list(blocks)
        details = sorted({b.detail for b in self.blocks})
        super().__init__("; ".join(details) or "game changes are blocked on this host")


@dataclass(frozen=True)
class ProxyLoadEvidence:
    """Why a proxy DLL name would (or would not) be loaded from the game folder. Evidence, never a claim."""

    proxy: str
    known_dll: bool  # a KnownDLL is always loaded from System32: hard block
    imported_by: tuple[str, ...] = ()  # modules with a static or delay import of the proxy
    redirection: tuple[str, ...] = ()  # <exe>.local or manifest redirection found
    verdict: Literal["loads", "loaded-by-name", "blocked", "unknown"] = "unknown"
    detail: str = ""


class Host(Protocol):
    name: HostName
    # False: no WINEDLLOVERRIDES, no launcher close/reopen, no launcher process checks for them
    writes_launch_options: bool

    def paths(self) -> Paths: ...
    def launcher_locations(self) -> LauncherLocations: ...  # where launchers keep their own files; may be empty
    def detect_gpus(self) -> list[Gpu]: ...
    def driver_fsr(self, game: Game) -> DriverFsr | None: ...
    def game_processes(self, roots: list[Path]) -> list[ProcessInfo]: ...
    def process_running(self, names: tuple[str, ...]) -> bool: ...
    def write_preflight(self, targets: list[Path]) -> list[WriteBlock]: ...
    def proxy_load(self, exe: Path, proxy: str, extra_modules: list[Path]) -> ProxyLoadEvidence: ...


class LinuxHost:
    """Today's Linux behavior, unchanged. `sysfs` and `processes` are test hooks."""

    name: HostName = "linux"
    writes_launch_options = True

    def __init__(self, sysfs: Path | None = None, processes: ProcessTable | None = None):
        self.sysfs = Path("/sys") if sysfs is None else Path(sysfs)
        self.processes = processes

    def __repr__(self) -> str:
        return f"LinuxHost(sysfs={str(self.sysfs)!r})"

    def paths(self) -> Paths:
        return linux_paths()

    def launcher_locations(self) -> LauncherLocations:
        return linux_launcher_locations()

    def detect_gpus(self) -> list[Gpu]:
        from .gpu import detect

        return detect(self.sysfs)

    def driver_fsr(self, game: Game) -> DriverFsr | None:
        from . import fsr4

        prefix = game.prefix or fsr4.steam_prefix(game.library, game.appid)
        return fsr4.driver_fsr(prefix)

    def game_processes(self, roots: list[Path]) -> list[ProcessInfo]:
        from .launchers.control import LiveProcessTable, processes_under

        return processes_under(self.processes or LiveProcessTable(), roots)

    def process_running(self, names: tuple[str, ...]) -> bool:
        return linux_process_running(names)

    def write_preflight(self, targets: list[Path]) -> list[WriteBlock]:
        return []  # 0.3.2 has no host-level preflight; the plan's own checks still apply

    def proxy_load(self, exe: Path, proxy: str, extra_modules: list[Path]) -> ProxyLoadEvidence:
        return ProxyLoadEvidence(proxy, False, verdict="unknown",
                                 detail="Wine loads the proxy through the WINEDLLOVERRIDES launch option; "
                                        "no load evidence is collected on Linux")


class WindowsHost:
    """Read-only Windows adapters. Game deployment remains disabled.

    `deployment` is the explicit, test-only `windows.deploy.NativeTestDeployment` capability. It
    only takes effect while that same object is also activated (`deployment.activated()`), and
    it only ever authorizes paths inside its marked fixture directories. Without it every
    write target is blocked, as before.
    """

    name: HostName = "windows"
    writes_launch_options = False

    def __init__(self, deployment: object | None = None):
        self.deployment = deployment
        self.gpu_diagnostics = None

    def __repr__(self) -> str:
        return "WindowsHost()" if self.deployment is None else "WindowsHost(deployment=<test fixture>)"

    def readiness(self, game, proxies=()):
        """Read-only production evidence; never authorizes a mutation."""
        from .windows.processes import default_source
        from .windows.readiness import (assess_game_processes, assess_launcher,
                                        assess_steam_app, assess_proxy, deployment_ready)
        from .windows.steam_locate import locate_steam

        process = assess_game_processes(default_source(), [game.install_dir])
        source = getattr(game.source, "value", game.source)
        launcher = (assess_steam_app(locate_steam(), game.appid) if source == "steam"
                    else assess_launcher(source, process_source=default_source()))
        evidence = tuple(assess_proxy(game.exe, proxy) for proxy in proxies) if game.exe else ()
        return deployment_ready(process, launcher, evidence)

    def active_deployment(self) -> object | None:
        """The injected capability, only while it is the activated one."""
        dep = self.deployment
        return dep if dep is not None and active_native_deployment() is dep else None

    def _unsupported(self, what: str) -> HostUnsupported:
        return HostUnsupported(f"{what} is not available on Windows yet")

    def paths(self) -> Paths:
        return windows_paths()

    def launcher_locations(self) -> LauncherLocations:
        from .windows.steam_locate import locate_steam

        located = locate_steam()
        return LauncherLocations(steam_roots=[located.root] if located else [])

    def detect_gpus(self) -> list[Gpu]:
        from .windows.gpu_win import snapshot

        self.gpu_diagnostics = snapshot()
        return self.gpu_diagnostics.gpus

    def driver_fsr(self, game: Game) -> DriverFsr | None:
        raise self._unsupported("reading the driver's FSR")

    def game_processes(self, roots: list[Path]) -> list[ProcessInfo]:
        from .windows.processes import default_source, RunState
        from .windows.readiness import assess_game_processes

        evidence = assess_game_processes(default_source(), roots)
        if evidence.state == RunState.UNKNOWN:
            raise HostUnsupported(evidence.reason)
        from .launchers.control import ProcessInfo

        # Read-only identity projection; these are never inputs to launcher termination.
        return [ProcessInfo(p.pid, -1, 0, (p.image_path or p.name,), comm=p.name,
                            exe=p.image_path) for p in evidence.matches]

    def process_running(self, names: tuple[str, ...]) -> bool:
        from .windows.processes import default_source

        snapshot = default_source().snapshot()
        if not snapshot.complete:
            raise HostUnsupported(snapshot.error or "process enumeration incomplete")
        wanted = {name.casefold() for name in names}
        return any(p.name.casefold() in wanted for p in snapshot.processes)

    def write_preflight(self, targets: list[Path]) -> list[WriteBlock]:
        dep = self.active_deployment()
        if dep is None or not targets:
            return [WriteBlock(Path(t), "native-windows-disabled", NATIVE_WINDOWS_DISABLED)
                    for t in targets] or [WriteBlock(Path(), "native-windows-disabled", NATIVE_WINDOWS_DISABLED)]
        return list(dep.write_preflight([Path(t) for t in targets]))

    def proxy_load(self, exe: Path, proxy: str, extra_modules: list[Path]) -> ProxyLoadEvidence:
        from .windows.dll_loading import assess_proxy_load

        return assess_proxy_load(exe, proxy, extra_modules).to_host(ProxyLoadEvidence)


def native_platform() -> str:
    """`sys.platform` of this process. One seam so tests can model either OS on any runner."""
    return sys.platform


def current_host(platform: str | None = None, *, sysfs: Path | None = None,
                 processes: ProcessTable | None = None) -> Host:
    """The host for this process. Anything but Windows keeps the existing (Linux) behavior."""
    if (native_platform() if platform is None else platform) == "win32":
        return WindowsHost()
    return LinuxHost(sysfs=sysfs, processes=processes)


def native_game_writes_blocked(platform: str | None = None) -> bool:
    """True while this process runs natively on Windows and the safety gates are not integrated."""
    return (native_platform() if platform is None else platform) == "win32" and not NATIVE_WINDOWS_GAME_WRITES


def native_mutation_host(host: object | None) -> bool:
    """True when game mutations must pass the native Windows gate: natively on Windows, or on a
    Windows host model on any OS. Linux keeps its unchanged behavior."""
    return native_platform() == "win32" or getattr(host, "name", None) == "windows"


def native_write_blocks(paths: list[Path]) -> list[WriteBlock]:
    """Why these direct writes are refused natively on Windows (empty: allowed).

    Without an activated test capability every path is blocked (`native-windows-disabled`).
    With one, only marked fixture paths that pass the per-path preflight are allowed.
    """
    paths = [Path(p) for p in paths]
    if not native_game_writes_blocked():
        return []
    dep = active_native_deployment()
    if dep is None:
        return [WriteBlock(p, "native-windows-disabled", NATIVE_WINDOWS_DISABLED) for p in paths] or [
            WriteBlock(Path(), "native-windows-disabled", NATIVE_WINDOWS_DISABLED)]
    return list(dep.authorize_direct(paths))


def ensure_native_game_writes(path: Path) -> None:
    """Refuse a game write while running natively on Windows, whatever host a Context was given."""
    blocks = native_write_blocks([Path(path)])
    if blocks:
        raise GameWritesBlocked(blocks)
