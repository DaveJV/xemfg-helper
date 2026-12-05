"""Typed compatibility and setup presentation: real core scan results over disposable game folders.

Only observed support may carry a check mark; unknown and neutral facts never look passed; a
compatible estimate alone never reads as ready when the backend reports a blocker.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xemfg.core.compat import analyze
from xemfg.core.models import Game, Source
from xemfg.gui import assessment, production
from xemfg.gui.contracts import (BLOCKED, BLOCKER, CAUTION, CHOOSE, FOUND, INFO, LOCKED, MISSING, REVIEW, UNCHECKED,
                                 UNSUPPORTED, WARNING, Compatibility, EvidenceItem, GameEntry, OptiScalerStatus)

from fakes import RESHADE_DLL, TIER_FILES
from fakepe import make_dll
from test_windows_dll_loading import make_pe

DX12 = make_pe(imports=("d3d12.dll", "dxgi.dll"))


def folder(tmp_path, name="Fixture", files=None, exe=DX12, candidates=(), source=Source.ROOT, appid=None):
    root = tmp_path / name
    root.mkdir()
    todo = dict(TIER_FILES["native"] if files is None else files)
    if exe is not None:
        todo["Game.exe"] = exe
    for candidate in candidates:
        todo[candidate] = DX12
    for rel, data in todo.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return Game(f"{source.value}:{root}", name, source, root, root / "Game.exe" if exe is not None else None,
                [root / c for c in candidates], appid=appid)


def assess(game, *, mode="live", live=()):
    report = analyze(game)
    compat = assessment.compatibility(game, report, ("raw line",), mod_labels={"reshade": "ReShade"})
    return compat, assessment.readiness(game, compat, mode=mode, live=live)


def entry(compat, setup, title="Fixture"):
    return GameEntry(key="k", title=title, apis=(), executable="Game.exe", install_dir="C:/fixture",
                     compatibility=compat, optiscaler=OptiScalerStatus(False, "Not installed"), readiness=setup)


def kinds(compat):
    return {item.text: item.kind for item in compat.evidence}


def only_support_is_checked(compat):
    for item in compat.evidence:
        assert (assessment.MARKS[item.kind] == "\u2713") == (item.kind == FOUND)
        if item.kind == FOUND:
            assert not item.text.startswith(("No ", "Graphics API not", "Anti-cheat"))


def test_compatible_game_separates_estimate_support_and_gaps(tmp_path):
    compat, setup = assess(folder(tmp_path))
    facts = kinds(compat)
    assert compat.tier == "native-fg" and compat.summary == "Includes FSR frame generation"
    assert facts["DirectX 12 detected"] == FOUND and facts["FSR frame generation files"] == FOUND
    assert facts["No known anti-cheat files"] == MISSING  # absence is not a passed check
    assert not any(k in (WARNING, BLOCKER) for k in facts.values())
    assert setup.state == REVIEW and setup.label == "Ready to preview" and not setup.issues
    only_support_is_checked(compat)


def test_missing_optional_evidence_is_never_support(tmp_path):
    compat, setup = assess(folder(tmp_path, files={"libxess.dll": b"x"}), mode="apply")
    facts = kinds(compat)
    assert facts["Upscaler files: XeSS"] == FOUND
    assert facts["No FSR frame generation files"] == MISSING
    assert not any("Engine" in text for text in facts)
    assert setup.state == UNCHECKED  # the upscaler ghosting note affects results, not applying
    assert any(i.kind == WARNING and not i.affects_setup for i in compat.evidence)
    only_support_is_checked(compat)


def test_anti_cheat_is_a_blocker_with_a_next_step(tmp_path):
    game = folder(tmp_path, files={**TIER_FILES["native"], "EasyAntiCheat/settings.json": b"{}"})
    compat, setup = assess(game)
    assert setup.state == BLOCKED and setup.headline == "Anti-cheat detected: EasyAntiCheat."
    assert setup.issues[0].next_step and compat.evidence[0].kind == BLOCKER
    assert "No known anti-cheat files" not in kinds(compat)
    only_support_is_checked(compat)


@pytest.mark.parametrize("imports, files, headline", [
    (("d3d11.dll",), {}, "Needs DirectX 12 or Vulkan; found DirectX 11."),
    (("kernel32.dll",), {}, "Compatibility could not be confirmed: no graphics API or upscaler was detected."),
    (("d3d12.dll",), {}, "No supported frame generation or upscaler was found."),
])
def test_incompatible_or_undetected_games_are_not_available(tmp_path, imports, files, headline):
    compat, setup = assess(folder(tmp_path, files=files, exe=make_pe(imports=imports)))
    assert setup.state == UNSUPPORTED and setup.headline == headline
    if imports == ("kernel32.dll",):
        assert kinds(compat)["Graphics API not detected"] == MISSING
    only_support_is_checked(compat)


def test_a_directx_12_import_alone_is_never_ready(tmp_path):
    compat, setup = assess(folder(tmp_path, files={}))
    assert kinds(compat)["DirectX 12 detected"] == FOUND
    assert setup.state == UNSUPPORTED and setup.state != REVIEW


def test_unknown_executable_asks_for_a_choice(tmp_path):
    compat, setup = assess(folder(tmp_path, files={}, exe=None, candidates=("A.exe", "B.exe")))
    assert compat.tier == "unknown" and setup.state == CHOOSE
    assert setup.issues[0].next_step == "Select Choose next to Executable."
    assert not any(i.kind == FOUND for i in compat.evidence)


def test_foreign_proxy_and_manual_optiscaler_are_warnings(tmp_path):
    compat, setup = assess(folder(tmp_path, files={**TIER_FILES["native"], "dxgi.dll": RESHADE_DLL}))
    assert setup.state == CAUTION and setup.headline == "dxgi.dll is already used by ReShade."
    assert "will not overwrite" in setup.issues[0].next_step
    manual = folder(tmp_path, "Manual", files={**TIER_FILES["native"], "winmm.dll": b"MZ OptiScaler v10.0.0-dev"})
    compat, setup = assess(manual)
    assert setup.state == CAUTION and "installed as winmm.dll, outside XeMFG Helper" in setup.headline
    assert (manual.install_dir / "winmm.dll").read_bytes() == b"MZ OptiScaler v10.0.0-dev"


def test_evidence_conflicts_are_warnings(tmp_path):
    game = folder(tmp_path)
    report = analyze(game)
    report.evidence = report.evidence.__class__(**{**report.evidence.__dict__, "conflicts": ("two versions",)})
    item = next(i for i in assessment.facts(game, report) if "two versions" in i.text)
    assert item.kind == WARNING


def duplicate_streamline_files():
    files = dict(TIER_FILES["native"])
    files.update({
        "nvngx_dlssg.dll": make_dll("310.2.0.0"),
        "sl.interposer.dll": make_dll("2.4.0.0"),
        "sl.dlss_g.dll": make_dll("2.4.0.0"),
        "sl.common.dll": make_dll("2.4.0.0"),
        "bin/sl.interposer.dll": make_dll("2.4.0.0"),
    })
    return files


PAIR = "more than one game-local Streamline pair candidate"


def test_native_fsr_duplicate_streamline_pairs_are_technical_only(tmp_path):
    game = folder(tmp_path, files=duplicate_streamline_files())
    report = analyze(game)
    assert report.tier == "native-fg" and report.fg_input == "FSRFG"
    assert any(PAIR in c for c in report.evidence_conflicts)
    assert not any(PAIR in w for w in report.warnings)

    compat = production.game_compatibility(SimpleNamespace(), game, report, selected_input="FSRFG")
    assert not any(PAIR in i.text for i in compat.evidence)
    assert any(PAIR in line for line in compat.technical)  # kept as diagnostic detail
    setup = assessment.readiness(game, compat, mode="live")
    assert setup.state == REVIEW and "Streamline pair" not in setup.headline

    # Without an explicit selection the report's native FSR input is authoritative.
    assert not any(PAIR in i.text for i in assessment.facts(game, report))


def test_native_fsr_keeps_other_streamline_conflicts_as_warnings(tmp_path):
    files = duplicate_streamline_files()
    files.pop("bin/sl.interposer.dll")
    files["sl.common.dll"] = make_dll("1.5.0.0")
    game = folder(tmp_path, files=files)
    report = analyze(game)
    assert report.tier == "native-fg"
    assert any("different Streamline majors" in w or "Streamline major 1" in w for w in report.warnings)
    assert any("Streamline major 1" in i.text and i.kind == WARNING for i in assessment.facts(game, report))


def test_dlss_route_keeps_the_duplicate_streamline_pair_warning(tmp_path):
    game = folder(tmp_path, files=duplicate_streamline_files())
    report = analyze(game)

    compat = production.game_compatibility(SimpleNamespace(), game, report, selected_input="DLSSG")
    item = next(i for i in compat.evidence if PAIR in i.text)
    assert item.kind == WARNING

    from xemfg.core import fginput as fg
    decision = fg.evaluate(report.evidence, fg.gpu_hint(0x10DE))
    assert decision.dlssg_support == "manual"
    assert any(PAIR in warning for warning in decision.warnings)


def test_dlssg_only_game_still_warns_about_duplicate_streamline_pairs(tmp_path):
    game = folder(tmp_path, files={
        "nvngx_dlssg.dll": make_dll("310.2.0.0"),
        "sl.interposer.dll": make_dll("2.4.0.0"),
        "sl.dlss_g.dll": make_dll("2.4.0.0"),
        "bin/sl.interposer.dll": make_dll("2.4.0.0"),
    })
    report = analyze(game)
    assert report.tier == "dlssg-only" and report.fg_input is None
    assert any(PAIR in w for w in report.warnings)
    assert any(PAIR in i.text and i.kind == WARNING for i in assessment.facts(game, report))


def review(blockers=(), process="not_running", launcher="not_applicable"):
    def domain(state, allowed):
        return SimpleNamespace(state=SimpleNamespace(value=state), allows_deployment=state in allowed, reason=state)

    return SimpleNamespace(blockers=tuple(blockers), diagnostics=(), readiness=SimpleNamespace(
        process=domain(process, ("not_running",)), launcher=domain(launcher, ("not_applicable", "stable"))))


@pytest.mark.parametrize("source, observed, first", [
    ("root", review(("process: running (x)",), process="running"), "The game is running."),
    ("root", review(("process: unknown (x)",), process="unknown"), "Could not confirm that the game is closed."),
    ("steam", review(("launcher: busy",), launcher="updating"),
     "Steam is updating this game or has not finished installing it."),
    ("steam", review(("Close the game and launchers; no client will be terminated automatically.",),
                     launcher="stable"), "Steam is running."),
    ("epic", review(("launcher: no per-game updater state",), launcher="unknown"),
     "Setup is blocked for games installed through Epic Games: XeMFG Helper cannot check for pending updates."),
    ("root", review(("something new",)), "something new"),
])
def test_live_blockers_override_a_compatible_estimate(tmp_path, source, observed, first):
    live = assessment.live_issues(observed, source)
    compat, setup = assess(folder(tmp_path), live=live)
    assert compat.ready and setup.state == BLOCKED and setup.headline == first


def test_scan_probe_reports_a_running_game_and_a_failed_check_is_not_clear(tmp_path):
    game = folder(tmp_path)
    compat, _ = assess(game)
    running = production.setup_status(game, compat, True, lambda g: review(("process: running (1)",), "running"))
    assert running.state == BLOCKED and any("process: running" in line for line in running.technical)

    def broken(_game):
        raise OSError("snapshot failed")

    failed = production.setup_status(game, compat, True, broken)
    assert failed.state == BLOCKED and "could not run" in failed.headline
    assert production.setup_status(game, compat, False, None).state == LOCKED
    assert production.setup_status(game, compat, True, None).state == UNCHECKED


def test_failure_messages_are_plain_and_keep_unknown_text():
    assert assessment.failure_message("process: running (1 process(es)); proxy dxgi.dll: unknown (x)", True) == (
        "Nothing was changed: the game is running; the game may not load the chosen loader file.")
    assert assessment.failure_message("Unsupported choice: x", True) == "Nothing was changed: Unsupported choice: x."
    assert assessment.failure_message("OSError: disk", False) == "Did not finish: OSError: disk"


def test_tooltips_are_compact_escaped_and_leave_raw_output_to_details(qapp):
    from xemfg.gui.evidence_dialog import EvidenceDialog
    from xemfg.gui.games_table import compat_tooltip_html, setup_tooltip_html

    compat = Compatibility("incompatible", "Anti-cheat detected", (
        EvidenceItem("Anti-cheat <b>x</b>", BLOCKER, "Stop <i>y</i>"), EvidenceItem("DirectX 12 detected", FOUND),
        *(EvidenceItem(f"fact {n}", INFO) for n in range(20))), ("Install: C:/raw/path.dll",))
    game = entry(compat, assessment.readiness(
        SimpleNamespace(exe=Path("Game.exe"), exe_candidates=[]), compat, mode="live"))
    hover, status = compat_tooltip_html(game), setup_tooltip_html(game)
    for html in (hover, status):
        assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
        assert "raw/path" not in html and "guarantee" not in html
    assert "\u2713" not in hover and "\u2713" not in status  # no check marks on a blocked game
    assert "fact 5" not in hover and "&lt;i&gt;y&lt;/i&gt;" in status
    dialog = EvidenceDialog(game)
    text = dialog.text.toPlainText()
    assert "Install: C:/raw/path.dll" in text and "fact 19" in text and "does not guarantee" in text
    assert dialog.text.isReadOnly() and "<b>x</b>" in text
    dialog.close()


def test_without_a_scan_time_check_nothing_reads_as_ready():
    ready = entry(Compatibility("native-fg", "x"), None)
    assert ready.setup.label == "Not checked"
    assert entry(Compatibility("incompatible", "no"), None).setup.state == UNSUPPORTED
