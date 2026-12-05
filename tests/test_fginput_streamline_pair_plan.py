"""Focused synthetic: the selected FG input decides whether duplicate Streamline pairs warn.

A native-FSR game keeps the duplicate-copy observation as technical evidence, but explicitly
selecting the DLSS/Streamline route still needs one unique pair, so the apply plan must say so.
No game files are touched; the fixtures model both inputs and a genuine Streamline conflict.
"""
from __future__ import annotations

from xemfg.core.models import Tier
from xemfg.core.ops import apply

from fakepe import make_dll
from fakes import TIER_FILES
from fakeset import make_ctx, setup_sets

PAIR = "more than one game-local Streamline pair candidate"

DUPLICATE_PAIRS = {
    "nvngx_dlssg.dll": make_dll("310.2.0.0"),
    "sl.interposer.dll": make_dll("2.4.0.0"),
    "sl.common.dll": make_dll("2.4.0.0"),
    "sl.dlss_g.dll": make_dll("2.4.0.0"),
    "bin/sl.interposer.dll": make_dll("2.4.0.0"),
}


def _build(world, tmp_path, files, name, fg_input=None):
    _, fetcher = setup_sets(world)
    root = world.faugus_game(name.lower(), name, tmp_path / name, files)
    ctx = make_ctx(world, fetcher)
    game = ctx.resolve(name)
    req = apply.Request(fg_input=fg_input) if fg_input else apply.Request()
    return apply.build(ctx, game, req), ctx.compat(game)


def pair_warnings(plan) -> list[str]:
    return [w for w in plan.warnings if PAIR in w]


def test_native_fsr_default_leaves_the_duplicate_pairs_as_detail(world, tmp_path):
    prep, report = _build(world, tmp_path, {**TIER_FILES["native"], **DUPLICATE_PAIRS}, "Native")
    assert report.tier == Tier.NATIVE_FG
    assert any(PAIR in c for c in report.evidence_conflicts)
    assert prep.opts.fg_input == "FSRFG"
    assert pair_warnings(prep.plan) == []


def test_explicit_dlssg_on_native_fsr_reports_the_pair_ambiguity(world, tmp_path):
    prep, report = _build(world, tmp_path, {**TIER_FILES["native"], **DUPLICATE_PAIRS},
                          "Native DLSSG", fg_input="DLSSG")
    assert report.tier == Tier.NATIVE_FG
    assert prep.opts.fg_input == "DLSSG"
    found = pair_warnings(prep.plan)
    assert len(found) == 1  # once, from the selected DLSS route
    assert found[0].startswith("DLSS evidence conflict:")


def test_dlssg_only_game_still_reports_the_pair_once(world, tmp_path):
    prep, report = _build(world, tmp_path, DUPLICATE_PAIRS, "Only DLSSG", fg_input="DLSSG")
    assert report.tier == Tier.DLSSG_ONLY
    conflict = [w for w in prep.plan.warnings
                if w.startswith("DLSS evidence conflict:") and PAIR in w]
    assert len(conflict) == 1  # unchanged, not duplicated by the DLSSG route


def test_native_fsr_keeps_a_genuine_streamline_conflict(world, tmp_path):
    files = {**TIER_FILES["native"], **DUPLICATE_PAIRS}
    files.pop("bin/sl.interposer.dll")
    files["sl.common.dll"] = make_dll("1.5.0.0")
    prep, report = _build(world, tmp_path, files, "Conflicting Native")
    assert report.tier == Tier.NATIVE_FG
    assert not any(PAIR in w for w in prep.plan.warnings)
    assert any("Streamline major 1" in w or "different Streamline majors" in w
               for w in prep.plan.warnings)
