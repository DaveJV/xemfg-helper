"""Compatibility evidence: DLSS upscaling vs frame generation and Streamline versions."""
from __future__ import annotations

import pytest

from xemfg.core import compat, fsr4
from xemfg.core.config import Config
from xemfg.core.discovery import library
from xemfg.core.models import Tier
from xemfg.core.peversion import pe_file_version

from fakepe import make_dll
from fakes import TIER_FILES, make_pe


def analyze(world, title):
    lib = library.discover_all(world.locations(), Config())
    g = next(g for g in lib.games if g.title == title)
    return compat.analyze(g)


def dlss_files(sr="310.2.0.0", fg="310.2.0.0", interposer="2.4.0.0", dlss_g="2.4.0.0", reflex="2.4.0.0"):
    files = {
        "nvngx_dlssg.dll": make_dll(fg, b"dlssg"),
        "sl.interposer.dll": make_dll(interposer, b"sl"),
        "sl.common.dll": make_dll(interposer, b"common"),
        "sl.reflex.dll": make_dll(reflex, b"reflex"),
    }
    if sr is not None:
        files["nvngx_dlss.dll"] = make_dll(sr, b"dlss")
    if dlss_g is not None:
        files["sl.dlss_g.dll"] = make_dll(dlss_g, b"dlssg plugin")
    return files


def test_report_distinguishes_dlss_upscaling_from_frame_generation(world):
    world.steam_game("1", "Both", dlss_files(), exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "Both")

    # The existing tier/input decision is untouched: nvngx_dlss still means Upscaler.
    assert r.tier == Tier.UPSCALER and r.fg_input == "Upscaler"
    assert "dlss" in r.inputs and "dlssg" in r.inputs

    assert r.dlss_upscaling.name == "nvngx_dlss.dll"
    assert r.dlss_upscaling.version == "310.2.0.0"
    assert r.dlss_upscaling.path == "nvngx_dlss.dll"
    assert r.dlss_frame_generation.name == "nvngx_dlssg.dll"
    assert r.dlss_frame_generation.version == "310.2.0.0"
    assert r.streamline.present and r.streamline.version == "2.4.0.0"
    assert r.streamline.dlss_g.version == "2.4.0.0"
    assert r.streamline.dlss_g.path == "sl.dlss_g.dll"
    assert r.streamline.reflex.version == "2.4.0.0"
    assert r.streamline.find("sl.common.dll").version == "2.4.0.0"
    assert r.streamline.dlss_d is None
    assert r.streamline_integration.verified and r.streamline_integration.major == 2
    assert r.evidence_conflicts == []
    assert any("DLSS upscaling 310.2.0.0" in f and "Streamline SDK 2.4.0.0" in f for f in r.flags)


def test_dlssg_only_report_keeps_its_tier(world):
    files = {k: v for k, v in dlss_files().items() if k != "nvngx_dlss.dll"}
    world.steam_game("1", "OnlyFG", files, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "OnlyFG")
    assert r.tier == Tier.DLSSG_ONLY and r.fg_input is None
    assert r.dlss_upscaling is None
    assert r.dlss_frame_generation.version == "310.2.0.0"
    assert r.evidence_conflicts == []


def test_duplicate_streamline_copies_are_conflicting_evidence(world):
    files = dlss_files()
    files["bin/sl.interposer.dll"] = make_dll("2.4.0.0")
    world.steam_game("1", "TwoPairs", files, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "TwoPairs")
    assert any("more than one game-local Streamline pair candidate" in c for c in r.evidence_conflicts)
    assert any("DLSS evidence conflict" in w for w in r.warnings)


def test_contradictory_companion_major_is_conflicting_evidence(world):
    files = dlss_files()
    files["sl.common.dll"] = make_dll("1.5.0.0")
    world.steam_game("1", "Companion", files, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "Companion")
    assert any("sl.common.dll" in c and "Streamline major 1" in c for c in r.evidence_conflicts)


def test_streamline_without_frame_generation_is_evidence_only(world):
    world.steam_game("1", "SR", {
        **TIER_FILES["upscaler"],
        "sl.interposer.dll": make_dll("2.4.0"),
        "sl.reflex.dll": make_dll("2.4.0"),
    }, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "SR")
    assert r.tier == Tier.UPSCALER
    assert r.streamline.present and r.streamline.dlss_g is None
    assert r.evidence_conflicts == []  # Streamline without FG is normal


def test_conflicting_version_evidence_is_reported(world):
    world.steam_game("1", "Mixed", dlss_files(interposer="2.4.0.0", dlss_g="3.0.0.0"),
                     exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "Mixed")
    assert any("different Streamline majors" in c for c in r.evidence_conflicts)
    assert any("DLSS evidence conflict" in w for w in r.warnings)


def test_missing_interposer_is_conflicting_evidence(world):
    files = dlss_files()
    del files["sl.interposer.dll"]
    world.steam_game("1", "NoInterposer", files, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "NoInterposer")
    assert any("without a complete game-local Streamline" in c for c in r.evidence_conflicts)
    assert r.streamline.version is None


def test_matched_fsr_dlls_are_recorded_as_evidence(world):
    world.steam_game("1", "Fsr", {
        "amd_fidelityfx_upscaler_dx12.dll": make_dll("4.1.2.4555"),
        "ffx_fsr3_x64.dll": make_dll("3.0.0.0"),
        "ffx_frameinterpolation_x64.dll": make_dll("3.0.0.0"),
    })
    r = analyze(world, "Fsr")
    found = {d.name: d for d in r.evidence.fsr_dlls}
    assert found["amd_fidelityfx_upscaler_dx12.dll"].version == "4.1.2.4555"
    assert found["ffx_fsr3_x64.dll"].version == "3.0.0.0"
    assert found["amd_fidelityfx_upscaler_dx12.dll"].path == "amd_fidelityfx_upscaler_dx12.dll"
    assert r.tier == Tier.NATIVE_FG and r.fg_input == "FSRFG30"


def test_installed_optiscaler_payload_is_not_game_evidence(world):
    world.steam_game("1", "Managed", {
        **TIER_FILES["upscaler"],
        "OptiScaler/sl.interposer.dll": make_dll("2.4.0.0"),
        "OptiScaler/sl.dlss_g.dll": make_dll("2.4.0.0"),
        "_backup_20261129/sl.interposer.dll": make_dll("2.4.0.0"),
    }, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "Managed")
    assert not r.streamline.present and not r.evidence.dlss_framegen
    assert r.evidence_conflicts == []


def test_graphics_api_combinations_are_recorded_in_evidence(world):
    world.steam_game("1", "Apis", TIER_FILES["upscaler"],
                     exe_bytes=make_pe(strings=(b"d3d11.dll", b"d3d12.dll", b"vulkan-1.dll")))
    r = analyze(world, "Apis")
    assert r.evidence.graphics_apis[:3] == ("d3d12", "d3d11", "vulkan")


@pytest.mark.parametrize("fixture, expected", [
    ("native", "FSRFG"), ("native30", "FSRFG30"), ("upscaler", "Upscaler"),
])
def test_evaluator_preserves_the_legacy_inputs(world, fixture, expected):
    from xemfg.core import fginput as fg

    world.steam_game("1", "Game", TIER_FILES[fixture])
    r = analyze(world, "Game")
    d = fg.evaluate(r.evidence, fg.gpu_hint(0x1002))
    assert r.fg_input == expected and d.fg_input == expected and d.admitted


def test_unreadable_dll_versions_do_not_crash_or_invent_versions(world):
    world.steam_game("1", "Plain", {
        "nvngx_dlss.dll": b"not really a PE",
        "nvngx_dlssg.dll": b"not really a PE",
        "sl.interposer.dll": b"not really a PE",
        "sl.dlss_g.dll": b"not really a PE",
    }, exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    r = analyze(world, "Plain")
    assert r.dlss_upscaling.version is None and r.dlss_frame_generation.version is None
    assert r.streamline.present and r.streamline.version is None
    assert not any("DLSS upscaling" in f or "Streamline SDK" in f for f in r.flags)


def test_analysis_is_hardware_independent(world, monkeypatch):
    """compat.analyze must not consult the GPU: the same files give the same evidence on any machine."""
    from xemfg.core import gpu

    def explode(*args, **kwargs):
        raise AssertionError("compatibility analysis must not read the GPU")

    monkeypatch.setattr(gpu, "detect", explode)
    world.steam_game("1", "Both", dlss_files(), exe_bytes=make_pe(strings=(b"d3d12.dll",)))
    world.add_gpu(1, "0000:03:00.0", 0x1002, 0x7480, (11, 0, 2))
    r = analyze(world, "Both")
    assert r.evidence == compat.analyze(
        next(g for g in library.discover_all(world.locations(), Config()).games if g.title == "Both")).evidence
    assert not hasattr(r.evidence, "vendor")


def test_shared_pe_file_version_reader(tmp_path):
    p = tmp_path / "thing.dll"
    p.write_bytes(make_dll("3.7.10.42"))
    assert pe_file_version(p) == "3.7.10.42"
    assert fsr4.pe_version(p) == "3.7.10.42"  # the FSR4 inspection uses the same reader
    p.write_bytes(b"MZ not a real PE")
    assert pe_file_version(p) is None


@pytest.mark.parametrize("version", ["2.0.0.0", "2.4.0.0", "2.4.0.1", "3.10.0.0"])
def test_streamline_versions_round_trip(tmp_path, version):
    p = tmp_path / "sl.interposer.dll"
    p.write_bytes(make_dll(version))
    assert pe_file_version(p) == version
