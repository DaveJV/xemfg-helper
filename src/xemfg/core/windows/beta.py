"""Production adapter over the corrected Plan/gate and live Windows readiness.

A preview is always read-only. A production plan becomes executable only inside
``activated()``, which the GUI enters after its own exact-plan confirmation; the existing
``NativePlanGate`` still performs the process, launcher, anti-cheat, proxy, path and
hash checks immediately before and during every write. A fixture scope remains an
explicit test-only capability and is never available in a frozen build.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from ..host import GameWritesBlocked, WriteBlock, NATIVE_WINDOWS_DISABLED
from .processes import default_source


@dataclass(frozen=True)
class BetaReview:
    readiness: object
    blockers: tuple[str, ...]
    estimate: str = "Static proxy name references are compatibility estimates, not runtime loading proof."
    production_locked: bool = True
    warnings: tuple[str, ...] = ()  # e.g. no direct loader import; never disables Apply


class WindowsProductionAdapter:
    """Existing native Plan/gate with real read-only evidence.

    A preview is read-only. Execution requires the adapter's explicit activation, which the
    GUI enters only after its exact-plan confirmation. An optional marked
    ``NativeTestDeployment`` remains a separate test-only scope with injected evidence.
    """
    def __init__(self, ctx, *, fixture_scope=None, game=None):
        from .deploy import NativeTestDeployment
        if ctx.host.name != "windows":
            raise ValueError("Windows adapter needs a Windows context")
        if fixture_scope is not None and not isinstance(fixture_scope, NativeTestDeployment):
            raise ValueError("controlled adapter tests require a native fixture scope")
        self.ctx = ctx
        self.fixture_scope = fixture_scope
        self.game = game
        self.test_only = fixture_scope is not None

    def authorized(self):
        return True

    def activated(self):
        from contextlib import contextmanager
        from ..host import _ACTIVE_NATIVE_DEPLOYMENT
        @contextmanager
        def scope():
            if not self.authorized():
                raise GameWritesBlocked([WriteBlock(Path(), "native-windows-disabled", NATIVE_WINDOWS_DISABLED)])
            token = _ACTIVE_NATIVE_DEPLOYMENT.set(self)
            try:
                yield self
            finally:
                _ACTIVE_NATIVE_DEPLOYMENT.reset(token)
        return scope()

    # ---------------------------------------------------------------- production scope
    def _profile_roots(self) -> set[str]:
        paths = self.ctx.paths
        return {os.path.normcase(os.path.abspath(p))
                for p in (paths.config_dir, paths.data_dir, paths.cache_dir)}

    def _allowed_roots(self) -> list[Path]:
        if self.fixture_scope is not None:
            return [shown for shown, _ in self.fixture_scope.roots]
        paths, roots = self.ctx.paths, []
        roots += [Path(paths.config_dir), Path(paths.data_dir), Path(paths.cache_dir)]
        if self.game is not None:
            for p in (getattr(self.game, "install_dir", None), getattr(getattr(self.game, "exe", None), "parent", None)):
                if p is not None:
                    roots.append(Path(p))
        out: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            key = os.path.normcase(os.path.abspath(root))
            if key not in seen:
                seen.add(key)
                out.append(root)
        return out

    def _root_for(self, path: Path) -> Path | None:
        from .write_guard import PathRejected, parse_local_path
        try:
            parsed = parse_local_path(path)
        except PathRejected:
            return None
        for root in self._allowed_roots():
            try:
                inside = parsed.within(parse_local_path(root)) and \
                    os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(root))
            except PathRejected:
                continue
            if inside:
                return root
        return None

    def _scope(self, paths) -> list[WriteBlock]:
        from .deploy import MAX_PATH, _block
        out: list[WriteBlock] = []
        for p in paths:
            text = os.fspath(p)
            if len(text) >= MAX_PATH:
                out.append(_block(p, "path-too-long", f"{len(text)} characters; MAX_PATH is {MAX_PATH}"))
                continue
            root = self._root_for(Path(text))
            if root is None:
                out.append(_block(p, "outside-root", "not inside this game's folder or xemfg's profile"))
                continue
            try:
                lex = os.path.normcase(os.path.abspath(text))
                base = os.path.normcase(os.path.abspath(root))
                real = os.path.normcase(os.path.realpath(text))
                rbase = os.path.normcase(os.path.realpath(root))
                inside = os.path.commonpath([lex, base]) == base and os.path.commonpath([real, rbase]) == rbase
            except (OSError, ValueError):
                inside = False
            if not inside:
                out.append(_block(p, "reparse-point", "resolves outside its allowed game/profile folder"))
        return out

    def scope_blocks(self, paths):
        if self.fixture_scope is not None:
            return self.fixture_scope.scope_blocks(paths)
        return self._scope(paths)

    def path_blocks(self, paths):
        if self.fixture_scope is not None:
            return self.fixture_scope.path_blocks(paths)
        from .deploy import _PathOnly
        from .write_guard import WriteGuard
        guard = WriteGuard()
        out: list[WriteBlock] = []
        profile = self._profile_roots()
        for p in paths:
            root = self._root_for(Path(p))
            if root is None:
                out.append(WriteBlock(Path(p), "outside-root", "not inside this game's folder or xemfg's profile"))
                continue
            if os.path.normcase(os.path.abspath(root)) in profile:
                continue  # xemfg's own profile may not exist yet; the scope check above is enough
            report = guard.preflight(root, [Path(p)], process_evidence=_PathOnly())
            out += [WriteBlock(b.path, b.reason, b.detail) for b in report.blocks]
        return out

    def write_preflight(self, paths):
        return self.scope_blocks(paths) or self.path_blocks(paths)

    def authorize_direct(self, paths):
        paths = [Path(p) for p in paths]
        if self.fixture_scope is not None:
            if all(p == Path(self.ctx.paths.registry_file) for p in paths):
                return self.fixture_scope.write_preflight(paths)
            return [WriteBlock(p, "native-windows-disabled", "Use the reviewed native Plan") for p in paths]
        if paths and all(p == Path(self.ctx.paths.registry_file) for p in paths):
            return self.scope_blocks(paths) or self.path_blocks(paths)
        return [WriteBlock(p, "outside-root", "direct game writes are not part of the reviewed Plan") for p in paths]

    def _source(self):
        return self.fixture_scope.process_source if self.fixture_scope is not None else default_source()

    def known_for(self, exe):
        from .readiness import read_known_dlls_view
        from .dll_loading import parse_pe
        return (self.fixture_scope.known_dlls if self.fixture_scope is not None else
                read_known_dlls_view(parse_pe(exe).bits).known)

    def assess(self, game, proxies=(), *, restore=False):
        from .readiness import (assess_game_processes, assess_launcher, assess_steam_app,
                                assess_proxy, deployment_ready)
        from .steam_locate import locate_steam
        source = self._source()
        openfg = "" if restore else _openfg_block(game)  # restore only removes xemfg's own files
        snapshot = source.snapshot()
        process = assess_game_processes(source, [game.install_dir], snapshot=snapshot)
        origin = getattr(game.source, "value", game.source)
        steam = locate_steam() if origin == "steam" else None
        if self.fixture_scope is not None and origin == "steam":
            steam = self.fixture_scope.steam_install_for(game)
        launcher = (assess_steam_app(steam, game.appid) if origin == "steam" else
                    assess_launcher(origin, snapshot=snapshot))
        estimates = tuple(assess_proxy(game.exe, name, proxy_file=payload,
                         known_dlls=self.known_for(game.exe), allow_static_name_reference=True)
                         for name, payload in ((p if isinstance(p, tuple) else (p, None)) for p in proxies))
        evidence = deployment_ready(process, launcher, estimates)
        blocks = ([openfg] if openfg else []) + [b for b in evidence.blocks if not b.startswith("proxy ")]
        blocks += [f"proxy {p.proxy}: {p.state.value} ({p.reason})"
                   for p in evidence.proxies if p.conflict]
        warnings = tuple(evidence.advisory_notes)
        from .deploy import LAUNCHER_CLIENTS
        clients = ({"steam.exe", "steamwebhelper.exe"} if origin == "steam" else
                   {n.casefold() for n in LAUNCHER_CLIENTS.get(origin, ())})
        if not snapshot.complete:
            blocks.append("Launcher close state is unknown (incomplete process enumeration).")
        elif any(p.name.casefold() in clients for p in snapshot.processes):
            blocks.append("Close the game and launchers; no client will be terminated automatically.")
        return BetaReview(evidence, tuple(blocks), production_locked=not self.authorized(),
                          warnings=warnings)

    def evidence_blocks(self, game, *, restore=False):
        review = self.assess(game, restore=restore)
        return [WriteBlock(game.install_dir, "unverifiable", reason) for reason in review.blockers]

    def prepare(self, game, request=None, *, restore=False, preview=True):
        from ..ops import apply
        from ..ops.uninstall import build_uninstall
        from ..platform import PROXY_NAMES, OTHER_PROXY_NAMES
        loader_names = (*PROXY_NAMES, *OTHER_PROXY_NAMES)
        self.game = game

        def check_loader(name):
            # The verdict the review and the gate reach from the executable alone, so a refusal costs no
            # download. Checks that need the payload still run on the finished plan and in the gate.
            openfg = _openfg_block(game)
            if openfg:
                raise GameWritesBlocked([WriteBlock(game.exe.parent, "openfg-conflict", openfg)])
            if name.casefold() not in loader_names:
                return
            review = self.assess(game, (name,))
            if any(p.conflict for p in review.readiness.proxies):
                raise GameWritesBlocked([WriteBlock(game.exe.parent / name, "proxy-load",
                                                    "; ".join(review.blockers))])

        if restore:
            conflicts = restore_conflicts(self.ctx, game)
            if conflicts:
                raise ValueError("Restore conflict; backups retained: " + "; ".join(conflicts))
        else:
            openfg = _openfg_block(game)
            if openfg:
                raise GameWritesBlocked([WriteBlock(game.exe.parent, "openfg-conflict", openfg)])
        plan = (build_uninstall(self.ctx, game, preview=preview) if restore else
                apply.build(self.ctx, game, request or apply.Request(), dry_run=preview,
                            check_loader=None if preview else check_loader).plan)
        plan.preview_only = bool(preview)  # a dry-run plan is never executable, even after activation
        for op in plan.ops:
            if op.kind in ("copy", "write", "delete"):
                plan.expect_current(op.dest)
            if op.kind == "copy" and op.src is not None:
                plan.expect_current(op.src)
        plan.notes.append("Close the game and launchers before confirming. Static proxy evidence is "
                          "a compatibility estimate, not runtime loading proof.")
        proxies = tuple((o.dest.name, o.src) for o in plan.ops
                        if o.kind == "copy" and o.dest.parent == game.exe.parent and
                        o.dest.name.casefold() in loader_names)
        return plan, self.assess(game, proxies, restore=restore)

    def execute(self, plan):
        if not self.authorized() or self.ctx.host.active_deployment() is not self:
            raise GameWritesBlocked([WriteBlock(plan.base if plan else Path(), "native-windows-disabled",
                                                "The reviewed plan is not activated")])
        return plan.execute()


def _openfg_block(game) -> str:
    """A positive OpenFG conflict in this game folder, or an empty string.

    OpenFG is a different frame-generation runtime.  Its presence is not missing
    loader evidence: replacing the OptiScaler files would break that setup, so it
    refuses rather than warning.
    """
    if game is None or getattr(game, "exe", None) is None:
        return ""
    from ..compat import openfg_evidence

    found = openfg_evidence(game.exe.parent)
    if not found:
        return ""
    return ("OpenFG is installed in this game folder (" + ", ".join(found) +
            "); XeMFG Helper will not replace another frame-generation setup.")


def restore_conflicts(ctx, game):
    """Conservative GUI restore: retain state/backups when restoration cannot be verified."""
    from ..fsutil import sha256_or_none
    from ..ops.apply import changed_by_someone_else
    state = ctx.state(game.exe.parent)
    if state is None:
        return ["no managed install record"]
    out = []
    for rel, item in state.files.items():
        if item.action == "kept":
            continue
        if changed_by_someone_else(game.exe.parent / rel, item):
            out.append(f"{rel} changed since installation")
        if item.action == "replaced":
            if not item.backup or not item.original_sha256:
                out.append(f"{rel} has no verifiable original backup")
            elif sha256_or_none(game.exe.parent / item.backup) != item.original_sha256:
                out.append(f"{rel} original backup is missing or changed")
    return out
