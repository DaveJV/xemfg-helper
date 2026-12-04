"""Change plans: every write is described first, confirmed, then executed transactionally.

A Plan lists file operations, ini diffs and launch option changes. `render()` shows exactly
what changes (this is also the --dry-run output). `execute()` saves every file it is about to
overwrite or delete into a journal and restores them all if any step fails.

Metadata writes can opt into the same journal instead of running as an `after` callback:
`stage_state()` and `stage_registry()` add a serialized GameState/Registry (plus the schema 1
migration backup, when the first schema 2 write needs one) as staged writes. Their in-memory
publish runs only after the whole plan commits. Options are opt-in; legacy `after` callbacks
are unchanged and are still not journaled.

`expect()`/`expect_current()`/`expect_absent()` record the file content the preview was built
from. `execute()` verifies those expectations before touching anything, so a file changed
between preview and execution rejects the plan instead of overwriting the newer content.

For metadata, a caller that loaded a state/registry from bytes should capture a `FileSnapshot`
from those exact bytes and pass it to `stage_state(..., snapshot=...)` /
`stage_registry(..., snapshot=...)`. Staging then rejects a file that already changed since the
snapshot, the snapshot content supplies any schema 1 migration backup, and execution checks it
again before mutating. Without a snapshot, the older behavior (capture the disk state at
staging time) is kept.

This is a single-process, best-effort file transaction. It does not lock against other
processes and the in-memory undo list does not survive a crash. Staged targets and backups
must be regular file paths; symlink targets are rejected rather than replaced.

Native Windows: a plan executed natively on Windows (or for a Windows host model) must carry a
`native_gate` bound by `Context.bind_native_gate`; without one `execute()` refuses before any
mutation. The gate runs the shared native preflight on the complete target set immediately
before the journal is created, re-checks each target right before it is mutated, verifies each
copy/write afterwards, and every rollback restore is verified against its journal copy.
Linux plans have no gate and behave exactly as before.
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import fsutil
from .fsutil import atomic_write_bytes, sha256_or_none


class PlanError(RuntimeError):
    pass


class StalePlanError(PlanError):
    """A file no longer matches the content the plan was previewed against."""


class RollbackError(PlanError):
    """A failed operation could not be undone completely; its journal and backups were kept."""

    def __init__(self, message: str, journal: Path, errors: list[BaseException]):
        detail = "; ".join(str(e) or type(e).__name__ for e in errors)
        super().__init__(f"{message} Rollback was incomplete ({detail}). Journal kept at {journal}.")
        self.journal = journal
        self.errors = errors


@dataclass
class UndoJournal:
    """A kept transaction journal, used to roll back a completed phase if a later phase fails."""

    root: Path
    _undo: list[Callable[[], None]]
    _rolled_back: bool = False

    def rollback(self) -> None:
        if self._rolled_back:
            return
        errors: list[BaseException] = []
        for fn in reversed(self._undo):
            try:
                fn()
            except BaseException as e:  # collect every failure; never hide a partial rollback
                errors.append(e)
        if errors:
            raise RollbackError("could not restore the previous files.", self.root, errors)
        self._rolled_back = True
        shutil.rmtree(self.root, ignore_errors=True)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


@dataclass(frozen=True)
class FileSnapshot:
    """The bytes a caller read before deriving metadata, used to bind a preview to its source.

    `capture()` reads once; pass the same object to `GameState.load(..., snapshot=...)` /
    `Registry.load(..., snapshot=...)` and to the matching `stage_*` call. `absent()` records
    that the file did not exist. A snapshot is never written by planning.
    """

    path: Path
    present: bool
    content: bytes | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path))
        if self.present and self.content is None:
            raise ValueError("a present snapshot needs content")
        if not self.present and self.content is not None:
            raise ValueError("an absent snapshot cannot have content")

    @classmethod
    def capture(cls, path: Path) -> "FileSnapshot":
        path = Path(path)
        try:
            return cls(path, True, path.read_bytes())
        except FileNotFoundError:
            return cls(path, False)

    @classmethod
    def from_content(cls, path: Path, content: bytes) -> "FileSnapshot":
        return cls(Path(path), True, bytes(content))

    @classmethod
    def absent(cls, path: Path) -> "FileSnapshot":
        return cls(Path(path), False)

    @property
    def sha256(self) -> str | None:
        return None if self.content is None else hashlib.sha256(self.content).hexdigest()


@dataclass
class StagedWrite:
    """A metadata file write that is journaled together with the plan's file operations.

    `backup_path`/`backup_data` describe a migration backup that is written first and only
    when it does not exist yet, matching the state/registry save rules. `publish` is called
    after the complete plan commits and must only update in-memory bookkeeping.
    """

    path: Path
    data: bytes
    backup_path: Path | None = None
    backup_data: bytes | None = None
    note: str = ""
    # The exact bytes `data` was derived from. It is checked again immediately before the
    # write, so an edit that arrives while earlier file operations run is not overwritten.
    pin: FileSnapshot | None = None
    publish: Callable[[], None] | None = None
    # Called once before execution. A shared metadata file (the registry) uses it to merge
    # this plan's entry into a newer registry published by an earlier plan in the same batch.
    refresh: Callable[[], None] | None = None
    # Called before restoring this file. It may refuse (raise) a concurrent change or return
    # False when the original bytes are already back, so no restore is needed.
    before_undo: Callable[[], bool | None] | None = None


@dataclass
class Expectation:
    path: Path
    sha256: str | None
    absent: bool


@dataclass
class FileOp:
    kind: str  # copy | delete | write | mkdir | rmdir
    dest: Path
    src: Path | None = None
    data: bytes | None = None
    note: str = ""


@dataclass
class TextChange:
    label: str  # e.g. "OptiScaler.ini" or "Faugus launch options"
    diff: str


@dataclass
class Plan:
    title: str
    ops: list[FileOp] = field(default_factory=list)
    texts: list[TextChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    after: list[Callable[[], None]] = field(default_factory=list)  # state/registry writes
    staged: list[StagedWrite] = field(default_factory=list)  # opt-in journaled metadata writes
    expectations: list[Expectation] = field(default_factory=list)  # preview freshness checks
    base: Path | None = None  # for shorter paths in render
    launch_changes: list = field(default_factory=list)  # launchers.session.LaunchChange
    launcher_session: object | None = None  # launchers.session.LauncherSession
    subject: object | None = None  # the Game this plan changes (native gate binding)
    native_gate: object | None = None  # windows.deploy.NativePlanGate / ProfileOnlyGate
    after_targets: list[Path] = field(default_factory=list)  # files the `after` callbacks write

    def copy(self, src: Path, dest: Path, note: str = "") -> None:
        self.ops.append(FileOp("copy", dest, src=src, note=note))

    def write(self, dest: Path, data: bytes, note: str = "") -> None:
        self.ops.append(FileOp("write", dest, data=data, note=note))

    def delete(self, dest: Path, note: str = "") -> None:
        self.ops.append(FileOp("delete", dest, note=note))

    def rmdir(self, dest: Path, note: str = "") -> None:
        self.ops.append(FileOp("rmdir", dest, note=note))

    def expect(self, path: Path, *, sha256: str | None = None, content: bytes | None = None,
               absent: bool = False) -> None:
        """Require `path` to still match the preview before execute() mutates anything.

        Pass exactly one of `sha256`, `content` or `absent=True`.
        """
        path = Path(path)
        if absent:
            if sha256 is not None or content is not None:
                raise ValueError("absent= is exclusive with sha256= and content=")
            self.expectations.append(Expectation(path, None, True))
            return
        if (sha256 is None) == (content is None):
            raise ValueError("pass exactly one of sha256=, content= or absent=True")
        digest = sha256 if sha256 is not None else hashlib.sha256(content).hexdigest()
        self.expectations.append(Expectation(path, digest, False))

    def expect_current(self, path: Path) -> None:
        """Record the file's current content (or absence) as the expected preview state."""
        path = Path(path)
        digest = sha256_or_none(path)
        if digest is None:
            if path.exists() or path.is_symlink():
                raise PlanError(f"cannot preview {path}: not a regular file")
            self.expect(path, absent=True)
        else:
            self.expect(path, sha256=digest)

    def expect_absent(self, path: Path) -> None:
        self.expect(path, absent=True)

    def expect_snapshot(self, snapshot: FileSnapshot) -> None:
        """Require `snapshot.path` to still match the captured bytes or absence."""
        if snapshot.present:
            self.expect(snapshot.path, content=snapshot.content)
        else:
            self.expect_absent(snapshot.path)

    def stage(self, write: StagedWrite, *, snapshot: FileSnapshot | None = None) -> StagedWrite:
        """Add a metadata write to the plan's journal.

        `snapshot` is the content the caller loaded the metadata from. When given, it is checked
        against the disk immediately and its bytes supply the migration backup; when omitted,
        the current disk content is captured at this point (the legacy behavior).
        """
        self._reject_symlink(write.path)
        if write.backup_path is not None:
            self._reject_symlink(write.backup_path)
        used = {w.path for w in self.staged} | {w.backup_path for w in self.staged if w.backup_path}
        if write.path in used or (write.backup_path is not None and write.backup_path in used):
            raise PlanError(f"{write.path} is staged more than once")
        if write.backup_path is not None and write.backup_data is None:
            raise PlanError("a staged backup needs backup_data")
        if snapshot is not None:
            if snapshot.path != write.path:
                raise PlanError(f"snapshot is for {snapshot.path}, not {write.path}")
            self._check_snapshot(snapshot)
            self.expect_snapshot(snapshot)
            write.pin = snapshot
        else:
            self.expect_current(write.path)
            write.pin = FileSnapshot.capture(write.path)
        if write.backup_path is not None:
            self.expect_absent(write.backup_path)
        self.staged.append(write)
        return write

    def stage_state(self, state, exe_dir: Path, *,
                    snapshot: FileSnapshot | None = None) -> StagedWrite:
        """Stage `state.save(exe_dir)` (including its schema 1 backup) into this plan."""
        write = state.staged_save(Path(exe_dir), snapshot=snapshot)
        return self.stage(write, snapshot=snapshot)

    def stage_registry(self, registry, *, snapshot: FileSnapshot | None = None) -> StagedWrite:
        """Stage `registry.save()` (including its schema 1 backup) into this plan."""
        write = registry.staged_save(snapshot=snapshot)
        return self.stage(write, snapshot=snapshot)

    def refresh_staged(self, write: StagedWrite, *, data: bytes, snapshot: FileSnapshot,
                       backup_path: Path | None = None, backup_data: bytes | None = None) -> None:
        """Accept freshly serialized data for an already staged metadata write.

        Only the caller that owns the shared file should use this, and only after validating
        that `snapshot` is the exact content the refreshed data is derived from. The pinned
        snapshot becomes this write's expectation instead of re-reading later disk bytes.
        """
        if Path(snapshot.path) != Path(write.path):
            raise PlanError(f"snapshot is for {snapshot.path}, not {write.path}")
        old_paths = {write.path, write.backup_path}
        write.data = data
        write.backup_path = backup_path
        write.backup_data = backup_data
        write.pin = snapshot
        self.expectations = [e for e in self.expectations if e.path not in old_paths]
        if snapshot.present:
            self.expectations.append(Expectation(write.path, snapshot.sha256, False))
        else:
            self.expectations.append(Expectation(write.path, None, True))
        if backup_path is not None:
            self.expectations.append(Expectation(backup_path, None, True))

    @property
    def empty(self) -> bool:
        return not self.ops and not self.texts and not self.after and not self.staged \
            and not self.launch_changes

    @property
    def destructive(self) -> bool:
        return (any(o.kind in ("delete", "rmdir") or (o.kind in ("copy", "write") and o.dest.exists())
                    for o in self.ops) or bool(self.texts) or bool(self.launch_changes)
                or any(sw.path.exists() for sw in self.staged))

    def _rel(self, p: Path) -> str:
        if self.base:
            try:
                return str(p.relative_to(self.base))
            except ValueError:
                pass
        return str(p)

    def render(self, verbose: bool = False) -> str:
        out = [self.title]
        if self.base:
            out.append(f"  in {self.base}")
        groups: dict[str, list[str]] = {}
        sym = {"copy": "+", "write": "+", "delete": "-", "rmdir": "-", "mkdir": "+"}
        for o in self.ops:
            verb = o.kind
            if o.kind in ("copy", "write"):
                verb = "replace" if o.dest.exists() else "add"
            line = f"  {sym.get(o.kind, '*') if verb != 'replace' else '~'} {verb:8} {self._rel(o.dest)}"
            if o.note:
                line += f"  ({o.note})"
            groups.setdefault(o.dest.parent.name if self._is_bulk(o) and not verbose else "", []).append(line)
        for g, lines in groups.items():
            if g and len(lines) > 6:
                out += lines[:3] + [f"    ... and {len(lines) - 3} more files in {g}/"]
            else:
                out += lines
        for sw in self.staged:
            verb = "replace" if sw.path.exists() else "add"
            line = f"  {'~' if verb == 'replace' else '+'} {verb:8} {self._rel(sw.path)}"
            if sw.note:
                line += f"  ({sw.note})"
            out.append(line)
            if sw.backup_path is not None:
                out.append(f"  + {'add':8} {self._rel(sw.backup_path)}  (schema 1 backup)")
        for t in self.texts:
            out.append(f"  ~ {t.label}:")
            out += ["    " + line for line in t.diff.rstrip("\n").splitlines()]
        for n in self.notes:
            out.append(f"  * {n}")
        for w in self.warnings:
            out.append(f"  ! {w}")
        if self.empty:
            out.append("  (nothing to change)")
        return "\n".join(out)

    def _is_bulk(self, o: FileOp) -> bool:
        return "OptiScaler" in o.dest.parts and o.dest.parent.name != "plugins"

    def execute(self, journal_root: Path | None = None, *, keep_undo: bool = False):
        """Apply ops, then staged writes, then legacy `after` callbacks.

        A launcher session prepared on the plan closes the owning launcher before the
        journal is created, stages the re-read launch write together with the game files
        and reopens it once afterwards. All expectations are checked before any mutation.
        Any failure restores every file the plan touched, including staged schema 1 backups.
        With `keep_undo`, a successful phase returns an `UndoJournal` instead of deleting
        its backups so a later phase can restore this one.
        """
        session = self.launcher_session
        if self.launch_changes and session is None:
            raise PlanError("launch option changes need a prepared launcher session; "
                            "run the operation through ops.run")
        staged = list(self.staged)
        try:
            for sw in staged:
                if sw.refresh is not None:
                    sw.refresh()
            self._check_conflicts(staged)
            self._check_staged_paths(staged)
            self._check_expectations()
        except BaseException:
            raise
        gate = self._native_gate()
        if gate is not None:
            # Immediately before any mutation, and before a launcher session could act.
            gate.before_mutation(staged, journal_root if journal_root and journal_root.exists() else None)
        if session is not None and self.launch_changes:
            staged += session.prepare(self.launch_changes)
        try:
            self._check_conflicts(staged)
            self._check_staged_paths(staged)
            jroot = Path(tempfile.mkdtemp(prefix="xemfg-txn-", dir=journal_root if journal_root and journal_root.exists() else None))
        except BaseException:
            if session is not None and not session.hold_open and session.auto_finish:
                session.finish(False)
            raise
        undo: list[Callable[[], None]] = []
        incomplete: RollbackError | None = None
        try:
            if session is not None and self.launch_changes:
                session.verify_closed()
            for i, o in enumerate(self.ops):
                if gate is not None:
                    gate.before_op(o)
                if gate is None:
                    self._do(o, jroot / str(i), undo)
                else:
                    self._do(o, jroot / str(i), undo, verify=True)
                if gate is not None:
                    gate.after_op(o)
            for i, sw in enumerate(staged):
                if session is not None:
                    session.before_write(sw)
                if gate is not None:
                    gate.before_staged(sw)
                if gate is None:
                    self._do_staged(sw, jroot / f"staged-{i}", undo)
                else:
                    self._do_staged(sw, jroot / f"staged-{i}", undo, verify=True)
                if gate is not None:
                    gate.after_staged(sw)
            if session is not None and self.launch_changes:
                session.commit(self.launch_changes)
            if gate is not None and self.after:
                gate.before_after_callbacks()
            for fn in self.after:
                fn()
            for sw in staged:
                if sw.publish is not None:
                    sw.publish()
        except BaseException as exc:
            errors: list[BaseException] = []
            for fn in reversed(undo):
                try:
                    fn()
                except BaseException as e:
                    errors.append(e)
            if errors:
                incomplete = RollbackError("the operation failed and could not be undone completely.",
                                           jroot, errors)
            if session is not None and not session.hold_open and session.auto_finish and incomplete is None:
                session.finish(False)
            if incomplete is not None:
                raise incomplete from exc
            if keep_undo:
                shutil.rmtree(jroot, ignore_errors=True)
            raise
        else:
            if session is not None and not session.hold_open and session.auto_finish:
                session.finish(True)
            if keep_undo:
                return UndoJournal(jroot, undo)
            return None
        finally:
            if not keep_undo and incomplete is None:
                shutil.rmtree(jroot, ignore_errors=True)

    def _native_gate(self):
        """The bound native gate, or None on Linux. Natively on Windows a plan without a gate is
        refused here, before anything is written."""
        if self.native_gate is not None:
            return self.native_gate
        from .host import (NATIVE_WINDOWS_DISABLED, GameWritesBlocked, WriteBlock,
                           native_game_writes_blocked)

        if native_game_writes_blocked():
            raise GameWritesBlocked([WriteBlock(o.dest, "native-windows-disabled", NATIVE_WINDOWS_DISABLED)
                                     for o in self.ops]
                                    or [WriteBlock(Path(), "native-windows-disabled", NATIVE_WINDOWS_DISABLED)])
        return None

    def _check_conflicts(self, staged: list[StagedWrite] | None = None) -> None:
        staged = self.staged if staged is None else staged
        destinations = {o.dest for o in self.ops}
        seen: set[Path] = set()
        for sw in staged:
            for path in (sw.path, sw.backup_path):
                if path is None:
                    continue
                if path in destinations:
                    raise PlanError(f"{path} is both a file op and a staged write")
                if path in seen:
                    raise PlanError(f"{path} is staged more than once")
                seen.add(path)

    def _check_staged_paths(self, staged: list[StagedWrite] | None = None) -> None:
        for sw in (self.staged if staged is None else staged):
            self._reject_symlink(sw.path)
            if sw.backup_path is not None:
                self._reject_symlink(sw.backup_path)

    @staticmethod
    def _reject_symlink(path: Path) -> None:
        if path.is_symlink():
            raise PlanError(f"{path} is a symlink; staged writes require a regular file path")

    def _check_snapshot(self, snapshot: FileSnapshot) -> None:
        expectation = (Expectation(snapshot.path, snapshot.sha256, False) if snapshot.present
                       else Expectation(snapshot.path, None, True))
        self._check_expectation(expectation)

    @staticmethod
    def _check_expectation(e: Expectation) -> None:
        if e.absent:
            if e.path.exists() or e.path.is_symlink():
                raise StalePlanError(f"{e.path} appeared since the plan was built; rebuild the preview")
        elif sha256_or_none(e.path) != e.sha256:
            raise StalePlanError(f"{e.path} changed since the plan was built; rebuild the preview")

    def _check_expectations(self) -> None:
        for e in self.expectations:
            self._check_expectation(e)

    @staticmethod
    def _save(dest: Path, jfile: Path, undo: list, guard: Callable[[], bool | None] | None = None, *,
              verify: bool = False) -> None:
        if dest.is_file():
            jfile.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, jfile)
            saved = sha256_or_none(jfile) if verify else None
            if verify and saved != sha256_or_none(dest):
                raise PlanError(f"the journal copy of {dest} does not match the original")

            def restore() -> None:
                if guard is not None and guard() is False:
                    return
                dest.parent.mkdir(parents=True, exist_ok=True)
                if verify and sha256_or_none(jfile) != saved:
                    raise PlanError(f"the journal copy of {dest} was altered; it was not restored")
                if guard is None:
                    shutil.copy2(jfile, dest)
                else:
                    # Prepare a complete atomic restore, preserving the journal's metadata.
                    # Repeat the guard after preparation, at the replacement boundary.
                    fsutil.atomic_write_bytes(dest, jfile.read_bytes(),
                                              before_replace=guard, metadata_from=jfile)
                if verify and sha256_or_none(dest) != saved:
                    raise PlanError(f"restoring {dest} did not reproduce the original bytes")

            undo.append(restore)
        else:
            def restore_absent() -> None:
                if guard is not None and guard() is False:
                    return
                dest.unlink(missing_ok=True)
                if verify and (dest.exists() or dest.is_symlink()):
                    raise PlanError(f"{dest} could not be removed during rollback")

            undo.append(restore_absent)

    @staticmethod
    def _written_guard(write: StagedWrite, jfile: Path) -> Callable[[], bool]:
        """Allow a rollback only while the file still holds what this plan wrote.

        If a later external edit replaced it, raise instead of restoring older bytes over
        them; the undo journal stays available for manual recovery.
        """
        written = write.data
        path = write.path

        def guard() -> bool:
            if path.is_symlink():
                raise StalePlanError(f"{path} became a symlink; newer content was left in place")
            try:
                current = path.read_bytes() if path.is_file() else None
                original = jfile.read_bytes() if jfile.is_file() else None
            except OSError as e:
                raise PlanError(f"cannot re-read {path} before rollback: {e}") from None
            if current == written:
                return True
            if current == original:
                return False  # the write never landed or the original bytes are already back
            raise StalePlanError(
                f"{path} changed after this plan wrote it; the newer content was left in place")

        return guard

    @classmethod
    def _prepare_parent(cls, parent: Path, undo: list) -> None:
        created = []
        p = parent
        while not p.exists():
            created.append(p)
            p = p.parent
        parent.mkdir(parents=True, exist_ok=True)
        for d in created:
            undo.append(lambda d=d: d.rmdir() if d.exists() and not any(d.iterdir()) else None)

    def _do_staged(self, sw: StagedWrite, jfile: Path, undo: list, *, verify: bool = False) -> None:
        # The preview pinned these bytes. Launcher preparation and the game-file operations
        # ran since; refuse to write a newer file this plan never read.
        if sw.pin is not None:
            self._check_snapshot(sw.pin)
        backup = None
        if sw.backup_path is not None:
            if sw.backup_data is None:
                raise PlanError("a staged backup needs backup_data")
            self._prepare_parent(sw.backup_path.parent, undo)
            backup = sw.backup_path
            atomic_write_bytes(sw.backup_path, sw.backup_data)
        self._prepare_parent(sw.path.parent, undo)
        mark = len(undo)
        self._save(sw.path, jfile, undo, guard=sw.before_undo or self._written_guard(sw, jfile), verify=verify)
        main_undo = undo.pop() if len(undo) > mark else None

        replaced = False
        written_identity = None

        def restore() -> None:
            if replaced and main_undo is not None:
                if verify and self._rollback_fingerprint(sw.path) != written_identity:
                    raise StalePlanError(f"{sw.path} changed after write; rollback refused")
                main_undo()  # a refusal keeps the fresh backup for manual recovery
            if backup is not None:
                backup.unlink(missing_ok=True)

        def check_replacement() -> None:
            self._reject_symlink(sw.path)
            if sw.pin is not None:
                self._check_snapshot(sw.pin)

        undo.append(restore)
        atomic_write_bytes(sw.path, sw.data, before_replace=check_replacement)
        replaced = True
        written_identity = self._rollback_fingerprint(sw.path) if verify else None

    @staticmethod
    def _rollback_fingerprint(path: Path):
        # Check ancestor link attributes; directory identity races need verified handles.
        chain = []
        for p in (path, *path.parents):
            try:
                st = p.lstat()
                if p != path:
                    chain.append((str(p), bool(p.is_symlink()), getattr(st, "st_file_attributes", 0) & 0x400))
                    continue
                chain.append((str(p), st.st_dev, st.st_ino, st.st_mode, st.st_nlink,
                              getattr(st, "st_file_attributes", 0)))
            except FileNotFoundError:
                chain.append((str(p), None) if p == path else (str(p), False, 0))
        return chain, sha256_or_none(path) if path.is_file() else None

    def _do(self, o: FileOp, jfile: Path, undo: list, *, verify: bool = False) -> None:
        if verify and o.kind != "rmdir":
            # Integration seam for the native verified-handle worker. This path-level
            # check is fixture-only and does not claim to close replacement races.
            mark = len(undo)
            try:
                self._do_impl(o, jfile, undo, verify=True)
            finally:
                expected = self._rollback_fingerprint(o.dest)
                for index in range(max(mark, len(undo) - 1), len(undo)):
                    restore = undo[index]
                    def guarded(restore=restore):
                        if self._rollback_fingerprint(o.dest) != expected:
                            raise StalePlanError(f"{o.dest} changed after write; rollback refused")
                        restore()
                    undo[index] = guarded
            return
        self._do_impl(o, jfile, undo, verify=verify)

    def _do_impl(self, o, jfile, undo, *, verify=False):
        if o.kind in ("copy", "write"):
            created = []
            p = o.dest.parent
            while not p.exists():
                created.append(p)
                p = p.parent
            o.dest.parent.mkdir(parents=True, exist_ok=True)
            for d in created:
                undo.append(lambda d=d: d.rmdir() if d.exists() and not any(d.iterdir()) else None)
            self._save(o.dest, jfile, undo, verify=verify)
            if o.kind == "copy":
                shutil.copy2(o.src, o.dest)
            else:
                o.dest.write_bytes(o.data)
        elif o.kind == "delete":
            if o.dest.is_file() or o.dest.is_symlink():
                self._save(o.dest, jfile, undo, verify=verify)
                o.dest.unlink()
        elif o.kind == "rmdir":
            if o.dest.is_dir() and not any(o.dest.iterdir()):
                o.dest.rmdir()
                undo.append(lambda d=o.dest: d.mkdir(parents=True, exist_ok=True))
        else:
            raise PlanError(f"unknown op {o.kind}")
