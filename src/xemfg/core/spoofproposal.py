"""Small, scoped DLSSG spoof proposals for the verified pairing.

Keys and defaults were checked against the pinned `mfgunlocker-v1.7.2` OptiScaler.ini:

* `[Spoofing] StreamlineSpoofing`: default `auto`, which upstream resolves to `true`.
* `[Spoofing] Dxgi`: default `auto`, which upstream resolves to `true` on AMD/Intel and `false` on
  NVIDIA.
* `[Spoofing] SpoofHAGS`: default `auto`, which upstream resolves to `false` unless the DLSSG mod
  is enabled. It is deliberately never proposed here, particularly for pre-Ada NVIDIA cards.

The proposal is limited to an explicit DLSSG route on a verified component pairing and a D3D12 or
Vulkan API. AMD gets the narrow `Dxgi=false` + `StreamlineSpoofing=true` pair so Streamline sees a
spoofed adapter even with whole-game DXGI spoofing off. NVIDIA gets only `Dxgi=false`, which is the
upstream default for NVIDIA anyway; `StreamlineSpoofing` and `SpoofHAGS` stay on upstream `auto`.
Intel, unknown vendors, unverified pairings and non-DLSSG routes get no proposal.

No vendor device/vendor IDs, Vulkan identity keys, extension spoofing, FSR/upscaler settings or
other speculative keys are introduced. Applying a proposal is still the ownership helper's job, so
explicit user values win.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .fginput import AMD, DLSSG, INTEL, NVIDIA, PairingEvidence, normalize_input

SPOOF_SECTION = "Spoofing"
AMD_DLSSG = "amd-dlssg"
NVIDIA_DLSSG = "nvidia-dlssg"


@dataclass(frozen=True)
class ProposedKey:
    section: str
    key: str
    value: str


@dataclass(frozen=True)
class SpoofProposal:
    profile: str | None
    keys: tuple[ProposedKey, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def applies(self) -> bool:
        return bool(self.keys)

    def as_mapping(self) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for item in self.keys:
            out.setdefault(item.section, {})[item.key] = item.value
        return out


def propose_dlssg_spoof_keys(*, vendor: str, pairing: PairingEvidence | None,
                             fg_input: str | None,
                             graphics_apis: Iterable[str]) -> SpoofProposal:
    """Return the scoped spoof keys for this route, or an empty proposal with the reason."""
    if normalize_input(fg_input) != DLSSG:
        return SpoofProposal(None, reasons=("only the DLSSG input uses this spoof proposal",))
    if pairing is None or not pairing.verified or not pairing.id:
        return SpoofProposal(None, reasons=("the component pairing is not verified",))

    apis = {str(api).strip().casefold() for api in graphics_apis}
    if "d3d12" not in apis and "vulkan" not in apis:
        return SpoofProposal(None, reasons=("the DLSSG route has no D3D12 or Vulkan API",))

    name = vendor.strip().casefold()
    if name == AMD.casefold():
        profile = AMD_DLSSG
        keys = (
            ProposedKey(SPOOF_SECTION, "Dxgi", "false"),
            ProposedKey(SPOOF_SECTION, "StreamlineSpoofing", "true"),
        )
        reason = "AMD DLSSG uses Dxgi=false and StreamlineSpoofing=true"
        if "vulkan" in apis and "d3d12" not in apis:
            reason += " (manual AMD Vulkan route; Vulkan identity keys stay upstream defaults)"
        return SpoofProposal(profile, keys, (reason,))
    if name == NVIDIA.casefold():
        return SpoofProposal(
            NVIDIA_DLSSG,
            (ProposedKey(SPOOF_SECTION, "Dxgi", "false"),),
            ("NVIDIA DLSSG sets Dxgi=false; StreamlineSpoofing and SpoofHAGS stay on upstream auto",),
        )
    if name == INTEL.casefold():
        return SpoofProposal(None, reasons=("there is no DLSSG spoof profile for Intel",))
    return SpoofProposal(None, reasons=(f"there is no DLSSG spoof profile for vendor {vendor!r}",))
