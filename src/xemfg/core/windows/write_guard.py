"""Read-only Windows write preflight: "may xemfg write these paths?" without writing anything.

Every answer is a list of `Block` records; an empty list means "no objection found *now*". The
guard fails closed: evidence that is missing, uncertain or unreadable is a block, never a pass.

What it checks, per target (all lexical checks first, then the file system):

- the path is a plain local drive path inside the game root: no ``..``, no UNC / device paths,
  no alternate data streams, reserved device names or trailing dots/spaces (``invalid-path``,
  ``outside-root``);
- it is not in a protected location (Windows directory, ``WindowsApps``, recycle bin, ...) and the
  root is not a drive root (``protected-location``);
- no component from the drive root down to the target is a reparse point (symlink, junction,
  cloud placeholder, mount point), so an *ancestor* cannot redirect the write either, and the
  final path the OS reports matches the lexical path (``reparse-point``);
- the file is not read-only or marked SYSTEM (``read-only``, ``protected-location``). Attributes
  are never cleared;
- the file is not open elsewhere (``in-use``): probed by opening it with write+delete access and
  full sharing, then closing at once. Nothing is written, truncated, renamed or deleted. For a
  target that does not exist yet, the nearest existing directory is opened with add-file access;
- the target is accessible to the current user (``no-write-access``). No privilege escalation, no
  ACL change, no attempt to take ownership;
- game process evidence is a definite ``not_running`` (``game-running``) and, when a launcher is
  involved, its state is definitely stable (``launcher-updating``).

Win32 is reached only through `FileApi`, so this module imports on Linux and tests use fakes.

Limits: this is a *snapshot*. The file system, the game and the launcher can change between the
preflight and the later write (TOCTOU); callers must re-check close to the write and still handle
write errors. Existing multiply linked files are rejected; links created after the check remain
a TOCTOU risk. 8.3 short names (rejected by the final-path comparison, conservatively),
``subst``/mapped drives (same) and file-system filters (antivirus, OneDrive) are not modelled.
"""
from __future__ import annotations

import ctypes
import ntpath
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

DWORD = ctypes.c_uint32
HANDLE = ctypes.c_void_p
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

DELETE = 0x00010000
FILE_WRITE_DATA = 0x2  # FILE_ADD_FILE on a directory
FILE_ADD_SUBDIRECTORY = 0x4
FILE_READ_ATTRIBUTES = 0x80
FILE_SHARE_ALL = 0x7  # read | write | delete: the probe never blocks anyone else
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_ACCESS_DENIED = 5
ERROR_WRITE_PROTECT = 19
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33
ERROR_INSUFFICIENT_BUFFER = 122
_MISSING = (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND)
_IN_USE = (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION)

FILE_PROBE_ACCESS = FILE_WRITE_DATA | DELETE | FILE_READ_ATTRIBUTES
DIR_PROBE_ACCESS = FILE_WRITE_DATA | FILE_ADD_SUBDIRECTORY | FILE_READ_ATTRIBUTES

# Reasons match `host.WriteBlockReason` where one exists; the last three are extra and map to
# the closest host reason in `HOST_REASON`.
REASONS = ("game-running", "in-use", "read-only", "reparse-point", "protected-location", "no-write-access",
           "launcher-updating", "invalid-path", "outside-root", "unverifiable")
HOST_REASON = {"invalid-path": "protected-location", "outside-root": "protected-location",
               "unverifiable": "no-write-access"}


@dataclass(frozen=True)
class Block:
    path: Path
    reason: str
    detail: str

    @property
    def host_reason(self) -> str:
        return HOST_REASON.get(self.reason, self.reason)


@dataclass
class GuardReport:
    blocks: list[Block] = field(default_factory=list)
    checked: list[Path] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocks


class LauncherState(str, Enum):
    NOT_APPLICABLE = "not_applicable"  # standalone game / custom folder: nothing to wait for
    STABLE = "stable"
    UPDATING = "updating"
    UNKNOWN = "unknown"


# --- path parsing --------------------------------------------------------------------------

class PathRejected(ValueError):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                       *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
                       "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"})
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_DRIVE = re.compile(r"^[A-Za-z]:\\")


@dataclass(frozen=True)
class ParsedPath:
    drive: str  # "C:"
    parts: tuple[str, ...]  # original case, no empty parts

    def text(self, n: int | None = None) -> str:
        p = self.parts if n is None else self.parts[:n]
        return self.drive + "\\" + "\\".join(p)

    def key(self) -> tuple[str, ...]:
        return (self.drive.lower(),) + tuple(ntpath.normcase(x) for x in self.parts)

    def within(self, other: "ParsedPath") -> bool:
        """True if self is `other` or below it (component-wise, case-insensitive)."""
        a, b = self.key(), other.key()
        return len(a) >= len(b) and a[:len(b)] == b


def parse_local_path(p: str | os.PathLike[str]) -> ParsedPath:
    """A validated local absolute path, or `PathRejected`. Never touches the disk."""
    try:
        s = os.fspath(p)
    except TypeError:
        raise PathRejected("invalid-path", "path is not a string") from None
    if not isinstance(s, str) or not s.strip():
        raise PathRejected("invalid-path", "empty path")
    if "\x00" in s:
        raise PathRejected("invalid-path", "path contains NUL")
    s = s.replace("/", "\\")
    low = s.lower()
    if low.startswith("\\\\?\\unc\\") or (s.startswith("\\\\") and not s.startswith(("\\\\?\\", "\\\\.\\"))):
        raise PathRejected("invalid-path", "network (UNC) paths are not allowed")
    if s.startswith("\\\\.\\"):
        raise PathRejected("invalid-path", "device namespace paths are not allowed")
    if s.startswith("\\\\?\\"):
        s = s[4:]
    if not _DRIVE.match(s):
        raise PathRejected("invalid-path", "path must be absolute with a drive letter")
    drive, rest = s[:2], s[3:]
    parts: list[str] = []
    for comp in rest.split("\\"):
        if comp == "":
            continue  # tolerate a doubled or trailing separator
        if comp in (".", ".."):
            raise PathRejected("invalid-path", f"path traversal component {comp!r}")
        if _BAD_CHARS.search(comp):
            if ":" in comp:
                raise PathRejected("invalid-path", f"alternate data stream or drive syntax in {comp!r}")
            raise PathRejected("invalid-path", f"illegal character in {comp!r}")
        if comp.endswith((".", " ")):
            raise PathRejected("invalid-path", f"trailing dot or space in {comp!r}")
        if comp.split(".")[0].rstrip(" ").upper() in _RESERVED:
            raise PathRejected("invalid-path", f"reserved device name {comp!r}")
        parts.append(comp)
    return ParsedPath(drive, tuple(parts))


def default_protected(env: Mapping[str, str] | None = None) -> list[str]:
    """Locations xemfg never writes into, from the environment (injectable) with literal fallbacks."""
    e = {k.lower(): v for k, v in (os.environ if env is None else env).items()}
    drive = e.get("systemdrive", "C:")
    out = [e.get("systemroot") or e.get("windir") or drive + "\\Windows",
           drive + "\\System Volume Information", drive + "\\$Recycle.Bin", drive + "\\Recovery"]
    pf = [e.get("programfiles"), e.get("programw6432"), e.get("programfiles(x86)")]
    pf = [x for x in pf if x] or [drive + "\\Program Files", drive + "\\Program Files (x86)"]
    out += [ntpath.join(x, "WindowsApps") for x in pf]
    return out


# --- Win32 file access ---------------------------------------------------------------------

class FileApi(Protocol):
    """The only way this module touches the file system. All calls are read-only."""

    def attributes(self, path: str) -> tuple[int | None, int]:
        """(attributes of the entry itself without following links, error). attributes None on failure."""

    def probe_open(self, path: str, access: int, *, directory: bool) -> int:
        """Open with full sharing and close at once. 0 on success, else the Win32 error."""

    def link_count(self, path: str) -> int | None:
        """Number of hard links, or None when unavailable."""

    def final_path(self, path: str) -> tuple[str | None, int]:
        """(path the OS resolves to, error)."""


def _extended(path: str) -> str:
    return path if path.startswith("\\\\?\\") else "\\\\?\\" + path


class Win32FileApi:
    """`FileApi` over kernel32. Binds lazily; ``kernel32`` and ``get_last_error`` are injectable."""

    def __init__(self, kernel32: Any = None, get_last_error: Callable[[], int] | None = None):
        self._k32 = kernel32
        self._bound = False
        self._last_error = get_last_error or getattr(ctypes, "get_last_error", lambda: -1)

    def _kernel32(self) -> Any:
        if self._k32 is None:
            windll = getattr(ctypes, "WinDLL", None)
            if windll is None:
                return None
            self._k32 = windll("kernel32", use_last_error=True)
        if not self._bound:
            sigs = {"CreateFileW": ([ctypes.c_wchar_p, DWORD, DWORD, ctypes.c_void_p, DWORD, DWORD, HANDLE], HANDLE),
                    "GetFileAttributesW": ([ctypes.c_wchar_p], DWORD),
                    "GetFinalPathNameByHandleW": ([HANDLE, ctypes.c_wchar_p, DWORD, DWORD], DWORD),
                    "CloseHandle": ([HANDLE], ctypes.c_int32)}
            for name, (args, res) in sigs.items():
                fn = getattr(self._k32, name)
                fn.argtypes, fn.restype = args, res
            self._bound = True
        return self._k32

    def attributes(self, path: str) -> tuple[int | None, int]:
        k32 = self._kernel32()
        if k32 is None:
            return None, -1
        a = k32.GetFileAttributesW(_extended(path))
        if a == INVALID_FILE_ATTRIBUTES:
            return None, self._last_error()
        return int(a), 0

    def _open(self, k32: Any, path: str, access: int, flags: int) -> Any:
        return k32.CreateFileW(_extended(path), access, FILE_SHARE_ALL, None, OPEN_EXISTING, flags, None)

    def probe_open(self, path: str, access: int, *, directory: bool) -> int:
        k32 = self._kernel32()
        if k32 is None:
            return -1
        flags = FILE_FLAG_OPEN_REPARSE_POINT | (FILE_FLAG_BACKUP_SEMANTICS if directory else 0)
        h = self._open(k32, path, access, flags)
        if h is None or h == INVALID_HANDLE_VALUE:
            return self._last_error() or -1
        k32.CloseHandle(h)
        return 0

    def link_count(self, path: str) -> int | None:
        # Python's Windows stat obtains st_nlink from file handle information.
        # Do not follow a final symlink; ancestor checks are separate snapshots.
        try:
            return os.stat(_extended(path), follow_symlinks=False).st_nlink
        except (OSError, AttributeError):
            return None

    def final_path(self, path: str) -> tuple[str | None, int]:
        k32 = self._kernel32()
        if k32 is None:
            return None, -1
        h = self._open(k32, path, FILE_READ_ATTRIBUTES, FILE_FLAG_BACKUP_SEMANTICS)
        if h is None or h == INVALID_HANDLE_VALUE:
            return None, self._last_error() or -1
        try:
            size = 1024
            while size <= 65536:
                buf = ctypes.create_unicode_buffer(size)
                n = k32.GetFinalPathNameByHandleW(h, buf, size, 0)
                if n == 0:
                    return None, self._last_error() or -1
                if n < size:
                    return buf.value, 0
                size = n + 1
            return None, ERROR_INSUFFICIENT_BUFFER
        finally:
            k32.CloseHandle(h)


# --- guard ---------------------------------------------------------------------------------

def _strip_ext_prefix(p: str) -> str:
    if p.lower().startswith("\\\\?\\unc\\"):
        return "\\\\" + p[8:]
    return p[4:] if p.startswith("\\\\?\\") else p


class WriteGuard:
    def __init__(self, api: FileApi | None = None, protected: Iterable[str] | None = None, *,
                 env: Mapping[str, str] | None = None, check_above_root: bool = True):
        self.api: FileApi = api if api is not None else Win32FileApi()
        self.check_above_root = check_above_root
        self.protected: list[ParsedPath] = []
        for p in (default_protected(env) if protected is None else protected):
            try:
                self.protected.append(parse_local_path(p))
            except PathRejected:
                continue  # an unusable protected entry must not disable the others

    # -- public ----------------------------------------------------------------------------

    def preflight(self, root: str | os.PathLike[str], targets: Sequence[str | os.PathLike[str]], *,
                  process_evidence: Any = None,
                  launcher_state: LauncherState | str = LauncherState.NOT_APPLICABLE) -> GuardReport:
        """Every reason `targets` (inside the game folder `root`) must not be written right now."""
        report = GuardReport()
        root_path = Path(os.fspath(root)) if isinstance(root, (str, os.PathLike)) else Path()
        for blk in (self.check_process(root_path, process_evidence), self.check_launcher(root_path, launcher_state)):
            if blk:
                report.blocks.append(blk)
        if report.blocks:
            return report  # do not even touch the files while the game or launcher is busy
        try:
            proot = parse_local_path(root)
        except PathRejected as e:
            report.blocks.append(Block(root_path, e.reason, f"install folder: {e.detail}"))
            return report
        if not proot.parts:
            report.blocks.append(Block(root_path, "protected-location", "install folder is a drive root"))
            return report
        pblock = self._protected(proot, root_path, "install folder")
        if pblock:
            report.blocks.append(pblock)
            return report
        if not targets:
            report.blocks.append(Block(root_path, "unverifiable", "no write targets were given"))
            return report
        for t in targets:
            tp = Path(os.fspath(t)) if isinstance(t, (str, os.PathLike)) else Path()
            report.checked.append(tp)
            report.blocks.extend(self._check_target(proot, t, tp))
        return report

    def as_host_preflight(self, root: str | os.PathLike[str], evidence: Callable[[], Any],
                          launcher: Callable[[], Any] | None = None) -> Callable[[list[Path]], list[Block]]:
        """A ``targets -> blocks`` callable (the `Host.write_preflight` shape) bound to one game.

        Evidence is fetched on every call, never cached.
        """
        def run(targets: list[Path]) -> list[Block]:
            try:
                ev = evidence()
            except Exception as e:  # noqa: BLE001 - uncertain evidence is a block
                ev = _Failed(str(e))
            try:
                ls = launcher() if launcher else LauncherState.NOT_APPLICABLE
            except Exception:  # noqa: BLE001
                ls = LauncherState.UNKNOWN
            return self.preflight(root, targets, process_evidence=ev, launcher_state=ls).blocks
        return run

    # -- process and launcher evidence -------------------------------------------------------

    @staticmethod
    def check_process(root: Path, evidence: Any) -> Block | None:
        if evidence is None:
            return Block(root, "game-running", "no process evidence: cannot tell whether the game is running")
        if callable(evidence):
            try:
                evidence = evidence()
            except Exception as e:  # noqa: BLE001
                return Block(root, "game-running", f"process check failed ({e}): cannot tell whether the game is running")
        if isinstance(evidence, _Failed):
            return Block(root, "game-running", f"process check failed ({evidence.error}): cannot tell whether the game is running")
        state = getattr(evidence, "state", evidence)
        state = str(getattr(state, "value", state)).lower()
        reason = str(getattr(evidence, "reason", "") or "")
        if state == "running":
            return Block(root, "game-running", reason or "the game is running")
        if state != "not_running":
            return Block(root, "game-running", f"cannot tell whether the game is running ({reason or state})")
        if getattr(evidence, "unresolved", None):
            return Block(root, "game-running", "a process with an unreadable path could be the game")
        return None

    @staticmethod
    def check_launcher(root: Path, state: LauncherState | str | None) -> Block | None:
        try:
            st = LauncherState(getattr(state, "value", state))
        except ValueError:
            return Block(root, "launcher-updating", f"unrecognized launcher state {state!r}")
        if st in (LauncherState.NOT_APPLICABLE, LauncherState.STABLE):
            return None
        if st is LauncherState.UPDATING:
            return Block(root, "launcher-updating", "the launcher is updating or verifying the game")
        return Block(root, "launcher-updating", "the launcher state is unknown")

    # -- per target --------------------------------------------------------------------------

    def _protected(self, parsed: ParsedPath, shown: Path, what: str) -> Block | None:
        if not parsed.parts:
            return Block(shown, "protected-location", f"{what} is a drive root")
        for prot in self.protected:
            if parsed.within(prot):
                return Block(shown, "protected-location", f"{what} is inside a protected location ({prot.text()})")
        return None

    def _check_target(self, root: ParsedPath, target: Any, shown: Path) -> list[Block]:
        try:
            t = parse_local_path(target)
        except PathRejected as e:
            return [Block(shown, e.reason, e.detail)]
        if not t.within(root):
            return [Block(shown, "outside-root", f"not inside the install folder {root.text()}")]
        p = self._protected(t, shown, "target")
        if p:
            return [p]
        return self._fs_checks(root, t, shown)

    def _blk(self, shown: Path, reason: str, detail: str) -> list[Block]:
        return [Block(shown, reason, detail)]

    def _fs_checks(self, root: ParsedPath, t: ParsedPath, shown: Path) -> list[Block]:
        api = self.api
        start = 1 if self.check_above_root else len(root.parts)
        existing = 0  # number of leading parts known to exist
        attrs_last: int | None = None
        for n in range(start, len(t.parts) + 1):
            prefix = t.text(n)
            attrs, err = api.attributes(prefix)
            if attrs is None:
                if err in _MISSING:
                    break
                return self._blk(shown, "no-write-access", f"cannot inspect {prefix} (error {err})")
            if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
                return self._blk(shown, "reparse-point", f"{prefix} is a reparse point (link, junction or placeholder)")
            if n < len(t.parts) and not attrs & FILE_ATTRIBUTE_DIRECTORY:
                return self._blk(shown, "invalid-path", f"{prefix} is a file, not a folder")
            existing, attrs_last = n, attrs
        if existing < len(root.parts):
            return self._blk(shown, "no-write-access", f"install folder {root.text()} does not exist")
        exists = existing == len(t.parts)
        anchor = t.text(existing)
        resolved, err = api.final_path(anchor)
        if resolved is None:
            return self._blk(shown, "no-write-access", f"cannot resolve {anchor} (error {err})")
        if ntpath.normcase(ntpath.normpath(_strip_ext_prefix(resolved))) != ntpath.normcase(anchor):
            return self._blk(shown, "reparse-point",
                             f"{anchor} resolves to {_strip_ext_prefix(resolved)} (link, short name or mapped drive)")
        is_dir = exists and bool((attrs_last or 0) & FILE_ATTRIBUTE_DIRECTORY)
        if exists and not is_dir:
            a = attrs_last or 0
            if a & FILE_ATTRIBUTE_READONLY:
                return self._blk(shown, "read-only", "the file is marked read-only (attribute is not cleared)")
            if a & FILE_ATTRIBUTE_SYSTEM:
                return self._blk(shown, "protected-location", "the file has the SYSTEM attribute")
            try:
                count = api.link_count(anchor)
            except Exception:  # missing/failed adapter evidence must fail closed
                count = None
            if type(count) is not int or count < 1:
                return self._blk(shown, "unverifiable", "cannot establish the file's hard link count")
            if count != 1:
                return self._blk(shown, "protected-location", "the file has multiple hard links")
            err = api.probe_open(anchor, FILE_PROBE_ACCESS, directory=False)
        else:
            access = DIR_PROBE_ACCESS if not exists and existing < len(t.parts) - 1 else FILE_WRITE_DATA | FILE_READ_ATTRIBUTES
            err = api.probe_open(anchor, access, directory=True)
        if err == 0:
            return []
        if err in _IN_USE:
            return self._blk(shown, "in-use", "the file is open in another program")
        if err == ERROR_WRITE_PROTECT:
            return self._blk(shown, "read-only", "the volume or file is write-protected")
        if err == ERROR_ACCESS_DENIED:
            return self._blk(shown, "no-write-access", "access denied (xemfg does not change permissions or elevate)")
        return self._blk(shown, "no-write-access", f"cannot be opened for writing (error {err})")


class _Failed:
    def __init__(self, error: str):
        self.error = error
