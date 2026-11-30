"""INI key removal and helper-owned spoof key apply/restore, with no file writes."""
from __future__ import annotations

import pytest

from xemfg.core import ini
from xemfg.core import iniownership as own


def test_remove_key_is_section_scoped_and_preserves_comments_and_crlf():
    text = "[A]\r\n; keep me\r\nx=1\r\ny=2\r\n\r\n[B]\r\nx=3\r\n"
    i = ini.Ini(text)
    removed = i.remove("a", "X")
    assert removed == ini.Removal("a", "X", "1")
    assert i.text() == "[A]\r\n; keep me\r\ny=2\r\n\r\n[B]\r\nx=3\r\n"


def test_remove_missing_key_returns_none_and_changes_nothing():
    i = ini.Ini("[A]\r\nx=1\r\n")
    assert i.remove("A", "y") is None
    assert i.text() == "[A]\r\nx=1\r\n"


def test_remove_last_line_without_trailing_eol():
    i = ini.Ini("[A]\nkey=1")
    assert i.remove("A", "key") is not None
    assert i.text() == "[A]\n"


def test_missing_key_is_adopted_and_restored_by_removal():
    text = "[Spoofing]\r\n; keep\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    assert "[Spoofing]\r\n; keep\r\nDxgi=false\r\n" == applied.text
    assert applied.records == (own.OwnedKey("Spoofing", "Dxgi", None, "false"),)
    assert applied.adopted == ("[Spoofing] Dxgi",)
    assert applied.changed

    restored = own.restore_spoof_keys(applied.text, applied.records)
    assert restored.text == text
    assert restored.records == () and restored.released == ("[Spoofing] Dxgi",)
    assert restored.changed


def test_auto_value_is_adopted_and_restored_with_its_original_spelling():
    text = "[Spoofing]\r\nDxgi=Auto\r\nStreamlineSpoofing=auto\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false",
                                                      "StreamlineSpoofing": "true"}})
    assert applied.records[0] == own.OwnedKey("Spoofing", "Dxgi", "Auto", "false")
    assert applied.records[1] == own.OwnedKey("Spoofing", "StreamlineSpoofing", "auto", "true")
    assert "Dxgi=false\r\n" in applied.text

    restored = own.restore_spoof_keys(applied.text, applied.records)
    assert restored.text == text
    assert "\r\n" in restored.text and "\n" not in restored.text.replace("\r\n", "")


def test_existing_matching_value_is_never_adopted():
    text = "[Spoofing]\r\nDxgi=false\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    assert applied.text == text and applied.records == () and applied.edits == ()
    assert any("kept as the user's value, not owned" in n for n in applied.notes)
    # Nothing was owned, so leaving the route must not delete the user's value.
    restored = own.restore_spoof_keys(applied.text, applied.records)
    assert restored.text == text


def test_existing_different_value_is_a_reported_conflict():
    text = "[Spoofing]\r\nDxgi=true\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    assert applied.text == text and applied.records == () and applied.edits == ()
    assert applied.conflicts and "Dxgi" in applied.conflicts[0]
    assert "true" in applied.conflicts[0] and "false" in applied.conflicts[0]


def test_repeated_transition_updates_only_a_still_owned_value():
    text = "[Spoofing]\r\nDxgi=auto\r\n"
    first = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    second = own.apply_spoof_keys(first.text, {"Spoofing": {"Dxgi": "true"}}, first.records)
    assert second.records == (own.OwnedKey("Spoofing", "Dxgi", "auto", "true"),)
    assert "Dxgi=true" in second.text and "Dxgi=false" not in second.text
    assert own.restore_spoof_keys(second.text, second.records).text == text


def test_user_edit_after_helper_write_breaks_ownership():
    applied = own.apply_spoof_keys("[Spoofing]\r\nDxgi=auto\r\n", {"Spoofing": {"Dxgi": "false"}})
    edited = applied.text.replace("Dxgi=false", "Dxgi=true")
    transition = own.apply_spoof_keys(edited, {"Spoofing": {"Dxgi": "false"}}, applied.records)
    assert transition.text == edited and transition.conflicts
    assert transition.records == () and transition.released == ("[Spoofing] Dxgi",)
    restored = own.restore_spoof_keys(edited, applied.records)
    assert restored.text == edited and restored.conflicts and restored.records == ()
    assert restored.released == ("[Spoofing] Dxgi",)


def test_observed_divergence_is_never_restored_after_the_user_reverts():
    applied = own.apply_spoof_keys("[Spoofing]\r\nDxgi=auto\r\n", {"Spoofing": {"Dxgi": "false"}})
    edited = applied.text.replace("Dxgi=false", "Dxgi=true")
    transition = own.apply_spoof_keys(edited, {"Spoofing": {"Dxgi": "false"}}, applied.records)
    assert transition.records == ()  # observed edit released ownership

    # The user later happens to set the value back to the old helper write. The stale record is
    # gone, so leaving the route must not restore the original "auto" over it.
    reverted = transition.text.replace("Dxgi=true", "Dxgi=false")
    exited = own.restore_spoof_keys(reverted, transition.records)
    assert exited.text == reverted and exited.records == () and not exited.changed


def test_user_removal_after_helper_write_is_not_re_adopted():
    applied = own.apply_spoof_keys("[Spoofing]\r\nDxgi=auto\r\n", {"Spoofing": {"Dxgi": "false"}})
    removed = ini.Ini(applied.text)
    removed.remove("Spoofing", "Dxgi")
    transition = own.apply_spoof_keys(removed.text(), {"Spoofing": {"Dxgi": "false"}}, applied.records)
    assert transition.text == removed.text() and transition.conflicts
    assert transition.records == () and transition.released == ("[Spoofing] Dxgi",)


def test_case_insensitive_key_and_section_names_across_transitions():
    text = "[Spoofing]\r\nDxgi=auto\r\n"
    first = own.apply_spoof_keys(text, {"SPOOFING": {"DXGI": "false"}})
    assert first.records[0].section == "SPOOFING" and first.records[0].key == "DXGI"
    second = own.apply_spoof_keys(first.text, {"spoofing": {"dxgi": "true"}}, first.records)
    assert second.records == (own.OwnedKey("SPOOFING", "DXGI", "auto", "true"),)
    restored = own.restore_spoof_keys(second.text, second.records)
    assert restored.text == text


def test_unrelated_keys_and_sections_are_untouched():
    text = ("[Spoofing]\r\nDxgi=auto\r\nStreamlineSpoofing=true\r\n; note\r\n"
            "[Other]\r\nDxgi=auto\r\n")
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    assert "[Spoofing]\r\nDxgi=false\r\nStreamlineSpoofing=true\r\n; note\r\n[Other]\r\nDxgi=auto\r\n" \
        == applied.text
    assert applied.records == (own.OwnedKey("Spoofing", "Dxgi", "auto", "false"),)

    restored = own.restore_spoof_keys(applied.text, applied.records)
    assert restored.text == text


def test_apply_subset_keeps_records_for_other_owned_keys():
    text = "[Spoofing]\r\nDxgi=auto\r\nStreamlineSpoofing=auto\r\n"
    first = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false",
                                                     "StreamlineSpoofing": "true"}})
    second = own.apply_spoof_keys(first.text, {"Spoofing": {"Dxgi": "true"}}, first.records)
    assert {r.key: r.last_write for r in second.records} == {"Dxgi": "true",
                                                             "StreamlineSpoofing": "true"}
    restored = own.restore_spoof_keys(second.text, second.records)
    assert restored.text == text


def test_auto_proposed_as_auto_is_not_adopted():
    text = "[Spoofing]\r\nDxgi=auto\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "Auto"}})
    assert applied.text == text and applied.records == () and not applied.changed
    assert any("not adopted" in n for n in applied.notes)


def test_restore_matches_the_last_write_case_insensitively():
    text = "[Spoofing]\r\nDxgi=auto\r\n"
    applied = own.apply_spoof_keys(text, {"Spoofing": {"Dxgi": "false"}})
    cased = applied.text.replace("Dxgi=false", "Dxgi=FALSE")
    restored = own.restore_spoof_keys(cased, applied.records)
    assert restored.text == text and restored.released == ("[Spoofing] Dxgi",)


def test_no_proposal_and_no_records_is_a_noop():
    text = "[A]\r\nx=1\r\n"
    result = own.apply_spoof_keys(text, {})
    assert result.text == text and result.records == () and not result.changed
    restored = own.restore_spoof_keys(text, ())
    assert restored.text == text and restored.records == () and not restored.changed
