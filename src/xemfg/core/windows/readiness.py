"""Conservative real-Windows evidence adapters for the native deployment gate.

This module is read-only: it opens processes for query, registry keys for read,
and files for parsing.  It never writes a game, launcher, registry value,
launch option or setting, and it never closes or restarts a process.

It exists because the reviewed native gate consumes *test-injected* evidence.
The adapters here build the same evidence from a real Windows host, reusing the
tested readers in this package (`processes`, `steam_locate`, `dll_loading`,
`regread`), and make four policy points explicit:

Process identity
    Only a definite ``NOT_RUNNING`` permits deployment.  A process whose image
    path cannot be read is a suspect when its name matches an executable in the
    install folder (or when the folder scan is incomplete), and then the result
    is ``UNKNOWN``.  An unreadable process with an unrelated name is ignored only
    when the executable-name scan completed.  Path aliases (8.3 short names,
    junctions, symlinks) are resolved through the existing canonicalizer; an
    alias that cannot be resolved is ``UNKNOWN``, never ``NOT_RUNNING``.

Steam
    Only an affirmatively stable app manifest permits deployment: trusted
    ``StateFlags``, trustworthy counters, fully installed, not busy, not damaged,
    no pending update, and the ``AppRunning`` bit clear.  Missing, unreadable,
    malformed or duplicated manifests are ``UNKNOWN``.

KnownDLLs
    The registry name list is read through the registry view that matches the
    *target* binary's bitness, with no write rights.  ``HKLM\\SYSTEM`` is a WOW64
    shared key, so the view does not select a different name list; on 64-bit
    Windows ``smss`` builds both the ``\\KnownDlls`` and ``\\KnownDlls32`` object
    directories from the same list.  An optional ``KnownDLLs32`` registry key is
    unioned when present, but its absence is normal.  Unreadable keys, unexpected
    value types, malformed values and unreadable exclusions make the view
    unusable, so a name that was not seen can never be treated as loadable.

Proxy loading
    ``KnownDLLs`` / API-set names, invalid names and bitness mismatches are
    ``BLOCKED``.  A static or delay import is reported as
    ``NAME_REFERENCE_ONLY``: it is evidence that the loader would search the
    game folder, **not** evidence that the proxy was loaded at runtime.  A
    runtime-loaded state is only produced by an explicit probe that reports the
    module path, and only when that path is the proxy name inside the game
    folder.  No probe is bundled, because a read-only loaded-module reader does
    not exist here.  Name-reference evidence is refused for deployment unless
    the caller explicitly opts in with ``allow_static_name_reference=True``.
    Absence of a direct import is ``UNKNOWN`` with ``advisory=True``: a dynamic
    ``LoadLibrary``, a dependency of another module or another process can
    still load the name, so it is reported as a warning and never blocks
    deployment.  Unreadable executable or proxy evidence stays a conflict.

Non-Steam launchers
    Store clients are checked for presence only; no per-game updater state is
    read.  Absence of ``EpicGamesLauncher.exe`` (or a GOG/Ubisoft/Battle.net/EA
    client) does **not** prove that an update is not pending.  Store-launched
    games therefore stay ``UNKNOWN`` and blocked unless an explicit
    ``UpdaterEvidence(idle=True)`` is supplied.  Only a ``root``/``path``
    standalone folder is ``NOT_APPLICABLE`` (there is no launcher record).

Integration contract
    ``assess_game_processes`` -> ``ProcessReadiness.evidence`` for
    ``WriteGuard.check_process``; ``assess_steam_app`` / ``assess_launcher`` ->
    ``LauncherState`` for ``WriteGuard.check_launcher``; ``read_known_dlls_view``
    -> ``KnownDllsView.known`` for ``assess_proxy_load(known_dlls=...)``;
    ``assess_proxy`` -> the gate's ``proxy-load`` decision.  ``deployment_ready``
    combines them and is allowed only when every required domain affirmatively
    allows.  Production stays disabled: nothing here flips
    ``NATIVE_WINDOWS_GAME_WRITES`` or constructs a production deployment object.

Remaining limits
    Every check is a snapshot, so starts, links, updates and reparse points can
    race it.  Process containment is path-based: a hard link that starts the
    same image through another name cannot be detected from its image path.
    The registry is not the boot-time ``\\KnownDlls`` object directory; entries
    changed after boot and implicit KnownDLLs (dependencies of listed DLLs) are
    not visible, and ``ExcludeFromKnownDlls`` changes also need a reboot.  A
    name absent from the list is therefore never proof of loadability.  Runtime
    loading needs a future loaded-module observer; static imports cannot
    substitute for one.
"""
from __future__ import annotations

import ntpath
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .dll_loading import (
    KNOWN_DLLS_KEY,
    SESSION_MANAGER_KEY,
    KnownDlls,
    PeError,
    assess_proxy_load,
    normalize_dll_name,
    parse_pe,
)
from .processes import (
    Canonicalizer,
    PathStatus,
    ProcessInfo,
    ProcessSnapshot,
    ProcessSource,
    RunState,
    assess_running,
    exe_names_under,
    install_roots,
    normalize_path,
    path_within,
)
from .regread import KEY_READ, REG_SZ, VIEW_32, VIEW_64
from .steam_locate import STATE_APP_RUNNING, SteamAppState, read_app_state
from .write_guard import LauncherState

REG_MULTI_SZ = 7
ERROR_NO_MORE_ITEMS = 259
KEY_WOW64_32KEY = 0x0200
KEY_WOW64_64KEY = 0x0100
KNOWN_DLLS32_KEY = KNOWN_DLLS_KEY + "32"
EXCLUDE_FROM_KNOWN_DLLS = "ExcludeFromKnownDlls"
_NOT_A_DLL = frozenset({"dlldirectory", "dlldirectory32"})
_MAX_KNOWN_DLL_VALUES = 4096

# Mirrors ``deploy.LAUNCHER_CLIENTS``; kept here so the evidence layer does not
# import the gate (and host/plan) just for a name table.  A test pins the values.
LAUNCHER_CLIENTS: dict[str, frozenset[str]] = {
    "epic": frozenset({"epicgameslauncher.exe", "epicwebhelper.exe"}),
    "gog": frozenset({"galaxyclient.exe", "galaxyclient helper.exe"}),
    "ubisoft": frozenset({"upc.exe", "ubisoftconnect.exe", "uplaywebcore.exe"}),
    "battlenet": frozenset({"battle.net.exe", "agent.exe"}),
    "ea": frozenset({"eadesktop.exe", "eabackgroundservice.exe", "origin.exe"}),
}
_STANDALONE_SOURCES = frozenset({"root", "path"})


class SteamState(str, Enum):
    STABLE = "stable"
    RUNNING = "running"
    UPDATING = "updating"
    DAMAGED = "damaged"
    UNKNOWN = "unknown"


class ProxyState(str, Enum):
    RUNTIME_LOADED = "runtime_loaded"
    NAME_REFERENCE_ONLY = "name_reference_only"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProcessReadiness:
    """Evidence that a game is not running, with the suspects that were considered."""

    state: RunState
    reason: str
    roots: tuple[str, ...] = ()
    suspect_names: tuple[str, ...] | None = None  # None: every unreadable process was a suspect
    matches: tuple[ProcessInfo, ...] = ()
    unresolved: tuple[ProcessInfo, ...] = ()
    ambiguous: tuple[ProcessInfo, ...] = ()
    ignored_unreadable: tuple[ProcessInfo, ...] = ()
    snapshot_complete: bool = False

    @property
    def allows_deployment(self) -> bool:
        return self.state is RunState.NOT_RUNNING


@dataclass(frozen=True)
class SteamReadiness:
    state: SteamState
    appid: str
    reason: str
    install: str | None = None
    manifest: str | None = None
    app: SteamAppState | None = None

    @property
    def allows_deployment(self) -> bool:
        return self.state is SteamState.STABLE


@dataclass(frozen=True)
class KnownDllsView:
    """The KnownDLL name list for one target bitness, read with KEY_READ only."""

    bits: int
    registry_view: str
    known: KnownDlls
    source_keys: tuple[str, ...] = ()
    detail: str = ""

    @property
    def usable(self) -> bool:
        return self.known.usable

    @property
    def names(self) -> frozenset[str] | None:
        return self.known.names

    def is_known(self, name: str) -> bool:
        return self.known.is_known(name)


@dataclass(frozen=True)
class RuntimeLoadEvidence:
    """A loaded-module observation: the path the name was actually loaded from."""

    module_path: str | None
    source: str = ""
    detail: str = ""


@dataclass(frozen=True)
class ProxyReadiness:
    proxy: str
    state: ProxyState
    reason: str
    runtime_load: bool = False
    static_name_reference: bool = False
    known_dll: bool = False
    imported_by: tuple[str, ...] = ()
    delay_imported_by: tuple[str, ...] = ()
    redirection: tuple[str, ...] = ()
    exe_bits: int | None = None
    known_dlls_usable: bool = False
    issues: tuple[str, ...] = ()
    static_accepted: bool = False
    code: str = ""  # machine-readable reason from the static evidence
    advisory: bool = False  # missing evidence only; never a positive conflict

    @property
    def allows_deployment(self) -> bool:
        if self.state is ProxyState.RUNTIME_LOADED:
            return True
        return self.static_accepted and self.state is ProxyState.NAME_REFERENCE_ONLY

    @property
    def conflict(self) -> bool:
        """A definite reason the proxy cannot load, not merely missing evidence."""
        return not self.allows_deployment and not self.advisory


@dataclass(frozen=True)
class UpdaterEvidence:
    """Explicit updater evidence: ``idle=True`` is the only affirmative value."""

    idle: bool
    source: str = ""
    detail: str = ""


@dataclass(frozen=True)
class LauncherReadiness:
    state: LauncherState
    source: str
    reason: str
    client_running: bool = False
    snapshot_complete: bool = True
    evidence_source: str = ""

    @property
    def allows_deployment(self) -> bool:
        return self.state in (LauncherState.NOT_APPLICABLE, LauncherState.STABLE)


@dataclass(frozen=True)
class ReadinessSummary:
    process: ProcessReadiness | None = None
    launcher: SteamReadiness | LauncherReadiness | None = None
    proxies: tuple[ProxyReadiness, ...] = ()

    @property
    def allowed(self) -> bool:
        return (
            self.process is not None
            and self.process.allows_deployment
            and self.launcher is not None
            and self.launcher.allows_deployment
            and all(p.allows_deployment or p.advisory for p in self.proxies)
        )

    @property
    def blocks(self) -> tuple[str, ...]:
        out: list[str] = []
        if self.process is None:
            out.append("process evidence missing")
        elif not self.process.allows_deployment:
            out.append(f"process: {self.process.state.value} ({self.process.reason})")
        if self.launcher is None:
            out.append("launcher evidence missing")
        elif not self.launcher.allows_deployment:
            out.append(f"launcher: {self.launcher.reason}")
        for proxy in self.proxies:
            if proxy.conflict:
                out.append(f"proxy {proxy.proxy}: {proxy.state.value} ({proxy.reason})")
        return tuple(out)

    @property
    def advisory_notes(self) -> tuple[str, ...]:
        """Loader checks that could not confirm a direct import; never blockers."""
        return tuple(f"{proxy.proxy}: {proxy.reason}" for proxy in self.proxies if proxy.advisory)


# --------------------------------------------------------------------------- processes

def assess_game_processes(source: ProcessSource | None, install_dirs: Sequence[str | os.PathLike[str]], *,
                          names: Iterable[str] | None = None,
                          canonicalize: Canonicalizer | None = None,
                          snapshot: ProcessSnapshot | None = None) -> ProcessReadiness:
    """Is anything running from ``install_dirs``?  Only a definite NOT_RUNNING allows writes.

    ``names`` (exe base names) limits which unreadable processes can make the
    answer UNKNOWN.  When omitted, every install folder is scanned; if any scan
    is incomplete (errors, too many files, a reparse-point subdirectory) every
    unreadable process is a suspect.  An unrelated unreadable process is ignored
    only when the name set is complete.
    """
    dirs = tuple(Path(os.fspath(d)) for d in install_dirs)
    if not dirs:
        return ProcessReadiness(RunState.UNKNOWN, "no install folders were given")

    roots: list[str] = []
    for d in dirs:
        try:
            roots += install_roots(d, canonicalize)
        except (OSError, ValueError):
            roots.append(str(d))
    seen: set[str] = set()
    unique_roots: list[str] = []
    for r in roots:
        key = normalize_path(r)
        if key not in seen:
            seen.add(key)
            unique_roots.append(r)

    try:
        snap = snapshot if snapshot is not None else (source.snapshot() if source is not None else None)
    except Exception as e:  # noqa: BLE001 - any snapshot failure is UNKNOWN
        return ProcessReadiness(RunState.UNKNOWN, f"process snapshot failed ({e})",
                                roots=tuple(unique_roots), snapshot_complete=False)
    if snap is None:
        return ProcessReadiness(RunState.UNKNOWN, "no process snapshot was available",
                                roots=tuple(unique_roots), snapshot_complete=False)

    suspects: frozenset[str] | None
    if names is not None:
        suspects = frozenset(str(n).casefold() for n in names)
    else:
        found: set[str] = set()
        suspects = None
        for d in dirs:
            scan = exe_names_under(d)
            if scan is None:
                break
            found |= scan
        else:
            suspects = frozenset(found)

    try:
        evidence = assess_running(snap, unique_roots,
                                  suspect_names=None if suspects is None else suspects,
                                  canonicalize=canonicalize)
    except Exception as e:  # noqa: BLE001 - never turn an evaluator failure into NOT_RUNNING
        return ProcessReadiness(RunState.UNKNOWN, f"process assessment failed ({e})",
                                roots=tuple(unique_roots),
                                suspect_names=None if suspects is None else tuple(sorted(suspects)),
                                snapshot_complete=snap.complete)

    ignored: list[ProcessInfo] = []
    if suspects is not None:
        for p in snap.processes:
            if p.resolved or p.status == PathStatus.GONE or p.pid in (0, 4):
                continue
            if p.name.casefold() not in suspects:
                ignored.append(p)

    reason = evidence.reason
    if ignored:
        reason += (f"; ignored {len(ignored)} unreadable process(es) whose names cannot be in the "
                   "install folder")
    return ProcessReadiness(
        state=evidence.state,
        reason=reason,
        roots=tuple(unique_roots),
        suspect_names=None if suspects is None else tuple(sorted(suspects)),
        matches=tuple(evidence.matches),
        unresolved=tuple(evidence.unresolved),
        ambiguous=tuple(evidence.ambiguous),
        ignored_unreadable=tuple(ignored),
        snapshot_complete=snap.complete,
    )


# --------------------------------------------------------------------------- Steam

def assess_steam_app(install: Any | None, appid: str | None) -> SteamReadiness:
    """Read one Steam app's update state; only an affirmatively stable install allows writes.

    A duplicated manifest in more than one library is UNKNOWN: the stale copy may
    not be the one Steam updates.
    """
    appid_text = "" if appid is None else str(appid)
    if not appid_text.isdigit():
        return SteamReadiness(SteamState.UNKNOWN, appid_text, f"invalid appid {appid_text!r}")
    if install is None:
        return SteamReadiness(SteamState.UNKNOWN, appid_text, "no Steam install was located")

    steam = getattr(install, "install", install)
    libraries = [Path(p) for p in (getattr(steam, "libraries", None) or [])]
    manifests: list[Path] = []
    for lib in libraries:
        acf = lib / "steamapps" / f"appmanifest_{appid_text}.acf"
        try:
            if acf.is_file():
                manifests.append(acf)
        except OSError as e:
            return SteamReadiness(SteamState.UNKNOWN, appid_text,
                                  f"cannot inspect {acf}: {e}", install=str(getattr(steam, "root", "")))
    if not manifests:
        return SteamReadiness(SteamState.UNKNOWN, appid_text, "no appmanifest found",
                              install=str(getattr(steam, "root", "")))
    if len(manifests) > 1:
        return SteamReadiness(SteamState.UNKNOWN, appid_text,
                              f"{len(manifests)} appmanifests exist for this appid; "
                              "the effective update state is ambiguous",
                              install=str(getattr(steam, "root", "")))

    try:
        state = read_app_state(steam, appid_text)
    except (OSError, ValueError) as e:
        return SteamReadiness(SteamState.UNKNOWN, appid_text, f"Steam app state unreadable ({e})",
                              install=str(getattr(steam, "root", "")), manifest=str(manifests[0]))
    kind, reason = _classify_steam(state)
    return SteamReadiness(kind, appid_text, reason, install=str(getattr(steam, "root", "")),
                          manifest=str(manifests[0]), app=state)


def _classify_steam(state: SteamAppState) -> tuple[SteamState, str]:
    if state.state_flags is not None and state.state_flags & STATE_APP_RUNNING:
        return SteamState.RUNNING, "Steam reports the app as running"
    if not state.known:
        return SteamState.UNKNOWN, state.error or "StateFlags are missing or not trustworthy"
    if not state.counters_trusted:
        return SteamState.UNKNOWN, state.error or "download/staging counters are not trustworthy"
    if state.damaged:
        return SteamState.DAMAGED, state.error or "the install is damaged, locked or incomplete"
    if state.busy:
        return SteamState.UPDATING, state.error or "Steam is updating, validating or moving the app"
    if state.update_required:
        return SteamState.UPDATING, state.error or "an update is queued, paused or partially downloaded"
    if not state.fully_installed:
        return SteamState.UPDATING, state.error or "the app is not fully installed"
    if state.files_stable:
        return SteamState.STABLE, "trusted, fully installed, idle and with nothing pending"
    return SteamState.UNKNOWN, state.error or "stable state could not be affirmed"


# --------------------------------------------------------------------------- KnownDLLs

def read_known_dlls_view(bits: int, *, winreg: Any = None) -> KnownDllsView:
    """KnownDLLs for a 32- or 64-bit target, read-only, in the target's registry view.

    ``HKLM\\SYSTEM`` is shared by WOW64 views, so both views normally return the
    same name list; the selected view is still recorded.  ``KnownDLLs32`` is
    unioned only when that (optional) key exists.  Anything unreadable or of an
    unexpected type makes the view unusable, so a missing name never becomes
    affirmative evidence.
    """
    try:
        bits = int(bits)
    except (TypeError, ValueError):
        bits = 0
    if bits not in (32, 64):
        return KnownDllsView(bits, "", KnownDlls(None, complete=False, error=f"unsupported bitness {bits!r}"),
                             detail="known DLLs can only be read for a 32- or 64-bit target")

    view = VIEW_64 if bits == 64 else VIEW_32
    if winreg is None:
        try:
            import winreg as module  # type: ignore[no-redef]
        except ImportError:
            return KnownDllsView(bits, view,
                                 KnownDlls(None, complete=False,
                                           error="the registry is only available on Windows"),
                                 detail="no winreg module")
    else:
        module = winreg

    access = _const(module, "KEY_READ", KEY_READ) | (
        _const(module, "KEY_WOW64_64KEY", KEY_WOW64_64KEY) if bits == 64
        else _const(module, "KEY_WOW64_32KEY", KEY_WOW64_32KEY))
    source_keys: list[str] = []
    errors: list[str] = []

    base_names, base_complete, base_error, base_present = _read_known_dll_key(
        module, KNOWN_DLLS_KEY, access, optional=False)
    if base_present:
        source_keys.append(KNOWN_DLLS_KEY)
    names = None if base_names is None else set(base_names)
    complete = base_complete
    if base_error:
        errors.append(base_error)

    if bits == 32:
        extra_names, extra_complete, extra_error, extra_present = _read_known_dll_key(
            module, KNOWN_DLLS32_KEY, access, optional=True)
        if extra_present:
            source_keys.append(KNOWN_DLLS32_KEY)
            if names is not None:
                names |= extra_names
            complete = complete and extra_complete
        elif not extra_complete:
            # The key exists but could not be opened: its names may be missing.
            complete = False
        if extra_error:
            errors.append(extra_error)

    excluded, excluded_complete, excluded_error = _read_exclusions(module, access)
    complete = complete and excluded_complete
    if excluded_error:
        errors.append(excluded_error)

    known = KnownDlls(
        None if names is None else frozenset(names),
        frozenset(excluded),
        complete,
        "; ".join(errors),
    )
    detail = ("HKLM\\SYSTEM is a shared WOW64 key; the selected view is recorded but the name list "
              "is normally the same. On 64-bit Windows smss builds \\KnownDlls and \\KnownDlls32 "
              "from this list. The registry is not the boot-time object directory and implicit "
              "KnownDLLs (dependencies of listed DLLs) are not enumerated.")
    return KnownDllsView(bits, view, known, tuple(source_keys), detail)


def _const(module: Any, name: str, default: int) -> int:
    value = getattr(module, name, default)
    return value if isinstance(value, int) else default


def _read_known_dll_key(winreg: Any, subkey: str, access: int, *,
                        optional: bool) -> tuple[set[str] | None, bool, str, bool]:
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, access)
    except FileNotFoundError:
        if optional:
            return None, True, "", False
        return None, False, f"cannot open {subkey}: not found", False
    except Exception as e:  # noqa: BLE001 - a broken registry shim is unusable, not empty
        return None, False, f"cannot open {subkey}: {e}", False

    names: set[str] = set()
    complete, error = True, ""
    try:
        index = 0
        while True:
            try:
                value_name, data, value_type = winreg.EnumValue(key, index)
            except OSError as e:
                code = getattr(e, "winerror", None)
                if code is None:
                    code = e.errno
                if code != ERROR_NO_MORE_ITEMS:
                    complete, error = False, f"reading {subkey} failed: {e}"
                break
            index += 1
            if index > _MAX_KNOWN_DLL_VALUES:
                complete, error = False, f"{subkey} has implausibly many values"
                break
            if str(value_name).lower() in _NOT_A_DLL:
                continue
            if value_type != REG_SZ:
                complete = False
                error = (f"{subkey}: value {value_name!r} has unexpected type {value_type}; "
                         "the list cannot be trusted")
                continue
            for candidate in (data, value_name):
                normalized = normalize_dll_name(str(candidate))
                if normalized:
                    names.add(normalized)
    except Exception as e:  # noqa: BLE001 - a broken registry shim must not look like an empty list
        complete, error = False, f"reading {subkey} failed: {e}"
    finally:
        try:
            winreg.CloseKey(key)
        except Exception:  # noqa: BLE001
            pass
    return names, complete, error, True


def _read_exclusions(winreg: Any, access: int) -> tuple[set[str], bool, str]:
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SESSION_MANAGER_KEY, 0, access)
    except Exception as e:  # noqa: BLE001 - unusable, not an empty exclusion list
        return set(), False, f"cannot read {EXCLUDE_FROM_KNOWN_DLLS}: {e}"
    try:
        try:
            value, value_type = winreg.QueryValueEx(key, EXCLUDE_FROM_KNOWN_DLLS)
        except FileNotFoundError:
            return set(), True, ""
        except OSError as e:
            return set(), False, f"cannot read {EXCLUDE_FROM_KNOWN_DLLS}: {e}"
        if value_type in (REG_SZ, REG_MULTI_SZ):
            if isinstance(value, str):
                items = [value]
            elif isinstance(value, (list, tuple)):
                items = list(value)
            else:
                return set(), False, (f"{EXCLUDE_FROM_KNOWN_DLLS} has unexpected data "
                                      f"for type {value_type}; exclusions cannot be trusted")
        else:
            return set(), False, (f"{EXCLUDE_FROM_KNOWN_DLLS} has unexpected type {value_type}; "
                                  "exclusions cannot be trusted")
        out: set[str] = set()
        for item in items:
            if not isinstance(item, str):
                return out, False, f"{EXCLUDE_FROM_KNOWN_DLLS} contains a non-string entry"
            normalized = normalize_dll_name(item)
            if normalized:
                out.add(normalized)
        return out, True, ""
    finally:
        try:
            winreg.CloseKey(key)
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- proxy loading

def assess_proxy(exe: str | os.PathLike[str], proxy: str, *, proxy_file: str | os.PathLike[str] | None = None,
                 extra_modules: Sequence[str | os.PathLike[str]] = (), root: str | os.PathLike[str] | None = None,
                 known_dlls: KnownDllsView | KnownDlls | Callable[[], Any] | None = None,
                 winreg: Any = None,
                 runtime_probe: Callable[[Path, str], RuntimeLoadEvidence | str | None] | None = None,
                 allow_static_name_reference: bool = False) -> ProxyReadiness:
    """Conservative proxy-load evidence; static imports are never reported as a runtime load."""
    exe_path = Path(os.fspath(exe))
    name = normalize_dll_name(proxy)
    bits: int | None = None
    try:
        bits = parse_pe(exe_path).bits
    except (PeError, OSError):
        bits = None

    view: KnownDllsView | None = None
    if known_dlls is None:
        if bits is None:
            view = KnownDllsView(0, "", KnownDlls(None, complete=False,
                                                  error="the executable architecture is unknown"),
                                 detail="KnownDLLs was not read")
            kd = view.known
        else:
            view = read_known_dlls_view(bits, winreg=winreg)
            kd = view.known
    else:
        try:
            kd, view = _coerce_known_dlls(known_dlls)
        except Exception as e:  # noqa: BLE001 - unreadable evidence is UNKNOWN, not a pass
            return ProxyReadiness(str(proxy), ProxyState.UNKNOWN,
                                  f"known-DLL evidence could not be read ({e})", exe_bits=bits,
                                  static_accepted=bool(allow_static_name_reference))
    if view is not None and bits is not None and view.bits != bits:
        return ProxyReadiness(str(proxy), ProxyState.UNKNOWN,
                              f"known-DLL evidence was read for a {view.bits}-bit target but the "
                              f"executable is {bits}-bit", exe_bits=bits,
                              known_dlls_usable=kd.usable,
                              static_accepted=bool(allow_static_name_reference))

    try:
        evidence = assess_proxy_load(exe_path, proxy, extra_modules, known_dlls=kd, root=root,
                                     proxy_file=proxy_file)
    except Exception as e:  # noqa: BLE001 - hostile input must never look like a pass
        return ProxyReadiness(str(proxy), ProxyState.UNKNOWN, f"proxy assessment failed ({e})",
                              exe_bits=bits, known_dlls_usable=kd.usable,
                              static_accepted=bool(allow_static_name_reference))

    runtime, runtime_detail, runtime_issue = _runtime_load(runtime_probe, exe_path, name, root)
    issues = list(evidence.issues)
    if runtime_issue:
        issues.append(runtime_issue)
    if runtime is False and runtime_detail:
        issues.append(runtime_detail)

    if runtime is True and evidence.verdict == "blocked":
        state = ProxyState.UNKNOWN
        reason = ("runtime evidence says the proxy loaded from the game folder, but static evidence "
                  "says that is impossible; the conflict is unresolved")
    elif runtime is True:
        state = ProxyState.RUNTIME_LOADED
        reason = runtime_detail or "runtime load observed inside the game folder"
    elif evidence.verdict == "blocked":
        state = ProxyState.BLOCKED
        reason = evidence.detail
    elif evidence.verdict == "loaded-by-name":
        state = ProxyState.NAME_REFERENCE_ONLY
        reason = (evidence.detail + "; this is a static name reference, not a runtime load")
    else:
        state = ProxyState.UNKNOWN
        reason = evidence.detail or f"unrecognized proxy verdict {evidence.verdict!r}"

    return ProxyReadiness(
        proxy=evidence.proxy,
        state=state,
        reason=reason,
        runtime_load=state is ProxyState.RUNTIME_LOADED,
        static_name_reference=evidence.verdict == "loaded-by-name",
        known_dll=evidence.known_dll,
        imported_by=tuple(evidence.imported_by),
        delay_imported_by=tuple(evidence.delay_imported_by),
        redirection=tuple(evidence.redirection),
        exe_bits=evidence.exe_bits if evidence.exe_bits is not None else bits,
        known_dlls_usable=kd.usable,
        issues=tuple(issues),
        static_accepted=bool(allow_static_name_reference),
        code=evidence.code,
        advisory=evidence.advisory,
    )


def _coerce_known_dlls(value: KnownDllsView | KnownDlls | Callable[[], Any]) -> tuple[KnownDlls, KnownDllsView | None]:
    if isinstance(value, KnownDllsView):
        return value.known, value
    if isinstance(value, KnownDlls):
        return value, None
    if callable(value):
        return _coerce_known_dlls(value())
    raise TypeError(f"unsupported known_dlls evidence {value!r}")


def _runtime_load(probe: Callable[[Path, str], RuntimeLoadEvidence | str | None] | None,
                  exe: Path, name: str | None, root: str | os.PathLike[str] | None) -> tuple[bool | None, str, str]:
    if probe is None:
        return None, "", ""
    if name is None:
        return None, "", "runtime probe skipped: the proxy name is not a plain DLL file name"
    try:
        raw = probe(exe, name)
    except Exception as e:  # noqa: BLE001 - a broken observer is not evidence
        return None, "", f"runtime load probe failed ({e})"
    if raw is None:
        return None, "", ""
    if isinstance(raw, RuntimeLoadEvidence):
        module_path, source = raw.module_path, raw.source
    elif isinstance(raw, str):
        module_path, source = raw, ""
    else:
        return None, "", f"unrecognized runtime load evidence {raw!r}"
    if not module_path:
        return None, "", ""
    base = ntpath.basename(str(module_path)).casefold()
    if base != name.casefold():
        return None, "", f"runtime evidence names {base!r}, not the {name!r} proxy"
    game_root = Path(root) if root is not None else exe.parent
    try:
        inside = path_within(str(module_path), str(game_root))
    except (TypeError, ValueError) as e:
        return None, "", f"runtime evidence path could not be compared ({e})"
    if not inside:
        return False, (f"runtime evidence says {name} was loaded from outside the game folder "
                       f"({module_path})"), ""
    return True, f"runtime evidence says {name} was loaded from {module_path}" + (
        f" (source: {source})" if source else ""), ""


# --------------------------------------------------------------------------- launchers

def assess_launcher(source: Any, *, snapshot: ProcessSnapshot | None = None,
                    process_source: ProcessSource | None = None,
                    updater_probe: Callable[[str], UpdaterEvidence | bool | None] | None = None) -> LauncherReadiness:
    """Non-Steam launcher evidence; absence of a store client is not proof of a stable install."""
    src = str(getattr(source, "value", source) or "").casefold()
    if src == "steam":
        return LauncherReadiness(LauncherState.UNKNOWN, src,
                                 "Steam apps must use assess_steam_app; a running client is not app state")
    if src in _STANDALONE_SOURCES:
        return LauncherReadiness(LauncherState.NOT_APPLICABLE, src,
                                 "no launcher record exists for a standalone folder")
    names = LAUNCHER_CLIENTS.get(src)
    if names is None:
        return LauncherReadiness(LauncherState.UNKNOWN, src,
                                 f"launcher state for source {src or '?'} is unknown")

    if snapshot is None:
        if process_source is None:
            return LauncherReadiness(LauncherState.UNKNOWN, src, "no process evidence was supplied")
        try:
            snapshot = process_source.snapshot()
        except Exception as e:  # noqa: BLE001
            return LauncherReadiness(LauncherState.UNKNOWN, src, f"process snapshot failed ({e})",
                                     snapshot_complete=False)

    if any(p.name.casefold() in names for p in snapshot.processes):
        return LauncherReadiness(LauncherState.UPDATING, src,
                                 f"the {src} client is running and may update or verify the game",
                                 client_running=True, snapshot_complete=snapshot.complete)
    if not snapshot.complete:
        return LauncherReadiness(LauncherState.UNKNOWN, src,
                                 "the process list is incomplete: the launcher may be running",
                                 snapshot_complete=False)

    if updater_probe is not None:
        try:
            raw = updater_probe(src)
        except Exception as e:  # noqa: BLE001
            return LauncherReadiness(LauncherState.UNKNOWN, src, f"updater probe failed ({e})")
        if raw is True:
            return LauncherReadiness(LauncherState.STABLE, src,
                                     "an explicit updater probe affirmed an idle state",
                                     evidence_source="updater_probe")
        if isinstance(raw, UpdaterEvidence) and raw.idle:
            return LauncherReadiness(LauncherState.STABLE, src,
                                     raw.detail or "an explicit updater probe affirmed an idle state",
                                     evidence_source=raw.source or "updater_probe")

    return LauncherReadiness(
        LauncherState.UNKNOWN, src,
        "no per-game updater state is read for this launcher; the client not running does not "
        "prove that an update is not pending",
        snapshot_complete=True,
    )


# --------------------------------------------------------------------------- aggregate

def deployment_ready(process: ProcessReadiness | None, launcher: SteamReadiness | LauncherReadiness | None,
                     proxies: Sequence[ProxyReadiness] = ()) -> ReadinessSummary:
    """Combine the domains; allowed only when every supplied domain affirmatively allows."""
    return ReadinessSummary(process=process, launcher=launcher, proxies=tuple(proxies))
