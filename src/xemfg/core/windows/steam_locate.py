"""Locate a Windows Steam install and read app update state, read-only.

Root candidates, in order:
  1. HKCU\\Software\\Valve\\Steam  SteamPath
  2. HKLM\\SOFTWARE\\Valve\\Steam  InstallPath (32-bit registry view)
  3. %ProgramFiles(x86)%\\Steam

The first candidate holding a ``steamapps`` folder wins. Libraries come from
``steamapps\\libraryfolders.vdf`` through the shared VDF parser. Files are read
as UTF-8 (Steam writes UTF-8; Windows' locale codec would garble non-ASCII
paths). Nothing here writes to Steam's files or the registry.
"""
from __future__ import annotations

import ntpath
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .. import vdf
from ..discovery.steam import SteamInstall
from .regread import HKCU, HKLM, VIEW_32, RegistryReader, default_reader

HKCU_STEAM_KEY = r"Software\Valve\Steam"
HKLM_STEAM_KEY = r"SOFTWARE\Valve\Steam"

ORIGIN_HKCU = r"HKCU\Software\Valve\Steam\SteamPath"
ORIGIN_HKLM = r"HKLM\SOFTWARE\Valve\Steam\InstallPath (32-bit view)"
ORIGIN_PROGRAM_FILES = r"%ProgramFiles(x86)%\Steam"
ORIGIN_EXPLICIT = "explicit"


@dataclass(frozen=True)
class SteamRootCandidate:
    path: Path
    origin: str


@dataclass
class LocatedSteam:
    install: SteamInstall
    origin: str  # which candidate matched
    candidates: tuple[SteamRootCandidate, ...]
    warnings: tuple[str, ...] = ()

    @property
    def root(self) -> Path:
        return self.install.root

    @property
    def libraries(self) -> list[Path]:
        return self.install.libraries


def path_key(p: Path | str) -> str:
    """Case- and separator-insensitive comparison key for a Windows path."""
    return ntpath.normcase(ntpath.normpath(str(p)))


def steam_root_candidates(reader: RegistryReader | None = None,
                          env: Mapping[str, str] | None = None) -> list[SteamRootCandidate]:
    reader = reader if reader is not None else default_reader()
    env = os.environ if env is None else env
    raw: list[tuple[str | None, str]] = [
        (reader.read_str(HKCU, HKCU_STEAM_KEY, "SteamPath"), ORIGIN_HKCU),
        (reader.read_str(HKLM, HKLM_STEAM_KEY, "InstallPath", view=VIEW_32), ORIGIN_HKLM),
    ]
    pf86 = _env_ci(env, "ProgramFiles(x86)")
    raw.append((ntpath.join(pf86, "Steam") if pf86 else None, ORIGIN_PROGRAM_FILES))

    out: list[SteamRootCandidate] = []
    seen: set[str] = set()
    for value, origin in raw:
        value = (value or "").strip().strip('"')
        if not value:
            continue
        key = path_key(value)
        if key in seen:
            continue
        seen.add(key)
        out.append(SteamRootCandidate(Path(value), origin))
    return out


def locate_steam(reader: RegistryReader | None = None, env: Mapping[str, str] | None = None,
                 extra: list[Path] | None = None) -> LocatedSteam | None:
    """First Steam root that has a ``steamapps`` folder, with its libraries.

    ``extra`` roots (e.g. a user-configured path) are tried first.
    """
    cands = [SteamRootCandidate(Path(p), ORIGIN_EXPLICIT) for p in (extra or [])]
    cands += steam_root_candidates(reader, env)
    for c in cands:
        root = _resolve(c.path)
        try:
            if not (root / "steamapps").is_dir():
                continue
        except OSError:
            continue
        libs, warnings = read_libraries(root)
        return LocatedSteam(SteamInstall(root, libs), c.origin, tuple(cands), tuple(warnings))
    return None


def read_libraries(root: Path) -> tuple[list[Path], list[str]]:
    """Library roots from ``steamapps\\libraryfolders.vdf``; the Steam root always comes first."""
    libs = [root]
    seen = {path_key(root)}
    warnings: list[str] = []
    lf = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = lf.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return libs, warnings
    except OSError as e:
        return libs, [f"could not read {lf}: {e}"]
    try:
        data = vdf.loads(text)
    except vdf.VdfError as e:
        return libs, [f"could not parse {lf}: {e}"]
    for _, entry in (vdf.get_ci(data, "libraryfolders") or {}).items():
        path = vdf.get_ci(entry, "path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path.strip():
            continue
        p = _resolve(Path(path.strip()))
        k = path_key(p)
        if k not in seen:
            seen.add(k)
            libs.append(p)
    return libs, warnings


# --- app update state from appmanifest_<appid>.acf ---------------------------

# EAppState bits as Steam writes them to StateFlags.
STATE_UNINSTALLED = 1
STATE_UPDATE_REQUIRED = 2
STATE_FULLY_INSTALLED = 4
STATE_ENCRYPTED = 8
STATE_LOCKED = 16
STATE_FILES_MISSING = 32
STATE_APP_RUNNING = 64
STATE_FILES_CORRUPT = 128
STATE_UPDATE_RUNNING = 256
STATE_UPDATE_PAUSED = 512
STATE_UPDATE_STARTED = 1024
STATE_UNINSTALLING = 2048
STATE_BACKUP_RUNNING = 4096
STATE_RECONFIGURING = 65536
STATE_VALIDATING = 131072
STATE_ADDING_FILES = 262144
STATE_PREALLOCATING = 524288
STATE_DOWNLOADING = 1048576
STATE_STAGING = 2097152
STATE_COMMITTING = 4194304
STATE_UPDATE_STOPPING = 8388608

# Steam is (or may soon be) touching the game's files.
BUSY_MASK = (STATE_UPDATE_RUNNING | STATE_UPDATE_STARTED | STATE_UNINSTALLING | STATE_BACKUP_RUNNING
             | STATE_RECONFIGURING | STATE_VALIDATING | STATE_ADDING_FILES | STATE_PREALLOCATING
             | STATE_DOWNLOADING | STATE_STAGING | STATE_COMMITTING | STATE_UPDATE_STOPPING)
# The install is not in a consistent state.
DAMAGED_MASK = STATE_FILES_MISSING | STATE_FILES_CORRUPT | STATE_ENCRYPTED | STATE_LOCKED | STATE_UNINSTALLED
# Every EAppState bit this module understands. Any other bit makes the flags
# untrusted: newer Steam versions may mean something we would misread.
KNOWN_STATE_MASK = (STATE_UNINSTALLED | STATE_UPDATE_REQUIRED | STATE_FULLY_INSTALLED | STATE_ENCRYPTED
                    | STATE_LOCKED | STATE_FILES_MISSING | STATE_APP_RUNNING | STATE_FILES_CORRUPT
                    | STATE_UPDATE_RUNNING | STATE_UPDATE_PAUSED | STATE_UPDATE_STARTED | STATE_UNINSTALLING
                    | STATE_BACKUP_RUNNING | STATE_RECONFIGURING | STATE_VALIDATING | STATE_ADDING_FILES
                    | STATE_PREALLOCATING | STATE_DOWNLOADING | STATE_STAGING | STATE_COMMITTING
                    | STATE_UPDATE_STOPPING)

# (manifest total name, manifest done name, dataclass field, dataclass field)
# for both staging phases.
_COUNTER_PAIRS = (
    ("BytesToDownload", "BytesDownloaded", "bytes_to_download", "bytes_downloaded"),
    ("BytesToStage", "BytesStaged", "bytes_to_stage", "bytes_staged"),
)


@dataclass(frozen=True)
class SteamAppState:
    """Steam's view of one app, from its manifest. ``state_flags`` None means unknown."""

    appid: str
    manifest: Path | None = None
    state_flags: int | None = None
    bytes_to_download: int | None = None
    bytes_downloaded: int | None = None
    bytes_to_stage: int | None = None
    bytes_staged: int | None = None
    error: str = ""
    unknown_flags: int = 0
    invalid_counters: tuple[str, ...] = ()

    @property
    def known(self) -> bool:
        """True only when StateFlags is a non-negative value of understood bits."""
        if self.state_flags is None or self.state_flags < 0:
            return False
        return (self.state_flags & ~KNOWN_STATE_MASK) == 0

    @property
    def flags_trusted(self) -> bool:
        """Alias of `known` kept explicit for callers that gate on flag trust."""
        return self.known

    @property
    def invalid_counter_names(self) -> tuple[str, ...]:
        """Parse errors plus missing halves, negative values or done > total."""
        names = list(self.invalid_counters)
        for total_name, done_name, total_attr, done_attr in _COUNTER_PAIRS:
            total = getattr(self, total_attr)
            done = getattr(self, done_attr)
            if (total is None) != (done is None):
                names.append(f"{total_name}/{done_name}")
                continue
            if total is not None and total < 0:
                names.append(total_name)
            if done is not None and done < 0:
                names.append(done_name)
            if total is not None and done is not None and done > total:
                names.append(done_name)
        return tuple(dict.fromkeys(names))

    @property
    def counters_trusted(self) -> bool:
        return not self.invalid_counter_names

    @property
    def indeterminate(self) -> bool:
        """Unusable flags, unknown flag bits or bad counters: nothing may be concluded."""
        return not self.known or not self.counters_trusted

    def _has(self, mask: int) -> bool:
        return self.state_flags is not None and bool(self.state_flags & mask)

    @property
    def fully_installed(self) -> bool:
        return self._has(STATE_FULLY_INSTALLED)

    @property
    def update_required(self) -> bool:
        """An update is queued, paused, partially downloaded or cannot be ruled out."""
        if self.indeterminate:
            return True
        if self._has(STATE_UPDATE_REQUIRED | STATE_UPDATE_PAUSED):
            return True
        return (_incomplete(self.bytes_to_download, self.bytes_downloaded)
                or _incomplete(self.bytes_to_stage, self.bytes_staged))

    @property
    def busy(self) -> bool:
        """Steam is updating, validating, moving or uninstalling the app right now."""
        return self._has(BUSY_MASK)

    @property
    def damaged(self) -> bool:
        return self._has(DAMAGED_MASK)

    @property
    def files_stable(self) -> bool:
        """Conservative: True only when trusted, fully installed, idle and with nothing pending."""
        return (self.flags_trusted and self.fully_installed
                and not (self.indeterminate or self.busy or self.damaged or self.update_required))


def _incomplete(total: int | None, done: int | None) -> bool:
    """A present total is incomplete until the done counter reaches it."""
    return total is not None and done is not None and total > 0 and done < total


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _nonneg_int(v) -> int | None:
    n = _int(v)
    return n if n is not None and n >= 0 else None


def _read_counters(st: dict) -> tuple[dict[str, int | None], tuple[str, ...]]:
    """Parse both counter pairs; report absent, invalid, negative or inconsistent values."""
    out: dict[str, int | None] = {}
    invalid: list[str] = []
    for total_name, done_name, _total_attr, _done_attr in _COUNTER_PAIRS:
        raw_total = vdf.get_ci(st, total_name)
        raw_done = vdf.get_ci(st, done_name)
        total = _nonneg_int(raw_total) if raw_total is not None else None
        done = _nonneg_int(raw_done) if raw_done is not None else None
        if raw_total is not None and total is None:
            invalid.append(total_name)
        if raw_done is not None and done is None:
            invalid.append(done_name)
        if (raw_total is None) != (raw_done is None):
            invalid.append(f"{total_name}/{done_name}")
        elif total is not None and done is not None and done > total:
            invalid.append(done_name)
        out[total_name] = total
        out[done_name] = done
    return out, tuple(dict.fromkeys(invalid))


def find_manifest(install: SteamInstall, appid: str) -> Path | None:
    if not str(appid).isdigit():
        raise ValueError(f"invalid appid {appid!r}")
    for lib in install.libraries:
        acf = lib / "steamapps" / f"appmanifest_{appid}.acf"
        try:
            if acf.is_file():
                return acf
        except OSError:
            continue
    return None


def read_app_state(install: SteamInstall, appid: str) -> SteamAppState:
    """Read-only Steam update state for ``appid``; unknown (not raised) if the manifest is unusable."""
    appid = str(appid)
    acf = find_manifest(install, appid)
    if acf is None:
        return SteamAppState(appid, error="no appmanifest found")
    try:
        data = vdf.loads(acf.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VdfError) as e:
        return SteamAppState(appid, acf, error=f"unreadable manifest: {e}")
    st = vdf.get_ci(data, "AppState")
    if not isinstance(st, dict):
        return SteamAppState(appid, acf, error="manifest has no AppState")

    errors: list[str] = []
    raw_flags = vdf.get_ci(st, "StateFlags")
    flags: int | None = None
    unknown_flags = 0
    if raw_flags is None:
        errors.append("manifest has no StateFlags")
    else:
        parsed = _int(raw_flags)
        if parsed is None or parsed < 0:
            errors.append(f"invalid StateFlags {raw_flags!r}")
        else:
            flags = parsed
            unknown_flags = parsed & ~KNOWN_STATE_MASK
            if unknown_flags:
                errors.append(f"unknown StateFlags bits 0x{unknown_flags:x}")

    counters, invalid_counters = _read_counters(st)
    if invalid_counters:
        errors.append("invalid or inconsistent counters: " + ", ".join(invalid_counters))

    return SteamAppState(
        appid, acf, flags,
        bytes_to_download=counters["BytesToDownload"],
        bytes_downloaded=counters["BytesDownloaded"],
        bytes_to_stage=counters["BytesToStage"],
        bytes_staged=counters["BytesStaged"],
        error="; ".join(errors),
        unknown_flags=unknown_flags,
        invalid_counters=invalid_counters,
    )


# --- helpers ------------------------------------------------------------------

def _env_ci(env: Mapping[str, str], name: str) -> str | None:
    v = env.get(name)
    if v is None:
        low = name.lower()
        v = next((val for k, val in env.items() if k.lower() == low), None)
    return v or None


def _resolve(p: Path) -> Path:
    try:
        return p.resolve()
    except (OSError, RuntimeError):
        return p
