"""Adopt an existing manual setup (xemfg-linux.sh) so update/repair/uninstall can manage it.

Game files are not touched; only .xemfg/state.json and the registry are written.
"""
from __future__ import annotations

import copy
import re
import os
from dataclasses import dataclass
from pathlib import Path

from .. import fginput, fgpreference, ini as ini_mod
from .. import launchopts as lo
from ..backends import get_backend
from ..backends.base import Options
from ..backends.xemfg import UPSCALER_DLL
from ..compat import openfg_evidence
from ..context import Context
from ..fsutil import sha256_or_none
from ..models import Game
from ..plan import FileSnapshot, Plan
from ..platform import dll_override_name
from ..state import GameState, IniState, LaunchState, ManagedFile, now
from .apply import _register, current_launch_text
from .common import OpError
from .health import inspect_unmanaged

CHOICE_BY_DIR = [(r"l-exact$", "exact-l"), (r"l-lossy$", "lossy-l"), (r"^exact$", "exact"), (r"^lossy$", "lossy")]


def _choice(d: str) -> str:
    import re

    return next(c for pat, c in CHOICE_BY_DIR if re.search(pat, d))


def build_adopt(ctx: Context, game: Game, *, automatic: bool = False) -> Plan:
    """The adoption plan. ``automatic`` inherits only live, supported values and never fabricates.

    In automatic mode every inherited value must be present and supported in the live
    OptiScaler.ini (see ``autoimport.assess``); anything else raises ``OpError`` so the setup
    stays unmanaged and visible instead of being recorded with a guessed value. Only the keys
    that are actually present are recorded, with their live values as the originals.
    """
    exe_dir = game.exe.parent
    # Pin the record's absence as of this decision. Staging refuses if an install record
    # appears before it: an external owner's state is never replaced by the import.
    state_snapshot = FileSnapshot.capture(GameState.path(exe_dir))
    if state_snapshot.present or ctx.state(exe_dir):
        raise OpError(f"{game.title} is already managed by xemfg")
    if getattr(getattr(ctx, "host", None), "name", "") == "windows":
        openfg = openfg_evidence(exe_dir)
        if openfg:
            raise OpError(f"{game.title}: OpenFG is installed ({', '.join(openfg)}); XeMFG Helper does not "
                          "adopt a folder holding another frame-generation setup")
    u = inspect_unmanaged(ctx, game)
    if u is None:
        raise OpError(f"{game.title}: no OptiScaler found to adopt")
    sid = u.matches_set
    if not sid:
        raise OpError(f"{game.title}: the installed files do not match a known set ({'; '.join(u.notes)}). "
                      "Use `xemfg install` to replace them.")
    xs = ctx.manifest.get(sid)
    ip = exe_dir / "OptiScaler.ini"
    if not ip.is_file():
        raise OpError(f"{game.title}: OptiScaler.ini is missing")
    # Read once and keep these exact bytes: the recorded keys and the preview expectation below
    # must describe the same content instead of re-reading the file later.
    ini_snapshot = FileSnapshot.from_content(ip, ip.read_bytes())
    i = ini_mod.Ini(ini_snapshot.content.decode("utf-8", errors="surrogateescape"))
    live_fg = i.get("FrameGen", "FGInput")
    report = ctx.compat(game)
    recommendation = fginput.Decision(report.fg_input, True) if report.fg_input else None
    pref = fgpreference.resolve_fg_preference(
        live=live_fg if fginput.normalize_input(live_fg) else None, recommendation=recommendation)
    fg_input = pref.fg_input or "FSRFG"
    fg_unmanaged = live_fg is not None and fginput.normalize_input(live_fg) is None
    if automatic and (fginput.normalize_input(live_fg) is None or pref.origin != fgpreference.LIVE):
        raise OpError(f"{game.title}: live [FrameGen] FGInput {live_fg!r} is not a supported input")
    if automatic:
        from .autoimport import REQUIRED
        for sec, key, want in REQUIRED:
            if not ini_mod.values_equal(i.get(sec, key), want):
                raise OpError(f"{game.title}: live [{sec}] {key} {i.get(sec, key)!r} is not {want}")
    pairing = fginput.pairing_evidence(ctx.manifest, ctx.manifest.versions_of(sid))
    if automatic:
        dmfg = live_target(i.get("XeFG", "FramerateTargetDMFG"))
        if dmfg is None:
            raise OpError(f"{game.title}: live [XeFG] FramerateTargetDMFG "
                          f"{i.get('XeFG', 'FramerateTargetDMFG')!r} is not a supported target")
    else:
        dmfg = live_target(i.get("XeFG", "FramerateTargetDMFG"))
        if dmfg is None:
            dmfg = ctx.config.dmfg_target
    fsr4, family = "none", ctx.config.gpu_family
    if u.fsr4_variant:
        _, family, d = u.fsr4_variant
        try:
            fsr4 = _choice(d)
        except StopIteration:
            raise OpError(f"{game.title}: FSR4 variant {d!r} is not a known choice") from None
    elif automatic and (exe_dir / UPSCALER_DLL).exists():
        raise OpError(f"{game.title}: {UPSCALER_DLL} is not a recognized FSR4 build; left unmanaged")
    opts = Options(u.proxy, fg_input, fsr4, family, dmfg)
    backend = get_backend()

    files: dict[str, ManagedFile] = {}
    windows = getattr(getattr(ctx, "host", None), "name", "") == "windows"
    if windows:
        # A manual Windows setup did not go through xemfg: its files predate the install record.
        # Record only the components this known set actually pins, as pre-existing ("kept"), so
        # nothing the user already had is claimed for deletion. No original DLL backup is inferred.
        files[u.proxy] = _kept(exe_dir, u.proxy, "optiscaler", u.proxy_sha256)
        plugin_rel = "OptiScaler/plugins/MFGUnlocker.asi"
        if (exe_dir / plugin_rel).is_file():
            files[plugin_rel] = _kept(exe_dir, plugin_rel, "plugin", u.plugin_sha256)
        if u.fsr4_variant and (exe_dir / UPSCALER_DLL).is_file():
            files[UPSCALER_DLL] = _kept(exe_dir, UPSCALER_DLL, "fsr4", u.upscaler_sha256)
    else:
        files[u.proxy] = _added(exe_dir, u.proxy, "optiscaler", backups=_script_backup(exe_dir, u.proxy))
        opti_dir = exe_dir / "OptiScaler"
        for p in sorted(opti_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(exe_dir).as_posix()
                comp = {"OptiScaler/plugins/MFGUnlocker.asi": "plugin", UPSCALER_DLL: "fsr4" if u.fsr4_variant else "nightly",
                        UPSCALER_DLL + ".orig": "fsr4-stock"}.get(rel, "nightly")
                files[rel] = _added(exe_dir, rel, comp)

    owned = backend.owned_ini_keys(opts)
    if automatic:
        # Record only what is really there: a missing key is not invented with a default.
        keys = {s: {k: i.get(s, k) for k in kv if i.get(s, k) is not None} for s, kv in owned.items()}
        keys = {s: kv for s, kv in keys.items() if kv}
    else:
        keys = {s: {k: (i.get(s, k) if i.get(s, k) is not None else v) for k, v in kv.items()}
                for s, kv in owned.items()}
    if fg_unmanaged:
        keys.get("FrameGen", {}).pop("FGInput", None)
    missing = [f"[{s}] {k}" for s, kv in keys.items() for k in kv if i.get(s, k) is None]
    unrecorded = [f"[{s}] {k}" for s, kv in owned.items() for k in kv
                  if automatic and i.get(s, k) is None]
    if windows:
        # The INI existed before adoption. Never mark it as xemfg-created: uninstall must not
        # delete a user file it cannot reconstruct. Record the live values so later key changes
        # can still be put back, while every other line stays untouched.
        ini_bak = None
        original = {s: {k: i.get(s, k) for k in kv} for s, kv in keys.items()}
        ist = IniState(created=False, backup=None, keys=keys, original=original)
    else:
        ini_bak = _script_backup(exe_dir, "OptiScaler.ini")
        ist = IniState(created=ini_bak is None, backup=None, keys=keys, original={})
        if ini_bak:
            files_ini_note = f"OptiScaler.ini existed before; its backup {ini_bak} is kept as the original"
            ist.backup = ini_bak
    dll = dll_override_name(u.proxy)
    writes_launch = getattr(ctx.host, "writes_launch_options", True)
    cur = current_launch_text(ctx, game) if game.launch_target and writes_launch else None
    # Native Windows records no launcher: the proxy loads from the game folder.
    ls = (LaunchState(target=game.launch_target, dll=dll, env={}, had_override=False, original=None, written=cur)
          if writes_launch else LaunchState())

    st = GameState(game_key=game.key, title=game.title, set=sid, options=opts.to_dict(), files=files, ini=ist,
                   launch=ls, adopted=True, history=[{"set": sid, "at": now(), "action": "adopt"}])
    from .apply import _record_components

    _record_components(ctx, st, None, ctx.manifest.versions_of(sid), opts, xs)
    plan = Plan(f"adopt the existing setup in {game.title} as set {sid}", base=exe_dir)
    plan.notes.append(f"OptiScaler {u.optiscaler_version} as {u.proxy}, MFG Unlocker {xs.mfgu_version}, "
                      f"FSR4 {u.fsr4 or 'stock'} -> options: input {fg_input}, fsr4 {fsr4}, target {dmfg}")
    if windows:
        plan.notes.append(f"records {len(files)} files that were already there as xemfg-managed; "
                          "no original DLL backup is assumed or invented")
        plan.notes.append("uninstall leaves those pre-existing files in place; a later update backs "
                          "them up before replacing them, so that update can be restored")
        plan.notes.append("OptiScaler.ini was there before adoption and is not marked for deletion; "
                          "only the recorded keys are managed, its other lines and sections stay yours")
    else:
        plan.notes.append(f"records {len(files)} files as xemfg-managed (uninstall removes them; "
                          f"OptiScaler.ini is {'deleted' if ist.created else 'restored from its backup'})")
        if ini_bak:
            plan.notes.append(files_ini_note)
    if missing:
        plan.warnings.append(f"OptiScaler.ini lacks {', '.join(missing)}; `xemfg repair` will add them")
    if unrecorded:
        plan.notes.append(f"OptiScaler.ini has no {', '.join(unrecorded)}; not recorded and not added")
    if fg_unmanaged:
        plan.warnings.append(f"live FGInput {live_fg!r} is not supported; adopted as unmanaged and left "
                             "unchanged (no automatic recommendation is recorded)")
    if not pairing.verified:
        plan.notes.append("the adopted set is not a verified bundled pairing; automatic DLSSG admission and "
                          "scoped spoof profiles are not available for it")
    if cur is not None and lo.override_mode(cur, dll) is None:
        plan.warnings.append(f"launch option {dll}=n,b is not set; `xemfg repair` will add it")
    plan.notes.append("writes .xemfg/state.json and the registry only; no game or launcher file changes")
    if windows:
        # The recorded hashes and INI values must still be the ones previewed: the expectations
        # are the bytes recognition and the single INI read verified, not a later re-read.
        for rel, mf in files.items():
            if not mf.sha256:
                raise OpError(f"{game.title}: {rel} could not be read")
            plan.expect(exe_dir / rel, sha256=mf.sha256)
        plan.expect_snapshot(ini_snapshot)

    plan.stage_state(st, exe_dir, snapshot=state_snapshot)
    base = ctx.registry
    registry = _register(ctx, game, st, registry=copy.deepcopy(base))
    staged = plan.stage_registry(registry, snapshot=ctx.registry_snapshot_for(base, read_only=True))
    staged.publish = lambda: ctx.publish_registry(registry, staged.data)
    plan.after_targets = [GameState.path(exe_dir), ctx.paths.registry_file]
    ctx.bind_native_gate(plan, game, "adopt")
    return plan


def live_target(value: str | None) -> int | None:
    """A live Dynamic MFG target exactly as written: a whole number of FPS from 1 to 1000.

    Fractions, ``auto`` and other text are never rounded or replaced with a default.
    """
    text = (value or "").strip()
    if not re.fullmatch(r"[0-9]+(?:\.0+)?", text):
        return None
    fps = int(text.split(".")[0])
    return fps if 1 <= fps <= 1000 else None


def _kept(exe_dir: Path, rel: str, comp: str, sha256: str | None = None) -> ManagedFile:
    """A file that predates adoption: tracked for health/update, never removed on uninstall.

    ``sha256`` is the digest recognition verified; when omitted the file is hashed now.
    """
    return ManagedFile("kept", sha256 if sha256 is not None else (sha256_or_none(exe_dir / rel) or ""),
                       None, None, comp)


def _added(exe_dir: Path, rel: str, comp: str, backups: str | None = None) -> ManagedFile:
    sha = sha256_or_none(exe_dir / rel) or ""
    if backups:
        return ManagedFile("replaced", sha, backups, sha256_or_none(exe_dir / backups), comp)
    return ManagedFile("added", sha, None, None, comp)


def _script_backup(exe_dir: Path, name: str) -> str | None:
    """xemfg-linux.sh kept <name>.bak-<timestamp>; the oldest is the original."""
    baks = sorted(exe_dir.glob(f"{name}.bak-*"))
    return baks[0].relative_to(exe_dir).as_posix() if baks else None
