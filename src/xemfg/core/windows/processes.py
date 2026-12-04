"""Read-only Windows process snapshot and "is something running from here" evidence.

`Win32ProcessSource` enumerates processes with Toolhelp32 and asks each one for
its image path via ``QueryFullProcessImageNameW`` (PROCESS_QUERY_LIMITED_INFORMATION
only; no process is ever modified). kernel32 is bound lazily and can be injected,
so this module imports and tests fine on Linux.

Evidence is three-valued. A process whose path we could not read (access
denied, or any other failure) is never taken as proof that nothing is running:
if it could be the target, the answer is UNKNOWN.
"""
from __future__ import annotations

import ctypes
import ntpath
import os
import re
import stat
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Sequence

# Fixed-width stand-ins for ctypes.wintypes (which is not reliably importable off Windows).
DWORD = ctypes.c_uint32
BOOL = ctypes.c_int32
LONG = ctypes.c_int32
HANDLE = ctypes.c_void_p
ULONG_PTR = ctypes.c_size_t
MAX_PATH = 260

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87  # OpenProcess on a pid that has exited
ERROR_NO_MORE_FILES = 18
ERROR_INSUFFICIENT_BUFFER = 122

_PATH_BUF_START = 1024
_PATH_BUF_MAX = 32768


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", DWORD),
        ("cntUsage", DWORD),
        ("th32ProcessID", DWORD),
        ("th32DefaultHeapID", ULONG_PTR),
        ("th32ModuleID", DWORD),
        ("cntThreads", DWORD),
        ("th32ParentProcessID", DWORD),
        ("pcPriClassBase", LONG),
        ("dwFlags", DWORD),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    ]


def bind_kernel32(k32: Any) -> Any:
    """Set argtypes/restype on the kernel32 functions this module calls."""
    p_entry = ctypes.POINTER(PROCESSENTRY32W)
    sigs = {
        "CreateToolhelp32Snapshot": ([DWORD, DWORD], HANDLE),
        "Process32FirstW": ([HANDLE, p_entry], BOOL),
        "Process32NextW": ([HANDLE, p_entry], BOOL),
        "OpenProcess": ([DWORD, BOOL, DWORD], HANDLE),
        "QueryFullProcessImageNameW": ([HANDLE, DWORD, ctypes.c_wchar_p, ctypes.POINTER(DWORD)], BOOL),
        "CloseHandle": ([HANDLE], BOOL),
    }
    for name, (args, res) in sigs.items():
        fn = getattr(k32, name)
        fn.argtypes = args
        fn.restype = res
    return k32


class PathStatus(str, Enum):
    OK = "ok"
    ACCESS_DENIED = "access_denied"
    GONE = "gone"  # exited between snapshot and query
    ERROR = "error"  # any other failure


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str  # exe base name from the snapshot (always present)
    parent_pid: int = 0
    image_path: str | None = None  # full Win32 path when status is OK
    status: PathStatus = PathStatus.OK
    error_code: int = 0

    @property
    def resolved(self) -> bool:
        return self.status == PathStatus.OK and bool(self.image_path)


@dataclass
class ProcessSnapshot:
    processes: list[ProcessInfo] = field(default_factory=list)
    complete: bool = True  # False: enumeration failed or was cut short
    error: str = ""


class ProcessSource:
    def snapshot(self) -> ProcessSnapshot:
        raise NotImplementedError


class StaticProcessSource(ProcessSource):
    """Returns a fixed snapshot (tests, non-Windows hosts)."""

    def __init__(self, snap: ProcessSnapshot):
        self._snap = snap

    def snapshot(self) -> ProcessSnapshot:
        return self._snap


class Win32ProcessSource(ProcessSource):
    def __init__(self, kernel32: Any = None, get_last_error: Callable[[], int] | None = None):
        self._k32 = kernel32
        self._bound = False
        # ctypes.get_last_error does not exist on non-Windows hosts, and this
        # class must be constructible there so callers can degrade to UNKNOWN.
        if get_last_error is None:
            get_last_error = getattr(ctypes, "get_last_error", None)
        self._last_error = get_last_error or (lambda: 0)

    def _kernel32(self) -> Any:
        if self._k32 is None:
            windll = getattr(ctypes, "WinDLL", None)
            if windll is None:
                return None
            self._k32 = windll("kernel32", use_last_error=True)
        if not self._bound:
            bind_kernel32(self._k32)
            self._bound = True
        return self._k32

    def snapshot(self) -> ProcessSnapshot:
        k32 = self._kernel32()
        if k32 is None:
            return ProcessSnapshot(complete=False, error="process enumeration needs Windows")
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == INVALID_HANDLE_VALUE:
            return ProcessSnapshot(complete=False, error=f"CreateToolhelp32Snapshot failed ({self._last_error()})")
        out: list[ProcessInfo] = []
        complete, error = True, ""
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ptr = ctypes.pointer(entry)
            ok = k32.Process32FirstW(snap, ptr)
            if not ok:
                err = self._last_error()
                if err != ERROR_NO_MORE_FILES:
                    complete, error = False, f"Process32FirstW failed ({err})"
            while ok:
                out.append(self._describe(k32, int(entry.th32ProcessID), entry.szExeFile,
                                          int(entry.th32ParentProcessID)))
                ok = k32.Process32NextW(snap, ptr)
                if not ok:
                    err = self._last_error()
                    if err != ERROR_NO_MORE_FILES:
                        complete, error = False, f"Process32NextW failed ({err})"
        finally:
            k32.CloseHandle(snap)
        return ProcessSnapshot(out, complete, error)

    def _describe(self, k32: Any, pid: int, name: str, ppid: int) -> ProcessInfo:
        if pid == 0:  # System Idle Process: no image, not openable
            return ProcessInfo(pid, name, ppid, None, PathStatus.ERROR, ERROR_INVALID_PARAMETER)
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            err = self._last_error()
            return ProcessInfo(pid, name, ppid, None, _status_for(err), err)
        try:
            size = _PATH_BUF_START
            while True:
                buf = ctypes.create_unicode_buffer(size)
                n = DWORD(size)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.pointer(n)):
                    return ProcessInfo(pid, name, ppid, buf.value[: n.value] or buf.value, PathStatus.OK)
                err = self._last_error()
                if err == ERROR_INSUFFICIENT_BUFFER and size < _PATH_BUF_MAX:
                    size = min(size * 4, _PATH_BUF_MAX)
                    continue
                return ProcessInfo(pid, name, ppid, None, _status_for(err), err)
        finally:
            k32.CloseHandle(h)


def _status_for(err: int) -> PathStatus:
    if err == ERROR_ACCESS_DENIED:
        return PathStatus.ACCESS_DENIED
    if err == ERROR_INVALID_PARAMETER:
        return PathStatus.GONE
    return PathStatus.ERROR


def default_source() -> ProcessSource:
    return Win32ProcessSource()


# --- path comparison -----------------------------------------------------------

def normalize_path(p: str | Any) -> str:
    """Case-folded, separator-normalized Windows path; strips ``\\\\?\\`` prefixes."""
    s = str(p)
    if s.startswith("\\\\?\\UNC\\") or s.startswith("//?/UNC/"):
        s = "\\\\" + s[8:]
    elif s.startswith("\\\\?\\") or s.startswith("//?/"):
        s = s[4:]
    return ntpath.normcase(ntpath.normpath(s))


def path_within(child: str | Any, root: str | Any) -> bool:
    """True if ``child`` is ``root`` or below it. ``C:\\Game`` does not contain ``C:\\Games\\x.exe``."""
    c, r = normalize_path(child), normalize_path(root)
    if c == r:
        return True
    prefix = r if r.endswith("\\") else r + "\\"
    return c.startswith(prefix)


# Canonical final path / file identity. The default resolves symlinks,
# junctions, drive-letter case, ``\\\\?\\`` prefixes and (on Windows) 8.3 short
# names through the OS. It must stay injectable both for tests and for hosts
# where a caller has stronger identity information (e.g. volume serial + file
# index). Contract: return a canonical comparison path, or None when the path
# cannot be resolved without guessing.
Canonicalizer = Callable[[str], str | None]


def default_canonicalize(p: str | Any) -> str | None:
    """Canonical final path for ``p``, or None if the host cannot resolve it.

    ``os.path.realpath`` is the portable choice: on Windows it asks the
    filesystem for the final path, which turns ``C:\\PROGRA~1`` into
    ``C:\\Program Files`` and follows junctions. On other hosts it still
    normalizes the string, but cannot reconcile Windows aliases, which is why
    `assess_running` treats still-short components as ambiguous.
    """
    try:
        real = os.path.realpath(str(p))
    except (OSError, ValueError, RuntimeError):
        return None
    canon = normalize_path(real)
    return canon or None


_SHORT_NAME_RE = re.compile(r"~[0-9]+")


def _has_short_name(p: str | None) -> bool:
    """True if a path still contains a Windows 8.3 short-name component."""
    if not p:
        return False
    return any(_SHORT_NAME_RE.search(part) for part in re.split(r"[\\/]", str(p)))


def _volume(p: str | Any) -> str:
    try:
        return ntpath.splitdrive(normalize_path(p))[0].lower()
    except (TypeError, ValueError):
        return ""


def _same_volume(a: str | Any, b: str | Any) -> bool:
    """Whether an alias between ``a`` and ``b`` is at all possible."""
    va, vb = _volume(a), _volume(b)
    return not va or not vb or va == vb


def _canonicalizer_cache(canonicalize: Canonicalizer) -> Callable[[str | Any], str | None]:
    cache: dict[str, str | None] = {}

    def canon(p: str | Any) -> str | None:
        key = str(p)
        if key not in cache:
            try:
                value = canonicalize(key)
            except (OSError, ValueError, RuntimeError):
                value = None
            cache[key] = str(value) if value else None
        return cache[key]

    return canon


# --- evidence -------------------------------------------------------------------

class RunState(str, Enum):
    RUNNING = "running"
    NOT_RUNNING = "not_running"
    UNKNOWN = "unknown"


@dataclass
class RunEvidence:
    state: RunState
    matches: list[ProcessInfo] = field(default_factory=list)  # resolved, inside a root
    unresolved: list[ProcessInfo] = field(default_factory=list)  # relevant but path unknown
    reason: str = ""
    ambiguous: list[ProcessInfo] = field(default_factory=list)  # path known, identity not provable

    @property
    def safe_to_modify(self) -> bool:
        """Only a definite NOT_RUNNING allows touching files."""
        return self.state == RunState.NOT_RUNNING


# Kernel pseudo-processes that never have a user-mode image and can never be a game.
PSEUDO_PROCESSES = frozenset({"[system process]", "system", "registry", "secure system",
                              "memory compression", "vmmem", "vmmemws"})


def _canonical_within(image_path: str, roots: Sequence[str | Any],
                      canon: Callable[[str | Any], str | None]) -> bool | None:
    """Canonical containment: True (match), False (outside), None (ambiguous).

    A raw string comparison already failed, so an alias (8.3 short name,
    junction, symlink, different normalization) is the only remaining way the
    process could be inside. If the canonical form of either side is
    unavailable, or still carries a short-name component, we refuse to conclude
    NOT_RUNNING and return None.
    """
    cp = canon(image_path)
    ambiguous = False
    for root in roots:
        if not _same_volume(image_path, root):
            continue  # an alias can never change the volume
        cr = canon(root)
        if cp is not None and cr is not None and not _has_short_name(cp) and not _has_short_name(cr):
            if path_within(cp, cr):
                return True
            continue  # both fully resolved: the canonical comparison is decisive
        ambiguous = True
    return None if ambiguous else False


def assess_running(snapshot: ProcessSnapshot, roots: Sequence[str | Any], *,
                   names: Iterable[str] | None = None,
                   suspect_names: Iterable[str] | None = None,
                   canonicalize: Canonicalizer | None = None) -> RunEvidence:
    """Is any process running from inside ``roots``?

    ``roots`` should include both the configured and the resolved (junction-free)
    install path, since image paths are final paths.

    ``names`` (exe base names, case-insensitive), when given, restricts which
    processes can match at all. ``suspect_names`` decides which processes with
    an unreadable path make the answer UNKNOWN; it defaults to ``names``, and if
    both are omitted every unreadable non-kernel process is a suspect (strict,
    and on a normal desktop almost always UNKNOWN). A process that exited before
    it could be queried is ignored.

    Paths are compared as strings first, then through ``canonicalize`` to
    reconcile aliases such as ``C:\\PROGRA~1`` / ``C:\\Program Files``,
    junctions and symlinks. When a same-volume path cannot be canonicalized
    (or still contains an 8.3 component) the result is UNKNOWN, never
    NOT_RUNNING. ``canonicalize`` defaults to `default_canonicalize` and is
    resolved at call time so tests can replace it.
    """
    roots = [r for r in roots if str(r)]
    if not roots:
        raise ValueError("assess_running needs at least one root")
    wanted = {n.lower() for n in names} if names is not None else None
    if suspect_names is not None:
        suspects = {n.lower() for n in suspect_names}
    else:
        suspects = wanted
    canon = _canonicalizer_cache(canonicalize if canonicalize is not None else default_canonicalize)
    matches: list[ProcessInfo] = []
    unresolved: list[ProcessInfo] = []
    ambiguous: list[ProcessInfo] = []
    for p in snapshot.processes:
        lname = p.name.lower()
        if wanted is not None and lname not in wanted:
            continue
        if p.resolved:
            if any(path_within(p.image_path, r) for r in roots):
                matches.append(p)
            elif canon is not None:
                canonical = _canonical_within(p.image_path, roots, canon)
                if canonical is True:
                    matches.append(p)
                elif canonical is None:
                    ambiguous.append(p)
        elif p.status == PathStatus.GONE:
            continue
        elif suspects is not None:
            if lname in suspects:
                unresolved.append(p)
        elif p.pid not in (0, 4) and lname not in PSEUDO_PROCESSES:
            unresolved.append(p)
    if matches:
        return RunEvidence(RunState.RUNNING, matches, unresolved,
                           f"{len(matches)} process(es) running from the install folder",
                           ambiguous)
    if not snapshot.complete:
        return RunEvidence(RunState.UNKNOWN, [], unresolved,
                           f"process list unavailable: {snapshot.error or 'incomplete'}", ambiguous)
    if unresolved:
        return RunEvidence(RunState.UNKNOWN, [], unresolved,
                           f"could not read the path of {len(unresolved)} candidate process(es)",
                           ambiguous)
    if ambiguous:
        return RunEvidence(RunState.UNKNOWN, [], unresolved,
                           f"could not prove {len(ambiguous)} process path(s) are outside the install folder",
                           ambiguous)
    return RunEvidence(RunState.NOT_RUNNING, reason="no process runs from the install folder")


def install_roots(install_dir: str | Any,
                  canonicalize: Canonicalizer | None = None) -> list[str]:
    """The install path plus its canonical form when an alias makes them differ.

    ``canonicalize`` resolves junctions, symlinks and 8.3 short names; failures
    simply leave the raw path as the only root. It defaults to
    `default_canonicalize`, resolved at call time.
    """
    raw = str(install_dir)
    out = [raw]
    try:
        real = (canonicalize if canonicalize is not None else default_canonicalize)(raw)
    except (OSError, ValueError, RuntimeError):
        return out
    if real and normalize_path(real) != normalize_path(raw):
        out.append(str(real))
    return out


EXE_SCAN_LIMIT = 20000

_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_reparse_directory(path: str) -> bool:
    """True for a symlink/junction/reparse directory we must not silently skip.

    ``os.walk(followlinks=False)`` does not descend into these, so an exe that
    is only reachable through one would be invisible. Unclassifiable entries
    also count as reparse: the scan must fail closed rather than under-report.
    """
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool((getattr(st, "st_file_attributes", 0) or 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def exe_names_under(install_dir: str | Any, limit: int = EXE_SCAN_LIMIT) -> set[str] | None:
    """Lower-case names of every ``.exe`` below ``install_dir`` (read-only walk).

    None when the walk fails, exceeds ``limit`` entries, or meets a directory
    reparse point (symlink/junction) that ``os.walk`` would skip. Callers then
    treat every unreadable process as a suspect, so a skipped alias can never
    become a false NOT_RUNNING.
    """
    names: set[str] = set()
    seen = 0
    errors: list[OSError] = []
    for dirpath, dirs, files in os.walk(str(install_dir), onerror=errors.append, followlinks=False):
        for d in dirs:
            if _is_reparse_directory(os.path.join(dirpath, d)):
                return None
        seen += len(files)
        if seen > limit:
            return None
        names.update(f.lower() for f in files if f.lower().endswith(".exe"))
    if errors:
        return None
    return names


def game_running(snapshot: ProcessSnapshot, install_dir: str | Any, *,
                 canonicalize: Canonicalizer | None = None) -> RunEvidence:
    """Evidence that something runs from a game's install folder.

    Any process (whatever its name) whose image is inside the folder is a
    match. A process with an unreadable path is a suspect when its name equals
    an ``.exe`` present in the folder; if the folder cannot be fully scanned
    (errors, too many files, or a skipped junction), every unreadable process
    is a suspect.
    """
    return assess_running(snapshot, install_roots(install_dir, canonicalize),
                          suspect_names=exe_names_under(install_dir),
                          canonicalize=canonicalize)


STEAM_CLIENT_NAMES = ("steam.exe", "steamwebhelper.exe")


def steam_client_running(snapshot: ProcessSnapshot, steam_root: str | Any, *,
                         canonicalize: Canonicalizer | None = None) -> RunEvidence:
    """Steam client evidence: steam.exe / steamwebhelper.exe under the Steam root.

    A same-named process we cannot read makes this UNKNOWN, never NOT_RUNNING.
    Path aliases are reconciled; an unresolvable same-volume alias is UNKNOWN.
    """
    return assess_running(snapshot, [steam_root], names=STEAM_CLIENT_NAMES,
                          canonicalize=canonicalize)
