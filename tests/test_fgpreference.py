"""The pure FG input precedence helper: no files, no eligibility changes."""
from __future__ import annotations

import pytest

from xemfg.core import fgpreference as pref
from xemfg.core.fginput import DLSSG, DLSSG_MANUAL, FSRFG, FSRFG30, UPSCALER, Decision


def auto(input: str | None) -> Decision:
    return Decision(input, input is not None, reasons=("fresh recommendation",))


def manual_dlssg() -> Decision:
    return Decision(None, False, candidates=(DLSSG,), blockers=("manual on Intel",),
                    dlssg_support=DLSSG_MANUAL)


def test_explicit_wins_over_live_recorded_and_recommendation():
    r = pref.resolve_fg_preference(explicit="DLSSG", live="fsrfg", recorded="Upscaler",
                                   recommendation=auto(FSRFG))
    assert r.fg_input == DLSSG and r.origin == pref.EXPLICIT
    assert not r.automatic and r.selected and r.rewrite_required


def test_explicit_is_case_insensitive_and_canonicalised():
    for raw, expected in (("fsrfg", FSRFG), ("DLSsg", DLSSG), ("upscaler", UPSCALER),
                          ("fsrfg30", FSRFG30)):
        r = pref.resolve_fg_preference(explicit=raw)
        assert r.fg_input == expected and r.origin == pref.EXPLICIT


def test_explicit_matching_live_case_insensitively_needs_no_rewrite():
    r = pref.resolve_fg_preference(explicit="FSRFG", live="fsrfg")
    assert r.fg_input == FSRFG and r.origin == pref.EXPLICIT
    assert not r.rewrite_required


@pytest.mark.parametrize("bad", ["auto", "", "   ", "FSR", "DLSS", "xefg"])
def test_invalid_explicit_input_is_rejected(bad):
    with pytest.raises(pref.FgPreferenceError) as exc:
        pref.resolve_fg_preference(explicit=bad)
    assert "unsupported FG input" in str(exc.value)


def test_invalid_explicit_input_is_not_masked_by_a_valid_live_value():
    with pytest.raises(pref.FgPreferenceError):
        pref.resolve_fg_preference(explicit="auto", live="FSRFG", recorded="Upscaler")


def test_live_supported_input_wins_over_recorded_and_recommendation():
    r = pref.resolve_fg_preference(live="upscaler", recorded="FSRFG", recommendation=auto(FSRFG))
    assert r.fg_input == UPSCALER and r.origin == pref.LIVE
    assert not r.automatic and r.selected and not r.rewrite_required


def test_live_supported_casing_is_kept_on_disk():
    r = pref.resolve_fg_preference(live="fsrfg30")
    assert r.fg_input == FSRFG30 and r.live_token == "fsrfg30"
    assert not r.rewrite_required  # canonicalising for comparison must not rewrite the file


def test_live_unrecognised_token_is_preserved_unmanaged():
    r = pref.resolve_fg_preference(live="Custom", recorded="FSRFG", recommendation=auto(FSRFG))
    assert r.fg_input is None and r.live_token == "Custom"
    assert r.origin == pref.UNMANAGED and r.unmanaged
    assert not r.supported and not r.selected and r.blocked is None
    assert r.keep_live and not r.rewrite_required
    assert any("preserved unchanged" in n for n in r.notes)


@pytest.mark.parametrize("flags", [{"reset": True}, {"clean_repair": True}])
def test_live_unrecognised_token_blocks_reset_and_clean_repair(flags):
    r = pref.resolve_fg_preference(live="Custom", recorded="FSRFG", recommendation=auto(FSRFG), **flags)
    assert r.fg_input is None and r.blocked
    assert r.unmanaged and not r.supported and not r.selected
    assert r.live_token == "Custom"
    assert any("reset or clean repair" in n for n in r.notes)


def test_explicit_supported_input_unblocks_reset():
    r = pref.resolve_fg_preference(explicit="FSRFG", live="Custom", reset=True)
    assert r.fg_input == FSRFG and r.origin == pref.EXPLICIT and r.blocked is None


def test_missing_live_key_falls_back_to_recorded():
    r = pref.resolve_fg_preference(live=None, recorded="dlssg", recommendation=auto(FSRFG))
    assert r.fg_input == DLSSG and r.origin == pref.RECORDED
    assert not r.automatic and r.selected and r.rewrite_required
    assert any("recorded choice" in n for n in r.notes)


def test_missing_live_and_recorded_falls_back_to_recommendation():
    r = pref.resolve_fg_preference(live=None, recorded=None, recommendation=auto(FSRFG))
    assert r.fg_input == FSRFG and r.origin == pref.RECOMMENDATION
    assert r.automatic and r.selected and r.rewrite_required


def test_missing_live_does_not_block_reset():
    r = pref.resolve_fg_preference(live=None, recorded="FSRFG", reset=True)
    assert r.fg_input == FSRFG and r.blocked is None and r.origin == pref.RECORDED


def test_missing_live_uses_recorded_choice_without_new_eligibility():
    """A recorded DLSSG stays manual/recorded even when the evaluator no longer recommends it."""
    r = pref.resolve_fg_preference(live=None, recorded="DLSSG", recommendation=manual_dlssg())
    assert r.fg_input == DLSSG and r.origin == pref.RECORDED
    assert not r.automatic and r.selected
    assert any("not a new automatic recommendation" in n for n in r.notes)


def test_unrecognised_recorded_value_is_ignored():
    r = pref.resolve_fg_preference(live=None, recorded="auto", recommendation=auto(UPSCALER))
    assert r.fg_input == UPSCALER and r.origin == pref.RECOMMENDATION
    assert any("recorded FGInput 'auto' is not supported" in n for n in r.notes)


def test_manual_recommendation_is_never_admitted():
    r = pref.resolve_fg_preference(live=None, recorded=None, recommendation=manual_dlssg())
    assert r.fg_input is None and r.origin == pref.NONE
    assert not r.automatic and not r.selected and r.blocked is None


def test_nothing_available_yields_no_choice():
    r = pref.resolve_fg_preference(live=None, recorded=None, recommendation=None)
    assert r.fg_input is None and r.origin == pref.NONE
    assert not r.automatic and not r.selected and r.blocked is None


@pytest.mark.parametrize("live", ["", "   "])
def test_present_but_blank_live_token_is_unmanaged(live):
    r = pref.resolve_fg_preference(live=live, recorded="FSRFG")
    assert r.fg_input is None and r.live_token == live and r.unmanaged and not r.supported
    assert r.keep_live
    assert pref.resolve_fg_preference(live=live, reset=True).blocked
