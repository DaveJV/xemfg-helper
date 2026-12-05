"""Native Windows deployment gate: the shared preflight every game mutation must pass.

A production plan passes only when the GUI has bound and activated its confirmed
`WindowsProductionAdapter` for that exact game. Direct writes still require that active
capability, and `NATIVE_WINDOWS_GAME_WRITES` keeps unrelated direct writes closed. The
separate `NativeTestDeployment` is an explicit, test-only capability that

* must be injected into the host (`WindowsHost(deployment=...)`) *and* activated
  (`with deployment.activated(): ...`) - the same object for both;
* only accepts fixture directories carrying the `FIXTURE_MARKER` file with `FIXTURE_TOKEN`
  (a real game folder never has it), and authorizes only paths inside them;
* takes its process snapshot, Steam installs and KnownDLLs evidence from the test, so no real
  game, launcher or registry state is consulted for a decision.

`NativePlanGate` is bound to a plan when it is built (`Context.bind_native_gate`) and runs
inside `Plan.execute`:

1. `before_mutation` - immediately before the journal is created and before any launcher
   session could act: exact target set (file ops, staged writes and their migration backups,
   declared `after` targets, the journal folder), fixture scope, path length, cross-host state,
   launch-option or launcher changes (always refused natively), anti-cheat, game process
   evidence (only a definite NOT_RUNNING passes), launcher/Steam app state (unknown flags or
   incomplete counters refuse), per-proxy load evidence (KnownDLLs + PE bitness; a static or
   delay import is evidence of a name reference, never proof of a runtime load; a definite
   conflict refuses, while mere absence of a direct import is a warning and proceeds), foreign
   proxy ownership, per-target `WriteGuard` checks (reparse
   points on every ancestor, aliases via final path, hard links, read-only, in-use, access),
   and the bind-time fingerprint of every file the plan read or will replace (INI ownership
   and foreign files are therefore preserved or the plan is stale).
2. `before_op` / `before_staged` - the per-target checks again right before each mutation;
   the process and launcher evidence again before the metadata writes.
3. `after_op` / `after_staged` - post-copy verification against the bind-time source hash.
4. `Plan` verifies every rollback restore against its journal copy while a gate is bound.

Remaining limits (see docs/windows-native-deployment.md): the checks are snapshots, so a write
racing them (TOCTOU) is narrowed, not excluded; paths are refused at or above MAX_PATH; no
handle-based or transactional file system primitive is used.
"""
from __future__ import annotations

import contextlib
import hashlib
import ntpath
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

from ..host import (NATIVE_WINDOWS_DISABLED, GameWritesBlocked, WriteBlock, _ACTIVE_NATIVE_DEPLOYMENT,
                    active_native_deployment)
from ..platform import OTHER_PROXY_NAMES, PROXY_NAMES
from .dll_loading import KnownDlls, assess_proxy_load
from .processes import (ProcessSnapshot, ProcessSource, RunEvidence, RunState, assess_running, exe_names_under,
                        install_roots)
from .write_guard import FileApi, LauncherState, ParsedPath, PathRejected, WriteGuard, parse_local_path

if TYPE_CHECKING:  # pragma: no cover
    from ..context import Context
    from ..models import Game
    from ..plan import FileOp, Plan, StagedWrite

FIXTURE_MARKER = ".xemfg-native-fixture"
FIXTURE_TOKEN = "xemfg native deployment test fixture; never a real game folder\n"
# Win32 MAX_PATH including the terminator. Long paths are refused, never prefixed.
MAX_PATH = 260
# Room for the transaction journal below <exe dir>/.xemfg (xemfg-txn-XXXXXXXX/staged-NNN).
JOURNAL_ALLOWANCE = 40

# Launcher clients that may update or verify a non-Steam game while running.
LAUNCHER_CLIENTS = {
    "epic": ("epicgameslauncher.exe", "epicwebhelper.exe"),
    "gog": ("galaxyclient.exe", "galaxyclient helper.exe"),
    "ubisoft": ("upc.exe", "ubisoftconnect.exe", "uplaywebcore.exe"),
    "battlenet": ("battle.net.exe", "agent.exe"),
    "ea": ("eadesktop.exe", "eabackgroundservice.exe", "origin.exe"),
}
STATE_APP_RUNNING = 0x40  # Steam EAppState: the app reports itself running

# Plan kinds that only restore what xemfg recorded; anti-cheat does not block them.
RESTORE_KINDS = frozenset({"uninstall"})
_ABSENT = "absent"


def _sha(path: Path) -> str | None:
    """Content digest, `_ABSENT`, or None for anything that is not a plain readable file."""
    try:
        if path.is_symlink():
            return None
        if not path.exists():
            return _ABSENT
        if not path.is_file():
            return None
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


@dataclass(frozen=True)
class _PathOnly:
    """Process evidence placeholder for path-only WriteGuard checks. Process evidence is
    always assessed separately by the gate; this never stands in for it."""

    state: str = "not_running"
    reason: str = "path check only"
    unresolved: tuple = ()


def _block(path: Path | str, reason: str, detail: str) -> WriteBlock:
    return WriteBlock(Path(path), reason, detail)  # type: ignore[arg-type]


def _from_guard(blocks: Iterable[Any]) -> list[WriteBlock]:
    """Adapt WriteGuard blocks to host WriteBlocks without dropping or merging any reason."""
    return [_block(b.path, b.reason, b.detail) for b in blocks]


class NativeTestDeployment:
    """Explicit, test-only native deployment capability bound to marked fixture directories."""

    test_only = True

    def __init__(self, fixture_roots: Sequence[str | os.PathLike[str]], *, process_source: ProcessSource,
                 known_dlls: KnownDlls, steam_installs: Sequence[Any] = (), file_api: FileApi | None = None,
                 protected: Iterable[str] | None = None, env: dict[str, str] | None = None):
        if process_source is None or known_dlls is None:
            raise ValueError("a native test deployment needs explicit process and KnownDLLs evidence")
        roots: list[tuple[Path, ParsedPath]] = []
        for r in fixture_roots:
            p = Path(os.fspath(r))
            if not p.is_absolute():
                raise ValueError(f"fixture root {p} is not absolute")
            marker = p / FIXTURE_MARKER
            try:
                ok = (not p.is_symlink() and not marker.is_symlink()
                      and marker.read_text(encoding="utf-8") == FIXTURE_TOKEN)
            except OSError:
                ok = False
            if not ok:
                raise ValueError(f"{p} is not a marked native deployment test fixture")
            try:
                roots.append((p, parse_local_path(p)))
            except PathRejected as e:
                raise ValueError(f"fixture root {p}: {e.detail}") from None
        if not roots:
            raise ValueError("a native test deployment needs at least one fixture root")
        self.roots = roots
        self.process_source = process_source
        self.known_dlls = known_dlls
        self.steam_installs = list(steam_installs)
        self.guard = WriteGuard(file_api, protected, env=env)

    @staticmethod
    def mark_fixture(root: str | os.PathLike[str]) -> Path:
        """Create the marker that makes `root` usable as a fixture (tests only)."""
        p = Path(os.fspath(root))
        p.mkdir(parents=True, exist_ok=True)
        (p / FIXTURE_MARKER).write_text(FIXTURE_TOKEN, encoding="utf-8")
        return p

    @contextlib.contextmanager
    def activated(self) -> Iterator["NativeTestDeployment"]:
        token = _ACTIVE_NATIVE_DEPLOYMENT.set(self)
        try:
            yield self
        finally:
            _ACTIVE_NATIVE_DEPLOYMENT.reset(token)

    # ---------------------------------------------------------------- scope and paths
    def _root_for(self, path: Path) -> tuple[Path, ParsedPath] | None:
        try:
            parsed = parse_local_path(path)
        except PathRejected:
            return None
        for shown, root in self.roots:
            if parsed.within(root) and parsed.key() != root.key():
                return shown, root
        return None

    def scope_blocks(self, paths: Iterable[Path]) -> list[WriteBlock]:
        """Fixture containment (lexical and resolved) and path length, before touching any file."""
        out: list[WriteBlock] = []
        for p in paths:
            text = os.fspath(p)
            if len(text) >= MAX_PATH:
                out.append(_block(p, "path-too-long", f"{len(text)} characters; paths at or above "
                                  f"MAX_PATH ({MAX_PATH}) are not supported"))
                continue
            hit = self._root_for(Path(text))
            if hit is None:
                out.append(_block(p, "fixture-scope", "not inside a marked native deployment test fixture"))
                continue
            try:
                real = os.path.realpath(text)
                real_root = os.path.realpath(hit[0])
                inside = os.path.commonpath([ntpath.normcase(real), ntpath.normcase(real_root)]) == \
                    ntpath.normcase(real_root)
            except (OSError, ValueError):
                inside = False
            if not inside:
                out.append(_block(p, "reparse-point", "resolves outside its test fixture (link or alias)"))
        return out

    def path_blocks(self, paths: Iterable[Path]) -> list[WriteBlock]:
        """Per-target WriteGuard checks; every reason is kept."""
        out: list[WriteBlock] = []
        for p in paths:
            hit = self._root_for(Path(p))
            if hit is None:
                out.append(_block(p, "fixture-scope", "not inside a marked native deployment test fixture"))
                continue
            report = self.guard.preflight(hit[0], [p], process_evidence=_PathOnly())
            out += _from_guard(report.blocks)
        return out

    # ---------------------------------------------------------------- evidence
    def snapshot(self) -> ProcessSnapshot:
        return self.process_source.snapshot()

    def run_evidence(self, roots: Sequence[Path], snapshot: ProcessSnapshot | None = None) -> RunEvidence:
        """Is anything running from these game folders? Only NOT_RUNNING allows writes."""
        snap = snapshot if snapshot is not None else self.snapshot()
        expanded: list[str] = []
        names: set[str] | None = set()
        for r in roots:
            expanded += install_roots(r)
            found = exe_names_under(r) if Path(r).is_dir() else set()
            names = None if (names is None or found is None) else names | found
        return assess_running(snap, list(dict.fromkeys(expanded)), suspect_names=names)

    def steam_install_for(self, game: "Game") -> Any | None:
        lib = getattr(game, "library", None)
        for inst in self.steam_installs:
            libs = [Path(x) for x in getattr(inst, "libraries", [])]
            if lib is not None and any(ntpath.normcase(str(lib)) == ntpath.normcase(str(x)) for x in libs):
                return inst
        return None

    # ---------------------------------------------------------------- host-level entry points
    def write_preflight(self, targets: Sequence[Path]) -> list[WriteBlock]:
        """`Host.write_preflight`: scope and path checks (metadata in the xemfg profile)."""
        blocks = self.scope_blocks(targets)
        return blocks or self.path_blocks(targets)

    def authorize_direct(self, paths: Sequence[Path]) -> list[WriteBlock]:
        """Direct (non-plan) writes such as `GameState.save`: scope, path and, for a game's
        `.xemfg` folder, the game process evidence of that folder."""
        blocks = self.write_preflight(paths)
        if blocks:
            return blocks
        for p in paths:
            p = Path(p)
            if p.parent.name.casefold() == ".xemfg":
                ev = self.run_evidence([p.parent.parent])
                blk = WriteGuard.check_process(p.parent.parent, ev)
                if blk is not None:
                    blocks += _from_guard([blk])
        return blocks


class NativePlanGate:
    """The per-plan native preflight; see the module docstring for the phases."""

    def __init__(self, ctx: "Context", game: "Game | None", plan: "Plan", kind: str):
        self.ctx, self.game, self.plan, self.kind = ctx, game, plan, kind
        self.ops = list(plan.ops)
        self.after_targets = [Path(p) for p in plan.after_targets]
        self.touched: set[str] = set()
        self.dest_digest: dict[str, str | None] = {}
        self.dest_path: dict[str, Path] = {}
        self.src_digest: dict[int, str | None] = {}
        for o in self.ops:
            if o.kind in ("copy", "write", "delete"):
                self._record(o.dest)
            if o.kind == "copy" and o.src is not None:
                self.src_digest[id(o)] = _sha(o.src)
            elif o.kind == "write" and o.data is not None:
                self.src_digest[id(o)] = hashlib.sha256(o.data).hexdigest()
        for p in self.after_targets:
            self._record(p)
        self.state_origin = self._state_origin()

    def _record(self, p: Path) -> None:
        key = self._k(p)
        if key not in self.dest_digest:
            self.dest_digest[key] = _sha(p)
            self.dest_path[key] = Path(p)

    @staticmethod
    def _k(p: Path) -> str:
        return ntpath.normcase(os.fspath(p))

    def _state_origin(self) -> str:
        """'' for a native (or absent) state; otherwise why it belongs to another host."""
        exe = getattr(self.game, "exe", None) if self.game is not None else None
        if exe is None:
            return ""
        try:
            st = self.ctx.state(exe.parent)
        except Exception as e:  # noqa: BLE001 - unreadable state is not native evidence
            return f"the recorded state cannot be read ({e})"
        if st is None:
            return ""
        ls = st.launch
        if ls.target or ls.dll or ls.env or ls.written or ls.original or ls.queued:
            return (f"recorded launch options ({ls.target or 'manual'} {ls.dll or ''}) show this install was "
                    "made under Proton/Wine on another host; manage it from that host")
        return ""

    # ---------------------------------------------------------------- helpers
    def _deployment(self) -> NativeTestDeployment | None:
        host = self.ctx.host
        if getattr(host, "name", None) != "windows":
            return None
        get = getattr(host, "active_deployment", None)
        dep = get() if get is not None else None
        from .beta import WindowsProductionAdapter
        valid = isinstance(dep, NativeTestDeployment) or (isinstance(dep, WindowsProductionAdapter) and dep.authorized())
        return dep if valid and active_native_deployment() is dep else None

    def _exe_dir(self) -> Path | None:
        exe = getattr(self.game, "exe", None) if self.game is not None else None
        return exe.parent if exe is not None else None

    def _game_roots(self) -> list[Path]:
        roots: list[Path] = []
        for p in (getattr(self.game, "install_dir", None), self._exe_dir()):
            if p is not None and all(self._k(p) != self._k(r) for r in roots):
                roots.append(Path(p))
        return roots

    def _launcher_blocks(self, dep: NativeTestDeployment, snapshot: ProcessSnapshot) -> list[WriteBlock]:
        game = self.game
        root = self._exe_dir() or Path()
        source = getattr(getattr(game, "source", None), "value", "")
        if source == "steam":
            inst = dep.steam_install_for(game)
            if inst is None:
                return [_block(root, "launcher-updating", "no Steam install for this game's library: "
                               "its update state is unknown")]
            from .steam_locate import read_app_state

            try:
                st = read_app_state(inst, str(game.appid or ""))
            except (ValueError, OSError) as e:
                return [_block(root, "launcher-updating", f"Steam app state unreadable: {e}")]
            if st.state_flags is not None and st.state_flags & STATE_APP_RUNNING:
                return [_block(root, "game-running", "Steam reports the game as running")]
            if not st.files_stable:
                why = st.error or ("busy" if st.busy else "update pending" if st.update_required
                                   else "damaged" if st.damaged else "not fully installed")
                return [_block(root, "launcher-updating", f"Steam app state is not stable ({why})")]
            return []
        names = LAUNCHER_CLIENTS.get(source)
        if names is None:
            if source in ("root", "path"):
                return []  # standalone folder: no launcher, no Steam required
            return [_block(root, "launcher-updating", f"launcher state for source {source or '?'} is unknown")]
        if not snapshot.complete:
            return [_block(root, "launcher-updating", "process list incomplete: cannot tell whether "
                           "the launcher is updating the game")]
        wanted = set(names)
        if any(p.name.casefold() in wanted for p in snapshot.processes):
            return [_block(root, "launcher-updating", "the launcher is running and may update or verify the "
                           "game; close it first (xemfg never closes it)")]
        return []

    def _evidence_blocks(self, dep: NativeTestDeployment) -> list[WriteBlock]:
        from .beta import WindowsProductionAdapter
        if isinstance(dep, WindowsProductionAdapter):
            try:
                return dep.evidence_blocks(self.game, restore=self.kind in RESTORE_KINDS)
            except Exception as exc:
                return [_block(self._exe_dir() or Path(), "unverifiable", f"live readiness failed: {exc}")]

        roots = self._game_roots()
        if not roots:
            return []
        try:
            snapshot = dep.snapshot()
        except Exception as e:  # noqa: BLE001 - uncertain evidence is a block
            return [_block(roots[0], "game-running", f"process check failed ({e})")]
        try:
            ev = dep.run_evidence(roots, snapshot)
        except Exception as e:  # noqa: BLE001
            ev = RunEvidence(RunState.UNKNOWN, reason=str(e))
        blk = WriteGuard.check_process(roots[0], ev)
        out = _from_guard([blk]) if blk is not None else []
        if not out:
            out += self._launcher_blocks(dep, snapshot)
        return out

    def _is_proxy_deploy(self, o: "FileOp", exe_dir: Path) -> bool:
        if o.kind != "copy" or o.src is None:
            return False
        if self._k(o.dest.parent) != self._k(exe_dir):
            return False
        name = o.dest.name.casefold()
        if name not in PROXY_NAMES and name not in OTHER_PROXY_NAMES:
            return False
        # a restore from the game's own backup is the user's original, not a deployment
        return not self._k(o.src).startswith(self._k(exe_dir) + "\\")

    def _proxy_blocks(self, dep: NativeTestDeployment) -> list[WriteBlock]:
        exe_dir = self._exe_dir()
        if exe_dir is None:
            return []
        out: list[WriteBlock] = []
        osh = None
        for o in self.ops:
            if not self._is_proxy_deploy(o, exe_dir):
                continue
            ev = assess_proxy_load(self.game.exe, o.dest.name, root=exe_dir, proxy_file=o.src,
                                   known_dlls=dep.known_for(self.game.exe) if hasattr(dep, "known_for") else dep.known_dlls)
            if ev.exe_bits is None and ev.verdict != "blocked":
                out.append(_block(o.dest, "proxy-load", f"unknown executable architecture: {ev.detail}"))
            elif ev.verdict != "loaded-by-name" and not ev.advisory:
                # Missing direct-import evidence is not a conflict: the name can still load through a
                # dynamic LoadLibrary or as a dependency of another module. Real collisions still block.
                out.append(_block(o.dest, "proxy-load", f"{ev.verdict}: {ev.detail}"))
            if o.dest.is_file():
                from ..ops.common import proxy_owner

                if osh is None:
                    osh = self.ctx.manifest.optiscaler_hashes()
                owner = proxy_owner(exe_dir, o.dest.name, osh)
                if owner not in (None, "optiscaler"):
                    out.append(_block(o.dest, "foreign-proxy", f"{o.dest.name} belongs to {owner}; "
                                      "xemfg never overwrites another mod's DLL"))
        return out

    def _openfg_blocks(self, dep: NativeTestDeployment) -> list[WriteBlock]:
        """Refuse a separate OpenFG setup; it is a conflict, not missing loader evidence."""
        if self.game is None or self.kind in RESTORE_KINDS or self.game.exe is None:
            return []
        from .beta import WindowsProductionAdapter
        if isinstance(dep, WindowsProductionAdapter):
            return []  # its live readiness evidence already carries this blocker
        from ..compat import openfg_evidence
        found = openfg_evidence(self.game.exe.parent)
        if not found:
            return []
        return [_block(self.game.exe.parent, "openfg-conflict",
                       f"OpenFG is installed ({', '.join(found)}); xemfg never replaces another "
                       "frame-generation setup")]

    def _anticheat_blocks(self) -> list[WriteBlock]:
        if self.game is None or self.kind in RESTORE_KINDS or self.game.exe is None:
            return []
        from .. import compat as compat_mod

        m = self.ctx.manifest
        try:
            report = compat_mod.analyze(self.game, m.optiscaler_hashes(), m.cyboman_by_hash())
        except Exception as e:  # noqa: BLE001 - unknown evidence is conservative
            return [_block(self.game.exe.parent, "anti-cheat", f"anti-cheat evidence unavailable ({e})")]
        if report.anti_cheat:
            return [_block(self.game.exe.parent, "anti-cheat",
                           f"anti-cheat ({', '.join(report.anti_cheat)}) found; native deployment never "
                           "changes such a game (no override)")]
        return []

    def _stale(self, path: Path) -> None:
        from ..plan import StalePlanError

        key = self._k(path)
        if key in self.touched or key not in self.dest_digest:
            return
        recorded = self.dest_digest[key]
        if recorded is None:
            raise StalePlanError(f"{path} was not a plain file when the plan was built; refusing")
        if _sha(path) != recorded:
            raise StalePlanError(f"{path} changed since the plan was built; rebuild the preview")

    def _check_source(self, o: "FileOp") -> None:
        from ..plan import StalePlanError

        if o.kind != "copy" or o.src is None:
            return
        recorded = self.src_digest.get(id(o))
        if recorded in (None, _ABSENT):
            raise StalePlanError(f"copy source {o.src} was not a plain file when the plan was built")
        if _sha(o.src) != recorded:
            raise StalePlanError(f"copy source {o.src} changed since the plan was built; rebuild the preview")

    # ---------------------------------------------------------------- phases
    def targets(self, staged: Sequence["StagedWrite"], journal_root: Path | None) -> list[Path]:
        out: list[Path] = []
        for o in self.plan.ops:
            out.append(o.dest)
        for sw in staged:
            out.append(sw.path)
            if sw.backup_path is not None:
                out.append(sw.backup_path)
        out += self.after_targets
        if journal_root is not None:
            out.append(Path(journal_root) / ("x" * JOURNAL_ALLOWANCE))
        seen: set[str] = set()
        uniq: list[Path] = []
        for p in out:
            k = self._k(p)
            if k not in seen:
                seen.add(k)
                uniq.append(Path(p))
        return uniq

    def before_mutation(self, staged: Sequence["StagedWrite"], journal_root: Path | None) -> None:
        from ..plan import PlanError

        if getattr(self.plan, "preview_only", False):
            raise PlanError("a preview-only plan cannot be executed; rebuild the exact plan first")
        dep = self._deployment()
        targets = self.targets(staged, journal_root)
        if dep is None:
            # Real evidence is diagnostic only. It cannot bypass the production interlock.
            if self.game is not None and hasattr(self.ctx.host, "readiness"):
                try:
                    self.readiness = self.ctx.host.readiness(self.game)
                except Exception as exc:
                    self.readiness_error = str(exc)  # diagnostics cannot suppress the write refusal
            raise GameWritesBlocked([_block(t, "native-windows-disabled", NATIVE_WINDOWS_DISABLED)
                                     for t in targets] or [_block(Path(), "native-windows-disabled",
                                                                  NATIVE_WINDOWS_DISABLED)])
        if [id(o) for o in self.plan.ops] != [id(o) for o in self.ops] or \
                [self._k(p) for p in self.plan.after_targets] != [self._k(p) for p in self.after_targets]:
            raise PlanError("the plan changed after its native preflight was bound; rebuild the preview")
        if self.plan.after and not self.plan.after_targets:
            raise GameWritesBlocked([_block(Path(), "unverifiable",
                                            "the plan has metadata callbacks without declared targets")])
        if not targets:
            raise GameWritesBlocked([_block(Path(), "unverifiable", "the plan has no write targets")])
        blocks: list[WriteBlock] = []
        if self.plan.launch_changes or self.plan.launcher_session is not None:
            blocks.append(_block(Path(), "launch-options", "native Windows never writes launch options and "
                                 "never closes or reopens a launcher"))
        if self.state_origin:
            blocks.append(_block(self._exe_dir() or Path(), "cross-host", self.state_origin))
        blocks += dep.scope_blocks(targets)
        if blocks:
            raise GameWritesBlocked(blocks)
        if self.game is not None:
            blocks += self._openfg_blocks(dep)
            blocks += self._anticheat_blocks()
            blocks += self._evidence_blocks(dep)
            if blocks:
                raise GameWritesBlocked(blocks)  # do not even probe files while the game is busy
            blocks += self._proxy_blocks(dep)
        blocks += dep.path_blocks([t for t in targets if not self._k(t).endswith("x" * JOURNAL_ALLOWANCE)])
        if blocks:
            raise GameWritesBlocked(blocks)
        for o in self.ops:
            self._check_source(o)
        for path in list(self.dest_path.values()):
            self._stale(path)

    def before_op(self, o: "FileOp") -> None:
        dep = self._deployment()
        if dep is None:
            raise GameWritesBlocked([_block(o.dest, "native-windows-disabled", NATIVE_WINDOWS_DISABLED)])
        blocks = dep.scope_blocks([o.dest]) or dep.path_blocks([o.dest]) or self._openfg_blocks(dep)
        from .beta import WindowsProductionAdapter
        if not blocks and isinstance(dep, WindowsProductionAdapter) and self.game is not None:
            blocks = self._evidence_blocks(dep)
        if blocks:
            raise GameWritesBlocked(blocks)
        self._check_source(o)
        self._stale(o.dest)
        self.touched.add(self._k(o.dest))

    def after_op(self, o: "FileOp") -> None:
        from ..plan import PlanError

        if o.kind in ("copy", "write"):
            want = self.src_digest.get(id(o))
            if want is None or _sha(o.dest) != want:
                raise PlanError(f"post-copy verification failed for {o.dest}")
        elif o.kind == "delete" and (o.dest.exists() or o.dest.is_symlink()):
            raise PlanError(f"{o.dest} still exists after its deletion")

    def before_staged(self, sw: "StagedWrite") -> None:
        dep = self._deployment()
        if dep is None:
            raise GameWritesBlocked([_block(sw.path, "native-windows-disabled", NATIVE_WINDOWS_DISABLED)])
        paths = [sw.path] + ([sw.backup_path] if sw.backup_path is not None else [])
        blocks = dep.scope_blocks(paths) or dep.path_blocks(paths) or self._openfg_blocks(dep)
        if not blocks and self.game is not None:
            blocks = self._evidence_blocks(dep)
        if blocks:
            raise GameWritesBlocked(blocks)

    def after_staged(self, sw: "StagedWrite") -> None:
        from ..plan import PlanError

        try:
            ok = sw.path.read_bytes() == sw.data and not sw.path.is_symlink()
        except OSError:
            ok = False
        if not ok:
            raise PlanError(f"post-write verification failed for {sw.path}")

    def before_after_callbacks(self) -> None:
        # Metadata must use staged writes; declared paths cannot make arbitrary callbacks transactional.
        from ..plan import PlanError
        raise PlanError("native after callbacks are unsupported; use staged metadata writes")


class ProfileOnlyGate:
    """A plan that may only touch xemfg's own profile folders (cache, data, config), never a game."""

    def __init__(self, ctx: "Context", plan: "Plan"):
        self.ctx, self.plan = ctx, plan
        paths = ctx.paths
        self.allowed = [Path(p) for p in (paths.cache_dir, paths.data_dir, paths.config_dir)]

    def _inside(self, p: Path) -> bool:
        for a in self.allowed:
            try:
                lex = ntpath.normcase(os.path.abspath(p))
                base = ntpath.normcase(os.path.abspath(a))
                real = ntpath.normcase(os.path.realpath(p))
                rbase = ntpath.normcase(os.path.realpath(a))
                if (os.path.commonpath([lex, base]) == base and os.path.commonpath([real, rbase]) == rbase
                        and lex != base):
                    return True
            except (OSError, ValueError):
                continue
        return False

    def _check(self, paths: Iterable[Path]) -> None:
        bad = [_block(p, "outside-root", "not inside xemfg's own cache, data or config folder")
               for p in paths if not self._inside(Path(p))]
        if bad:
            raise GameWritesBlocked(bad)

    def before_mutation(self, staged: Sequence["StagedWrite"], journal_root: Path | None) -> None:
        if self.plan.launch_changes or self.plan.launcher_session is not None or self.plan.after:
            raise GameWritesBlocked([_block(Path(), "unverifiable", "a profile-only plan cannot carry launcher "
                                            "changes or callbacks")])
        self._check([o.dest for o in self.plan.ops] + [p for sw in staged for p in (sw.path, sw.backup_path) if p])

    def before_op(self, o: "FileOp") -> None:
        self._check([o.dest])

    def after_op(self, o: "FileOp") -> None:
        return None

    def before_staged(self, sw: "StagedWrite") -> None:
        self._check([p for p in (sw.path, sw.backup_path) if p])

    def after_staged(self, sw: "StagedWrite") -> None:
        return None

    def before_after_callbacks(self) -> None:
        return None
