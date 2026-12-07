"""The lifecycle contract: one table maps real scan evidence to state, badges, filter and actions."""
from __future__ import annotations

import pytest

from xemfg.gui import lifecycle as L
from xemfg.gui.contracts import (BLOCKED, BLOCKER, CHOOSE, REVIEW, UNSUPPORTED, WARNING, Compatibility,
                                 GameEntry, Issue, OptiScalerStatus, Readiness, RenderGpu)

OK = L.Ctx()


def F(**kw):
    return L.Facts(**kw)


def C(**kw):
    return L.Ctx(**kw)


def visible_enabled(view):
    return {a.id: (a.visible, a.enabled) for a in view.actions}


# (id, facts, ctx, state, badges, filter, primary id or None, expected action flags)
TABLE = [
    ("ready", F(), OK, L.READY, ("Ready",), "ready", L.SETUP,
     {L.SETUP: (True, True), L.PREVIEW: (True, True), L.REMOVE: (False, False), L.SAVE: (False, False)}),
    ("ready with a warning", F(warnings=("Loader name already in use",)), OK, L.READY_WARN, ("Ready",), "ready",
     L.SETUP, {L.SETUP: (True, True)}),
    ("choose executable", F(needs_exe=True, can_change_exe=True, tier="incompatible"), OK, L.NEEDS_EXE,
     ("Action Needed",), "action", L.CHOOSE_EXE, {L.CHOOSE_EXE: (True, True), L.SETUP: (False, False)}),
    ("anti-cheat", F(anticheat=("EasyAntiCheat",)), OK, L.UNSUPPORTED, ("Unsupported",), "unsupported", None,
     {L.SETUP: (False, False), L.PREVIEW: (False, False)}),
    ("32-bit", F(bits32=True, tier="incompatible"), OK, L.UNSUPPORTED, ("Unsupported",), "unsupported", None,
     {L.SETUP: (False, False)}),
    ("dlss only", F(tier="dlssg-only"), OK, L.UNSUPPORTED, ("Unsupported",), "unsupported", None, {}),
    ("openfg", F(openfg=True), OK, L.CONFLICT, ("Conflict Detected",), "action", None,
     {L.SETUP: (False, False), L.MANAGE: (False, False)}),
    ("other optiscaler copy", F(foreign="dxgi.dll"), OK, L.CONFLICT, ("Conflict Detected",), "action", None,
     {L.SETUP: (False, False)}),
    ("unmanaged xemfg files", F(manual_found=True, manual_adoptable=True), OK, L.MANUAL,
     ("Existing Setup Detected",), "action", L.MANAGE, {L.MANAGE: (True, True)}),
    ("unmanaged files not adoptable", F(manual_found=True, manual_note="OptiScaler.ini is missing"), OK, L.MANUAL,
     ("Existing Setup Detected",), "action", L.MANAGE, {L.MANAGE: (True, False)}),
    ("installed", F(installed=True), OK, L.ON, ("Installed",), "installed", None,
     {L.SAVE: (True, False), L.REMOVE: (True, True), L.SETUP: (False, False)}),
    ("installed, edited", F(installed=True), C(dirty=True), L.ON, ("Installed",), "installed", None,
     {L.SAVE: (True, True), L.DISCARD: (True, True), L.REMOVE: (True, True)}),
    ("update available", F(installed=True, update_available=True), OK, L.UPDATE, ("Installed", "Update Available"),
     "installed", L.UPDATE_A, {L.UPDATE_A: (True, True), L.REMOVE: (True, True)}),
    ("repair needed", F(installed=True, repair_issues=("missing: dxgi.dll",)), OK, L.REPAIR,
     ("Installed", "Repair Needed"), "installed", L.REPAIR_A, {L.REPAIR_A: (True, True)}),
    ("repair beats update", F(installed=True, update_available=True, repair_issues=("changed: x",)), OK, L.REPAIR,
     ("Installed", "Repair Needed"), "installed", L.REPAIR_A, {L.UPDATE_A: (False, False)}),
    ("installed with openfg keeps remove only", F(installed=True, openfg=True, update_available=True), OK, L.ON,
     ("Installed", "Conflict Detected"), "installed", None,
     {L.REMOVE: (True, True), L.SAVE: (True, False), L.UPDATE_A: (False, False)}),
    ("live blocker (steam running)", F(blocked_now=(("Steam is running.", "Exit Steam completely, then select Scan."),)),
     OK, L.BLOCKED, ("Action Needed",), "action", L.SETUP, {L.SETUP: (True, False), L.PREVIEW: (True, False)}),
    ("installed + live blocker blocks every write", F(installed=True, blocked_now=(("The game is running.", ""),)), C(dirty=True),
     L.ON, ("Installed",), "installed", None,
     {L.SAVE: (True, False), L.REMOVE: (True, True)}),
    ("read only, ready", F(), C(writes_ok=False, write_reason="Game changes are locked"), L.READ_ONLY,
     ("Ready", "Read Only"), "ready", None, {L.SETUP: (False, False), L.PREVIEW: (True, False), L.REMOVE: (False, False)}),
    ("read only, installed", F(installed=True), C(writes_ok=False, write_reason="locked"), L.READ_ONLY,
     ("Installed", "Read Only"), "installed", None, {L.REMOVE: (True, False), L.SAVE: (True, False)}),
    ("read only conflict still shows the real status", F(openfg=True), C(writes_ok=False, write_reason="locked"),
     L.READ_ONLY, ("Conflict Detected", "Read Only"), "action", None, {L.SETUP: (False, False)}),
    ("busy", F(), C(busy=True), L.READY, ("Ready",), "ready", L.SETUP, {L.SETUP: (True, False), L.PREVIEW: (True, False)}),
    ("busy installed", F(installed=True, update_available=True), C(busy=True), L.UPDATE, ("Installed", "Update Available"),
     "installed", L.UPDATE_A, {L.UPDATE_A: (True, False), L.REMOVE: (True, False)}),
    ("stale scan after a change", F(installed=True), C(stale=True, dirty=True), L.ON, ("Installed",), "installed", None,
     {L.SAVE: (True, False), L.REMOVE: (True, False)}),
    ("stale scan, ready game", F(), C(stale=True), L.READY, ("Ready",), "ready", L.SETUP, {L.SETUP: (True, False)}),
]


@pytest.mark.parametrize("name,facts,ctx,state,badges,flt,primary,flags", TABLE, ids=[t[0] for t in TABLE])
def test_contract_table(name, facts, ctx, state, badges, flt, primary, flags):
    view = L.resolve(facts, ctx)
    assert view.state == state
    assert tuple(t for t, _ in view.badges)[:len(badges)] == badges
    assert L.FILTER_OF[view.base] == flt
    visible_primary = [a.id for a in view.actions if a.kind == "primary" and a.visible]
    assert visible_primary == ([primary] if primary else [])
    assert len(visible_primary) <= 1
    have = visible_enabled(view)
    for action, expected in flags.items():
        assert have[action] == expected, (action, have[action], expected)
    for a in view.actions:
        assert not (a.enabled and not a.visible)
        if a.visible and not a.enabled and a.kind != "menu":
            assert a.why, f"disabled {a.id} must explain itself"


def test_disabled_reason_names_the_cause():
    why = {n: L.resolve(*args).act(L.SETUP).why for n, args in {
        "readonly": (F(), C(writes_ok=False, write_reason="Game changes are locked")),
        "busy": (F(), C(busy=True)),
        "stale": (F(), C(stale=True)),
        "live": (F(blocked_now=(("Steam is running.", "Exit Steam."),)), OK)}.items()}
    assert why["readonly"] == "Game changes are locked"
    assert "in progress" in why["busy"]
    assert "scan" in why["stale"]
    assert why["live"].startswith("Steam is running.")


def test_filters_partition_every_state():
    assert set(L.FILTER_OF) == set(L.ALL_STATES) - {L.READ_ONLY}
    names = {key for key, _ in L.FILTERS}
    assert set(L.FILTER_OF.values()) <= names - {"all"}


def test_remove_is_never_offered_for_a_game_xemfg_does_not_own():
    for facts in (F(), F(manual_found=True, manual_adoptable=True), F(openfg=True), F(foreign="dxgi.dll"),
                  F(anticheat=("BattlEye",))):
        assert not L.resolve(facts, OK).act(L.REMOVE).visible


def test_no_write_action_when_ownership_conflicts():
    for facts in (F(openfg=True), F(foreign="winmm.dll"), F(anticheat=("BattlEye",))):
        view = L.resolve(facts, OK)
        for aid in (L.SETUP, L.MANAGE, L.UPDATE_A, L.REPAIR_A, L.SAVE, L.REMOVE):
            assert not view.act(aid).enabled


def test_input_and_fsr4_switches_follow_the_save_path_gates():
    view = L.resolve(F(installed=True, amd_fsr4=True), OK)
    assert view.act(L.FG_INPUT).enabled and view.act(L.FSR4).enabled
    for facts, ctx in ((F(installed=True, amd_fsr4=True, openfg=True), OK), (F(installed=True, amd_fsr4=True), C(busy=True)),
                       (F(installed=True, amd_fsr4=True, input_choices=1, fsr4_choices=1), OK)):
        blocked = L.resolve(facts, ctx)
        for aid in (L.FG_INPUT, L.FSR4):
            assert not blocked.act(aid).enabled and blocked.act(aid).why
    assert not L.resolve(F(installed=True), OK).act(L.FSR4).visible


# ------------------------------------------------------------------ evidence -> facts


def entry(*, readiness=None, tier="native-fg", ev=(), opt=None, **kw):
    return GameEntry(key="k", title="T", apis=("DirectX 12",), executable="T.exe", install_dir="C:/g",
                     compatibility=Compatibility(tier, "summary", ev),
                     optiscaler=opt or OptiScalerStatus(False, "Not installed"), readiness=readiness, **kw)


def test_facts_from_a_blocked_readiness_are_a_live_blocker_not_a_conflict():
    ready = Readiness(BLOCKED, "Steam is running.", (Issue("Steam is running.", "Exit Steam."),))
    f = L.facts_of(entry(readiness=ready), None)
    assert f.blocked_now == (("Steam is running.", "Exit Steam."),)
    assert L.base_state(f) == L.BLOCKED


def test_facts_keep_anticheat_a_hard_stop_even_when_readiness_is_blocked():
    ready = Readiness(BLOCKED, "Anti-cheat detected: EAC.", (Issue("Anti-cheat detected: EAC."),))
    f = L.facts_of(entry(readiness=ready, anticheat=("EAC",)), None)
    assert f.blocked_now == ()
    assert L.base_state(f) == L.UNSUPPORTED


def test_facts_choose_state_comes_from_the_executable_tie():
    ready = Readiness(CHOOSE, "Choose which executable starts this game.")
    game = entry(readiness=ready, tier="incompatible", executable_candidates=("a.exe", "b.exe"))
    f = L.facts_of(game, None)
    assert L.base_state(f) == L.NEEDS_EXE and f.can_change_exe


def test_facts_warnings_and_managed_evidence():
    ready = Readiness("caution", "dxgi.dll is already used", (Issue("dxgi.dll is already used", "", WARNING),))
    assert L.base_state(L.facts_of(entry(readiness=ready), None)) == L.READY_WARN
    managed = OptiScalerStatus(True, "Managed by XeMFG Helper", update="available", repair=("missing: dxgi.dll",))
    f = L.facts_of(entry(opt=managed, readiness=Readiness(REVIEW, "ok")), None)
    assert f.installed and f.update_available and f.repair_issues == ("missing: dxgi.dll",)
    assert L.base_state(f) == L.REPAIR


def test_unrecognized_optiscaler_is_a_conflict_but_recognized_manual_files_are_not():
    other = OptiScalerStatus(False, "OptiScaler installed manually as dxgi.dll", foreign="dxgi.dll")
    assert L.base_state(L.facts_of(entry(opt=other, readiness=Readiness(REVIEW, "ok")), None)) == L.CONFLICT
    manual = OptiScalerStatus(False, "Manual XeMFG setup recognized", manual_xemfg=True, adoptable=True)
    assert L.base_state(L.facts_of(entry(opt=manual, readiness=Readiness(REVIEW, "ok")), None)) == L.MANUAL


def test_unsupported_readiness_is_unsupported():
    ready = Readiness(UNSUPPORTED, "No supported frame generation", (Issue("x"),))
    game = entry(readiness=ready, tier="incompatible")
    assert L.base_state(L.facts_of(game, None)) == L.UNSUPPORTED


def test_fsr4_action_follows_the_real_gpu_gate():
    from xemfg.gui.contracts import ChoiceOption

    game = entry(readiness=Readiness(REVIEW, "ok"), fsr4_options=(ChoiceOption("official", "Official"),),
                 opt=OptiScalerStatus(True, "Managed"))
    amd = RenderGpu("Radeon", "AMD", True)
    nv = RenderGpu("GeForce", "NVIDIA", False)
    assert L.facts_of(game, amd).amd_fsr4 and not L.facts_of(game, nv).amd_fsr4
