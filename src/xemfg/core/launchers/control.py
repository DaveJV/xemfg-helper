"""Injectable process, command and clock access for launcher control.

Nothing in this module runs a launcher command by itself; `LauncherSession` decides.
Tests replace `ProcessTable`, `CommandRunner` and `Clock` with fakes, so no test ever
inspects or signals the real Steam/Faugus session.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .faugus_writer import faugus_process_kind


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    uid: int
    start_time: int
    argv: tuple[str, ...]
    comm: str = ""
    session: int | None = None
    exe: str | None = None
    cwd: str | None = None
    flatpak: bool = False


class ProcessTable(Protocol):
    def list(self) -> list[ProcessInfo]: ...
    def current_uid(self) -> int: ...
    def session_id(self) -> int | None: ...


def _audit_session(pid: int | str) -> int | None:
    """The login/audit session shared by processes even after setsid (``/proc/<pid>/sessionid``)."""
    try:
        value = int(Path(f"/proc/{pid}/sessionid").read_text().strip())
    except (OSError, ValueError):
        return None
    if value in (-1, 0xFFFFFFFF):  # audit disabled/unset
        return None
    return value


def _flatpak_environment(p: Path) -> bool:
    try:
        raw = (p / "environ").read_bytes()
    except OSError:
        raw = b""
    for item in raw.split(b"\0"):
        if item == b"container=flatpak" or item.startswith((b"FLATPAK_ID=", b"FLATPAK_BWRAP=")):
            return True
    try:
        cgroup = (p / "cgroup").read_text(errors="ignore")
    except OSError:
        cgroup = ""
    return ".flatpak" in cgroup or "app-flatpak-" in cgroup


class LiveProcessTable:
    """Read-only /proc inspection. Never sends a signal."""

    def list(self) -> list[ProcessInfo]:
        out: list[ProcessInfo] = []
        proc = Path("/proc")
        if not proc.is_dir():  # pragma: no cover - non-Linux
            return out
        for p in proc.iterdir():
            if not p.name.isdigit():
                continue
            try:
                st = (p / "stat").read_text()
                rest = st.rsplit(")", 1)[1].split()
                start_time = int(rest[19])
                argv = tuple(a for a in (p / "cmdline").read_bytes().split(b"\0") if a)
                uid = (p / "status").read_text().split("Uid:")[1].split()[0]
                comm = rest[0] if rest else ""
                try:
                    exe = os.readlink(p / "exe")
                except OSError:
                    exe = None
                try:
                    cwd = os.readlink(p / "cwd")
                except OSError:
                    cwd = None
                decoded = tuple(a.decode(errors="ignore") for a in argv)
                out.append(ProcessInfo(int(p.name), int(uid), start_time, decoded, comm,
                                       _audit_session(p.name), exe=exe, cwd=cwd,
                                       flatpak=_flatpak_environment(p)))
            except (OSError, ValueError, IndexError):
                continue
        return out

    def current_uid(self) -> int:
        return os.getuid()

    def session_id(self) -> int | None:
        return _audit_session("self")


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""


class CommandRunner(Protocol):
    def run(self, argv: list[str], timeout: float | None = None) -> CommandResult: ...

    def spawn(self, argv: list[str]) -> CommandResult: ...


class LiveCommandRunner:
    """Run a fixed argument vector without a shell. No signals, no replay of other processes."""

    def run(self, argv: list[str], timeout: float | None = None) -> CommandResult:
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
            return CommandResult(tuple(argv), p.returncode, p.stdout, p.stderr)
        except FileNotFoundError:
            return CommandResult(tuple(argv), 127, "", f"{argv[0]} not found")
        except subprocess.TimeoutExpired:
            return CommandResult(tuple(argv), 124, "", "timed out")

    def spawn(self, argv: list[str]) -> CommandResult:
        """Start a long-lived launcher without waiting for it or ever signalling it.

        ``run`` waits for exit and kills the child at its timeout, which is wrong for a GUI
        launcher. This starts the exact argv detached and returns as soon as the spawn is
        accepted; the caller observes the process table instead of waiting on the child.
        """
        try:
            subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            return CommandResult(tuple(argv), 127, "", f"{argv[0]} not found")
        except OSError as e:
            return CommandResult(tuple(argv), 126, "", str(e))
        return CommandResult(tuple(argv), 0)

    def available(self, name: str) -> bool:
        return shutil.which(name) is not None


class Clock(Protocol):
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def basename(arg: str) -> str:
    return Path(arg).name


def steam_process_kind(proc: ProcessInfo) -> str | None:
    argv = proc.argv
    if not argv:  # a kernel thread or raced exit has no cmdline; never guess
        return None
    names = {basename(a) for a in argv[:2]}
    if names & {"steam", "steam.sh"}:
        return "steam"
    if names & {"steamwebhelper"}:
        return "webhelper"
    if "flatpak" in basename(argv[0]):
        joined = " ".join(argv)
        if "com.valvesoftware.Steam" in joined:
            return "steam"
    if "com.valvesoftware.Steam" in " ".join(argv):
        return "steam"
    return None


def faugus_process_kind_of(proc: ProcessInfo) -> str | None:
    return faugus_process_kind(list(proc.argv))


def looks_like_flatpak_path(path: Path | None) -> bool:
    if path is None:
        return False
    parts = path.parts
    return ".var" in parts and "app" in parts


def is_flatpak_process(proc: ProcessInfo) -> bool:
    """Flatpak can hide behind a host executable; trust the sandbox markers as well."""
    if proc.flatpak:
        return True
    if looks_like_flatpak_path(Path(proc.exe) if proc.exe else None):
        return True
    if looks_like_flatpak_path(Path(proc.cwd) if proc.cwd else None):
        return True
    argv = proc.argv
    if any(".var/app/" in a for a in argv):
        return True
    return bool(argv and basename(argv[0]) == "flatpak" and "run" in argv[1:2])


@dataclass
class LauncherInstance:
    """A live launcher process bound to one user/session."""

    launcher: str  # steam | faugus
    kind: str  # steam | tray | ui
    pid: int
    uid: int
    start_time: int
    flatpak: bool = False
    starts: list[ProcessInfo] = field(default_factory=list)


def current_user_processes(table: ProcessTable) -> list[ProcessInfo]:
    uid = table.current_uid()
    session = table.session_id()
    out = []
    for p in table.list():
        if p.uid != uid:
            continue
        if session is not None and p.session is not None and p.session != session:
            continue
        out.append(p)
    return out


def steam_instances(table: ProcessTable) -> list[LauncherInstance]:
    out = []
    for p in current_user_processes(table):
        kind = steam_process_kind(p)
        if kind in ("steam", "webhelper"):
            out.append(LauncherInstance("steam", kind, p.pid, p.uid, p.start_time,
                                        flatpak=is_flatpak_process(p), starts=[p]))
    return out


def faugus_instances(table: ProcessTable) -> list[LauncherInstance]:
    out = []
    for p in current_user_processes(table):
        kind = faugus_process_kind_of(p)
        if kind in ("tray", "ui"):
            out.append(LauncherInstance("faugus", kind, p.pid, p.uid, p.start_time,
                                        flatpak=is_flatpak_process(p), starts=[p]))
    return out


def foreign_launcher_processes(table: ProcessTable, launcher: str) -> list[ProcessInfo]:
    """Launcher processes of another user or login session that could reach the same config.

    Their presence makes an automatic config write unsafe even though no *current* instance
    would be closed, so callers refuse and ask for the manual exit-and-retry path.
    """
    uid = table.current_uid()
    session = table.session_id()
    out: list[ProcessInfo] = []
    for p in table.list():
        kind = steam_process_kind(p) if launcher == "steam" else faugus_process_kind_of(p)
        if launcher == "steam":
            relevant = kind in ("steam", "webhelper")
        else:
            relevant = kind in ("tray", "ui")
        if not relevant:
            continue
        if p.uid != uid:
            out.append(p)
        elif session is not None and p.session != session:
            out.append(p)
    return out


def faugus_runner_processes(table: ProcessTable) -> list[ProcessInfo]:
    return [p for p in current_user_processes(table) if faugus_process_kind_of(p) == "runner"]


def processes_under(table: ProcessTable, roots: list[Path]) -> list[ProcessInfo]:
    """Processes whose executable or working directory is inside one of `roots`."""
    wanted = [str(r.resolve()) for r in roots if r]
    out = []
    for p in current_user_processes(table):
        for value in (p.exe, p.cwd):
            if not value:
                continue
            try:
                real = str(Path(value).resolve())
            except OSError:
                continue
            if any(real == w or real.startswith(w + os.sep) for w in wanted):
                out.append(p)
                break
    return out


def steam_game_processes(table: ProcessTable) -> list[ProcessInfo]:
    """Any process running from a Steam library's steamapps/common folder."""
    out = []
    for p in current_user_processes(table):
        for value in (p.exe, p.cwd):
            if value and f"{os.sep}steamapps{os.sep}common{os.sep}" in value:
                out.append(p)
                break
    return out
