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
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .fsutil import atomic_write_bytes, sha256_or_none


class PlanError(RuntimeError):
    pass


class StalePlanError(PlanError):
    """A file no longer matches the content the plan was previewed against."""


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
    publish: Callable[[], None] | None = None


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
    after: list[Callable[[], None]] = field(default_factory=list)  # state/registry/launcher writes
    staged: list[StagedWrite] = field(default_factory=list)  # opt-in journaled metadata writes
    expectations: list[Expectation] = field(default_factory=list)  # preview freshness checks
    base: Path | None = None  # for shorter paths in render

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
        else:
            self.expect_current(write.path)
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

    @property
    def empty(self) -> bool:
        return not self.ops and not self.texts and not self.after and not self.staged

    @property
    def destructive(self) -> bool:
        return (any(o.kind in ("delete", "rmdir") or (o.kind in ("copy", "write") and o.dest.exists())
                    for o in self.ops) or bool(self.texts)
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

    def execute(self, journal_root: Path | None = None) -> None:
        """Apply ops, then staged writes, then legacy `after` callbacks.

        All expectations are checked before the journal is created and before any mutation.
        Any failure restores every file the plan touched, including staged schema 1 backups.
        """
        self._check_conflicts()
        self._check_staged_paths()
        self._check_expectations()
        jroot = Path(tempfile.mkdtemp(prefix="xemfg-txn-", dir=journal_root if journal_root and journal_root.exists() else None))
        undo: list[Callable[[], None]] = []
        try:
            for i, o in enumerate(self.ops):
                self._do(o, jroot / str(i), undo)
            for i, sw in enumerate(self.staged):
                self._do_staged(sw, jroot / f"staged-{i}", undo)
            for fn in self.after:
                fn()
            for sw in self.staged:
                if sw.publish is not None:
                    sw.publish()
        except BaseException:
            for fn in reversed(undo):
                try:
                    fn()
                except Exception:
                    pass
            raise
        finally:
            shutil.rmtree(jroot, ignore_errors=True)

    def _check_conflicts(self) -> None:
        destinations = {o.dest for o in self.ops}
        staged: set[Path] = set()
        for sw in self.staged:
            for path in (sw.path, sw.backup_path):
                if path is None:
                    continue
                if path in destinations:
                    raise PlanError(f"{path} is both a file op and a staged write")
                if path in staged:
                    raise PlanError(f"{path} is staged more than once")
                staged.add(path)

    def _check_staged_paths(self) -> None:
        for sw in self.staged:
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
    def _save(dest: Path, jfile: Path, undo: list) -> None:
        if dest.is_file():
            jfile.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, jfile)
            undo.append(lambda: (dest.parent.mkdir(parents=True, exist_ok=True), shutil.copy2(jfile, dest)))
        else:
            undo.append(lambda: dest.unlink(missing_ok=True))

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

    def _do_staged(self, sw: StagedWrite, jfile: Path, undo: list) -> None:
        if sw.backup_path is not None:
            if sw.backup_data is None:
                raise PlanError("a staged backup needs backup_data")
            self._prepare_parent(sw.backup_path.parent, undo)
            undo.append(lambda p=sw.backup_path: p.unlink(missing_ok=True))
            atomic_write_bytes(sw.backup_path, sw.backup_data)
        self._prepare_parent(sw.path.parent, undo)
        self._save(sw.path, jfile, undo)
        atomic_write_bytes(sw.path, sw.data)

    def _do(self, o: FileOp, jfile: Path, undo: list) -> None:
        if o.kind in ("copy", "write"):
            created = []
            p = o.dest.parent
            while not p.exists():
                created.append(p)
                p = p.parent
            o.dest.parent.mkdir(parents=True, exist_ok=True)
            for d in created:
                undo.append(lambda d=d: d.rmdir() if d.exists() and not any(d.iterdir()) else None)
            self._save(o.dest, jfile, undo)
            if o.kind == "copy":
                shutil.copy2(o.src, o.dest)
            else:
                o.dest.write_bytes(o.data)
        elif o.kind == "delete":
            if o.dest.is_file() or o.dest.is_symlink():
                self._save(o.dest, jfile, undo)
                o.dest.unlink()
        elif o.kind == "rmdir":
            if o.dest.is_dir() and not any(o.dest.iterdir()):
                o.dest.rmdir()
                undo.append(lambda d=o.dest: d.mkdir(parents=True, exist_ok=True))
        else:
            raise PlanError(f"unknown op {o.kind}")
