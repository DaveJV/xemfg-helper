"""Read-only FG-input visibility for the CLI and TUI.

Nothing here writes a game or config file. The status combines:

* the game's own hardware-independent evidence (`compat.CompatReport.evidence`),
* the physical selected adapter (`Context.gpu_selection`, never the FSR4 profile override),
* the actual installed component versions, or the current target pairing when the game is not managed,
* the live `[FrameGen] FGInput` token and the recorded choice, resolved by `fgpreference`.

`options()` and `pick_input()` are the one evidence picker used by the TUI's single-install flow and
the installed-game "Change FG input" action. The actual switch remains in `core.ops.fginput`, which
this module deliberately does not import.
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import fginput, fgpreference, ini as ini_mod
from ..context import Context
from ..manifest import FILE_COMPONENTS
from ..models import Game
from ..presenters import pair_conflict_warning
from .common import require_exe

LIVE = "live"
UNMANAGED = "unmanaged"


@dataclass(frozen=True)
class FgOption:
    """One row in the shared FG-input picker, with the evidence that led to it."""

    name: str
    label: str
    default: bool = False
    current: bool = False
    recommended: bool = False
    manual: bool = False
    plausible: bool = False

    def line(self) -> str:
        return f"{'* ' if self.default else '  '}{self.label}"


@dataclass
class FgStatus:
    game: Game
    gpu_note: str
    installed: bool
    unmanaged: bool
    live_token: str | None
    recorded: str | None
    preference: fgpreference.FgPreference
    decision: fginput.Decision
    pairing: fginput.PairingEvidence
    versions_source: str
    versions: dict[str, str]
    compat_fg_input: str | None
    options: list[FgOption]

    @property
    def current(self) -> str | None:
        if self.preference.selected:
            return self.preference.fg_input
        return fginput.normalize_input(self.live_token)

    def lines(self) -> list[str]:
        """Plain lines for read-only CLI/TUI output."""
        live = self.live_token
        if live is None:
            live_text = "not set (no [FrameGen] FGInput found)"
        elif fginput.normalize_input(live) is None:
            live_text = f"{live!r} (unmanaged)"
        else:
            live_text = live
        management = "xemfg-managed" if self.installed else (
            "unmanaged OptiScaler" if self.unmanaged else "not installed")
        recommendation = self.decision.fg_input or "none"
        automatic = "automatic" if self.decision.admitted else "not automatic"
        pairing = self.pairing.id or "custom mix"
        verified = "verified" if self.pairing.verified else "not verified"
        out = [
            f"  gpu        {self.gpu_note}",
            f"  installed  {management}",
            f"  live       {live_text}",
            f"  recorded   {self.recorded or '-'}",
            f"  source     {self.preference.origin}",
            f"  recommend  {recommendation} ({automatic})",
            f"  dlssg      {self.decision.dlssg_support}",
            f"  pairing    {pairing} ({verified}, {self.versions_source})",
        ]
        if self.preference.notes:
            out.append("  notes      " + "; ".join(self.preference.notes))
        if self.decision.blockers:
            out.append("  manual     " + "; ".join(self.decision.blockers))
        if self.decision.warnings:
            out.append("  warning    " + "; ".join(self.decision.warnings))
        if self.decision.reasons:
            out.append("  why        " + "; ".join(self.decision.reasons))
        for note in self.pairing.notes:
            out.append("  pairing    " + note)
        return out


def _live_token(exe_dir) -> str | None:
    path = exe_dir / "OptiScaler.ini"
    if not path.is_file():
        return None
    return ini_mod.Ini(ini_mod.read_text(path)).get("FrameGen", "FGInput")


def pair_warning(ctx: Context, game: Game, report) -> str | None:
    """The duplicate Streamline-pair warning for this game's live or recorded FG input.

    Read-only. Live wins over the recorded choice, matching `fgpreference`; a native-FSR
    default stays quiet.
    """
    if game.exe is None:
        return None
    if not any(c.startswith(fginput.STREAMLINE_PAIR_AMBIGUITY) for c in report.evidence_conflicts):
        return None
    try:
        live = _live_token(game.exe.parent)
    except (OSError, ValueError, UnicodeError):
        live = None
    try:
        state = ctx.state(game.exe.parent)
    except (OSError, ValueError, TypeError, KeyError):
        state = None
    recorded = state.options.get("fg_input") if state else None
    selected = fginput.normalize_input(live) or fginput.normalize_input(recorded)
    return pair_conflict_warning(report, selected)


def _versions(ctx: Context, state) -> tuple[dict[str, str], str]:
    if state is not None:
        versions = {k: state.components[k]["version"] for k in FILE_COMPONENTS
                    if k in getattr(state, "components", {})}
        if state.set in ctx.manifest.pairings:
            paired = ctx.manifest.versions_of(state.set)
            for k in FILE_COMPONENTS:
                versions.setdefault(k, paired.get(k))
        if versions:
            return versions, f"installed set {state.set}"
    return dict(ctx.manifest.newest()), f"target pairing {ctx.manifest.current}"


def _upscalers(evidence: fginput.FgEvidence) -> str:
    found = [label for label, present in (("DLSS", bool(evidence.dlss_upscaling)),
                                          ("XeSS", evidence.xess),
                                          ("FSR 3.1", evidence.fsr31_upscaler)) if present]
    return ", ".join(found)


def _reason(name: str, evidence: fginput.FgEvidence, decision: fginput.Decision) -> str:
    if name == fginput.FSRFG:
        return "game ships FSR frame generation" if evidence.fsr_fg else "not detected in this game"
    if name == fginput.FSRFG30:
        return "game ships FSR 3.0 frame generation" if evidence.fsr30_fg else "not detected in this game"
    if name == fginput.DLSSG:
        if decision.dlssg_support == fginput.DLSSG_AUTOMATIC:
            return "verified DLSS frame generation is eligible"
        if decision.dlssg_support == fginput.DLSSG_MANUAL:
            why = decision.blockers[0] if decision.blockers else "needs an explicit choice"
            return "manual: " + why
        if decision.dlssg_support == fginput.DLSSG_UNSUPPORTED:
            why = decision.reasons[0] if decision.reasons else "unsupported here"
            return "unsupported: " + why
        return "not detected in this game"
    if name == fginput.UPSCALER:
        found = _upscalers(evidence)
        return f"upscaler input: {found} (OptiFG)" if found else "not detected in this game"
    return ""


def _options(evidence: fginput.FgEvidence, decision: fginput.Decision,
             preference: fgpreference.FgPreference, live: str | None) -> list[FgOption]:
    current = preference.fg_input if preference.selected else fginput.normalize_input(live)
    order = [name for name in decision.candidates]
    order += [name for name in fginput.FG_INPUTS if name not in order]
    default = decision.fg_input if decision.admitted else current
    if default is None and order:
        default = order[0]
    if default in order:
        order.remove(default)
        order.insert(0, default)
    out = []
    for name in order:
        plausible = name in decision.candidates
        recommended = decision.admitted and name == decision.fg_input
        manual = name == fginput.DLSSG and decision.dlssg_support == fginput.DLSSG_MANUAL
        label = " | ".join(part for part in (
            name,
            "recommended" if recommended else "",
            "current" if current == name else "",
            "manual" if manual else "",
            _reason(name, evidence, decision),
        ) if part)
        out.append(FgOption(name, label, default=name == default, current=current == name,
                            recommended=recommended, manual=manual, plausible=plausible))
    return out


def build_status(ctx: Context, game: Game) -> FgStatus:
    """Compute the read-only status. No files, config, state or registry are changed."""
    exe_dir = require_exe(game)
    state = ctx.state(exe_dir)
    report = ctx.compat(game)
    selection = ctx.gpu_selection()
    gpu_note = (selection.gpu.describe() + f" ({selection.reason})") if selection.gpu else selection.reason
    hint = fginput.hint_for(selection.gpu)
    versions, source = _versions(ctx, state)
    pairing = fginput.pairing_evidence(ctx.manifest, versions)
    decision = fginput.evaluate(report.evidence, hint, pairing)
    live = _live_token(exe_dir)
    recorded = state.options.get("fg_input") if state else None
    preference = fgpreference.resolve_fg_preference(live=live, recorded=recorded, recommendation=decision)
    options = _options(report.evidence, decision, preference, live)
    return FgStatus(game, gpu_note, state is not None,
                    state is None and (live is not None or bool(report.optiscaler_proxy)),
                    live, recorded, preference, decision, pairing, source, versions,
                    report.fg_input, options)


def pick_input(ctx: Context, game: Game, status: FgStatus | None = None) -> str | None:
    """One evidence-based picker, used by single install and the installed-game change action."""
    status = status or build_status(ctx, game)
    if not status.options:
        return None
    i = ctx.ui.pick(f"FG input for {game.title} (* = default)", [o.line() for o in status.options])
    return None if i is None else status.options[i].name


def offer_install_picker(status: FgStatus) -> bool:
    """True when a single install benefits from an FG-input choice.

    Simple FSRFG/upscaler games keep their existing no-extra-prompt flow. Multiple candidates, a
    manual/uncertain DLSSG route, or an evidence recommendation that differs from the legacy tier
    choice all need the picker.
    """
    plausible = [o for o in status.options if o.plausible]
    if not plausible:
        return False
    if status.decision.admitted and status.decision.fg_input == status.compat_fg_input:
        return False  # the existing tier default already is the evidence recommendation
    return True
