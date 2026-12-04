"""Switch one managed game's frame-generation input by editing only OptiScaler.ini.

The operation is deliberately narrower than install/repair:

* it requires a managed xemfg installation (state, OptiScaler proxy and MFG Unlocker plugin);
* it changes `[FrameGen] FGInput`, scoped `[Spoofing]` keys it owns, and the matching state and
  registry metadata; FSR4 keys, unrelated INI keys and files are left alone;
* it never downloads, copies a binary, writes launch options or repairs another component;
* INI, state and registry are all bound to the exact `FileSnapshot` bytes used for planning and
  staged in one Plan journal. A changed file rejects the plan before mutation; state/registry
  symlinks and INI symlinks are rejected before writes. The journal is the Plan's in-process
  undo list: these checks are not a cross-process lock and a crash is not rolled back automatically.

Explicit FSRFG/FSRFG30/Upscaler choices keep their ordinary behaviour. DLSSG is explicit-only
policy-wise: a plausible manual choice is allowed with a warning, but unsupported API, 32-bit
architecture, anti-cheat and proxy conflicts are independent hard gates. Spoof keys are only
proposed for a verified pairing and a known AMD/NVIDIA physical GPU; uncertain vendor or pairing
gets no new automatic spoofing.

`switch()` reuses `ops.run.run_plan` for the preview/confirm/execute sequence. The only extra step
here is publishing the freshly loaded registry after a successful execution (or invalidating the
cache); a future consolidation could move that hook into the shared runner.
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import fginput as fg
from .. import ini as ini_mod
from ..backends.xemfg import PLUGIN
from ..compat import analyze, pe_machine
from ..context import Context
from ..fginput import DLSSG, DLSSG_ABSENT, DLSSG_MANUAL, DLSSG_UNSUPPORTED, FG_INPUTS
from ..fsutil import sha256_or_none
from ..gpu import Gpu
from ..host import GameWritesBlocked, native_write_blocks
from ..iniownership import OwnedKey, apply_spoof_keys, restore_spoof_keys
from ..migrate import upgrade_registry, upgrade_state
from ..models import Game, Tier
from ..plan import FileSnapshot, Plan, StagedWrite, StalePlanError, TextChange
from ..registry import Entry, Registry
from ..spoofproposal import propose_dlssg_spoof_keys
from ..state import GameState, now
from .common import OpError, require_exe
from .run import run_plan

INI = "OptiScaler.ini"
FG_SECTION = "FrameGen"
FG_INPUT = "FGInput"


@dataclass
class _Prepared:
    plan: Plan
    state: GameState
    registry: Registry
    registry_staged: bool


def _norm(section: str, key: str) -> tuple[str, str]:
    return section.strip().casefold(), key.strip().casefold()


def _find_meta(mapping: dict, section: str, key: str) -> tuple[str | None, str | None]:
    for sec, values in mapping.items():
        if sec.casefold() != section.casefold():
            continue
        for existing in values:
            if existing.casefold() == key.casefold():
                return sec, existing
    return None, None


def _has_meta(mapping: dict, section: str, key: str) -> bool:
    return _find_meta(mapping, section, key)[0] is not None


def _get_meta(mapping: dict, section: str, key: str):
    sec, existing = _find_meta(mapping, section, key)
    return None if sec is None else mapping[sec][existing]


def _set_meta(mapping: dict, section: str, key: str, value) -> None:
    sec, existing = _find_meta(mapping, section, key)
    if sec is None:
        mapping.setdefault(section, {})[key] = value
    else:
        mapping[sec][existing] = value


def _drop_meta(mapping: dict, section: str, key: str) -> None:
    sec, existing = _find_meta(mapping, section, key)
    if sec is None:
        return
    del mapping[sec][existing]
    if not mapping[sec]:
        del mapping[sec]


def _state_meta(state: GameState) -> tuple:
    return (copy.deepcopy(state.options), copy.deepcopy(state.ini.keys),
            copy.deepcopy(state.ini.spoof_ownership), copy.deepcopy(state.ini.original))


def _require_writable(ctx: Context, paths: list[Path]) -> None:
    """Refuse every fginput write on a blocked host or natively on Windows.

    `switch()` stages INI, state and registry itself, so it must run the same gates as the
    shared install/uninstall paths even when only the INI would change. Nothing is written
    when this raises; an empty plan (no-op) never reaches it.
    """
    if not paths:
        return
    ctx.require_game_writes(paths)
    blocks = native_write_blocks([Path(p) for p in paths])
    if blocks:
        raise GameWritesBlocked(blocks)


def _snapshot(path: Path, role: str) -> FileSnapshot:
    if path.is_symlink():
        raise OpError(f"{role} {path} is a symlink; refusing to write through it")
    try:
        return FileSnapshot.capture(path)
    except OSError as e:
        raise OpError(f"cannot read {role} {path}: {e}") from None


def _verify_snapshot(snapshot: FileSnapshot) -> None:
    """Reject a metadata file that changed after the snapshot the plan was built from."""
    if snapshot.path.is_symlink():
        raise StalePlanError(f"{snapshot.path} became a symlink since the plan was built; rebuild the preview")
    if snapshot.present:
        if sha256_or_none(snapshot.path) != snapshot.sha256:
            raise StalePlanError(f"{snapshot.path} changed since the plan was built; rebuild the preview")
    elif snapshot.path.exists():
        raise StalePlanError(f"{snapshot.path} appeared since the plan was built; rebuild the preview")


def _load_state(ctx: Context, exe_dir: Path) -> tuple[GameState, FileSnapshot]:
    path = GameState.path(exe_dir)
    snapshot = _snapshot(path, "state file")
    state = GameState.load(exe_dir, snapshot=snapshot)
    if state is None:
        raise OpError(f"not installed by xemfg (no {path})")
    state = upgrade_state(state, ctx.manifest)
    if state is None:  # pragma: no cover - upgrade_state returns the same object or None
        raise OpError(f"not installed by xemfg (no {path})")
    return state, snapshot


def _load_registry(ctx: Context) -> tuple[Registry, FileSnapshot]:
    path = ctx.paths.registry_file
    snapshot = _snapshot(path, "registry")
    registry = Registry.load(path, snapshot=snapshot)
    return upgrade_registry(registry, ctx.manifest), snapshot


def _read_ini(exe_dir: Path, state: GameState) -> tuple[Path, FileSnapshot, str]:
    path = exe_dir / (state.ini.path or INI)
    snapshot = _snapshot(path, "OptiScaler.ini")
    if not snapshot.present:
        raise OpError(f"{path} is missing; run `xemfg repair` before switching the FG input")
    text = snapshot.content.decode("utf-8", errors="surrogateescape")
    return path, snapshot, text


def _managed_proxy(state: GameState, exe_dir: Path, report) -> str:
    proxy = state.options.get("proxy") or ""
    if not proxy:
        proxy = next((rel for rel, mf in state.files.items() if mf.component == "optiscaler"), "")
    if not proxy:
        raise OpError("not installed by xemfg (no managed OptiScaler proxy recorded)")
    proxy_path = Path(proxy)
    if proxy_path.is_absolute() or len(proxy_path.parts) != 1 or proxy in (".", ".."):
        raise OpError(f"recorded OptiScaler proxy {proxy!r} is not a plain file name")
    if not (exe_dir / proxy).is_file():
        raise OpError(f"{proxy} is missing from the game folder; run `xemfg repair`")
    if not (exe_dir / PLUGIN).is_file():
        raise OpError(f"{PLUGIN} is missing from the game folder; run `xemfg repair`")
    if any(fp.name == proxy for fp in report.foreign_proxies):
        raise OpError(f"{proxy} belongs to another mod now; xemfg will not write through it "
                      "(run `xemfg repair` after resolving the conflict)")
    if report.optiscaler_proxy and report.optiscaler_proxy != proxy:
        raise OpError(f"OptiScaler is also present as {report.optiscaler_proxy}; use one managed "
                      f"proxy ({proxy}) before switching the FG input")
    return proxy


def _installed_versions(state: GameState) -> dict[str, str]:
    out = {}
    for kind in ("nightly", "optiscaler", "mfgu"):
        version = (state.components.get(kind) or {}).get("version")
        if version:
            out[kind] = version
    return out


def pairing_evidence(*args, **kwargs):
    """Indirection over the pure policy function so callers/tests can replace the bundled check."""
    return fg.pairing_evidence(*args, **kwargs)


def evaluate(*args, **kwargs):
    return fg.evaluate(*args, **kwargs)


def hint_for(gpu):
    return fg.hint_for(gpu)


def normalize_input(value: str | None) -> str | None:
    return fg.normalize_input(value)


def _pairing(ctx: Context, state: GameState, exe_dir: Path, proxy: str):
    hashes = {}
    optiscaler_hash = sha256_or_none(exe_dir / proxy)
    if optiscaler_hash:
        hashes["optiscaler"] = optiscaler_hash
    mfgu_hash = sha256_or_none(exe_dir / PLUGIN)
    if mfgu_hash:
        hashes["mfgu_dll"] = mfgu_hash
    return pairing_evidence(ctx.manifest, _installed_versions(state), hashes)


def _physical_gpu(ctx: Context) -> tuple[Gpu | None, str]:
    selection = ctx.gpu_selection()
    return selection.gpu, selection.reason


def _dlssg_gates(game: Game, report, decision, proxy: str) -> None:
    if decision.dlssg_support == DLSSG_ABSENT or not report.evidence.dlss_framegen:
        raise OpError(f"{game.title}: no game-local DLSS frame generation evidence to switch to")
    if decision.dlssg_support == DLSSG_UNSUPPORTED:
        detail = "; ".join(decision.blockers or decision.reasons) or "unsupported DLSSG configuration"
        raise OpError(f"{game.title}: DLSSG is not supported here: {detail}")
    if report.anti_cheat:
        raise OpError(f"{game.title}: anti-cheat ({', '.join(report.anti_cheat)}) found; "
                      "xemfg does not switch to DLSSG there")
    if game.exe is not None and pe_machine(game.exe) == 0x14C:
        raise OpError(f"{game.title}: the game is 32-bit; DLSSG needs a 64-bit build")
    apis = set(report.graphics_api)
    if apis and not apis & {"d3d12", "vulkan"}:
        raise OpError(f"{game.title}: DLSSG needs DirectX 12 or Vulkan (found {'/'.join(sorted(apis))})")
    if any(fp.name == proxy for fp in report.foreign_proxies):
        raise OpError(f"{game.title}: {proxy} belongs to another mod now; DLSSG would write through it")
    if report.optiscaler_proxy and report.optiscaler_proxy != proxy:
        raise OpError(f"{game.title}: another OptiScaler proxy ({report.optiscaler_proxy}) is present; "
                      "only one managed proxy may carry the DLSSG route")
    if report.tier == Tier.INCOMPATIBLE:
        detail = "; ".join(report.reasons) or "the game is not compatible"
        raise OpError(f"{game.title}: DLSSG is not offered here: {detail}")


def _spoof_changes(state: GameState, text: str, choice: str, vendor: str, pairing, graphics_apis):
    """Apply/restore scoped spoof keys and return the new text plus metadata diagnostics."""
    try:
        records = tuple(OwnedKey(**raw) for raw in state.ini.spoof_ownership)
    except (TypeError, ValueError) as e:  # malformed metadata from a hand-edited state.json
        raise OpError(f"invalid spoof ownership metadata in state.json: {e}") from None

    proposal = propose_dlssg_spoof_keys(vendor=vendor, pairing=pairing, fg_input=choice,
                                        graphics_apis=graphics_apis)
    proposed = proposal.as_mapping()
    wanted = {_norm(section, key) for section, values in proposed.items() for key in values}
    obsolete = tuple(r for r in records if _norm(r.section, r.key) not in wanted)
    active = tuple(r for r in records if _norm(r.section, r.key) in wanted)

    restored = restore_spoof_keys(text, obsolete) if obsolete else None
    base = restored.text if restored is not None else text
    applied = apply_spoof_keys(base, proposed, active) if proposed else None

    new_text = applied.text if applied is not None else base
    new_records = applied.records if applied is not None else ()
    kept = {_norm(r.section, r.key) for r in new_records}
    released = list(obsolete) + [r for r in active if _norm(r.section, r.key) not in kept]

    conflicts = list(restored.conflicts if restored is not None else ())
    notes = list(restored.notes if restored is not None else ())
    if applied is not None:
        conflicts += list(applied.conflicts)
        notes += list(applied.notes)

    if released:
        for record in released:
            _drop_meta(state.ini.keys, record.section, record.key)
            _drop_meta(state.ini.original, record.section, record.key)
    for record in new_records:
        _set_meta(state.ini.keys, record.section, record.key, record.last_write)
        if not _has_meta(state.ini.original, record.section, record.key):
            _set_meta(state.ini.original, record.section, record.key, record.original)
    state.ini.spoof_ownership = [asdict(r) for r in new_records]
    return new_text, proposal, conflicts, notes


def _update_registry(game: Game, state: GameState, registry: Registry) -> bool:
    entry = registry.get(game.key)
    options = copy.deepcopy(state.options)
    if entry is None:
        registry.entries[game.key] = Entry(
            key=game.key, title=game.title, source=game.source.value, exe=str(game.exe),
            exe_dir=str(game.exe.parent), exe_sha256=sha256_or_none(game.exe), set=state.set,
            options=options, files={k: v.sha256 for k, v in state.files.items()},
            appid=game.appid, gameid=game.gameid, runner=game.runner,
            launch_target=game.launch_target, status="installed",
            previous_sets=list(state.previous_sets), installed_at=state.installed_at,
            updated_at=now(), adopted=state.adopted, components=copy.deepcopy(state.components),
        )
        return True
    if entry.options == options:
        return False
    entry.options = options
    entry.updated_at = now()
    return True


def _prepare(ctx: Context, game: Game, choice: str) -> _Prepared:
    exe_dir = require_exe(game)
    canonical = normalize_input(choice)
    if canonical is None:
        raise OpError(f"unsupported FG input {choice!r}; expected one of {', '.join(FG_INPUTS)}")

    state, state_snapshot = _load_state(ctx, exe_dir)
    registry, registry_snapshot = _load_registry(ctx)
    ini_path, ini_snapshot, text = _read_ini(exe_dir, state)
    meta_before = _state_meta(state)

    report = analyze(game, ctx.manifest.optiscaler_hashes(), ctx.manifest.cyboman_by_hash())
    gpu, gpu_reason = _physical_gpu(ctx)
    hint = hint_for(gpu)
    proxy = _managed_proxy(state, exe_dir, report)
    pairing = _pairing(ctx, state, exe_dir, proxy)
    decision = evaluate(report.evidence, hint, pairing)

    if canonical == DLSSG:
        _dlssg_gates(game, report, decision, proxy)

    plan = Plan(f"switch FG input to {canonical} for {game.title}", base=exe_dir)
    plan.notes.append(f"GPU: {gpu.describe() if gpu is not None else gpu_reason}")
    if proxy not in state.files:
        plan.warnings.append(f"{proxy} is not recorded as an xemfg-managed file; the switch only changes INI/metadata")
    if PLUGIN not in state.files:
        plan.warnings.append(f"{PLUGIN} is not recorded as an xemfg-managed file; run `xemfg repair` if FG is broken")
    if canonical == DLSSG:
        plan.notes.append(f"component pairing: {pairing.id or 'not verified'}"
                          + (f" ({'; '.join(pairing.notes)})" if pairing.notes else ""))
        plan.warnings.append("runtime unverified: check that the selected input, XeFG output, "
                            "generated frames and HUD work in this game")
        if decision.dlssg_support == DLSSG_MANUAL:
            detail = "; ".join(decision.blockers or decision.reasons) or "not admitted automatically"
            plan.warnings.append("DLSSG is a manual choice here: " + detail)
        if not hint.known:
            plan.warnings.append("the physical GPU vendor is not resolved; no DLSSG spoof keys will be proposed")
        if not pairing.verified:
            plan.warnings.append("the installed component pairing is not verified; no new spoof keys will be applied")
        plan.warnings.extend(decision.warnings)
    else:
        if decision.fg_input != canonical:
            plan.warnings.append(f"the game evidence does not currently recommend {canonical}; "
                                 "the explicit switch is still honoured")
        plan.warnings.append("runtime unverified: check the selected input in this game")

    settings = ini_mod.Ini(text)
    live = settings.get(FG_SECTION, FG_INPUT)
    if live is not None and live.strip().casefold() == canonical.casefold():
        plan.notes.append(f"FGInput already reads {live!r}; its spelling is preserved")
    else:
        plan.notes.append(f"FGInput: {live!r} -> {canonical}")
    output = settings.get(FG_SECTION, "FGOutput")
    if output is None or output.strip().casefold() != "xefg":
        plan.warnings.append(f"[FrameGen] FGOutput is {output!r}, not XeFG; the switch only changes FGInput")
    plugins = settings.get("Plugins", "LoadAsiPlugins")
    if plugins is None or plugins.strip().casefold() not in ("true", "1"):
        plan.warnings.append(f"[Plugins] LoadAsiPlugins is {plugins!r}; the MFG Unlocker plugin may not load")

    new_text, proposal, conflicts, notes = _spoof_changes(
        state, text, canonical, hint.vendor, pairing, report.graphics_api)
    if proposal.applies:
        plan.notes.append(f"spoof profile {proposal.profile}: "
                          + ", ".join(f"[{k.section}] {k.key}={k.value}" for k in proposal.keys))
    elif canonical == DLSSG:
        plan.notes.append("no spoof proposal: " + "; ".join(proposal.reasons))
    plan.warnings.extend(conflicts)
    plan.notes.extend(n for n in notes if n not in plan.notes)

    if normalize_input(live) != canonical:
        edited = ini_mod.Ini(new_text)
        edited.set(FG_SECTION, FG_INPUT, canonical)
        new_text = edited.text()

    # FGInput is now xemfg's; a newly owned key keeps the first value seen in the file.
    if not _has_meta(state.ini.keys, FG_SECTION, FG_INPUT):
        if not _has_meta(state.ini.original, FG_SECTION, FG_INPUT):
            _set_meta(state.ini.original, FG_SECTION, FG_INPUT, live)
        _set_meta(state.ini.keys, FG_SECTION, FG_INPUT, canonical)
    else:
        recorded = _get_meta(state.ini.keys, FG_SECTION, FG_INPUT)
        # Keep an already-recorded equivalent spelling so a case-only difference stays a no-op.
        _set_meta(state.ini.keys, FG_SECTION, FG_INPUT,
                  recorded if normalize_input(recorded) == canonical else canonical)
    recorded_option = state.options.get("fg_input")
    state.options["fg_input"] = (recorded_option if normalize_input(recorded_option) == canonical
                                 else canonical)

    if state.ini.generated_sha256:
        import hashlib
        if ini_snapshot.sha256 == state.ini.generated_sha256:
            state.ini.generated_sha256 = hashlib.sha256(new_text.encode("utf-8", errors="surrogateescape")).hexdigest()
        else:
            state.ini.generated_sha256 = None
    state_changed = _state_meta(state) != meta_before
    if state_changed:
        state.updated_at = now()
    registry_changed = _update_registry(game, state, registry)

    # A switch that changes only the INI still bypasses the registry/state writers' own native
    # Windows interlock. Gate the exact writes this plan would make, before anything is staged.
    writes = [ini_path] if new_text != text else []
    if state_changed:
        writes.append(state_snapshot.path)
    if registry_changed:
        writes.append(registry_snapshot.path)
    _require_writable(ctx, writes)

    # The plan derived INI/metadata decisions from these exact bytes. Bind all three files, even
    # when only one of them changes, so a concurrent overlay cannot be silently overwritten.
    for snapshot in (ini_snapshot, state_snapshot, registry_snapshot):
        _verify_snapshot(snapshot)
        plan.expect_snapshot(snapshot)

    if new_text != text:
        plan.stage(StagedWrite(ini_path, new_text.encode("utf-8", errors="surrogateescape"),
                               note="FGInput"), snapshot=ini_snapshot)
        plan.texts.append(TextChange(ini_path.name, ini_mod.unified_diff(text, new_text, ini_path.name)))
    if state_changed:
        plan.stage_state(state, exe_dir, snapshot=state_snapshot)
    if registry_changed:
        staged = plan.stage_registry(registry, snapshot=registry_snapshot)
        # Also publish for callers that execute build_switch() directly (TUI).
        staged.publish = lambda: setattr(ctx, "_registry", registry)
    ctx.bind_native_gate(plan, game, "fg-input")
    return _Prepared(plan, state, registry, registry_staged=registry_changed)


def build_switch(ctx: Context, game: Game, choice: str) -> Plan:
    """Describe an INI-only FG-input switch without writing files or changing install metadata."""
    return _prepare(ctx, game, choice).plan


def switch(ctx: Context, game: Game, choice: str, dry_run: bool = False, yes: bool = False) -> bool:
    """Apply an INI-only FG-input switch. Returns True for a successful, dry or no-op run."""
    try:
        prepared = _prepare(ctx, game, choice)
    except BaseException:
        ctx._registry = None
        raise
    plan = prepared.plan
    try:
        done = run_plan(ctx, plan, dry_run, yes)
    except BaseException:
        ctx._registry = None
        raise
    if done:
        ctx._registry = prepared.registry if prepared.registry_staged else None
    else:
        # Nothing was executed (dry run, cancel or no-op): the freshly loaded registry must not
        # be published as if it were on disk.
        ctx._registry = None
    return done or dry_run or plan.empty
