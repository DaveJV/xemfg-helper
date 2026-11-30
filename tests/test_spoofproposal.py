"""Scoped DLSSG spoof proposals: keys only, no profile beyond the audited vendor pair."""
from __future__ import annotations

import pytest

from xemfg.core import iniownership as own
from xemfg.core import spoofproposal as sp
from xemfg.core.fginput import AMD, DLSSG, INTEL, NVIDIA, FSRFG, FSRFG30, UPSCALER, PairingEvidence

PAIRING = PairingEvidence(id="v1.7.2", verified=True, mfgu_version="v1.7.2",
                          optiscaler_version="mfgunlocker-v1.7.2",
                          nightly_version="nightly-20261122")
UNVERIFIED = PairingEvidence(id="v1.7.2", verified=False)
NO_ID = PairingEvidence(id=None, verified=True)


def propose(vendor=AMD, pairing=PAIRING, fg_input=DLSSG, apis=("d3d12",)) -> sp.SpoofProposal:
    return sp.propose_dlssg_spoof_keys(vendor=vendor, pairing=pairing, fg_input=fg_input,
                                       graphics_apis=apis)


def test_amd_d3d12_proposal_is_exactly_dxgi_and_streamline():
    p = propose()
    assert p.profile == sp.AMD_DLSSG and p.applies
    assert p.keys == (
        sp.ProposedKey("Spoofing", "Dxgi", "false"),
        sp.ProposedKey("Spoofing", "StreamlineSpoofing", "true"),
    )
    assert p.as_mapping() == {"Spoofing": {"Dxgi": "false", "StreamlineSpoofing": "true"}}
    assert all(k.key != "SpoofHAGS" for k in p.keys)


def test_amd_vulkan_uses_the_same_narrow_pair_and_leaves_vulkan_keys_alone():
    p = propose(apis=("vulkan",))
    assert p.profile == sp.AMD_DLSSG
    assert p.as_mapping() == {"Spoofing": {"Dxgi": "false", "StreamlineSpoofing": "true"}}
    assert any("manual AMD Vulkan" in reason for reason in p.reasons)
    assert all(k.key not in ("Vulkan", "VulkanExtensionSpoofing") for k in p.keys)


def test_amd_dual_api_uses_the_same_pair():
    p = propose(apis=("d3d12", "vulkan"))
    assert p.as_mapping() == {"Spoofing": {"Dxgi": "false", "StreamlineSpoofing": "true"}}


@pytest.mark.parametrize("apis", [("d3d12",), ("vulkan",), ("d3d12", "vulkan")])
def test_nvidia_sets_only_dxgi_and_leaves_upstream_spoof_defaults(apis):
    p = propose(vendor=NVIDIA, apis=apis)
    assert p.profile == sp.NVIDIA_DLSSG
    assert p.keys == (sp.ProposedKey("Spoofing", "Dxgi", "false"),)
    assert p.as_mapping() == {"Spoofing": {"Dxgi": "false"}}
    keys = {k.key for k in p.keys}
    assert "StreamlineSpoofing" not in keys and "SpoofHAGS" not in keys
    assert any("upstream auto" in reason for reason in p.reasons)


@pytest.mark.parametrize("vendor", [INTEL, "unknown", "vendor 0x1234", ""])
def test_intel_and_unknown_vendors_get_no_profile(vendor):
    p = propose(vendor=vendor)
    assert not p.applies and p.profile is None and p.keys == ()
    assert p.reasons


@pytest.mark.parametrize("pairing", [None, UNVERIFIED, NO_ID])
def test_unverified_or_identityless_pairing_gets_no_profile(pairing):
    p = propose(pairing=pairing)
    assert not p.applies and p.profile is None
    assert any("not verified" in reason for reason in p.reasons)


@pytest.mark.parametrize("fg_input", [FSRFG, FSRFG30, UPSCALER, None, "auto", "nonsense"])
def test_non_dlssg_routes_are_unchanged(fg_input):
    p = propose(fg_input=fg_input)
    assert not p.applies and p.profile is None and p.keys == ()


@pytest.mark.parametrize("apis", [(), ("d3d11",), ("opengl",), ("d3d11", "opengl")])
def test_unsupported_apis_get_no_profile(apis):
    p = propose(apis=apis)
    assert not p.applies and p.profile is None
    assert any("D3D12 or Vulkan" in reason for reason in p.reasons)


def test_vendor_input_and_api_matching_is_case_insensitive():
    p = propose(vendor="amd", fg_input="dlssg", apis=("D3D12",))
    assert p.profile == sp.AMD_DLSSG
    p = propose(vendor="NVIDIA", fg_input="Dlssg", apis=("VULKAN",))
    assert p.profile == sp.NVIDIA_DLSSG
    p = propose(vendor="intel", fg_input="dlssg", apis=("d3d12",))
    assert not p.applies


def test_proposal_combines_with_ownership_so_user_values_win():
    p = propose()
    text = "[Spoofing]\r\nDxgi=true\r\nStreamlineSpoofing=auto\r\n"
    applied = own.apply_spoof_keys(text, p.as_mapping())
    assert "Dxgi=true" in applied.text  # explicit user value conflicts, is not overwritten
    assert "StreamlineSpoofing=true" in applied.text
    assert applied.conflicts and "Dxgi" in applied.conflicts[0]
    assert applied.records == (own.OwnedKey("Spoofing", "StreamlineSpoofing", "auto", "true"),)
