"""One launcher session per confirmed operation.

A `LaunchChange` pins the launcher, account or entry, the text the preview was built
from and the exact text to write. A `LauncherSession` closes only the launchers that
own those changes, re-reads the flushed config, writes through the normal `Plan`
journal and reopens each launcher at most once.

All process, command and time access is injectable. The session never signals a
process, replays another process's command line, starts a game or accepts a launcher
prompt. Tests replace every side effect.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..ops.common import OpError
from ..plan import FileSnapshot, StagedWrite
from ..state import now
from . import faugus_writer, steam_writer
from .control import (Clock, CommandRunner, LauncherInstance, LiveCommandRunner, LiveProcessTable,
                      ProcessTable, SystemClock, faugus_instances, faugus_runner_processes,
                      foreign_launcher_processes, is_flatpak_process, looks_like_flatpak_path,
                      processes_under, steam_game_processes, steam_instances)

STEAM_BIN = "/usr/bin/steam"
FAUGUS_BIN = "/usr/bin/faugus-launcher"
GDBUS = "gdbus"
TRAY_DEST = "io.github.Faugus.faugus-launcher.Tray"
TRAY_PATH = "/io/github/Faugus/faugus_launcher/Tray"
TRAY_IFACE = "io.github.Faugus.Tray"
APP_DEST = "io.github.Faugus.faugus-launcher"
APP_PATH = "/io/github/Faugus/faugus_launcher"

CLOSE_TIMEOUT = 30.0
POLL_SECONDS = 0.5
REOPEN_TIMEOUT = 10.0


class LauncherError(OpError):
    """The launcher cannot be closed safely; the message says what to do instead."""


class LauncherConsentRequired(LauncherError):
    pass


class LauncherTimeout(LauncherError):
    pass


class LauncherChanged(LauncherError):
    pass


@dataclass
class LaunchTarget:
    launcher: str  # steam | faugus
    config: Path
    variant: str = "native"  # native | flatpak
    appid: str | None = None
    gameid: str | None = None
    account: str = ""
    entry_path: str = ""
    entry_prefix: str = ""
    data_dir: Path | None = None
    title: str = ""
    game_roots: list[Path] = field(default_factory=list)

    @property
    def display(self) -> str:
        if self.launcher == "steam":
            who = f"account {self.account}" if self.account else "the current account"
            return f"Steam ({who})"
        entry = self.entry_path or self.gameid or "the Faugus entry"
        return f"Faugus Launcher ({entry})"


@dataclass
class LaunchChange:
    target: LaunchTarget
    label: str
    observed: str
    proposed: str
    apply_fn: Callable[[str], str]
    watch_dll: str = ""
    watch_dlls: tuple[str, ...] = ()
    watch_env: tuple[str, ...] = ()
    on_written: Callable[[str], None] | None = None

    def signature(self, text: str) -> tuple:
        from .. import launchopts as lo

        names: list[str] = []
        for name in (*self.watch_dlls, self.watch_dll):
            if name and name.lower() not in {n.lower() for n in names}:
                names.append(name)
        modes = tuple((name, lo.override_mode(text, name)) for name in names)
        env = tuple((k, lo.env_value(text, k)) for k in self.watch_env)
        return (modes, env)



@dataclass
class _Prepared:
    change: LaunchChange
    write: StagedWrite | None
    written: str
    current: str


@dataclass
class _Closed:
    launcher: str
    reopen_argv: list[str]


class LauncherSession:
    def __init__(self, ctx, changes: list[LaunchChange], *, processes: ProcessTable | None = None,
                 commands: CommandRunner | None = None, clock: Clock | None = None,
                 timeout: float = CLOSE_TIMEOUT):
        self.ctx = ctx
        self.changes = list(changes)
        self.processes = processes or getattr(ctx, "processes", None) or LiveProcessTable()
        self.commands = commands or getattr(ctx, "commands", None) or LiveCommandRunner()
        self.clock = clock or getattr(ctx, "clock", None) or SystemClock()
        self.timeout = timeout
        self.approved = False
        self.hold_open = False
        self.auto_finish = True  # clean repair defers reopening until its rollback outcome is known
        self._closed: dict[str, _Closed] = {}
        self._prepared: list[_Prepared] = []
        self._finished = False
        self._checked_instances = False
        self._was_running = False
        # Identities shown to the user at consent; a launcher that changed since then is
        # never closed on that consent.
        self._candidate: dict[str, tuple[tuple[int, int, int], ...]] = {}
        self._bound: dict[str, tuple[tuple[int, int, int], ...]] = {}

    # ---------------------------------------------------------------- preview
    def targets(self) -> list[LaunchTarget]:
        seen = {}
        for c in self.changes:
            seen[(c.target.launcher, str(c.target.config))] = c.target
        return list(seen.values())

    def _instances(self, launcher: str) -> list[LauncherInstance]:
        return steam_instances(self.processes) if launcher == "steam" else faugus_instances(self.processes)

    @staticmethod
    def _identities(instances: list[LauncherInstance]) -> tuple[tuple[int, int, int], ...]:
        return tuple(sorted((i.pid, i.uid, i.start_time) for i in instances))

    def _snapshot(self) -> dict[str, tuple[tuple[int, int, int], ...]]:
        return {t.launcher: self._identities(self._instances(t.launcher)) for t in self.targets()}

    def needs_close(self) -> bool:
        if not self._checked_instances:
            self._candidate = self._snapshot()
            self._was_running = any(self._candidate.values())
            self._checked_instances = True
        return self._was_running

    def restrict_to_rebuilt_changes(self, changes: list[LaunchChange]) -> None:
        """Keep only approved surviving changes without refreshing consent identities."""
        if self.approved or self._closed or self._prepared or self._finished:
            raise LauncherChanged("cannot change launcher targets after execution begins")
        def key(c):
            t = c.target
            return (t.launcher, t.config, t.variant, t.appid, t.gameid, t.account,
                    t.entry_path, t.entry_prefix, c.observed, c.proposed)
        original = [key(c) for c in self.changes]
        for change in changes:
            if key(change) not in original:
                raise LauncherChanged("rebuilt launcher change was not in the approved preview")
            original.remove(key(change))
        self.changes = list(changes)
        launchers = {c.target.launcher for c in changes}
        self._candidate = {name: ids for name, ids in self._candidate.items() if name in launchers}
        self._was_running = any(self._candidate.values())

    def late_consent_snapshot(self) -> dict[str, tuple[tuple[int, int, int], ...]]:
        """Capture newly appearing launcher identities before asking for consent."""
        if not self._checked_instances:
            return {}
        return {launcher: identities for launcher, identities in self._snapshot().items()
                if identities and not self._candidate.get(launcher)}

    def bind_late_consent(self, snapshot: dict[str, tuple[tuple[int, int, int], ...]]) -> None:
        """Bind only the identities captured before the fresh confirmation."""
        for launcher, identities in snapshot.items():
            if self._candidate.get(launcher) or self._identities(self._instances(launcher)) != identities:
                raise LauncherChanged(
                    f"{launcher} changed after you approved closing it; nothing was written. "
                    "Run the operation again so you can approve the current instance.")
        self._candidate.update(snapshot)
        self._bound.update(snapshot)
        self.approved = True

    def consent_text(self) -> str:
        targets = self.targets()
        if not targets:
            return ""
        names = ", ".join(t.display for t in targets)
        return (f"{names} is running. xemfg can close it gracefully, wait for it to exit, "
                "apply the launch option changes shown above, then reopen it once. "
                "Close and reopen the launcher?")

    def add_changes(self, changes: list[LaunchChange]) -> None:
        self.changes.extend(changes)
        self._checked_instances = False

    def approve(self) -> None:
        """Remember the exact instances the consent covered; never re-bind later."""
        if not self._checked_instances:
            self._candidate = self._snapshot()
            self._was_running = any(self._candidate.values())
            self._checked_instances = True
        if not self._bound:
            self._bound = dict(self._candidate)
        self.approved = True

    # ---------------------------------------------------------------- close
    def _foreign(self, launcher: str) -> None:
        foreign = foreign_launcher_processes(self.processes, launcher)
        if foreign:
            first = foreign[0]
            raise LauncherError(
                f"another {launcher} process (pid {first.pid}, user {first.uid}) could write the same "
                "configuration. xemfg will not change it from here. Exit that launcher yourself, "
                "then retry the same operation.")

    def _require_bound_instances(self, launcher: str) -> list[LauncherInstance]:
        """The live instances must be exactly the ones the consent named.

        An empty live set is fine after this session closed the launcher itself; a new or
        replacement instance is not, because this consent never covered it.
        """
        current = self._instances(launcher)
        if self._identities(current) == self._bound.get(launcher, ()):
            return current
        if not current and (not self._bound.get(launcher) or launcher in self._closed):
            return current
        raise LauncherChanged(
            f"{launcher} changed after you approved closing it; nothing was written. "
            "Run the operation again so you can approve the current instance.")

    def verify_preview(self, changes: list[LaunchChange] | None = None) -> None:
        """Re-read the previewed text before any launcher is closed for this operation."""
        for change in (changes if changes is not None else self.changes):
            t = change.target
            self._foreign(t.launcher)
            self._entry_valid(change)
            try:
                current = (faugus_writer.read_launch_args(t.config, t.gameid or "") or ""
                           if t.launcher == "faugus"
                           else steam_writer.read_launch_options(t.config, t.appid or ""))
            except (OSError, ValueError) as e:
                raise LauncherChanged(f"cannot re-read {t.display} before closing it: {e}") from None
            if change.signature(current) != change.signature(change.observed):
                raise LauncherChanged(
                    f"{t.display} launch options changed while it was open. Nothing was closed; "
                    "run the operation again to preview the new result.")

    def verify_ready(self) -> None:
        """Recheck closure, ownership and known running games immediately before mutation."""
        for target in self.targets():
            self._foreign(target.launcher)
            if self._instances(target.launcher):
                raise LauncherChanged(
                    f"{target.display} is running; nothing was written. Run the operation again "
                    "so you can approve closing it.")
            reason = self._game_running(target)
            if reason:
                raise LauncherError(f"{reason}. Close the game, then retry; xemfg will not terminate it.")

    def _wait_until_closed(self, launcher: str) -> None:
        deadline = self.clock.monotonic() + self.timeout
        while self.clock.monotonic() < deadline:
            if not self._instances(launcher):
                return
            self.clock.sleep(POLL_SECONDS)
        if self._instances(launcher):
            raise LauncherTimeout(
                f"{launcher} did not finish closing within {int(self.timeout)} seconds. "
                "Check the launcher, then retry the operation.")

    def _game_running(self, target: LaunchTarget) -> str | None:
        procs = self.processes.list()
        if target.launcher == "faugus":
            runners = faugus_runner_processes(self.processes)
            if runners:
                return "a Faugus game runner is active"
            path = _running_games_path(target.data_dir)
            if path and path.exists():
                try:
                    running = json.loads(path.read_text())
                except (OSError, json.JSONDecodeError):
                    running = None
                if isinstance(running, dict) and running:
                    if target.gameid and target.gameid in running:
                        return f"the '{target.gameid}' game is marked running"
                    return "Faugus reports a running game"
            roots = [p for p in [*target.game_roots, Path(target.entry_prefix) if target.entry_prefix else None]
                     if p]
            under = processes_under(self.processes, roots)
            if under:
                return "a game process is running from this Faugus prefix"
        else:
            if steam_game_processes(self.processes):
                return "a Steam game process is running"
            roots = [p for p in target.game_roots if p]
            if processes_under(self.processes, roots):
                return "this game is running"
        return None

    def _bus_owner(self, name: str, expected: list[LauncherInstance], label: str) -> str:
        result = self.commands.run([
            GDBUS, "call", "--session", "--dest", "org.freedesktop.DBus",
            "--object-path", "/org/freedesktop/DBus",
            "--method", "org.freedesktop.DBus.GetNameOwner", name], timeout=self.timeout)
        match = re.search(r":[0-9]+\.[0-9]+", result.stdout or "")
        if result.returncode != 0 or match is None:
            raise LauncherError(
                f"cannot verify the unique D-Bus owner of the {label}; xemfg will not guess. "
                "Exit Faugus Launcher yourself, then retry.")
        unique = match.group(0)
        pid_result = self.commands.run([
            GDBUS, "call", "--session", "--dest", "org.freedesktop.DBus",
            "--object-path", "/org/freedesktop/DBus",
            "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID", unique], timeout=self.timeout)
        pid_match = re.search(r"\b(\d+)\b", pid_result.stdout or "")
        if pid_result.returncode != 0 or pid_match is None:
            raise LauncherError(
                f"cannot verify which process owns the {label} bus name; xemfg will not guess. "
                "Exit Faugus Launcher yourself, then retry.")
        owner_pid = int(pid_match.group(1))
        if owner_pid not in {i.pid for i in expected}:
            raise LauncherError(
                f"the {label} bus name is owned by pid {owner_pid}, not the verified current-user "
                "process. Exit Faugus Launcher yourself, then retry.")
        return unique

    def _require_interface(self, unique: str, path: str, interface: str, method: str) -> None:
        result = self.commands.run([
            GDBUS, "introspect", "--session", "--dest", unique, "--object-path", path],
            timeout=self.timeout)
        if result.returncode != 0 or interface not in (result.stdout or "") \
                or method not in (result.stdout or ""):
            raise LauncherError(
                f"this Faugus build does not expose the verified {interface}.{method} control; "
                "xemfg will not send an unverified quit. Exit Faugus Launcher yourself, then retry.")

    def _no_game(self, launcher: str) -> None:
        reasons = [self._game_running(c.target) for c in self.changes if c.target.launcher == launcher]
        reason = next((r for r in reasons if r), None)
        if reason:
            where = "from Steam" if launcher == "steam" else "in Faugus"
            raise LauncherError(f"{reason}. Close the game {where}, then retry; "
                                "xemfg will not terminate it.")

    def _pre_dispatch(self, launcher: str) -> None:
        """The last gate before a graceful quit: the bound instance only, and no active game."""
        self._foreign(launcher)
        self._require_bound_instances(launcher)
        self._no_game(launcher)

    def _close_steam(self) -> None:
        instances = self._require_bound_instances("steam")
        if any(i.flatpak for i in instances):
            raise LauncherError(
                "Steam is running from Flatpak; xemfg does not assume the native shutdown command "
                "controls that instance. Exit Steam from its menu, then run the operation again.")
        if not any(i.kind == "steam" for i in instances):
            raise LauncherError(
                "only Steam helper processes were found; xemfg cannot verify the main Steam session. "
                "Exit Steam from its menu, then retry.")
        if not getattr(self.commands, "available", lambda _: Path(STEAM_BIN).is_file())(STEAM_BIN):
            raise LauncherError(f"{STEAM_BIN} is not available; exit Steam from its menu, then retry.")
        self._pre_dispatch("steam")
        result = self.commands.run([STEAM_BIN, "-shutdown"], timeout=self.timeout)
        if result.returncode == 127:
            raise LauncherError(f"could not run {STEAM_BIN}: {result.stderr or 'not found'}. "
                                "Exit Steam from its menu, then retry.")
        self._wait_until_closed("steam")

    def _close_faugus(self) -> None:
        instances = self._require_bound_instances("faugus")
        if any(i.flatpak for i in instances):
            raise LauncherError(
                "Faugus Launcher is running from Flatpak; xemfg has no verified graceful control for "
                "that instance. Exit it from its menu, then run the operation again.")
        if not getattr(self.commands, "available", lambda _: Path(GDBUS).is_file())(GDBUS):
            raise LauncherError("gdbus is not available, so xemfg cannot close Faugus gracefully. "
                                "Exit Faugus Launcher, then retry.")
        trays = [i for i in instances if i.kind == "tray"]
        uis = [i for i in instances if i.kind == "ui"]
        if trays:
            unique = self._bus_owner(TRAY_DEST, trays, "Faugus tray")
            self._require_interface(unique, TRAY_PATH, TRAY_IFACE, "Quit")
            # After every D-Bus probe, re-verify ownership and that the instance is still the
            # one the user approved, and that no game started meanwhile.
            unique = self._bus_owner(TRAY_DEST, self._require_bound_instances("faugus"), "Faugus tray")
            self._pre_dispatch("faugus")
            result = self.commands.run([
                GDBUS, "call", "--session", "--dest", unique, "--object-path", TRAY_PATH,
                "--method", f"{TRAY_IFACE}.Quit"], timeout=self.timeout)
        elif uis:
            unique = self._bus_owner(APP_DEST, uis, "Faugus UI")
            self._require_interface(unique, APP_PATH, "org.gtk.Actions", "Activate")
            described = self.commands.run([
                GDBUS, "call", "--session", "--dest", unique, "--object-path", APP_PATH,
                "--method", "org.gtk.Actions.Describe", "quit"], timeout=self.timeout)
            if described.returncode != 0:
                raise LauncherError(
                    "this Faugus build does not expose its quit action; xemfg will not send an "
                    "unverified quit. Exit Faugus Launcher yourself, then retry.")
            unique = self._bus_owner(APP_DEST, self._require_bound_instances("faugus"), "Faugus UI")
            self._pre_dispatch("faugus")
            result = self.commands.run([
                GDBUS, "call", "--session", "--dest", unique, "--object-path", APP_PATH,
                "--method", "org.gtk.Actions.Activate", "quit", "[]", "{}"], timeout=self.timeout)
        else:  # pragma: no cover - caller only calls this with an instance
            return
        if result.returncode not in (0,):
            raise LauncherError(
                f"Faugus did not accept the graceful close request ({result.stderr.strip() or result.returncode}). "
                "Exit Faugus Launcher, then retry the same operation.")
        self._wait_until_closed("faugus")
        self._closed["faugus"] = _Closed(
            "faugus", [FAUGUS_BIN] + (["--hide"] if trays and not uis else []))

    def _close_launcher(self, launcher: str) -> None:
        if launcher == "steam":
            self._close_steam()
            if "steam" not in self._closed:
                self._closed["steam"] = _Closed("steam", [STEAM_BIN])
        else:
            self._close_faugus()

    def _ensure_closed(self) -> None:
        for target in self.targets():
            launcher = target.launcher
            self._foreign(launcher)
            if not self.approved:
                if self._instances(launcher):
                    raise LauncherConsentRequired(self.consent_text())
                continue
            if not self._require_bound_instances(launcher):
                continue
            if target.variant != "native":
                raise LauncherError(
                    f"{target.display} is running and xemfg has no verified graceful close for this "
                    "installation. Exit it yourself, then retry the same operation.")
            self._close_launcher(launcher)

    def close(self) -> None:
        """Close every launcher named by the approved changes, without writing anything yet."""
        self._ensure_closed()

    # ---------------------------------------------------------------- write
    def _entry_valid(self, change: LaunchChange, text: str | None = None) -> None:
        t = change.target
        if t.launcher != "faugus":
            return
        try:
            entry = (faugus_writer.parse_entry_identity(text, t.gameid or "") if text is not None
                     else faugus_writer.entry_identity(t.config, t.gameid or ""))
        except (OSError, ValueError, faugus_writer.FaugusWriteError) as e:
            raise LauncherChanged(f"cannot identify the Faugus entry '{t.gameid}' unambiguously: {e}; "
                                  "refresh the preview and retry") from None
        if entry is None:
            raise LauncherChanged(f"the Faugus entry '{t.gameid}' disappeared; refresh the preview and retry")
        if t.entry_path and entry.get("path") != t.entry_path:
            raise LauncherChanged(f"the Faugus entry '{t.gameid}' now points somewhere else; "
                                  "refresh the preview and retry")
        if t.entry_prefix and entry.get("prefix") != t.entry_prefix:
            raise LauncherChanged(f"the Faugus entry '{t.gameid}' now uses a different prefix; "
                                  "refresh the preview and retry")

    @staticmethod
    def _launch_text(target: LaunchTarget, text: str) -> str:
        """The pinned launch field, read from the same config bytes the edit will use."""
        if target.launcher == "faugus":
            return faugus_writer.parse_launch_args(text, target.gameid or "") or ""
        return steam_writer.parse_launch_options(text, target.appid or "")

    def _backup_path(self, config: Path) -> Path:
        backups = self.ctx.paths.backups_dir
        stamp = now().replace(":", "").replace("-", "")
        candidate = backups / f"{config.name}.{stamp}"
        n = 1
        while candidate.exists():
            candidate = backups / f"{config.name}.{stamp}.{n}"
            n += 1
        return candidate

    def _stage_change(self, change: LaunchChange) -> _Prepared:
        t = change.target
        self._foreign(t.launcher)
        if self._instances(t.launcher):
            raise LauncherChanged(f"{t.display} opened again before the launch options were written; "
                                  "run the operation again so you can approve closing it.")
        reason = self._game_running(t)
        if reason:
            raise LauncherError(f"{reason}. Close the game, then retry; xemfg will not terminate it.")
        self._entry_valid(change)
        try:
            raw = t.config.read_bytes()
        except OSError as e:
            raise LauncherChanged(f"cannot read {t.config}: {e}") from None
        text = raw.decode("utf-8", errors="surrogateescape")
        self._entry_valid(change, text)
        current = self._launch_text(t, text)
        if change.signature(current) != change.signature(change.observed):
            raise LauncherChanged(
                f"{t.display} launch options changed while it was open. Nothing was written; "
                "run the operation again to preview the new result.")
        try:
            written = change.apply_fn(current)
        except Exception as e:
            raise LauncherChanged(f"cannot update {t.display} launch options: {e}") from None
        if change.signature(written) != change.signature(change.proposed):
            raise LauncherChanged(
                f"{t.display} launch options no longer match the approved change. Nothing was written; "
                "run the operation again to preview it.")
        if t.launcher == "faugus":
            new_text = faugus_writer.edit_launch_args(text, t.gameid or "", written)
        else:
            new_text = steam_writer.edit_launch_options(text, t.appid or "", written)
        data = new_text.encode("utf-8", errors="surrogateescape")
        if data == raw:
            return _Prepared(change, None, written, current)
        backup = self._backup_path(t.config)
        write = StagedWrite(t.config, data, backup, raw, note="launch options")

        def guard(w=write, target=t):
            # A foreign session can also flush the same config; never restore underneath it.
            self._foreign(target.launcher)
            if self._instances(target.launcher):
                raise LauncherChanged(
                    f"{target.display} opened again before rollback; xemfg did not restore an older "
                    "launch configuration over the live one.")
            try:
                current = target.config.read_bytes()
            except OSError as e:
                raise LauncherChanged(f"cannot re-read {target.config} before rollback: {e}") from None
            if current == w.backup_data:
                return False  # the original bytes are already back; nothing to restore
            if current != w.data:
                raise LauncherChanged(
                    f"{target.display} configuration changed again before rollback; xemfg did not "
                    "overwrite the newer content.")
            return True

        write.before_undo = guard
        return _Prepared(change, write, written, current)

    def prepare(self, changes: list[LaunchChange] | None = None) -> list[StagedWrite]:
        """Close what must be closed, re-read the config and stage the launch writes."""
        todo = list(changes if changes is not None else self.changes)
        try:
            self._ensure_closed()
            out = []
            for change in todo:
                prepared = self._stage_change(change)
                self._prepared.append(prepared)
                if prepared.write is not None:
                    out.append(prepared.write)
            return out
        except Exception:
            if self.auto_finish and not self.hold_open:
                self.finish(False)
            raise

    def verify_closed(self) -> None:
        """Recheck every target launcher immediately before game files are mutated."""
        for target in self.targets():
            self._foreign(target.launcher)
            if self._instances(target.launcher):
                raise LauncherChanged(
                    f"{target.display} opened again before the operation wrote anything; "
                    "run the operation again so you can approve closing it.")

    def before_write(self, write: StagedWrite) -> None:
        """Recheck and re-derive a launch config immediately before its staged replacement."""
        prepared = next((p for p in self._prepared if p.write is write), None)
        if prepared is None:
            return
        change = prepared.change
        t = change.target
        self._foreign(t.launcher)
        if self._instances(t.launcher):
            raise LauncherChanged(
                f"{t.display} opened again before the launch options were written; "
                "nothing was changed. Close it and retry.")
        self._entry_valid(change)
        try:
            raw = t.config.read_bytes()
        except OSError as e:
            raise LauncherChanged(f"cannot read {t.config}: {e}") from None
        text = raw.decode("utf-8", errors="surrogateescape")
        self._entry_valid(change, text)
        actual = self._launch_text(t, text)
        if change.signature(actual) != change.signature(prepared.current):
            raise LauncherChanged(
                f"{t.display} launch options changed while the operation was running; nothing was written.")
        if raw != write.backup_data:
            # unrelated edits arrived while game files were being written; derive again from fresh bytes
            written = change.apply_fn(actual)
            if change.signature(written) != change.signature(change.proposed):
                raise LauncherChanged(
                    f"{t.display} launch options no longer match the approved change; nothing was written.")
            if t.launcher == "faugus":
                new_text = faugus_writer.edit_launch_args(text, t.gameid or "", written)
            else:
                new_text = steam_writer.edit_launch_options(text, t.appid or "", written)
            write.data = new_text.encode("utf-8", errors="surrogateescape")
            write.backup_data = raw
            prepared.written = written
            prepared.current = actual
        # The staged write is re-checked against these exact bytes immediately before
        # `_do_staged` replaces the file.
        write.pin = FileSnapshot.from_content(t.config, raw)

    def commit(self, changes: list[LaunchChange] | None = None) -> None:
        """Verify the written field, then let the plan commit its metadata."""
        done = {id(p.change) for p in self._prepared}
        for change in (changes if changes is not None else self.changes):
            prepared = next((p for p in self._prepared if p.change is change), None)
            if prepared is None or id(change) not in done:
                continue
            t = change.target
            if t.launcher == "faugus":
                actual = faugus_writer.read_launch_args(t.config, t.gameid or "") or ""
            else:
                actual = steam_writer.read_launch_options(t.config, t.appid or "")
            if actual != prepared.written:
                raise LauncherChanged(
                    f"{t.display} launch options did not verify after writing; "
                    "the operation was rolled back")
            if change.on_written is not None:
                change.on_written(actual)

    def _observe_open(self, launcher: str) -> bool:
        """Bounded observation, never a wait on the child and never a signal."""
        deadline = self.clock.monotonic() + REOPEN_TIMEOUT
        while self.clock.monotonic() < deadline:
            if self._instances(launcher):
                return True
            self.clock.sleep(POLL_SECONDS)
        return bool(self._instances(launcher))

    def finish(self, success: bool) -> None:
        """Reopen each launcher this session closed, at most once, if it is still closed."""
        if self._finished:
            return
        self._finished = True
        state = "committed" if success else "rolled back"
        for launcher, closed in self._closed.items():
            if self._instances(launcher):
                continue  # someone already reopened it; never open a second copy
            if not closed.reopen_argv:
                continue
            argv = closed.reopen_argv
            if not getattr(self.commands, "available", lambda _: Path(argv[0]).is_file())(argv[0]):
                self.ctx.ui.warn(
                    f"changes {state}, but {launcher} is closed and {argv[0]} is missing; open it yourself.")
                continue
            spawn = getattr(self.commands, "spawn", None)
            if spawn is None:
                self.ctx.ui.warn(
                    f"changes {state}, but this control cannot reopen {launcher}; open it yourself.")
                continue
            try:
                result = spawn(argv)
            except Exception as e:  # the reopen is best-effort; never hide a spawn failure
                self.ctx.ui.warn(
                    f"changes {state}, but {launcher} could not be reopened automatically ({e}); "
                    "open it yourself.")
                continue
            if result.returncode not in (0, None):
                self.ctx.ui.warn(
                    f"changes {state}, but {launcher} could not be reopened automatically "
                    f"({result.stderr.strip() or result.returncode}); open it yourself.")
                continue
            if self._observe_open(launcher):
                self.ctx.ui.log(f"reopened {launcher}")
            else:
                self.ctx.ui.warn(
                    f"changes {state}, but xemfg could not confirm that {launcher} reopened; "
                    "check it and open it yourself if needed.")


def _running_games_path(data_dir: Path | None) -> Path | None:
    if data_dir is None:
        return None
    parts = data_dir.parts
    if ".var" in parts:  # Flatpak state lives beside its data in the sandbox
        candidate = data_dir / "running-games.json"
        return candidate if candidate.exists() else None
    if data_dir.name == "faugus-launcher" and data_dir.parent.name == "share" \
            and data_dir.parent.parent.name in (".local", "local"):
        candidate = data_dir.parent.parent / "state/faugus-launcher/running-games.json"
        return candidate
    return None


def target_for(ctx, game, launch=None) -> LaunchTarget | None:
    """Pin the launcher, account or entry and config path a preview will write.

    `launch` is the game's recorded `LaunchState`; its account/entry pin wins, and a
    recorded installation that no longer matches the launcher config is refused. A new
    install prefers the account Steam marks as the current login over stale app ownership.
    """
    lib = ctx.library()
    if game.launch_target == "faugus":
        fi = lib.faugus
        if fi is None:
            return None
        try:
            entry = faugus_writer.entry_identity(fi.games_json, game.gameid or "")
        except (OSError, ValueError, faugus_writer.FaugusWriteError) as e:
            raise LauncherError(f"cannot identify the Faugus entry '{game.gameid}' unambiguously: {e}; "
                                "refresh the game library and retry") from None
        if entry is None:
            raise LauncherError(f"the Faugus entry '{game.gameid}' no longer exists; refresh the game "
                                "library and retry")
        data_dir = fi.games_json.parent
        variant = "flatpak" if looks_like_flatpak_path(data_dir) else "native"
        path = str(entry.get("path") or "")
        prefix = str(entry.get("prefix") or "")
        if launch is not None:
            recorded_path = getattr(launch, "entry_path", "") or ""
            recorded_prefix = getattr(launch, "entry_prefix", "") or ""
            recorded_variant = getattr(launch, "variant", "") or ""
            if recorded_path and path != recorded_path:
                raise LauncherError(
                    f"the Faugus entry '{game.gameid}' now launches a different program than the one "
                    "xemfg installed for; the entry id was reused. xemfg will not edit it. Remove the "
                    "entry or reinstall this game under the new entry, then retry.")
            if recorded_prefix and prefix != recorded_prefix:
                raise LauncherError(
                    f"the Faugus entry '{game.gameid}' now uses a different prefix than the one xemfg "
                    "installed for; xemfg will not edit it. Restore the entry or reinstall, then retry.")
            if recorded_variant and recorded_variant != variant:
                raise LauncherError(
                    f"the Faugus installation changed from {recorded_variant} to {variant} since xemfg "
                    "installed this game; xemfg will not edit the launch options until you reinstall "
                    "or repair it under the current installation.")
        return LaunchTarget(
            "faugus", fi.games_json, variant=variant,
            gameid=game.gameid, entry_path=path,
            entry_prefix=prefix, data_dir=data_dir, title=game.title,
            game_roots=[p for p in (game.exe_dir, game.prefix) if p])
    if game.launch_target == "steam":
        steam = lib.steam
        if steam is None:
            return None
        cfgs = steam.userdata_configs()
        if not cfgs:
            raise LauncherError("no Steam user config (userdata/*/config/localconfig.vdf) found")
        variant = "flatpak" if looks_like_flatpak_path(steam.root) else "native"
        account = getattr(launch, "account", "") if launch is not None else ""
        recorded_variant = getattr(launch, "variant", "") if launch is not None else ""
        if launch is not None and recorded_variant and recorded_variant != variant:
            raise LauncherError(
                f"the Steam installation changed from {recorded_variant} to {variant} since xemfg "
                "installed this game; xemfg will not edit the launch options until you reinstall or "
                "repair it under the current installation.")
        if account:
            hit = next((c for c in cfgs if steam_writer.account_id(c) == account), None)
            if hit is None:
                raise LauncherError(f"Steam account {account} no longer has a userdata config; "
                                    "refresh the preview and retry")
            cfg = hit
        elif launch is not None:
            cfg = _unambiguous_steam_config(steam, cfgs, game)
        else:
            current = steam_writer.current_account(steam.root)
            pinned = next((c for c in cfgs if steam_writer.account_id(c) == current), None) if current else None
            if pinned is not None:
                cfg = pinned
            else:
                cfg = _unambiguous_steam_config(steam, cfgs, game)
        return LaunchTarget(
            "steam", cfg, variant=variant,
            appid=game.appid, account=steam_writer.account_id(cfg), title=game.title,
            game_roots=[p for p in (game.install_dir, game.prefix) if p])
    return None


def _unambiguous_steam_config(steam, cfgs: list[Path], game) -> Path:
    """One account when only it can be meant; otherwise refuse instead of guessing."""
    hits = [c for c in cfgs if steam_writer.has_app(c, game.appid or "")]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise LauncherError(
            f"several Steam accounts have launch options for {game.title}; xemfg will not guess "
            "which one to edit. Sign in to the account you use for this game, then retry.")
    if len(cfgs) == 1:
        return cfgs[0]
    raise LauncherError(
        f"{len(cfgs)} Steam accounts exist and none has a config entry for {game.title}; "
        "xemfg will not guess which account to edit. Start the game once under the account "
        "you use, then retry.")

