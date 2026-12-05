"""Build plans that bring a game to a set: install, reinstall, update, rollback, repair."""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable

from .. import fginput, fgpreference, ini as ini_mod, iniownership, spoofproposal
from .. import launchopts as lo
from ..backends import get_backend
from ..backends.base import Options, Placement
from ..backends.xemfg import UPSCALER_DLL
from ..context import Context
from ..fsutil import sha256_file, sha256_or_none
from ..launchers import faugus_writer, steam_writer
from ..launchers.session import LaunchChange, LauncherSession, target_for
from .. import fsr4, fsr4choice
from ..gpu import PROFILES, GpuChoice, Profile
from ..manifest import FILE_COMPONENTS
from ..models import Game, Tier
from ..mods import KIND_LABELS, cyboman_build
from ..plan import Plan, TextChange
from ..platform import dll_override_name
from ..registry import Entry, Registry
from ..state import STATE_DIR, GameState, IniState, LaunchState, ManagedFile, now
from .common import (ConflictError, OpError, conflict_message, free_proxies, proxy_owner, require_exe,
                     taken_proxies)

INI = "OptiScaler.ini"


@dataclass
class Request:
    """What the user asked for. None = use the recorded value / the default."""

    fg_input: str | None = None
    proxy: str | None = None
    fsr4: str | None = None
    dmfg_target: int | None = None
    dmfg_auto: bool = False
    gpu_spoof: bool | None = None
    set_id: str | None = None
    allow_anticheat: bool = False
    force_tier: bool = False  # explicit --input on a DLSS-FG-only/unknown game
    mode: str = "install"  # install | update | rollback | repair
    reset_ini: bool = False
    fsr4_explicit: bool = False
    versions: dict[str, str] | None = None  # component -> version to install (overrides the defaults)
    allow_unverified: bool = False  # a mix upstream does not document, without asking again
    replace_kept: bool = False  # replace a DLL the user put into OptiScaler's FSR4 slot
    auto_proxy: bool = False  # proxy name taken by another mod: use the first free one instead of asking
    gpu_choice: GpuChoice = field(default_factory=GpuChoice)  # this operation's PCI pick (never persisted here)


@dataclass
class Prepared:
    game: Game
    plan: Plan
    opts: Options
    set_id: str
    needs_download: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    unverified: list[str] = field(default_factory=list)  # why the mix is not one upstream documents


def _timestamp() -> str:
    return now().replace(":", "").replace("-", "")


def _preferred_proxy(ctx: Context, game: Game, req: Request, rec: Options | None) -> str:
    if req.proxy:
        return req.proxy
    if rec:
        return rec.proxy
    if (report := ctx.compat(game)).optiscaler_proxy and report.optiscaler_proxy.endswith(".dll"):
        return report.optiscaler_proxy  # reuse the name an existing OptiScaler already has
    return ctx.config.default_proxy


def _loader_in_place(exe_dir: Path, name: str, xset) -> bool:
    """The target OptiScaler build already sits under this name, so no loader is copied."""
    want = xset.optiscaler.sha256
    return bool(want) and sha256_or_none(exe_dir / name) == want


def loader_candidates(ctx: Context, game: Game) -> list[str]:
    """Loader names a default install would copy beside the exe. Reads only; downloads nothing.

    Empty when no loader would be copied (or no name is free). Several names mean the preferred one
    belongs to another mod and the install asks which free one to use.
    """
    exe_dir = require_exe(game)
    req = Request()
    state = ctx.state(exe_dir)
    name = _preferred_proxy(ctx, game, req, Options.from_dict(state.options) if state else None)
    if _loader_in_place(exe_dir, name, ctx.manifest.compose(target_versions(ctx, state, req))):
        return []
    osh = ctx.manifest.optiscaler_hashes()
    if proxy_owner(exe_dir, name, osh) in (None, "optiscaler"):
        return [name]
    return free_proxies(exe_dir, osh, skip=name) if state is None else []


def resolve_options(ctx: Context, game: Game, req: Request, state: GameState | None) -> Options:
    rec = Options.from_dict(state.options) if state else None
    cfg = ctx.config
    proxy = _preferred_proxy(ctx, game, req, rec)
    try:
        choice = fsr4choice.parse(req.fsr4 or (rec.fsr4 if rec else cfg.fsr4))
    except fsr4choice.ChoiceError as e:
        raise OpError(str(e)) from None
    explicit = bool(req.fsr4_explicit)
    new_choice = rec is None or explicit or req.mode == "install"
    profile_key = rec.gpu_profile if rec else ""
    family = rec.gpu_family if rec else cfg.gpu_family
    fallback = ""
    if new_choice and choice.kind in ("official", "cyboman"):
        p = _recorded_profile(rec, req)
        try:
            if p is None:
                p = fsr4_profile(ctx, choice, explicit=explicit, gpu_choice=req.gpu_choice)
            if p is not None and choice.kind == "official" and not explicit:
                try:
                    _official_for(ctx, choice, p)  # the default only stays official when one fits
                except OpError as e:
                    raise _NoProfile(str(e)) from e
        except _NoProfile as e:
            if explicit:
                raise
            choice, fallback = _implicit_fallback(game, state, str(e))
            p = None
        if p is not None:
            profile_key, family = p.key, p.cyboman or family
        else:
            profile_key = ""
    elif not profile_key and choice.kind == "official":  # an install from before GPU detection
        try:
            p = fsr4_profile(ctx, choice, explicit=False, gpu_choice=req.gpu_choice)
        except _NoProfile:
            p = None
        if p is not None:
            profile_key = p.key
    if req.gpu_spoof is not None:
        selected = ctx.gpu_selection(req.gpu_choice.slot).gpu
        if selected is None or not selected.amd:
            raise OpError("GPU spoofing is available only for a selected AMD GPU")
    spoof = req.gpu_spoof if req.gpu_spoof is not None else (rec.gpu_spoof if rec else None)
    if rec is None and spoof is None and not (require_exe(game) / INI).exists():
        selected = ctx.gpu_selection(req.gpu_choice.slot).gpu
        if selected is not None and selected.amd:
            spoof = False
    auto = req.dmfg_auto or (rec is None and req.dmfg_target is None and getattr(cfg, "dmfg_mode", "manual") == "auto")
    inherited_target = None
    if rec is None and req.dmfg_target is None and not req.dmfg_auto:
        from .adopt import live_target
        try:
            live_ini = ini_mod.Ini(ini_mod.read_text(require_exe(game) / INI))
            inherited_target = live_target(live_ini.get("XeFG", "FramerateTargetDMFG"))
        except (OSError, ValueError):
            pass
        if inherited_target is not None:
            auto = False
    from ..display import resolve
    target = resolve(cfg)[0] if auto else (
        req.dmfg_target if req.dmfg_target is not None else rec.dmfg_target if rec else inherited_target if inherited_target is not None else cfg.dmfg_target)
    return Options(
        proxy=proxy, fg_input="", fsr4=str(choice), gpu_family=family,
        dmfg_target=target, dmfg_mode="auto" if auto else (rec.dmfg_mode if rec and req.dmfg_target is None else "manual"),
        gpu_spoof=spoof,
        allow_anticheat=req.allow_anticheat or (rec.allow_anticheat if rec else False),
        gpu_profile=profile_key, fsr4_fallback=fallback,
    )


class _NoProfile(OpError):
    """No official/cyboman DLL fits what is selected; an implicit default falls back, an explicit one fails."""


def _recorded_profile(rec: Options | None, req: Request) -> "Profile | None":
    """Maintenance keeps the profile the recorded choice was made for, even if the selected GPU changed.

    A new FSR4 request (`fsr4_explicit`) is not maintenance: it is validated against the GPU selected now.
    """
    if rec is None or rec.gpu_profile not in PROFILES or req.fsr4_explicit:
        return None
    if req.mode in ("update", "rollback", "repair", "install"):
        return PROFILES[rec.gpu_profile]
    return None


def fsr4_profile(ctx: Context, choice, *, explicit: bool, gpu_choice: GpuChoice | None = None) -> "Profile":
    """The GPU class an official or cyboman DLL is chosen for.

    Several GPUs: ask once and keep the answer in the operation's `gpu_choice` (shared by preview and
    rebuild). A non-AMD card, an unknown chip or a GPU with no FSR4 model has no profile: `explicit`
    choices fail (`_NoProfile`), the implicit default falls back to the nightly's own DLL. A configured
    PCI slot that is gone stays unresolved.
    """
    from ..gpu import override_warning

    picked = gpu_choice if gpu_choice is not None else GpuChoice()
    sel = ctx.gpu_selection(picked.slot)
    if sel.needs_choice:
        i = ctx.ui.pick("Which GPU do your games run on?", [g.describe() for g in sel.choices])
        if i is None:
            raise OpError(f"{sel.reason}. Run `xemfg gpu --pick`, or pass --fsr4 nightly")
        picked.slot = sel.choices[i].slot  # scoped to this operation's GpuChoice
        sel = ctx.gpu_selection(picked.slot)
    g = sel.gpu
    if g is None:
        raise _NoProfile(f"{sel.reason}; xemfg needs to know the GPU to pick an FSR4 DLL (or pass --fsr4 nightly)")
    if not g.amd and not g.override:
        raise _NoProfile(f"{g.vendor} {g.pci_id} is not an AMD GPU, so no official or cyboman FSR4 DLL fits. "
                         "Pass --fsr4 nightly to use OptiScaler's own DLL")
    if not g.known and not g.override:
        raise _NoProfile(f"xemfg does not know this GPU ({g.describe()}) and will not guess which FSR4 DLL fits. "
                         "Pass --fsr4 nightly to use OptiScaler's own DLL, or `xemfg gpu --override <profile>`")
    p = g.profile
    if p.model is None:
        raise _NoProfile(f"{p.label}: {p.note or 'no FSR4 for this GPU'}. Pass --fsr4 nightly")
    if choice.kind == "cyboman" and p.cyboman is None:
        raise _NoProfile(f"cyboman's DLLs are not offered for {p.label}: {p.note}")
    if (w := override_warning(g)):
        ctx.ui.warn(w)
    return p


def _implicit_fallback(game: Game, state, reason: str) -> tuple[fsr4choice.Choice, str]:
    """What an implicit default becomes when no official/cyboman DLL fits: keep a DLL already there, else nightly."""
    slot = game.exe.parent / UPSCALER_DLL if game.exe else None
    rec = state.files.get(UPSCALER_DLL) if state else None
    pre_existing = bool(slot and slot.is_file() and (rec is None or rec.action == "kept"))
    if pre_existing:
        return fsr4choice.Choice("keep"), f"{reason}; keeping the DLL already in OptiScaler's FSR4 slot"
    return fsr4choice.Choice("nightly"), f"{reason}; using the FSR4 DLL from the bundled OptiScaler nightly"


def gpu_profile_for(ctx: Context, choice, gpu_choice: GpuChoice | None = None) -> "Profile":
    """The GPU class an official or cyboman DLL is chosen for; never falls back (explicit choices)."""
    return fsr4_profile(ctx, choice, explicit=True, gpu_choice=gpu_choice)


def check_tier(ctx: Context, game: Game, req: Request) -> list[str]:
    """Refuse hard compatibility gates; DLSSG/unknown-API admission is decided after FG evaluation."""
    r = ctx.compat(game)
    warnings = list(r.warnings)
    if r.tier == Tier.INCOMPATIBLE:
        only_ac = r.anti_cheat and r.reasons and r.reasons[0].startswith("anti-cheat")
        if only_ac and req.allow_anticheat:
            warnings.append(f"ANTI-CHEAT OVERRIDE: {', '.join(r.anti_cheat)} may ban accounts in online modes")
        else:
            hint = " (use --allow-anticheat only for offline single-player)" if only_ac else ""
            raise OpError(f"{game.title}: not compatible - {'; '.join(r.reasons)}{hint}")
    return warnings


def target_versions(ctx: Context, state: GameState | None, req: Request) -> dict[str, str]:
    """Component versions to install: install takes the newest known; the other modes keep what the game has.

    Explicit `req.versions` (update, rollback, pin) win; a pairing id (`req.set_id`) means all of its components.
    """
    m = ctx.manifest
    if req.set_id:
        base = m.versions_of(req.set_id)
    elif state is not None and req.mode != "install" and state.components:
        base = {k: state.components[k]["version"] for k in FILE_COMPONENTS if k in state.components}
        fsr = state.components.get("fsr4", {})
        if fsr.get("kind") == "cyboman" and fsr.get("version"):
            base["cyboman"] = fsr["version"]
    elif state is not None and req.mode != "install" and state.set in m.pairings:
        base = m.versions_of(state.set)
    else:
        base = m.newest()
    if "cyboman" not in base and m.newest().get("cyboman"):
        base["cyboman"] = m.newest()["cyboman"]
    base.update(req.versions or {})
    return base


@dataclass
class FgChoice:
    """The resolved FG input, its provenance, and the scoped spoof proposal for this operation."""

    preference: fgpreference.FgPreference | None
    decision: fginput.Decision | None
    gpu: fginput.GpuHint
    proposal: spoofproposal.SpoofProposal
    live: str | None
    managed: bool
    recorded_input: str
    warnings: list[str] = field(default_factory=list)

    @property
    def fg_input(self) -> str | None:
        return self.preference.fg_input if self.preference else None


def read_live_fg(exe_dir: Path) -> str | None:
    """The raw live FGInput, or None when the file or key is missing. Read before reset/uninstall."""
    path = exe_dir / INI
    if not path.is_file():
        return None
    return ini_mod.Ini(ini_mod.read_text(path)).get("FrameGen", "FGInput")


def _fg_vendor_changes_decision(report, pairing: fginput.PairingEvidence) -> bool:
    """True when AMD, NVIDIA and Intel would not make the same automatic choice."""
    outcomes = set()
    for vendor_id in (0x1002, 0x10DE, 0x8086):
        d = fginput.evaluate(report.evidence, fginput.gpu_hint(vendor_id), pairing)
        outcomes.add((d.automatic, d.fg_input))
    return len(outcomes) > 1


def _fg_recommendation(decision: fginput.Decision | None) -> fginput.Decision | None:
    return decision if decision is not None and decision.admitted else None


def _dlss_pair_conflict(report, decision: fginput.Decision) -> str | None:
    """The duplicate Streamline-pair conflict when the selected DLSS route needs one pair.

    `compat` keeps this out of `report.warnings` for a native-FSR game; a DLSSG selection still
    needs one unique pair, so surface it unless the decision or the report already says it.
    """
    if any(fginput.STREAMLINE_PAIR_AMBIGUITY in b for b in decision.blockers):
        return None
    for conflict in report.evidence_conflicts:
        if not conflict.startswith(fginput.STREAMLINE_PAIR_AMBIGUITY):
            continue
        line = f"DLSS evidence conflict: {conflict}"
        return None if line in report.warnings else line
    return None


def _resolve_gpu_hint(ctx: Context, req: Request, game: Game,
                      warnings: list[str]) -> fginput.GpuHint:
    """The physical adapter's vendor for FG, scoped to this operation; never a stale slot guess."""
    sel = ctx.gpu_selection(req.gpu_choice.slot)
    if sel.needs_choice:
        i = ctx.ui.pick("Which GPU do your games run on?", [g.describe() for g in sel.choices])
        if i is None:
            raise OpError(f"{game.title}: {sel.reason}. Run `xemfg gpu --pick`.")
        req.gpu_choice.slot = sel.choices[i].slot
        sel = ctx.gpu_selection(req.gpu_choice.slot)
    if sel.gpu is None:
        warnings.append(f"FG input: {sel.reason}; DLSSG stays manual without a physical vendor")
        return fginput.GpuHint()
    return fginput.hint_for(sel.gpu)


def resolve_fg(ctx: Context, game: Game, req: Request, state: GameState | None, report,
               pairing: fginput.PairingEvidence, *, clean_repair: bool = False) -> FgChoice:
    """Apply explicit > recognized live > recorded > evaluator recommendation.

    Target versions and the pairing must already be resolved. Swap operations keep FG settings
    untouched and do not evaluate vendor-dependent choices.
    """
    exe_dir = require_exe(game)
    live = read_live_fg(exe_dir)
    recorded = state.options.get("fg_input") if state else None
    maintenance = req.mode in ("update", "rollback", "repair")
    preserve_live = maintenance or req.reset_ini or clean_repair
    live_arg = live
    if not preserve_live and fginput.normalize_input(live) is None:
        live_arg = None  # a new install replaces an unknown pre-existing token

    warnings: list[str] = []
    if req.mode == "swap":
        if live is not None:
            recognized = fginput.normalize_input(live)
            if recognized:
                known, managed = recognized, True
            else:
                known = (fginput.normalize_input(recorded)
                         or fginput.normalize_input(report.fg_input) or "")
                managed = False  # preserve an unmanaged live token; do not let swap replay it
        else:
            known = (fginput.normalize_input(recorded) or fginput.normalize_input(report.fg_input) or "")
            managed = bool(known)
        return FgChoice(None, None, fginput.GpuHint(), spoofproposal.SpoofProposal(None), live,
                        managed, known, warnings)

    unknown = fginput.evaluate(report.evidence, fginput.GpuHint(), pairing)
    try:
        pref = fgpreference.resolve_fg_preference(
            explicit=req.fg_input, live=live_arg, recorded=recorded,
            recommendation=_fg_recommendation(unknown), reset=req.reset_ini, clean_repair=clean_repair)
    except fgpreference.FgPreferenceError as e:
        raise OpError(str(e)) from None
    if pref.blocked:
        raise OpError(f"{game.title}: {pref.blocked}")

    # A known non-DLSSG choice does not need a vendor. DLSSG needs one only when a verified
    # proposal can use it; an unverified pairing stays manual without a new recipe.
    needs_gpu = (pref.fg_input == fginput.DLSSG and pairing.verified) or (
        pref.fg_input is None and not pref.unmanaged and bool(unknown.candidates)
        and _fg_vendor_changes_decision(report, pairing))
    decision = unknown
    gpu = fginput.GpuHint()
    if needs_gpu:
        gpu = _resolve_gpu_hint(ctx, req, game, warnings)
        decision = fginput.evaluate(report.evidence, gpu, pairing)
        try:
            pref = fgpreference.resolve_fg_preference(
                explicit=req.fg_input, live=live_arg, recorded=recorded,
                recommendation=_fg_recommendation(decision), reset=req.reset_ini,
                clean_repair=clean_repair)
        except fgpreference.FgPreferenceError as e:
            raise OpError(str(e)) from None
        if pref.blocked:
            raise OpError(f"{game.title}: {pref.blocked}")

    if pref.unmanaged:
        warnings.append(f"live FGInput {pref.live_token!r} is not supported; left unchanged "
                        "and no new spoof keys are applied")
    elif pref.origin == fgpreference.RECOMMENDATION and pref.fg_input == fginput.DLSSG:
        warnings.append("FG input chosen by the evaluator; runtime behaviour is not verified")

    if pref.selected and pref.fg_input == fginput.DLSSG:
        support = decision.dlssg_support
        if support in (fginput.DLSSG_ABSENT, fginput.DLSSG_UNSUPPORTED):
            detail = "; ".join(decision.blockers or decision.reasons) or "no DLSSG route"
            raise OpError(f"{game.title}: DLSSG is not supported here: {detail}")
        if support == fginput.DLSSG_MANUAL:
            warnings.append("DLSSG is a manual/uncertain choice: "
                            + ("; ".join(decision.blockers) or "verify it at runtime"))
        elif pref.origin != fgpreference.RECOMMENDATION:
            warnings.append("DLSSG is a recorded/explicit choice, not a new automatic recommendation")
        pair_conflict = _dlss_pair_conflict(report, decision)
        if pair_conflict:
            warnings.append(pair_conflict)

    proposal = spoofproposal.SpoofProposal(None)
    if pref.selected and pref.fg_input == fginput.DLSSG:
        proposal = spoofproposal.propose_dlssg_spoof_keys(
            vendor=gpu.vendor, pairing=pairing, fg_input=pref.fg_input,
            graphics_apis=report.evidence.graphics_apis)
        if not proposal.applies:
            warnings.append("FG spoof: no scoped DLSSG profile was applied ("
                            + "; ".join(proposal.reasons) + ")")

    if pref.selected:
        recorded_input = pref.fg_input
    else:
        recorded_input = fginput.normalize_input(recorded) or ""
    return FgChoice(pref, decision, gpu, proposal, live, pref.selected, recorded_input, warnings)


def admit_fg(game: Game, req: Request, report, fg: FgChoice) -> None:
    """Hard gates after evaluation: automatic DLSSG single install, manual explicit, no batch promotion."""
    if req.mode != "install" or fg.preference is None:
        return
    chosen = fg.preference.fg_input
    if report.tier == Tier.INCOMPATIBLE:  # anti-cheat override already handled
        if chosen is None and not fg.preference.unmanaged:
            raise OpError(f"{game.title}: no frame-generation input was found for this game; "
                          "pass --input FSRFG|FSRFG30|DLSSG|Upscaler to choose one.")
        return
    if report.tier == Tier.DLSSG_ONLY:
        if chosen == fginput.DLSSG:
            return
        if chosen is None:
            raise OpError(f"{game.title}: {report.tier.label} - {'; '.join(report.reasons)}. "
                          "Verified DLSSG was not admitted; pass --input DLSSG to force it manually.")
        if req.force_tier:
            fg.warnings.append(f"forced {chosen} input on a DLSS-FG-only game")
            return
        raise OpError(f"{game.title}: {report.tier.label} - {'; '.join(report.reasons)}. "
                      "Never installed automatically; pass --input to force it.")
    if report.tier == Tier.UNKNOWN:
        if chosen is None:
            raise OpError(f"{game.title}: {report.tier.label} - {'; '.join(report.reasons)}. "
                          "Unknown graphics API; pass --input FSRFG|FSRFG30|DLSSG|Upscaler to choose manually.")
        if fg.preference.origin != fgpreference.EXPLICIT:
            raise OpError(f"{game.title}: {report.tier.label} - {'; '.join(report.reasons)}. "
                          "Unknown graphics API; pass --input FSRFG|FSRFG30|DLSSG|Upscaler to choose manually.")
    if chosen is None and not fg.preference.unmanaged:
        raise OpError(f"{game.title}: no frame-generation input was found for this game; "
                      "pass --input FSRFG|FSRFG30|DLSSG|Upscaler to choose one.")


@dataclass
class _Inputs:
    state: GameState | None
    backend: object
    report: object
    opts: Options
    versions: dict[str, str]
    xset: object
    set_id: str
    unverified: list[str]
    pairing: fginput.PairingEvidence
    fg: FgChoice
    warnings: list[str]


def prepare_inputs(ctx: Context, game: Game, req: Request, *, clean_repair: bool = False) -> _Inputs:
    """Resolve versions, pairing, FSR4 and FG in the order the install needs."""
    exe_dir = require_exe(game)
    state = ctx.state(exe_dir)
    backend = get_backend(state.backend if state else "xemfg")
    report = ctx.compat(game)
    if req.mode == "install":
        warnings = check_tier(ctx, game, req)
    else:
        if state is None:
            raise OpError(f"{game.title}: not installed by xemfg (no {STATE_DIR}/state.json)")
        warnings = []
        if report.anti_cheat and not (req.allow_anticheat or state.options.get("allow_anticheat")):
            raise OpError(f"{game.title}: anti-cheat ({', '.join(report.anti_cheat)}) found; xemfg does not replace "
                          "game files there (--allow-anticheat only for offline single-player)")

    versions = target_versions(ctx, state, req)
    xset = ctx.manifest.compose(versions)
    pairing = fginput.pairing_evidence(ctx.manifest, versions)
    opts = resolve_options(ctx, game, req, state)
    fg = resolve_fg(ctx, game, req, state, report, pairing, clean_repair=clean_repair)
    opts.fg_input = fg.recorded_input
    admit_fg(game, req, report, fg)
    warnings += fg.warnings
    return _Inputs(state, backend, report, opts, versions, xset, xset.id,
                   ctx.manifest.unverified(versions), pairing, fg, warnings)


def preflight_clean_repair(ctx: Context, game: Game, req: Request) -> Request:
    """Validate the captured input and target pairing before an uninstall starts."""
    inputs = prepare_inputs(ctx, game, req, clean_repair=True)
    if inputs.fg.preference is None or inputs.fg.preference.fg_input is None:
        raise OpError(f"{game.title}: clean repair needs a supported FG input; "
                      "run `xemfg fg-input set` or `xemfg install --input` first")
    choice = fsr4choice.parse(inputs.opts.fsr4)
    if choice.kind == "keep" and not (require_exe(game) / UPSCALER_DLL).is_file():
        raise OpError(f"{game.title}: --fsr4 keep, but OptiScaler's FSR4 slot is empty")
    return replace(req, fg_input=inputs.fg.preference.fg_input, force_tier=True)



def build(ctx: Context, game: Game, req: Request, dry_run: bool = False, *,
          launch_pin: LaunchState | None = None,
          check_loader: Callable[[str], None] | None = None) -> Prepared:
    """`check_loader` may refuse the resolved loader name by raising, before anything is downloaded."""
    exe_dir = require_exe(game)
    inputs = prepare_inputs(ctx, game, req)
    state, backend, report = inputs.state, inputs.backend, inputs.report
    opts, versions, xset = inputs.opts, inputs.versions, inputs.xset
    set_id, unverified = inputs.set_id, inputs.unverified
    choice = fsr4choice.parse(opts.fsr4)
    osh = ctx.manifest.optiscaler_hashes()

    # ---- proxy conflicts: another mod (ReShade, Special K, an ASI loader ...) may hold the name
    proxy_note = _choose_proxy(ctx, game, exe_dir, opts, req, state, osh)
    managed_proxy = state.options.get("proxy") if state else None
    if report.optiscaler_proxy and report.optiscaler_proxy not in (opts.proxy, managed_proxy):
        raise ConflictError(f"OptiScaler is already installed as {report.optiscaler_proxy}; "
                            f"use --proxy {report.optiscaler_proxy} so there is only one copy")
    if check_loader is not None and not _loader_in_place(exe_dir, opts.proxy, xset):
        check_loader(opts.proxy)

    plan = Plan(f"{req.mode} {xset.id} -> {game.title}", base=exe_dir)
    plan.warnings += inputs.warnings
    if proxy_note:
        plan.warnings.append(proxy_note)
    if unverified:
        plan.warnings.append("UNVERIFIED COMBINATION (upstream does not document it; it may crash): "
                             + "; ".join(unverified))
    if req.mode == "install":
        _note_fsr4(ctx, game, plan, req.gpu_choice)
    if opts.fsr4_fallback:
        plan.notes.append(f"FSR4: {opts.fsr4_fallback}")
    if inputs.fg.preference is not None:
        plan.notes.append(f"FG input: {inputs.fg.recorded_input or '-'}"
                          f" ({inputs.fg.preference.origin})")
    ts = _timestamp()
    backup_dir = f"{STATE_DIR}/backups/{ts}"

    # ---- a DLL the user put into OptiScaler's FSR4 slot stays theirs
    up_path = exe_dir / UPSCALER_DLL
    slot_rec = state.files.get(UPSCALER_DLL) if state else None
    keep_fsr4 = choice.kind == "keep"
    if slot_rec is not None and slot_rec.action == "kept" and choice.kind != "keep":
        if not req.fsr4_explicit:
            keep_fsr4 = True  # update/repair never replace it
        elif not req.replace_kept:
            raise OpError(f"{game.title}: OptiScaler's FSR4 DLL is one you put there yourself; pass "
                          "--replace-kept to replace it (it is backed up first)")
        else:
            plan.warnings.append("REPLACING your own FSR4 DLL (it is backed up first)")
    if up_path.is_file() and slot_rec is None and not req.fsr4_explicit and choice.kind != "nightly":
        cy = ctx.manifest.cyboman_by_hash().get(sha256_or_none(up_path) or "") or cyboman_build(up_path)
        if cy:
            keep_fsr4 = True
            plan.notes.append(f"keeping the existing cyboman FSR4 DLL ({cy}); pass --fsr4 to replace it")
    if keep_fsr4 and not up_path.is_file():
        raise OpError(f"{game.title}: --fsr4 keep, but OptiScaler's FSR4 slot is empty")

    # ---- what goes where
    cache = ctx.cache(xset)
    official = _official_for(ctx, choice, PROFILES.get(opts.gpu_profile or "")) if not keep_fsr4 else None
    if official:  # record the exact version: repair and update never move it silently
        choice = fsr4choice.Choice("official", official[0].version)
        opts.fsr4 = str(choice)
    try:
        if dry_run and not (cache.ready("none", opts.gpu_family) and _slot_ready(cache, choice, opts, official)):
            raise _NotCached()
        slot = None if keep_fsr4 else _slot(cache, xset, choice, opts, official)
        placements = backend.placements(cache, opts, keep_fsr4, slot)
        template = backend.ini_template(cache)
    except _NotCached:
        plan.notes.append(f"would download and verify the {set_id} files into {cache.dir}")
        placements, template = _coarse_placements(xset, opts, keep_fsr4, choice, official), None
    if template is not None:
        why = fsr4choice.template_supports(ini_mod.read_text(template), fsr4choice.ini_keys(
            choice, PROFILES.get(opts.gpu_profile or "")))
        if why:
            raise OpError(f"{game.title}: {why}")
    if not keep_fsr4:
        plan.notes.append(f"FSR4 DLL: {_describe_choice(choice, opts, official)}")
    if choice.kind == "cyboman" and choice.arg and "lossy" in fsr4choice.variant_dir(
            xset.family(opts.gpu_family), choice.arg):
        plan.warnings.append(f"cyboman {choice.arg} changes the picture against AMD's: "
                             + (cyboman_warning(cache, opts.gpu_family, choice.arg) or "read its WARNING.txt"))

    new_state = GameState(game_key=game.key, title=game.title, set=set_id, options=opts.to_dict(),
                          backend=backend.name) if state is None else _copy_state(state)
    new_state.set, new_state.options, new_state.updated_at = set_id, opts.to_dict(), now()
    new_state.title = game.title
    files: dict[str, ManagedFile] = {}

    for pl in placements:
        dest = exe_dir / pl.rel
        prior = state.files.get(pl.rel) if state else None
        src_sha = pl.sha256 or (sha256_file(pl.src) if pl.src and pl.src.exists() else None)
        cur_sha = sha256_or_none(dest)
        if prior is not None and prior.action != "kept" and changed_by_someone_else(dest, prior):
            # A managed file whose bytes are no longer the recorded install was changed by another
            # mod, the user or a game update. Replacing it would destroy those bytes without a
            # backup, so refuse even when the new source happens to match them.
            raise ConflictError(_foreign_change_message(game, req.mode, pl.rel))
        if src_sha and cur_sha == src_sha:
            files[pl.rel] = _record(prior, "kept" if prior is None else prior.action, src_sha, pl.component,
                                    original=cur_sha if prior is None else None)
            continue
        if prior and prior.action != "kept":
            files[pl.rel] = _record(prior, prior.action, src_sha, pl.component)
        elif cur_sha:
            bk = f"{backup_dir}/{pl.rel}"
            if prior and prior.backup:
                bk = prior.backup
            else:
                plan.copy(dest, exe_dir / bk, note="backup")
            files[pl.rel] = ManagedFile("replaced", src_sha or "", bk, cur_sha, pl.component)
        else:
            files[pl.rel] = ManagedFile("added", src_sha or "", None, None, pl.component)
        if pl.src is not None:
            plan.copy(pl.src, dest, note=pl.component)
        else:
            plan.notes.append(f"would install {pl.rel} ({pl.component})")

    # ---- managed files the new set no longer uses
    coarse = any(pl.src is None and pl.rel.startswith("OptiScaler/ (") for pl in placements)
    if coarse and state:
        plan.notes.append("the files inside OptiScaler/ are compared once they are downloaded "
                          "(a dry run downloads nothing)")
    if state:
        for rel, mf in state.files.items():
            if rel in files or rel == INI:
                continue
            if coarse and mf.component in ("nightly", "fsr4-stock") and not (
                    rel in SLOT.values() or rel == UPSCALER_DLL + ".orig"):
                continue
            if keep_fsr4 and rel == UPSCALER_DLL:
                continue
            _revert_file(plan, exe_dir, rel, mf)

    # ---- an existing cyboman DLL we keep is recorded, but stays the user's
    if keep_fsr4 and UPSCALER_DLL not in files:
        files[UPSCALER_DLL] = ManagedFile("kept", sha256_or_none(up_path) or "", None, sha256_or_none(up_path), "fsr4")

    new_state.files = files
    _record_components(ctx, new_state, state, versions, opts, xset, choice, official, keep_fsr4, req.gpu_choice)

    # ---- OptiScaler.ini
    _plan_ini(plan, exe_dir, state, new_state, backend, opts, req, template, backup_dir,
              existing_setup=bool(report.optiscaler_proxy), fg=inputs.fg)

    # ---- launch options
    _plan_launch(ctx, plan, game, state, new_state, opts, backend, launch_pin=launch_pin)

    # ---- state + registry: one journal with the files and launch config
    new_state.history = (state.history if state else []) + [
        {"set": set_id, "at": now(), "action": req.mode,
         "components": history_versions(new_state.components)}]
    plan.stage_state(new_state, exe_dir)
    # Mutate a copy so a failed execution cannot leave ctx.registry claiming the install.
    base_registry = ctx.registry
    # Building a plan only captures the registry bytes. The registry write is staged and
    # checked by the plan's own gate on execution, so this must stay read-only even for a
    # real install (a preview or cancellation writes nothing).
    base_snapshot = ctx.registry_snapshot_for(base_registry, read_only=True)
    registry = _register(ctx, game, new_state, registry=copy.deepcopy(base_registry))
    staged_registry = plan.stage_registry(registry, snapshot=base_snapshot)
    published = {"registry": registry}
    picked_slot = req.gpu_choice.slot

    def refresh() -> None:
        # A batch stages every plan against the same registry. Once an earlier plan published
        # its entry, merge this game into that exact snapshot. Any other bytes on disk are an
        # external edit and must not be overwritten.
        if ctx.registry is base_registry:
            return
        snapshot = ctx.registry_snapshot_for(ctx.registry)
        merged = _register(ctx, game, new_state, registry=copy.deepcopy(ctx.registry))
        regenerated = merged.staged_save(snapshot=snapshot)
        plan.refresh_staged(staged_registry, data=regenerated.data, snapshot=snapshot,
                            backup_path=regenerated.backup_path, backup_data=regenerated.backup_data)
        published["registry"] = merged

    staged_registry.refresh = refresh

    def publish() -> None:
        ctx.publish_registry(published["registry"], staged_registry.data)
        try:
            _keep_in_store(ctx, game, exe_dir, new_state)
        except Exception as e:  # cache bookkeeping never invalidates a committed game operation
            ctx.ui.warn(f"could not keep a copy of the FSR4 DLLs in the store: {e}")
        if picked_slot and ctx.config.gpu != picked_slot:
            # captured from this operation's Request: a later operation cannot leak a stale pick
            old_gpu = ctx.config.gpu
            try:
                ctx.persist_gpu_choice(picked_slot)
            except Exception as e:  # a preference write is bookkeeping, not part of the game transaction
                ctx.config.gpu = old_gpu
                ctx.ui.warn(f"could not save the GPU choice: {e}")

    staged_registry.publish = publish
    ctx.bind_native_gate(plan, game, req.mode)
    return Prepared(game, plan, opts, set_id, versions=versions, unverified=unverified)


class _NotCached(Exception):
    pass


def _choose_proxy(ctx: Context, game: Game, exe_dir: Path, opts: Options, req: Request,
                  state: GameState | None, osh: set[str]) -> str | None:
    """Keep OptiScaler off a name another mod holds. Returns a note for the plan when the name changed.

    A name given with --proxy is never replaced by another; a new install asks which free name to use
    (or takes the first with auto_proxy), like OptiScaler's own setup script.
    """
    owner = proxy_owner(exe_dir, opts.proxy, osh)
    if owner in (None, "optiscaler"):
        return None
    free = free_proxies(exe_dir, osh, skip=opts.proxy)
    q = _q_game(game)
    if req.proxy or state is not None or not free:
        fix = f"xemfg repair {q} --proxy {{name}}" if state is not None else "--proxy {name}"
        raise ConflictError(conflict_message(opts.proxy, owner, free, fix))
    label = KIND_LABELS.get(owner, owner)
    if req.auto_proxy:
        chosen = free[0]
    else:
        taken = ", ".join(taken_proxies(exe_dir, osh))
        i = ctx.ui.pick(f"{opts.proxy} already belongs to {label} (taken: {taken}). "
                        "Which name should OptiScaler be loaded under?", free)
        if i is None:
            raise ConflictError(conflict_message(opts.proxy, owner, free))
        chosen = free[i]
    note = f"{opts.proxy} belongs to {label}, so OptiScaler goes in as {chosen}"
    opts.proxy = chosen
    return note


def _old_proxy_foreign(state: GameState | None, game: Game) -> bool:
    """The name OptiScaler used before now holds another mod's DLL, which needs its launch override."""
    old = state.options.get("proxy") if state else None
    mf = state.files.get(old) if state and old else None
    return bool(mf and game.exe and changed_by_someone_else(game.exe.parent / old, mf))


def _q_game(game: Game) -> str:
    return game.appid or game.gameid or f'"{game.title}"'


SLOT = {"dx12": UPSCALER_DLL, "vk": "OptiScaler/amd_fidelityfx_upscaler_vk.dll"}


def _official_for(ctx: Context, choice, profile: "Profile | None") -> list:
    """The official DLL(s) for an `official` choice: dx12, plus vk when that version has one."""
    if choice.kind != "official":
        return []
    cat = fsr4.catalog(ctx.manifest)
    if choice.arg:
        dx = next((d for d in cat if d.api == "dx12" and d.version == choice.arg), None)
        if dx is None:
            known = ", ".join(sorted({d.version for d in cat if d.api == "dx12"}, key=fsr4.vtuple, reverse=True))
            raise OpError(f"no official FSR4 DLL {choice.arg} (known: {known})")
    else:
        dx = fsr4.newest_official(profile, "dx12", ctx.manifest) if profile else None
        if dx is None:
            raise OpError("no official FSR4 DLL fits this GPU")
    if profile is not None and (why := fsr4choice.official_ok(dx, profile)):
        raise OpError(f"official {dx.version} does not fit {profile.label}: {why}")
    vk = next((d for d in cat if d.api == "vk" and d.version == dx.version), None)
    return [dx] + ([vk] if vk else [])


def _slot_ready(cache, choice, opts: Options, official) -> bool:
    if choice.kind == "cyboman":
        return cache.ready(str(choice), opts.gpu_family)
    if choice.kind == "official":
        return all(cache.official_ready(d) for d in official)
    return True


def _slot(cache, xset, choice, opts: Options, official) -> dict | None:
    """What goes into OptiScaler's FSR4 slot instead of the nightly's own DLLs (None: the nightly's)."""
    if choice.kind == "nightly":
        return None
    if choice.kind == "original":  # whatever was there before xemfg; nothing: OptiScaler runs the game's
        return {UPSCALER_DLL: None, SLOT["vk"]: None, UPSCALER_DLL + ".orig": None}
    if choice.kind == "cyboman":
        fam = xset.family(opts.gpu_family)
        vdir = fsr4choice.variant_dir(fam, choice.arg)
        stock = cache.nightly_dir() / UPSCALER_DLL
        return {UPSCALER_DLL: Placement(cache.cyboman_dll(opts.gpu_family, vdir), UPSCALER_DLL, "fsr4", fam.dlls[vdir]),
                # AMD's file beside it, as cyboman's README and xemfg-linux.sh do
                UPSCALER_DLL + ".orig": Placement(stock, UPSCALER_DLL + ".orig", "fsr4-stock")}
    out = {UPSCALER_DLL + ".orig": None}
    for d in official:
        out[SLOT[d.api]] = Placement(cache.official_dll(d), SLOT[d.api], "fsr4", d.sha256)
    return out


def cyboman_warning(cache, family: str, variant: str, lines: int = 4) -> str | None:
    """The first lines of the WARNING.txt cyboman ships with a lossy build (when the archive is extracted)."""
    try:
        vdir = fsr4choice.variant_dir(cache.xset.family(family), variant)
    except Exception:
        return None
    p = cache.cyboman_dir() / family / vdir / "WARNING.txt"
    if not p.is_file():
        return None
    text = [x.strip() for x in p.read_text(errors="replace").splitlines() if x.strip()]
    return " ".join(text[:lines]) or None


def _describe_choice(choice, opts: Options, official) -> str:
    profile = PROFILES.get(opts.gpu_profile or "")
    gpu = f" for {profile.label}" if profile else ""
    if choice.kind == "official":
        d = official[0]
        return f"official {d.version} (AMD FSR SDK {d.sdk_tag}){gpu}" + (" + Vulkan" if len(official) > 1 else "")
    if choice.kind == "cyboman":
        return f"cyboman {choice.arg} from the {opts.gpu_family} archive{gpu}"
    if choice.kind == "original":
        return "what was in OptiScaler's slot before xemfg (nothing: OptiScaler runs the game's own copy)"
    return "the DLL that comes with the OptiScaler nightly"


def _keep_in_store(ctx: Context, game: Game, exe_dir: Path, st: GameState) -> None:
    """Every FSR4 DLL put into a game is kept in the store, so going back never needs the cache or network."""
    fsr = st.components.get("fsr4", {})
    for rel in (UPSCALER_DLL, SLOT["vk"]):
        mf = st.files.get(rel)
        if mf is None or mf.component != "fsr4" or not (exe_dir / rel).is_file():
            continue
        try:
            ctx.store.put(exe_dir / rel, {"kind": fsr.get("kind"), "version": fsr.get("version"),
                                          "variant": fsr.get("variant"), "family": fsr.get("family"),
                                          "api": "vk" if rel.endswith("_vk.dll") else "dx12", "games": [game.key]})
        except Exception as e:
            ctx.ui.warn(f"could not keep a copy of {rel} in the DLL store: {e}")


def history_versions(comps: dict) -> dict[str, str]:
    """What a history entry records: each file component's version, the FSR4 slot's kind, and the cyboman
    release when the slot holds one (what rollback and gc read back)."""
    out = {k: comps[k]["version"] for k in FILE_COMPONENTS if k in comps}
    fsr = comps.get("fsr4", {})
    if fsr:
        out["fsr4_kind"] = fsr.get("kind")
        if fsr.get("choice"):
            out["fsr4"] = fsr["choice"]
        if fsr.get("kind") == "cyboman":
            out["cyboman"] = fsr.get("version")
            out["cyboman_variant"] = fsr.get("variant")
    return out


def _record_components(ctx: Context, new_state: GameState, state: GameState | None, versions: dict[str, str],
                       opts: Options, xset, choice=None, official=None, kept: bool = False,
                       gpu_choice: GpuChoice | None = None) -> None:
    """Schema 2: each component's version, what the FSR4 slot holds, and the GPU it was chosen for."""
    from ..migrate import fsr4_component

    comps = {k: {"version": versions[k]} for k in FILE_COMPONENTS}
    slot = new_state.files.get(UPSCALER_DLL)
    sha = slot.sha256 if slot else None
    if choice is None:  # adopt: from what is installed
        comps["fsr4"] = fsr4_component(ctx.manifest, xset.id, opts.to_dict(), slot.action if slot else None, sha,
                                       xset=xset, nightly=versions["nightly"])
    elif kept:
        label = ctx.manifest.cyboman_by_hash().get(sha or "") or "your own DLL"
        comps["fsr4"] = {"kind": "kept", "version": label, "sha256": sha, "choice": "keep"}
    elif choice.kind == "official":
        comps["fsr4"] = {"kind": "official", "version": official[0].version, "sha256": official[0].sha256,
                         "choice": str(choice)}
    elif choice.kind == "cyboman":
        fam = xset.family(opts.gpu_family)
        comps["fsr4"] = {"kind": "cyboman", "version": xset.cyboman_tag, "variant": fsr4choice.variant_dir(fam, choice.arg),
                         "family": opts.gpu_family, "sha256": sha, "choice": str(choice)}
    elif choice.kind == "original":
        what = "the backed-up original" if slot and slot.action == "replaced" else "none: the game's own copy runs"
        comps["fsr4"] = {"kind": "original", "version": what, "sha256": sha, "choice": "original"}
    else:
        comps["fsr4"] = {**fsr4_component(ctx.manifest, xset.id, {"fsr4": "none"}, None, sha, xset=xset,
                                          nightly=versions["nightly"]), "choice": "nightly"}
    for k, c in comps.items():  # pins stay
        c["pinned"] = bool(state and state.pinned(k))
    new_state.components = comps
    g = ctx.gpu_selection(gpu_choice.slot if gpu_choice else "").gpu
    if g is not None:
        new_state.gpu = {"profile": g.profile.key, "slot": g.slot, "chip": g.chip, "override": bool(g.override)}


def _note_fsr4(ctx: Context, game: Game, plan: Plan, gpu_choice: GpuChoice | None = None) -> None:
    """What the game ships and which GPU xemfg sees (read-only; shown in the plan)."""
    from .. import fsr4

    sel = ctx.gpu_selection(gpu_choice.slot if gpu_choice else "")
    plan.notes.append(f"GPU: {sel.gpu.describe()}" if sel.gpu else f"GPU: {sel.reason}")
    for d in fsr4.scan_game(game.exe.parent, game.install_dir, ctx.manifest.cyboman_by_hash()):
        if d.location != "game":
            continue
        if d.role == "upscaler":
            plan.notes.append(f"the game ships {d.rel}: {d.label()}; OptiScaler runs its own copy instead")
        elif d.role == "combined":
            plan.notes.append(f"the game ships {d.rel}: {d.label()}; left alone, FSR4 comes from OptiScaler's copy")


def _coarse_placements(xset, opts: Options, keep_fsr4: bool, choice, official) -> list[Placement]:
    out = [Placement(None, opts.proxy, "optiscaler", xset.optiscaler.sha256),
           Placement(None, "OptiScaler/plugins/MFGUnlocker.asi", "plugin", xset.mfgu.inner_sha256.get("MFGUnlocker.dll")),
           Placement(None, "OptiScaler/ (all files from " + xset.nightly.asset + ")", "nightly")]
    if keep_fsr4:
        return out
    if choice.kind == "cyboman":
        fam = xset.family(opts.gpu_family)
        out.append(Placement(None, UPSCALER_DLL, "fsr4", fam.dlls[fsr4choice.variant_dir(fam, choice.arg)]))
    elif choice.kind == "official":
        for d in official:
            out.append(Placement(None, SLOT[d.api], "fsr4", d.sha256))
    return out


def _copy_state(s: GameState) -> GameState:
    import copy

    return copy.deepcopy(s)


def _record(prior: ManagedFile | None, action: str, sha: str | None, component: str,
            original: str | None = None) -> ManagedFile:
    if prior:
        return ManagedFile(action, sha or prior.sha256, prior.backup, prior.original_sha256, component)
    return ManagedFile(action, sha or "", None, original, component)


def changed_by_someone_else(dest: Path, mf: ManagedFile) -> bool:
    """The file is there but is not what xemfg put there (another mod or a game update replaced it)."""
    cur = sha256_or_none(dest)
    return cur is not None and bool(mf.sha256) and cur != mf.sha256


def _foreign_change_message(game: Game, mode: str, rel: str) -> str:
    """Actionable refusal for a managed file that another program changed."""
    q = _q_game(game)
    return (f"{game.title}: {rel} changed since xemfg installed it (another mod, the user or a game "
            f"update wrote it). xemfg will not overwrite those bytes without a backup. Move or rename "
            f"that file and run `xemfg {mode} {q}` again, or restore the recorded file first. "
            "The install record and existing backups were left unchanged.")


def _revert_file(plan: Plan, exe_dir: Path, rel: str, mf: ManagedFile) -> None:
    dest = exe_dir / rel
    if changed_by_someone_else(dest, mf):
        plan.warnings.append(f"{rel} changed since xemfg installed it (another mod or a game update?); "
                             "left as it is")
        return
    if mf.action == "added":
        if dest.exists():
            plan.delete(dest, note="no longer used")
    elif mf.action == "replaced" and mf.backup:
        bk = exe_dir / mf.backup
        if bk.exists():
            plan.copy(bk, dest, note="restore original")
            plan.delete(bk, note="backup no longer needed")


def _note_ownership(plan: Plan, result: iniownership.OwnershipResult) -> None:
    for label in result.adopted:
        plan.notes.append(f"spoof key {label} is now managed")
    for label in result.released:
        plan.notes.append(f"spoof key {label} released")
    for conflict in result.conflicts:
        plan.warnings.append(f"spoof key {conflict}")


def _plan_ini(plan, exe_dir, state, new_state, backend, opts, req, template, backup_dir,
              existing_setup: bool = False, fg: FgChoice | None = None) -> None:
    import copy

    path = exe_dir / INI
    exists = path.is_file()
    fresh = state is None
    ist = copy.deepcopy(state.ini) if state else IniState()
    touch_fg = req.mode != "swap" and fg is not None and fg.preference is not None
    managed_fg = bool(touch_fg and fg is not None and fg.managed)
    swap_only = None
    if req.mode in ("repair", "swap") and state and state.ini.keys:
        owned = copy.deepcopy(state.ini.keys)  # recorded values; other keys are the user's
        if hasattr(backend, "legacy_ini_keys"):
            owned = backend.legacy_ini_keys(owned, opts)
        if req.mode == "swap":  # a DLL swap changes only the keys that depend on the DLL
            fsr = {k: v for k, v in backend.owned_ini_keys(opts).get("FSR", {}).items()
                   if k in ("Fsr4GpuSupport", "Fsr4Model")}
            owned.setdefault("FSR", {}).update(fsr)
            swap_only = {"FSR": dict(fsr)}
            if fg is not None and fg.managed:
                owned.setdefault("FrameGen", {})["FGInput"] = opts.fg_input
            if fg is not None and fg.managed and fg.live is None:  # only repair a missing FGInput
                fgv = backend.owned_ini_keys(opts).get("FrameGen", {}).get("FGInput")
                if fgv:
                    owned.setdefault("FrameGen", {})["FGInput"] = fgv
                    swap_only.setdefault("FrameGen", {})["FGInput"] = fgv
    else:
        owned = backend.owned_ini_keys(opts)
    if touch_fg:
        if managed_fg:
            owned.setdefault("FrameGen", {})["FGInput"] = opts.fg_input
        else:
            owned.get("FrameGen", {}).pop("FGInput", None)
    if state and "Dxgi" in state.ini.keys.get("Spoofing", {}):
        owned.setdefault("Spoofing", {})["Dxgi"] = state.ini.keys["Spoofing"]["Dxgi"]
    ist.keys = owned
    new_state.ini = ist

    if not exists or req.reset_ini:
        if template is None:
            plan.notes.append(f"would {'reset' if exists else 'create'} {INI} from the paired nightly and set xemfg keys")
            return
        base_text = ini_mod.read_text(template)
        if not exists and fresh:
            ist.created = True
    else:
        base_text = ini_mod.read_text(path)

    if exists and (req.reset_ini or (fresh and not ist.created)):
        bk = f"{backup_dir}/{INI}"
        plan.copy(path, exe_dir / bk, note="backup")
        if not ist.backup:
            ist.backup = bk

    before = ini_mod.Ini(base_text)
    wanted = copy.deepcopy(swap_only if swap_only is not None else owned)
    if exists and not req.reset_ini:
        for sec, kv in wanted.items():
            for key in list(kv):
                if (sec.lower(), key.lower()) in ini_mod.USER_PREFERENCES:
                    if not fresh or before.get(sec, key) is not None:
                        del kv[key]
    if req.dmfg_target is not None or req.dmfg_auto:
        wanted.setdefault("XeFG", {})["FramerateTargetDMFG"] = str(opts.dmfg_target)
    if swap_only is not None:  # the watermark default, once, only over 'auto'
        wm = backend.fresh_install_ini_defaults(opts).get("FSR", {}).get("Fsr4EnableWatermark")
        cur = before.get("FSR", "Fsr4EnableWatermark")
        if wm and wm != "auto" and (cur is None or cur.strip().lower() == "auto"):
            wanted["FSR"]["Fsr4EnableWatermark"] = wm
    if (fresh and not (exists and existing_setup)) or req.reset_ini:
        # applied once, only over 'auto'/missing values; not owned, so repair never resets them
        for sec, kv in backend.fresh_install_ini_defaults(opts).items():
            if sec == "XeFG" and exists and not req.reset_ini:
                # New-install MFG defaults only belong to an INI this install writes from the
                # template; an INI already on disk is preserved and stays restorable on uninstall.
                continue
            for k, v in kv.items():
                cur = before.get(sec, k)
                if cur is None or cur.strip().lower() == "auto":
                    wanted.setdefault(sec, {}).setdefault(k, v)
    if fresh:
        ist.original = {sec: {k: (before.get(sec, k) if exists else None) for k in kv} for sec, kv in wanted.items()}

    # ---- scoped spoof ownership, separate from the regularly replayed INI keys
    if req.reset_ini:
        ist.spoof_ownership = []
    records = [iniownership.OwnedKey(**r) for r in ist.spoof_ownership
               if set(r) == {"section", "key", "original", "last_write"}]
    # Scoped keys must never be replayed by ordinary repair after the ownership check.
    prior_scoped = {(r.section.casefold(), r.key.casefold()) for r in records}
    for sec, kv in wanted.items():
        for key in list(kv):
            if (sec.casefold(), key.casefold()) in prior_scoped:
                del kv[key]
    if touch_fg and not managed_fg:
        # An unrecognized live value stays exactly where it is; do not touch spoof keys either.
        wanted.get("FrameGen", {}).pop("FGInput", None)
    elif touch_fg and managed_fg:
        wanted.setdefault("FrameGen", {})["FGInput"] = opts.fg_input
        proposed = fg.proposal.as_mapping() if fg is not None and fg.proposal.applies else {}
        route_is_dlssg = fg is not None and fg.fg_input == fginput.DLSSG
        if proposed:
            proposed_names = {(s.casefold(), k.casefold()) for s, kv in proposed.items() for k in kv}
            kept = [r for r in records
                    if (r.section.casefold(), r.key.casefold()) in proposed_names]
            obsolete = [r for r in records
                        if (r.section.casefold(), r.key.casefold()) not in proposed_names]
            if obsolete:
                result = iniownership.restore_spoof_keys(base_text, obsolete)
                base_text = result.text
                _note_ownership(plan, result)
            result = iniownership.apply_spoof_keys(base_text, proposed, kept)
            base_text = result.text
            records = list(result.records)
            _note_ownership(plan, result)
        elif route_is_dlssg:
            # Still DLSSG, but the pairing/vendor is uncertain: keep existing ownership, add no recipe.
            pass
        else:
            if records:
                result = iniownership.restore_spoof_keys(base_text, records)
                base_text = result.text
                _note_ownership(plan, result)
            records = []
        ist.spoof_ownership = [asdict(r) for r in records]
        active_scoped = {(r.section.casefold(), r.key.casefold()) for r in records}
        for mapping in (ist.keys, ist.original):
            for sec, kv in mapping.items():
                for key in list(kv):
                    if (sec.casefold(), key.casefold()) in prior_scoped - active_scoped:
                        del kv[key]

    if req.gpu_spoof is None and state is not None:
        wanted.get("Spoofing", {}).pop("Dxgi", None)
    if req.gpu_spoof is not None:
        # Explicit owner choice uses the existing tracked INI restore path.
        # Transfer any earlier scoped Dxgi ownership without losing its original.
        original = before.get("Spoofing", "Dxgi")
        for record in records:
            if (record.section.casefold(), record.key.casefold()) == ("spoofing", "dxgi"):
                original = record.original
        ist.spoof_ownership = [asdict(r) for r in records
                              if (r.section.casefold(), r.key.casefold()) != ("spoofing", "dxgi")]
        ist.original.setdefault("Spoofing", {}).setdefault("Dxgi", original)
        value = "true" if req.gpu_spoof else "false"
        ist.keys.setdefault("Spoofing", {})["Dxgi"] = value
        wanted.setdefault("Spoofing", {})["Dxgi"] = value
    new_text, changes = ini_mod.plan_edit(base_text, wanted)
    old_disk = ini_mod.read_text(path) if exists else ""
    # Never acquire ownership of user edits during repair/update, or legacy/adopted content.
    if ist.created:
        import hashlib
        owned = not exists or (ist.generated_sha256 is not None and
                               sha256_or_none(path) == ist.generated_sha256)
        ist.generated_sha256 = (hashlib.sha256(new_text.encode("utf-8", errors="surrogateescape")).hexdigest()
                                if owned else None)
    if new_text != old_disk:
        plan.write(path, new_text.encode("utf-8", errors="surrogateescape"), note="ini")
        if exists:
            diff = ini_mod.unified_diff(old_disk, new_text, INI)
        else:
            diff = "(new file from the paired nightly)\n" + "\n".join(
                f"[{c.section}] {c.key}={c.new}" for c in changes)
        plan.texts.append(TextChange(INI, diff))


def current_launch_text(ctx: Context, game: Game, launch=None) -> str | None:
    target = target_for(ctx, game, launch)
    if target is None:
        return None
    if target.launcher == "faugus":
        return faugus_writer.read_launch_args(target.config, target.gameid or "")
    return steam_writer.read_launch_options(target.config, target.appid or "")


def _plan_launch(ctx: Context, plan: Plan, game: Game, state, new_state: GameState, opts: Options,
                 backend, *, launch_pin: LaunchState | None = None) -> None:
    if not getattr(ctx.host, "writes_launch_options", True):
        # Native Windows: the game loads the proxy from its own folder. No WINEDLLOVERRIDES or
        # Proton variables, no launcher config edit and no launcher close/reopen. A recorded
        # launch state from another host is kept verbatim; the native gate refuses that install.
        new_state.launch = copy.deepcopy(state.launch) if state else LaunchState()
        plan.notes.append("no launch options are needed on Windows; none are written")
        return
    dll = dll_override_name(opts.proxy)
    env = backend.launch_env(opts)
    old = state.launch if state else (launch_pin or LaunchState())
    # only what xemfg added itself; a variable that was there before the install is the user's
    remove_env = {k: None for k in lo.xemfg_added_env(old.env, old.original) if k not in env}
    remove_env["PROTON_USE_OPTISCALER"] = None
    target = target_for(ctx, game, old if (state or launch_pin) else None)
    if target is None:
        ls = LaunchState(target=None, dll=dll, env=env, had_override=old.had_override,
                         original=old.original, queued=False)
        lines, steam_form = lo.display_lines(dll, env)
        plan.notes.append("no launcher entry to write; add these launch options yourself: " + steam_form)
        new_state.launch = ls
        return
    current = current_launch_text(ctx, game, old if (state or launch_pin) else None)
    ls = LaunchState(target=target.launcher, dll=dll, env=env, had_override=old.had_override,
                     original=old.original, queued=False, account=target.account,
                     entry_path=target.entry_path, entry_prefix=target.entry_prefix,
                     variant=target.variant)
    if state is None and launch_pin is None:
        ls.had_override = bool(current and lo.override_mode(current, dll))
        ls.original = current
    cur = current or ""
    remove_old = bool(old.dll and old.dll != dll and not old.had_override
                      and not _old_proxy_foreign(state, game))
    apply_fn = lo.faugus_apply if target.launcher == "faugus" else lo.steam_apply
    try:
        new = cur
        if remove_old:
            new = apply_fn(new, old.dll, None)
        new = apply_fn(new, dll, "n,b", {**env, **remove_env})
    except lo.LaunchOptsError as e:
        raise OpError(f"{game.title}: {e}") from None
    ls.written = new
    new_state.launch = ls
    plan.notes.append(
        f"{target.display}: launch options are written only while it is closed; it is closed gracefully "
        "and reopened once only if it was running. No game is started.")
    if new == cur:
        return

    def recompute(text: str) -> str:
        out = text
        if remove_old:
            out = apply_fn(out, old.dll, None)
        return apply_fn(out, dll, "n,b", {**env, **remove_env})

    def mark_written(written: str) -> None:
        ls.written = written

    label = "Faugus launch options" if target.launcher == "faugus" else "Steam launch options"
    if target.launcher == "faugus" and game.source.value == "faugus-prefix":
        plan.warnings.append(f"launch options go on the '{game.gameid}' entry that launches this prefix")
    plan.texts.append(TextChange(label, f"- {cur!r}\n+ {new!r}"))
    change = LaunchChange(
        target=target, label=label, observed=cur, proposed=new, apply_fn=recompute,
        watch_dlls=tuple(d for d in (dll, old.dll if remove_old else "") if d),
        watch_env=tuple({*env, *remove_env}), on_written=mark_written)
    plan.launch_changes = [change]
    plan.launcher_session = LauncherSession(ctx, [change])


def _register(ctx: Context, game: Game, st: GameState, registry=None) -> Registry:
    """Add or refresh this install's entry. Pass `registry` to mutate a copy instead of ctx.registry."""
    reg = ctx.registry if registry is None else registry
    prev = reg.get(game.key)
    previous_sets = list(prev.previous_sets) if prev else []
    if prev and prev.set != st.set and prev.status == "installed":
        previous_sets = [s for s in previous_sets if s != prev.set] + [prev.set]
    e = Entry(
        key=game.key, title=game.title, source=game.source.value, exe=str(game.exe), exe_dir=str(game.exe.parent),
        exe_sha256=sha256_or_none(game.exe), set=st.set, options=st.options,
        files={k: v.sha256 for k, v in st.files.items()}, appid=game.appid, gameid=game.gameid,
        runner=game.runner, launch_target=game.launch_target, status="installed",
        previous_sets=previous_sets, installed_at=prev.installed_at if prev and prev.status == "installed" else st.installed_at,
        updated_at=now(), adopted=st.adopted, components=st.components,
    )
    reg.entries[game.key] = e
    q = reg.steam_queue.get(game.appid or "")
    if q and _legacy_entry_spent(q.get("options", ""), st.launch):
        # the verified launch write already carries this managed change; the legacy entry is spent
        reg.steam_queue.pop(game.appid or "", None)
    if registry is None:
        reg.save()
    return reg


def _legacy_entry_spent(queued: str, launch: LaunchState) -> bool:
    """True when the fresh managed launch change already supersedes a queued legacy text.

    The queue from 0.3.0/0.3.1 may contain unrelated options from that moment; compare only
    the DLL override and environment variables xemfg records as its own.
    """
    if launch.target != "steam" or not launch.dll:
        return False
    if lo.override_mode(queued, launch.dll) != "n,b":
        return False
    for key, value in launch.env.items():
        if lo.env_value(queued, key) != value:
            return False
    return True
