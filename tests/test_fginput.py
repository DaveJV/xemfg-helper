"""The GPU-aware frame-generation input policy (core/fginput.py), independent of installs."""
from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path

import pytest

from xemfg.core import fginput as fg
from xemfg.core.manifest import Pairing, load as load_manifest

PAIRING = fg.PairingEvidence(id="v1.7.2", verified=True, mfgu_version="v1.7.2",
                             optiscaler_version="mfgunlocker-v1.7.2",
                             nightly_version="nightly-20261122",
                             digests=(("nightly", "a" * 64), ("optiscaler", "b" * 64), ("mfgu", "c" * 64)))

NVIDIA = fg.gpu_hint(0x10DE)
AMD = fg.gpu_hint(0x1002)
INTEL = fg.gpu_hint(0x8086)
OTHER = fg.gpu_hint(0x1234)
UNKNOWN = fg.GpuHint()


def dll(name: str, version: str | None, path: str = "") -> fg.DllVersion:
    return fg.DllVersion(name, version, path)


def pair(interposer: str | None = "2.4.0.0", plugin: str | None = "2.4.0.0",
         interposer_dir: str = "", plugin_dir: str = "", extra: tuple = ()) -> fg.StreamlineEvidence:
    idir = f"{interposer_dir}/" if interposer_dir else ""
    pdir = f"{plugin_dir}/" if plugin_dir else ""
    plugins = [
        dll("sl.interposer.dll", interposer, f"{idir}sl.interposer.dll"),
        dll("sl.dlss_g.dll", plugin, f"{pdir}sl.dlss_g.dll"),
    ]
    return fg.StreamlineEvidence(tuple(plugins) + extra)


def evidence(**over) -> fg.FgEvidence:
    """Coherent Streamline 2 DLSSG evidence on D3D12, with no upscaler input."""
    base = fg.FgEvidence(
        graphics_apis=("d3d12",),
        nvngx_dlssg=dll("nvngx_dlssg.dll", "310.2.0.0", "nvngx_dlssg.dll"),
        streamline=pair(),
    )
    return fg.with_conflicts(replace(base, **over))


def test_canonical_inputs_and_normalizer():
    assert fg.FG_INPUTS == ("FSRFG", "FSRFG30", "DLSSG", "Upscaler")
    assert fg.normalize_input("fsrfg") == "FSRFG"
    assert fg.normalize_input(" DLSsg ") == "DLSSG"
    assert fg.normalize_input("UPSCALER") == "Upscaler"
    assert fg.normalize_input("fsrfg30") == "FSRFG30"
    assert fg.normalize_input("auto") is None
    assert fg.normalize_input(None) is None


def test_gpu_hint_maps_only_known_vendors():
    assert (AMD.vendor, NVIDIA.vendor, INTEL.vendor) == (fg.AMD, fg.NVIDIA, fg.INTEL)
    assert OTHER.vendor == fg.UNKNOWN and not OTHER.known
    assert fg.gpu_hint(None).vendor == fg.UNKNOWN
    assert fg.hint_for(None) == fg.GpuHint()


@pytest.mark.parametrize("gpu", [AMD, NVIDIA, INTEL, UNKNOWN, None])
def test_fsr_frame_generation_is_gpu_independent(gpu):
    d = fg.evaluate(fg.FgEvidence(fsr_fg=True), gpu)
    assert d.fg_input == fg.FSRFG and d.admitted
    d = fg.evaluate(fg.FgEvidence(fsr30_fg=True), gpu)
    assert d.fg_input == fg.FSRFG30 and d.admitted


@pytest.mark.parametrize("gpu", [AMD, NVIDIA, INTEL, UNKNOWN, None])
@pytest.mark.parametrize("kind", ["dlss", "xess", "fsr31"])
def test_upscaler_input_is_gpu_independent(gpu, kind):
    e = {"dlss": fg.FgEvidence(dlss_upscaling=dll("nvngx_dlss.dll", "310.2.0.0")),
         "xess": fg.FgEvidence(xess=True),
         "fsr31": fg.FgEvidence(fsr31_upscaler=True)}[kind]
    d = fg.evaluate(e, gpu)
    assert d.fg_input == fg.UPSCALER and d.admitted
    assert any("HUD" in w for w in d.warnings)


def test_no_evidence_is_not_an_input():
    d = fg.evaluate(fg.FgEvidence(graphics_apis=("d3d12",)), NVIDIA, PAIRING)
    assert d.fg_input is None and not d.automatic and d.candidates == ()
    assert "no DLSS/XeSS/FSR upscaler or FSR FG evidence" in d.blockers


@pytest.mark.parametrize("vendor", [AMD, NVIDIA])
def test_dlssg_is_automatic_on_amd_and_nvidia_d3d12(vendor):
    d = fg.evaluate(evidence(), vendor, PAIRING)
    assert d.fg_input == fg.DLSSG and d.admitted
    assert d.dlssg_support == fg.DLSSG_AUTOMATIC
    assert any("eligible on D3D12" in r for r in d.reasons)
    assert any("runtime" in w for w in d.warnings)


def test_dlssg_is_manual_on_intel():
    d = fg.evaluate(evidence(), INTEL, PAIRING)
    assert d.fg_input is None and not d.automatic
    assert d.candidates == (fg.DLSSG,)
    assert d.dlssg_support == fg.DLSSG_MANUAL
    assert any("Intel" in b for b in d.blockers)


def test_amd_keeps_fsr_fg_priority():
    d = fg.evaluate(replace(evidence(), fsr_fg=True), AMD, PAIRING)
    assert d.fg_input == fg.FSRFG and d.admitted
    assert any("FSR FG keeps priority on AMD" in w for w in d.warnings)

    d = fg.evaluate(replace(evidence(), fsr30_fg=True), AMD, PAIRING)
    assert d.fg_input == fg.FSRFG30 and d.admitted


def test_nvidia_prefers_eligible_dlssg_over_fsr_and_upscaler():
    d = fg.evaluate(replace(evidence(), fsr_fg=True), NVIDIA, PAIRING)
    assert d.fg_input == fg.DLSSG and d.admitted
    d = fg.evaluate(replace(evidence(), dlss_upscaling=dll("nvngx_dlss.dll", "310.2.0.0")), NVIDIA, PAIRING)
    assert d.fg_input == fg.DLSSG and d.admitted


def test_amd_prefers_eligible_dlssg_over_upscaler_but_not_fsr():
    d = fg.evaluate(replace(evidence(), dlss_upscaling=dll("nvngx_dlss.dll", "310.2.0.0")), AMD, PAIRING)
    assert d.fg_input == fg.DLSSG and d.admitted


def test_an_uncertain_dlssg_leaves_a_qualifying_input_in_charge():
    legacy = evidence(streamline=pair("1.5.0.0", "1.5.0.0"))
    d = fg.evaluate(replace(legacy, fsr_fg=True), NVIDIA, PAIRING)
    assert d.fg_input == fg.FSRFG and d.admitted
    assert d.candidates == (fg.FSRFG, fg.DLSSG)
    assert any("Streamline 1" in w for w in d.warnings)


@pytest.mark.parametrize("apis, vendor, ok", [
    (("d3d12",), NVIDIA, True),
    (("vulkan",), NVIDIA, True),
    (("d3d12", "vulkan"), NVIDIA, True),
    (("d3d12",), AMD, True),
    (("vulkan",), AMD, False),
    (("d3d12", "vulkan"), AMD, False),
    ((), NVIDIA, False),
    ((), AMD, False),
    (("d3d11",), NVIDIA, False),
    (("d3d11", "d3d12"), NVIDIA, True),
])
def test_dlssg_api_matrix(apis, vendor, ok):
    d = fg.evaluate(evidence(graphics_apis=apis), vendor, PAIRING)
    assert d.admitted is ok
    if not ok:
        assert d.fg_input is None and d.blockers
        if d.dlssg_support == fg.DLSSG_MANUAL:
            assert fg.DLSSG in d.candidates


def test_streamline_1_is_manual_on_d3d12_and_unsupported_on_vulkan():
    legacy = evidence(streamline=pair("1.5.0.0", "1.5.0.0"))
    d = fg.evaluate(legacy, NVIDIA, PAIRING)
    assert not d.admitted and d.dlssg_support == fg.DLSSG_MANUAL
    assert any("Streamline 1" in b for b in d.blockers)
    d = fg.evaluate(replace(legacy, graphics_apis=("vulkan",)), NVIDIA, PAIRING)
    assert not d.admitted and d.dlssg_support == fg.DLSSG_UNSUPPORTED
    assert any("Vulkan is unsupported" in b for b in d.blockers)


def test_later_streamline_major_is_manual():
    d = fg.evaluate(evidence(streamline=pair("3.0.0.0", "3.0.0.0")), NVIDIA, PAIRING)
    assert not d.admitted and any("newer than the verified major 2" in b for b in d.blockers)


@pytest.mark.parametrize("interposer, plugin", [(None, "2.4.0.0"), ("2.4.0.0", None),
                                                ("0.0.0.0", "0.0.0.0")])
def test_unreadable_or_zero_streamline_versions_are_manual(interposer, plugin):
    d = fg.evaluate(evidence(streamline=pair(interposer, plugin)), NVIDIA, PAIRING)
    assert not d.admitted and fg.DLSSG in d.candidates


def test_mismatched_interposer_and_plugin_majors_are_contradictory():
    e = evidence(streamline=pair("2.4.0.0", "1.5.0.0"))
    assert any("different Streamline majors" in c for c in e.conflicts)
    d = fg.evaluate(e, NVIDIA, PAIRING)
    assert not d.admitted and any("conflicting Streamline evidence" in b for b in d.blockers)


def test_a_readable_companion_with_another_major_is_contradictory():
    extra = (dll("sl.common.dll", "1.5.0.0", "sl.common.dll"),)
    e = evidence(streamline=pair(extra=extra))
    assert any("sl.common.dll" in c and "major 1" in c for c in e.conflicts)
    assert not fg.evaluate(e, NVIDIA, PAIRING).admitted


def test_an_unreadable_companion_is_ignored():
    extra = (dll("sl.common.dll", None, "sl.common.dll"),)
    d = fg.evaluate(evidence(streamline=pair(extra=extra)), NVIDIA, PAIRING)
    assert d.admitted


def test_multiple_or_split_pairs_are_uncertain():
    two_interposers = pair(extra=(dll("sl.interposer.dll", "2.4.0.0", "bin/sl.interposer.dll"),))
    d = fg.evaluate(evidence(streamline=two_interposers), NVIDIA, PAIRING)
    assert not d.admitted and any("more than one" in b for b in d.blockers)

    split = pair(plugin_dir="bin")
    d = fg.evaluate(evidence(streamline=split), NVIDIA, PAIRING)
    assert not d.admitted and any("different directories" in b for b in d.blockers)


def test_missing_pair_or_ngx_only_framegen_is_manual():
    no_plugin = fg.StreamlineEvidence((dll("sl.interposer.dll", "2.4.0.0", "sl.interposer.dll"),))
    d = fg.evaluate(evidence(streamline=no_plugin), NVIDIA, PAIRING)
    assert not d.admitted and fg.DLSSG in d.candidates

    ngx_only = fg.with_conflicts(replace(evidence(), streamline=fg.StreamlineEvidence()))
    assert ngx_only.streamline.version is None  # never inferred from the NGX provider
    assert any("without a complete game-local Streamline" in c for c in ngx_only.conflicts)
    assert not fg.evaluate(ngx_only, NVIDIA, PAIRING).admitted


@pytest.mark.parametrize("vendor", [AMD, NVIDIA])
def test_dlssg_requires_a_verified_pairing(vendor):
    d = fg.evaluate(evidence(), vendor, None)
    assert not d.admitted and any("not verified" in b for b in d.blockers)
    bad = fg.PairingEvidence(id=None, verified=False, notes=("nightly N is documented with M",))
    d = fg.evaluate(evidence(), vendor, bad)
    assert not d.admitted and any("not verified" in b and "documented" in b for b in d.blockers)


def test_pairing_evidence_reads_manifest_identities_and_digests():
    m = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    versions = m.versions_of(m.current)
    p = fg.pairing_evidence(m, versions)
    assert p.verified and p.id == m.current and p.nightly_version == versions["nightly"]
    assert dict(p.digests)["optiscaler"] == m.components["optiscaler"][versions["optiscaler"]].sha256

    custom = dict(versions, nightly="nightly-19700101")
    p = fg.pairing_evidence(m, custom)
    assert not p.verified and p.id is None and p.notes

    p = fg.pairing_evidence(m, versions, hashes={"optiscaler": "0" * 64})
    assert not p.verified and any("optiscaler digest" in n for n in p.notes)

    inner = m.components["mfgu"][versions["mfgu"]].inner_sha256["MFGUnlocker.dll"]
    p = fg.pairing_evidence(m, versions, hashes={"mfgu_dll": inner})
    assert p.verified
    p = fg.pairing_evidence(m, versions, hashes={"mfgu_dll": "0" * 64})
    assert not p.verified and any("MFGUnlocker.dll digest" in n for n in p.notes)

    unpinned = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    unpinned.components["mfgu"][versions["mfgu"]].inner_sha256.clear()
    p = fg.pairing_evidence(unpinned, versions)
    assert not p.verified and any("MFGUnlocker.dll has no pinned digest" in n for n in p.notes)


def test_pairing_evidence_rejects_changed_digests_in_merged_manifest():
    m = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    versions = m.versions_of(m.current)
    trusted = fg.pairing_evidence(m, versions)
    assert trusted.verified
    trusted_digests = dict(trusted.digests)

    m.components["nightly"][versions["nightly"]].sha256 = "c" * 64
    m.components["optiscaler"][versions["optiscaler"]].sha256 = "a" * 64
    m.components["mfgu"][versions["mfgu"]].inner_sha256["MFGUnlocker.dll"] = "b" * 64
    p = fg.pairing_evidence(m, versions)
    assert not p.verified
    assert any("nightly digest " + "c" * 12 + " differs from the bundled" in n for n in p.notes)
    assert any("optiscaler digest " + "a" * 12 + " differs from the bundled" in n for n in p.notes)
    assert any("MFGUnlocker.dll digest " + "b" * 12 + " differs from the bundled" in n for n in p.notes)
    assert dict(p.digests) == trusted_digests  # reported values are the bundled ones, not the user's


def test_pairing_evidence_rejects_changed_component_identity():
    m = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    original = m.pairings[m.current].optiscaler
    tampered = "mfgunlocker-tampered"
    m.components["optiscaler"][tampered] = copy.deepcopy(m.components["optiscaler"][original])
    m.pairings[m.current].optiscaler = tampered

    p = fg.pairing_evidence(m, m.versions_of(m.current))
    assert p.id == m.current and not p.verified
    assert any("optiscaler version mfgunlocker-tampered differs from the bundled" in n for n in p.notes)


def test_pairing_evidence_rejects_a_new_custom_pairing():
    m = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    base = m.pairings[m.current]
    nightly = "nightly-custom-20990101"
    m.components["nightly"][nightly] = copy.deepcopy(m.components["nightly"][base.nightly])
    m.pairings["custom"] = Pairing("custom", base.mfgu, base.optiscaler, nightly, base.cyboman,
                                   base.created, base.notes, base.source)

    p = fg.pairing_evidence(m, m.versions_of("custom"))
    assert p.id == "custom" and not p.verified
    assert any("not declared by the bundled manifest" in n for n in p.notes)


def test_pairing_evidence_checks_actual_hashes_against_the_bundled_digests():
    m = load_manifest(Path("/nonexistent/xemfg-manifest.toml"))
    versions = m.versions_of(m.current)
    bundled = dict(fg.pairing_evidence(m, versions).digests)["optiscaler"]

    m.components["optiscaler"][versions["optiscaler"]].sha256 = "a" * 64
    p = fg.pairing_evidence(m, versions, hashes={"optiscaler": bundled})
    assert not p.verified  # the merged manifest still disagrees with the bundle
    assert any("differs from the bundled" in n for n in p.notes)


def test_dlss_upscaling_is_not_frame_generation():
    e = fg.FgEvidence(graphics_apis=("d3d12",), dlss_upscaling=dll("nvngx_dlss.dll", "310.2.0.0"))
    d = fg.evaluate(e, NVIDIA, PAIRING)
    assert d.fg_input == fg.UPSCALER and d.candidates == (fg.UPSCALER,)


def test_dlss_frame_generation_prefers_the_ngx_provider_for_display():
    e = evidence(streamline=pair(extra=(dll("sl.dlss_g.dll", "2.4.0.0", "x/sl.dlss_g.dll"),)))
    assert e.dlss_framegen_dll.name == "nvngx_dlssg.dll"


def test_unresolved_vendor_asks_only_when_the_choice_changes():
    d = fg.evaluate(evidence(), UNKNOWN, PAIRING)
    assert d.fg_input is None and not d.admitted
    assert any("GPU vendor is not resolved" in b for b in d.blockers)

    d = fg.evaluate(replace(evidence(), fsr_fg=True), UNKNOWN, PAIRING)
    assert d.fg_input is None and not d.admitted

    d = fg.evaluate(fg.FgEvidence(fsr_fg=True), UNKNOWN, PAIRING)
    assert d.fg_input == fg.FSRFG and d.admitted

    d = fg.evaluate(fg.FgEvidence(dlss_upscaling=dll("nvngx_dlss.dll", "310.2.0.0")), UNKNOWN, PAIRING)
    assert d.fg_input == fg.UPSCALER and d.admitted


def test_other_vendor_ids_are_unresolved():
    d = fg.evaluate(evidence(), OTHER, PAIRING)
    assert not d.admitted and any("GPU vendor is not resolved" in b for b in d.blockers)
