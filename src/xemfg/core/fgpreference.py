"""Resolve which FG input an existing or fresh install should use, without writing anything.

Precedence, highest first:

1. an explicit supported request (invalid requests are rejected);
2. the live `[FrameGen] FGInput` value when it is one of the four supported tokens;
3. the recorded supported choice from state;
4. the fresh evaluator's automatic recommendation.

The helper is pure: callers read the raw INI value and pass it in, then decide whether a write is
needed. `rewrite_required` is False for a recognized live token, so a differently-cased value on
disk is left alone (`core/ini.py` already treats keys case-insensitively).

A live value outside the four supported tokens is not a supported selection. During ordinary
maintenance it is preserved byte-for-byte through `live_token` (`fg_input` stays None) and marked
`unmanaged`; a reset or clean repair is blocked (`blocked` is set) unless an explicit supported
input was supplied. A missing key or file (`live is None`) falls back to the recorded choice, then
to the evaluator recommendation.

Recorded choices stay distinct from recommendations: `origin` says which one won and `automatic`
is True only for a fresh evaluator recommendation. A manual or uncertain DLSSG candidate is never
promoted by this helper, because only `Decision.admitted` recommendations are used.

Integration outline for a later milestone:

    live = ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput")
    decision = fginput.evaluate(report.evidence, gpu_hint, pairing)
    choice = fgpreference.resolve_fg_preference(
        explicit=request.fg_input, live=live, recorded=state.options.get("fg_input"),
        recommendation=decision, reset=reset, clean_repair=clean_repair)
    if choice.blocked:
        raise OpError(choice.blocked)
    if choice.unmanaged:
        leave the live value exactly as it is; choice.live_token is its on-disk spelling
"""
from __future__ import annotations

from dataclasses import dataclass

from .fginput import DLSSG, FG_INPUTS, Decision, normalize_input

EXPLICIT = "explicit"
LIVE = "live"
RECORDED = "recorded"
RECOMMENDATION = "recommendation"
UNMANAGED = "unmanaged"
NONE = "none"


class FgPreferenceError(ValueError):
    """An explicit FG input is not one of the supported tokens."""


@dataclass(frozen=True)
class FgPreference:
    """The resolved input, where it came from, and what the integration still has to do."""

    fg_input: str | None
    origin: str
    live_token: str | None = None  # exact on-disk value, for unmanaged preservation
    rewrite_required: bool = False  # False means the live spelling can stay as it is
    unmanaged: bool = False  # the live token is not a supported choice; see live_token
    blocked: str | None = None  # reset/clean repair must stop unless explicit input was supplied
    notes: tuple[str, ...] = ()

    @property
    def supported(self) -> bool:
        return self.fg_input is not None and not self.unmanaged

    @property
    def automatic(self) -> bool:
        return self.origin == RECOMMENDATION

    @property
    def selected(self) -> bool:
        """A supported choice that maintenance may use as-is (never an unmanaged token)."""
        return self.supported and self.blocked is None

    @property
    def keep_live(self) -> bool:
        """The unrecognized live token must be left untouched during non-reset maintenance."""
        return self.unmanaged and self.blocked is None


def resolve_fg_preference(*, explicit: str | None = None, live: str | None = None,
                          recorded: str | None = None, recommendation: Decision | None = None,
                          reset: bool = False, clean_repair: bool = False) -> FgPreference:
    """Apply the precedence above. Never reads or writes files, and never evaluates eligibility."""
    notes: list[str] = []

    if explicit is not None:
        choice = normalize_input(explicit)
        if choice is None:
            supported = ", ".join(FG_INPUTS)
            raise FgPreferenceError(f"unsupported FG input {explicit!r}; expected one of {supported}")
        same_as_live = live is not None and live.strip().casefold() == choice.casefold()
        return FgPreference(choice, EXPLICIT, live_token=live, rewrite_required=not same_as_live)

    if live is not None:
        choice = normalize_input(live)
        if choice is not None:
            return FgPreference(choice, LIVE, live_token=live, rewrite_required=False)
        reason = (f"live FGInput {live!r} is not supported; reset or clean repair needs an explicit "
                  f"supported input ({', '.join(FG_INPUTS)})")
        if reset or clean_repair:
            return FgPreference(None, UNMANAGED, live_token=live, unmanaged=True,
                                blocked=reason, notes=(reason,))
        note = f"live FGInput {live!r} is not supported; preserved unchanged as unmanaged"
        return FgPreference(None, UNMANAGED, live_token=live, unmanaged=True, notes=(note,))

    if recorded is not None:
        choice = normalize_input(recorded)
        if choice is not None:
            if choice == DLSSG:
                notes.append("recorded FGInput DLSSG kept as a recorded choice, not a new automatic "
                             "recommendation")
            return FgPreference(choice, RECORDED, rewrite_required=True, notes=tuple(notes))
        notes.append(f"recorded FGInput {recorded!r} is not supported; ignored")

    if recommendation is not None and recommendation.admitted:
        choice = normalize_input(recommendation.fg_input)
        if choice is not None:
            return FgPreference(choice, RECOMMENDATION, rewrite_required=True, notes=tuple(notes))

    return FgPreference(None, NONE, notes=tuple(notes))
