"""Automatic import of a verified existing XeMFG setup on native Windows.

A known OptiScaler + MFG Unlocker pair that a person installed by hand is recorded without a
per-game confirmation, but only when nothing has to be guessed:

* the proxy and plugin hashes pin exactly one manifest set (``health.inspect_unmanaged``);
* the live OptiScaler.ini has a supported FGInput, a whole-number Dynamic MFG target and the
  XeFG output this app manages; the FSR4 DLL, when present, is a recognized build;
* there is no install record, journal or registry entry for this game or folder, and no
  earlier restore that the person asked for (a restored game is never re-imported silently);
* no recorded file, the game folder or the metadata target is a link or reparse point.

The registration is the existing ``build_adopt`` plan in automatic mode. Before it is allowed
to run, the plan must be metadata only: no file operations, settings edits, launcher changes
or callbacks, and staged writes for exactly ``.xemfg/state.json`` and the registry. Execution
goes through the bound native gate, which repeats the running-game, launcher, anti-cheat,
path and hash checks. A gate refusal defers the import to the next scan; nothing is written.
"""
from __future__ import annotations

import json
import ntpath
import os
from dataclasses import dataclass
from pathlib import Path

from .. import fginput, ini as ini_mod
from ..backends.xemfg import UPSCALER_DLL
from ..compat import openfg_evidence
from ..state import STATE_DIR, GameState

IMPORTED = "imported"
DEFERRED = "deferred"
ELIGIBLE = "eligible"
UNSUPPORTED = "unsupported"  # recognized pair, but a live value or file is not supported
NONE = "none"  # nothing to import here (no OptiScaler, managed, not a known pair, wrong host)

PLUGIN = "OptiScaler/plugins/MFGUnlocker.asi"
# Live values the app manages and must find exactly, or the setup is not imported.
REQUIRED = (("Plugins", "LoadAsiPlugins", "true"), ("FrameGen", "Enabled", "true"),
            ("FrameGen", "FGOutput", "XeFG"), ("XeFG", "DynamicMFG", "true"))


@dataclass(frozen=True)
class Inherited:
    """The live setup as found. Values are literal text from the files, never defaults."""

    set_id: str
    proxy: str
    optiscaler_version: str
    fg_input: str  # canonical spelling of the live FGInput, or the raw text when unsupported
    target: str  # raw live FramerateTargetDMFG
    fsr4: str  # the recognized FSR4 build, or ""
    fsr4_variant: str  # its folder name in the set (for example 4.1.2l-exact), or ""


@dataclass(frozen=True)
class AutoImport:
    """What automatic import decided for one game, as plain immutable values."""

    status: str
    reason: str = ""
    inherited: Inherited | None = None
    unsupported: tuple[str, ...] = ()  # live values preserved as they are, never coerced

    @property
    def recognized(self) -> bool:
        return self.inherited is not None


def _k(p) -> str:
    return ntpath.normcase(os.path.abspath(os.fspath(p)))


def _linked(path: Path) -> bool:
    """A link, junction or reparse point anywhere on the way to ``path`` (when it exists)."""
    try:
        if path.is_symlink():
            return True
        if path.exists() and ntpath.normcase(os.path.realpath(path)) != _k(path):
            return True
        is_junction = getattr(os.path, "isjunction", None)
        return bool(is_junction and is_junction(path))
    except (OSError, ValueError):
        return True


def _registry_conflict(ctx, game) -> str:
    """Why the registry forbids an automatic import, or ''."""
    exe_dir = _k(game.exe.parent)
    for key, entry in ctx.registry.entries.items():
        same_folder = _k(entry.exe_dir) == exe_dir if entry.exe_dir else False
        if key != game.key and not same_folder:
            continue
        if entry.status == "removed":
            return "its XeMFG Helper install was restored earlier; use Adopt existing setup to manage it again"
        return "an install record already exists for this game; nothing was overwritten"
    return ""


def _state_dir_clean(exe_dir: Path) -> str:
    d = exe_dir / STATE_DIR
    if not d.exists() and not d.is_symlink():
        return ""
    if _linked(d) or not d.is_dir():
        return f"{STATE_DIR} is not a plain folder"
    try:
        if any(d.iterdir()):
            return f"{STATE_DIR} already holds records or an interrupted transaction"
    except OSError as exc:
        return f"{STATE_DIR} cannot be read ({exc})"
    return ""


def assess(ctx, game) -> AutoImport:
    """Read-only decision. Never writes, downloads or authorizes anything."""
    from .health import inspect_unmanaged

    if getattr(getattr(ctx, "host", None), "name", "") != "windows":
        return AutoImport(NONE, "automatic import runs on native Windows only")
    if game.exe is None:
        return AutoImport(NONE)
    exe_dir = game.exe.parent
    try:
        if ctx.state(exe_dir) is not None:
            return AutoImport(NONE, "already managed")
    except Exception as exc:  # noqa: BLE001 - an unreadable record is never replaced
        return AutoImport(NONE, f"the install record cannot be read ({exc})")
    try:
        u = inspect_unmanaged(ctx, game)
    except Exception as exc:  # noqa: BLE001
        return AutoImport(NONE, f"the existing files could not be inspected ({exc})")
    if u is None or not u.matches_set:
        return AutoImport(NONE, "; ".join(u.notes) if u is not None else "")

    ip = exe_dir / "OptiScaler.ini"
    live: dict[tuple[str, str], str | None] = {}
    if ip.is_file() and not _linked(ip):
        try:
            i = ini_mod.Ini(ini_mod.read_text(ip))
            live = {(s, k): i.get(s, k) for s, k in (("FrameGen", "FGInput"), ("XeFG", "FramerateTargetDMFG"),
                                                     *((s, k) for s, k, _ in REQUIRED))}
        except (OSError, ValueError, UnicodeError):
            live = {}
    raw_fg = live.get(("FrameGen", "FGInput"))
    raw_target = live.get(("XeFG", "FramerateTargetDMFG"))
    variant = u.fsr4_variant[2] if u.fsr4_variant else ""
    inherited = Inherited(u.matches_set, u.proxy or "", u.optiscaler_version or "",
                          fginput.normalize_input(raw_fg) or (raw_fg or ""), raw_target or "",
                          u.fsr4 or "", variant)

    from .adopt import live_target
    unsupported: list[str] = []
    openfg = openfg_evidence(exe_dir)
    if openfg:
        unsupported.append("OpenFG is installed (" + ", ".join(openfg) + ")")
    if not ip.is_file():
        unsupported.append("OptiScaler.ini is missing")
    elif _linked(ip):
        unsupported.append("OptiScaler.ini is a link")
    elif not live:
        unsupported.append("OptiScaler.ini cannot be read")
    else:
        if fginput.normalize_input(raw_fg) is None:
            unsupported.append(f"[FrameGen] FGInput = {raw_fg!r}" if raw_fg is not None
                               else "[FrameGen] FGInput is missing")
        if live_target(raw_target) is None:
            unsupported.append(f"[XeFG] FramerateTargetDMFG = {raw_target!r}" if raw_target is not None
                               else "[XeFG] FramerateTargetDMFG is missing")
        for s, k, want in REQUIRED:
            value = live.get((s, k))
            if not ini_mod.values_equal(value, want):
                unsupported.append(f"[{s}] {k} = {value!r}" if value is not None else f"[{s}] {k} is missing")
    upscaler = exe_dir / UPSCALER_DLL
    if upscaler.exists() and not u.fsr4_variant:
        unsupported.append(f"{UPSCALER_DLL} is not a recognized FSR4 build")
    if unsupported:
        return AutoImport(UNSUPPORTED, "kept as it is: " + "; ".join(unsupported), inherited, tuple(unsupported))

    for path in (exe_dir, game.exe, exe_dir / (u.proxy or ""), exe_dir / PLUGIN,
                 *((upscaler,) if u.fsr4_variant else ())):
        if _linked(path):
            return AutoImport(UNSUPPORTED, f"{path.name} is a link or reparse point", inherited,
                              (f"{path.name} is a link or reparse point",))
    why = _state_dir_clean(exe_dir) or _registry_conflict(ctx, game)
    if why:
        return AutoImport(UNSUPPORTED, why, inherited)
    return AutoImport(ELIGIBLE, "", inherited)


def metadata_only(ctx, game, plan) -> list[str]:
    """Every way this plan exceeds the automatic-import allowlist; empty means allowed."""
    exe_dir = game.exe.parent
    allowed = {_k(GameState.path(exe_dir)), _k(ctx.paths.registry_file)}
    problems: list[str] = []
    if plan.ops:
        problems.append(f"{len(plan.ops)} file operation(s)")
    if plan.texts:
        problems.append("settings file edits")
    if plan.launch_changes or plan.launcher_session is not None:
        problems.append("launcher changes")
    if plan.after:
        problems.append("metadata callbacks")
    staged = [_k(w.path) for w in plan.staged]
    if len(staged) != 2 or set(staged) != allowed:
        problems.append("staged writes outside .xemfg/state.json and the registry")
    if any(w.backup_path is not None for w in plan.staged):
        problems.append("staged backups")
    if {_k(p) for p in plan.after_targets} != allowed:
        problems.append("undeclared metadata targets")
    if plan.native_gate is None:
        problems.append("no native gate")
    for w in plan.staged:
        if _k(w.path) != _k(GameState.path(exe_dir)):
            continue
        try:
            data = json.loads(w.data.decode("utf-8"))
        except (ValueError, UnicodeError, AttributeError):
            problems.append("unreadable staged state")
            continue
        if not data.get("adopted") or data.get("game_key") != game.key:
            problems.append("the staged state is not this game's import record")
        if any(f.get("action") != "kept" for f in (data.get("files") or {}).values()):
            problems.append("the staged state claims files it did not find")
        if (data.get("ini") or {}).get("created") or (data.get("ini") or {}).get("backup"):
            problems.append("the staged state claims OptiScaler.ini or a backup")
    return problems


def run(ctx, game) -> AutoImport:
    """Assess, build, check the allowlist, then register through the native gate.

    Never raises for an expected refusal: a blocked gate or a changed file returns ``DEFERRED``
    and leaves every file as it was, so the next safe scan can try again.
    """
    from ..host import GameWritesBlocked
    from ..plan import PlanError
    from .adopt import build_adopt
    from .common import OpError

    found = assess(ctx, game)
    if found.status != ELIGIBLE:
        return found
    deployment = _deployment(ctx, game)
    if deployment is None:
        return AutoImport(DEFERRED, "game writes are locked on this system", found.inherited)
    try:
        plan = build_adopt(ctx, game, automatic=True)
    except OpError as exc:
        return AutoImport(UNSUPPORTED, str(exc), found.inherited)
    except PlanError as exc:
        return AutoImport(DEFERRED, f"files changed while reading them ({exc})", found.inherited)
    problems = metadata_only(ctx, game, plan)
    if problems:  # never weakened: a broader plan is not an import
        return AutoImport(UNSUPPORTED, "not a metadata-only registration: " + "; ".join(problems),
                          found.inherited)
    try:
        with deployment.activated():
            plan.execute(None)
    except GameWritesBlocked as exc:
        reasons = sorted({b.detail for b in getattr(exc, "blocks", ()) if getattr(b, "detail", "")})
        return AutoImport(DEFERRED, "; ".join(reasons) or str(exc), found.inherited)
    except PlanError as exc:
        return AutoImport(DEFERRED, f"files changed during import ({exc})", found.inherited)
    finally:
        ctx._compat.clear()
    return AutoImport(IMPORTED, "", found.inherited)


def _deployment(ctx, game):
    """The existing native production adapter (or an explicit test fixture), never a new bypass."""
    from ..host import WindowsHost
    from ..windows.beta import WindowsProductionAdapter
    from ..windows.deploy import NativeTestDeployment

    host = ctx.host
    if not isinstance(host, WindowsHost):
        return None
    dep = host.deployment
    if dep is None:
        dep = WindowsProductionAdapter(ctx, game=game)
        host.deployment = dep
    elif isinstance(dep, WindowsProductionAdapter):
        dep.game = game
    elif not isinstance(dep, NativeTestDeployment):
        return None
    return dep
