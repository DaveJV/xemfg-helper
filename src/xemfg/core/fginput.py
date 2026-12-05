"""The GPU-aware frame-generation input policy.

Two deliberately separate halves:

* `FgEvidence` is hardware-independent: what the game folder ships (the game's own FSR frame
  generation, FSR 3.0 frame interpolation, an upscaler, DLSS/Streamline plugins with their paths
  and FileVersions), plus any contradictory evidence.
* `evaluate` adds the machine: the selected GPU's vendor and whether the components to install are
  a pairing xemfg verifies.

Automatic DLSSG admission is deliberately conservative. It needs one unambiguous game-local
`sl.interposer.dll`/`sl.dlss_g.dll` pair in the same directory, readable version resources whose
major is exactly 2 with no contradictory major among readable companions, a verified component
pairing, and an API on which the route is eligible: D3D12 for AMD and NVIDIA, Vulkan only for
NVIDIA. Both APIs plausible means automatic only when eligible on both. Streamline 1, later
majors, missing/corrupt/ambiguous evidence, Intel and unresolved vendors stay manual (or, for
Streamline 1 on Vulkan, unsupported).

The recommendation order follows the reviewed matrix:

    AMD      FSRFG, FSRFG30, eligible DLSSG, Upscaler
    NVIDIA   eligible DLSSG, FSRFG, FSRFG30, Upscaler
    Intel    FSRFG, FSRFG30, Upscaler (DLSSG manual)

When the vendor is unresolved, a recommendation is returned only if every vendor would make the
same choice; otherwise the render adapter has to be picked first.

Nothing here installs anything. Milestone 1 defines and tests the policy; install, maintenance,
CLI and TUI still use the compatibility report's legacy `fg_input`.
"""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field, replace

from .peversion import version_tuple

FSRFG = "FSRFG"
FSRFG30 = "FSRFG30"
DLSSG = "DLSSG"
UPSCALER = "Upscaler"

FG_INPUTS = (FSRFG, FSRFG30, DLSSG, UPSCALER)  # canonical spelling, the order used for candidates

AMD = "AMD"
NVIDIA = "NVIDIA"
INTEL = "Intel"
UNKNOWN = "unknown"

VENDORS = {0x1002: AMD, 0x10DE: NVIDIA, 0x8086: INTEL}

INTERPOSER = "sl.interposer.dll"
DLSS_G = "sl.dlss_g.dll"
DLSS_SR = "nvngx_dlss.dll"
DLSS_FG = "nvngx_dlssg.dll"

STREAMLINE_VERIFIED = "streamline-2"
STREAMLINE_LEGACY = "streamline-1"
STREAMLINE_FUTURE = "streamline-future"
STREAMLINE_UNCERTAIN = "uncertain"
STREAMLINE_CONTRADICTORY = "contradictory"
STREAMLINE_ABSENT = "absent"

# Several game-local copies of the interposer/plugin pair. Only the DLSS/Streamline route needs one
# unique pair, so callers may keep this as diagnostic detail when another input is selected.
STREAMLINE_PAIR_AMBIGUITY = "more than one game-local Streamline pair candidate"

DLSSG_ABSENT = "absent"
DLSSG_AUTOMATIC = "automatic"
DLSSG_MANUAL = "manual"
DLSSG_UNSUPPORTED = "unsupported"


def normalize_input(value: str | None) -> str | None:
    """A supported `FGInput` in canonical spelling (case-insensitive); None if it is not one."""
    if value is None:
        return None
    folded = value.strip().casefold()
    return next((name for name in FG_INPUTS if name.casefold() == folded), None)


@dataclass(frozen=True)
class DllVersion:
    """A DLL found in the game folder: relative path and the FileVersion read from it, if any."""

    name: str
    version: str | None = None
    path: str = ""

    @property
    def directory(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def major(self) -> int | None:
        parts = version_tuple(self.version)
        return parts[0] if parts else None

    @property
    def major_minor(self) -> tuple[int, int] | None:
        parts = version_tuple(self.version)
        return parts[:2] if len(parts) >= 2 else None

    def describe(self) -> str:
        where = f" ({self.path})" if self.path else ""
        return f"{self.name}{where} {self.version or 'version unknown'}"


@dataclass(frozen=True)
class StreamlineEvidence:
    """Every game-local `sl.*.dll`, including duplicate copies in different directories."""

    plugins: tuple[DllVersion, ...] = ()

    def named(self, name: str) -> tuple[DllVersion, ...]:
        name = name.casefold()
        return tuple(p for p in self.plugins if p.name.casefold() == name)

    def find(self, name: str) -> DllVersion | None:
        """The first copy, for display; eligibility never trusts a single copy blindly."""
        found = self.named(name)
        return found[0] if found else None

    @property
    def present(self) -> bool:
        return bool(self.plugins)

    @property
    def interposer(self) -> DllVersion | None:
        return self.find(INTERPOSER)

    @property
    def dlss_g(self) -> DllVersion | None:
        return self.find(DLSS_G)

    @property
    def dlss_d(self) -> DllVersion | None:
        return self.find("sl.dlss_d.dll")

    @property
    def dlss(self) -> DllVersion | None:
        return self.find("sl.dlss.dll")

    @property
    def reflex(self) -> DllVersion | None:
        return self.find("sl.reflex.dll")

    @property
    def version(self) -> str | None:
        """The integration's Streamline version: the interposer defines it, never an NGX DLL."""
        return self.interposer.version if self.interposer else None


@dataclass(frozen=True)
class FgEvidence:
    """What a game folder shows about frame generation, with no knowledge of the machine."""

    graphics_apis: tuple[str, ...] = ()
    fsr_fg: bool = False
    fsr30_fg: bool = False
    fsr31_upscaler: bool = False
    fsr_dlls: tuple[DllVersion, ...] = ()  # matched FSR files, recorded for evidence only
    dlss_upscaling: DllVersion | None = None
    xess: bool = False
    nvngx_dlssg: DllVersion | None = None
    streamline: StreamlineEvidence = field(default_factory=StreamlineEvidence)
    conflicts: tuple[str, ...] = ()

    @property
    def has_upscaler(self) -> bool:
        return bool(self.dlss_upscaling or self.xess or self.fsr31_upscaler)

    @property
    def dlss_framegen_dll(self) -> DllVersion | None:
        """The DLL implementing DLSS Frame Generation; the NGX provider wins for display."""
        return self.nvngx_dlssg or self.streamline.dlss_g

    @property
    def dlss_framegen(self) -> bool:
        return bool(self.nvngx_dlssg or self.streamline.dlss_g)


@dataclass(frozen=True)
class StreamlineIntegration:
    """The one game-local interposer/plugin pair and how trustworthy it is."""

    status: str = STREAMLINE_ABSENT
    interposer: DllVersion | None = None
    plugin: DllVersion | None = None
    major: int | None = None
    reasons: tuple[str, ...] = ()

    @property
    def verified(self) -> bool:
        return self.status == STREAMLINE_VERIFIED


@dataclass(frozen=True)
class DlssgEligibility:
    """Whether DLSSG may be chosen automatically, only explicitly, or not at all."""

    support: str = DLSSG_ABSENT
    reasons: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class GpuHint:
    """The bit of the GPU the policy needs."""

    vendor: str = UNKNOWN
    name: str = ""

    @property
    def known(self) -> bool:
        return self.vendor != UNKNOWN


@dataclass(frozen=True)
class PairingEvidence:
    """Whether the components to install are a pairing upstream documents, with pinned digests."""

    id: str | None = None
    verified: bool = False
    mfgu_version: str | None = None
    optiscaler_version: str | None = None
    nightly_version: str | None = None
    digests: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    """The recommendation and everything that led to it.

    `fg_input` is the input that may be used without the user naming it (None when nothing
    qualifies automatically). `candidates` lists every plausible input, best first, including
    manual ones; `blockers` says why the leading candidate was not admitted automatically.
    """

    fg_input: str | None
    automatic: bool
    candidates: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    dlssg_support: str = DLSSG_ABSENT

    @property
    def admitted(self) -> bool:
        return self.automatic and self.fg_input is not None


def gpu_hint(vendor_id: int | None, name: str = "") -> GpuHint:
    """A policy hint from a PCI vendor id (unknown ids deliberately stay 'unknown')."""
    return GpuHint(VENDORS.get(vendor_id, UNKNOWN) if vendor_id is not None else UNKNOWN, name)


def hint_for(gpu) -> GpuHint:
    """A policy hint from xemfg's `Gpu` (duck-typed so this module stays hardware-free)."""
    if gpu is None:
        return GpuHint()
    describe = getattr(gpu, "describe", None)
    name = describe() if callable(describe) else ""
    return gpu_hint(getattr(gpu, "vendor_id", None), name)


def pairing_evidence(manifest, versions: dict[str, str],
                     hashes: dict[str, str] | None = None) -> PairingEvidence:
    """Check a component mix against the pairings xemfg ships and their pinned digests.

    The caller's manifest is merged with the user's copy, so its digests are not trusted as the
    source of truth. A target pairing is verified only when its component identities and every
    digest, including MFGUnlocker.dll inside the archive, match a freshly parsed bundled manifest.
    `hashes` optionally maps component names to SHA-256s of the files that would be installed
    (`nightly`, `optiscaler`, `mfgu`, and `mfgu_dll` for MFGUnlocker.dll inside the archive); they
    are compared with the bundled digests. A pairing the bundle does not declare is never verified.
    """
    from .manifest import Manifest, bundled_text

    def spec_of(m, kind: str, version: str | None):
        return m.components.get(kind, {}).get(version) if version is not None else None

    pid = manifest.pairing_for(versions)
    if pid is None:
        return PairingEvidence(id=None, verified=False, mfgu_version=versions.get("mfgu"),
                               optiscaler_version=versions.get("optiscaler"),
                               nightly_version=versions.get("nightly"),
                               notes=tuple(manifest.unverified(versions)))
    p = manifest.pairings[pid]
    trusted = Manifest.parse(bundled_text())
    tp = trusted.pairings.get(pid)
    notes: list[str] = []
    specs = {}
    mismatched: set[str] = set()
    if tp is None:
        notes.append(f"pairing {pid} is not declared by the bundled manifest")
    else:
        for kind in ("nightly", "optiscaler", "mfgu"):
            actual, expected = getattr(p, kind), getattr(tp, kind)
            if actual != expected:
                notes.append(f"{kind} version {actual} differs from the bundled {expected}")
                mismatched.add(kind)
            spec = spec_of(trusted, kind, expected)
            if spec is None or not getattr(spec, "sha256", ""):
                notes.append(f"the bundled {kind} {expected} has no pinned digest")
                continue
            specs[kind] = spec
            if kind in mismatched:
                continue
            target = spec_of(manifest, kind, actual)
            if target is None or not getattr(target, "sha256", ""):
                notes.append(f"{kind} {actual} has no pinned digest in the target manifest")
            elif target.sha256.casefold() != spec.sha256.casefold():
                notes.append(f"{kind} digest {target.sha256[:12]} differs from the bundled {spec.sha256[:12]}")
        trusted_mfgu = specs.get("mfgu")
        if trusted_mfgu is not None:
            expected_inner = trusted_mfgu.inner_sha256.get("MFGUnlocker.dll")
            if not expected_inner:
                notes.append("the bundled MFGUnlocker.dll digest is not pinned")
            elif "mfgu" not in mismatched:
                target_mfgu = spec_of(manifest, "mfgu", tp.mfgu)
                target_inner = target_mfgu.inner_sha256.get("MFGUnlocker.dll") if target_mfgu else None
                if not target_inner:
                    notes.append("MFGUnlocker.dll has no pinned digest in the target manifest")
                elif target_inner.casefold() != expected_inner.casefold():
                    notes.append(f"MFGUnlocker.dll digest {target_inner[:12]} differs from the "
                                 f"bundled {expected_inner[:12]}")
    for kind, actual in (hashes or {}).items():
        if kind == "mfgu_dll":
            expected = (specs["mfgu"].inner_sha256.get("MFGUnlocker.dll")
                        if "mfgu" in specs else None)
            if not expected:
                notes.append("the bundled MFGUnlocker.dll digest is not pinned")
            elif actual and actual.casefold() != expected.casefold():
                notes.append(f"MFGUnlocker.dll digest {actual[:12]} does not match the "
                             f"bundled {expected[:12]}")
        elif kind in specs:
            expected = specs[kind].sha256
            if actual and actual.casefold() != expected.casefold():
                notes.append(f"{kind} digest {actual[:12]} does not match the bundled {expected[:12]}")
    digests = tuple((kind, spec.sha256) for kind, spec in specs.items())
    return PairingEvidence(pid, not notes, p.mfgu, p.optiscaler, p.nightly, digests, tuple(notes))


def streamline_integration(evidence: FgEvidence) -> StreamlineIntegration:
    """Find the one game-local interposer/plugin pair and classify its Streamline major."""
    s = evidence.streamline
    interposers = s.named(INTERPOSER)
    plugins = s.named(DLSS_G)
    if not interposers or not plugins:
        missing = "sl.interposer.dll" if not interposers else "sl.dlss_g.dll"
        return StreamlineIntegration(STREAMLINE_ABSENT, reasons=(f"{missing} is missing",))
    if len(interposers) != 1 or len(plugins) != 1:
        copies = ", ".join(p.path or p.name for p in (*interposers, *plugins))
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, reasons=(
            f"{STREAMLINE_PAIR_AMBIGUITY} ({copies})",))
    interposer, plugin = interposers[0], plugins[0]
    if interposer.directory != plugin.directory:
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, interposer, plugin, reasons=(
            f"{interposer.describe()} and {plugin.describe()} are in different directories",))
    if interposer.version is None:
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, interposer, plugin, reasons=(
            f"{interposer.describe()} has no readable FileVersion",))
    if plugin.version is None:
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, interposer, plugin, reasons=(
            f"{plugin.describe()} has no readable FileVersion",))
    major, plugin_major = interposer.major, plugin.major
    if major == 0:
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, interposer, plugin, major, reasons=(
            f"{interposer.describe()} has FileVersion major 0",))
    if plugin_major == 0:
        return StreamlineIntegration(STREAMLINE_UNCERTAIN, interposer, plugin, major, reasons=(
            f"{plugin.describe()} has FileVersion major 0",))
    if plugin_major != major:
        return StreamlineIntegration(STREAMLINE_CONTRADICTORY, interposer, plugin, major, reasons=(
            f"{interposer.describe()} and {plugin.describe()} report different Streamline majors",))
    for companion in s.plugins:
        if companion.directory != interposer.directory or companion.name in (INTERPOSER, DLSS_G):
            continue
        if companion.version is None:
            continue  # only readable companions can contradict
        if companion.major != major:
            return StreamlineIntegration(STREAMLINE_CONTRADICTORY, interposer, plugin, major, reasons=(
                f"{companion.describe()} reports Streamline major {companion.major}, "
                f"but {interposer.describe()} reports {major}",))
    if major == 1:
        return StreamlineIntegration(STREAMLINE_LEGACY, interposer, plugin, major, reasons=(
            f"Streamline 1 integration ({interposer.version})",))
    if major == 2:
        return StreamlineIntegration(STREAMLINE_VERIFIED, interposer, plugin, major, reasons=(
            f"verified Streamline 2 integration ({interposer.version})",))
    return StreamlineIntegration(STREAMLINE_FUTURE, interposer, plugin, major, reasons=(
        f"Streamline major {major} is newer than the verified major 2",))


def dlss_conflicts(evidence: FgEvidence) -> tuple[str, ...]:
    """Contradictory or unusable DLSS file evidence, so callers can surface it."""
    integration = streamline_integration(evidence)
    out: list[str] = []
    if integration.status in (STREAMLINE_UNCERTAIN, STREAMLINE_CONTRADICTORY):
        out.extend(integration.reasons)
    if evidence.dlss_framegen and integration.status == STREAMLINE_ABSENT:
        out.append("DLSS frame generation is present without a complete game-local "
                   "Streamline interposer/plugin pair")
    return tuple(out)


def with_conflicts(evidence: FgEvidence) -> FgEvidence:
    """Return the evidence with `conflicts` filled in from its own DLLs."""
    return replace(evidence, conflicts=dlss_conflicts(evidence))


def evaluate(evidence: FgEvidence, gpu: GpuHint | None = None,
             pairing: PairingEvidence | None = None) -> Decision:
    """Recommend a frame-generation input, or explain why none can be automatic."""
    gpu = gpu or GpuHint()
    if gpu.vendor in (AMD, NVIDIA, INTEL):
        return _known_vendor(evidence, gpu.vendor, pairing)
    return _unresolved_vendor(evidence, pairing)


def _dlssg_eligibility(evidence: FgEvidence, vendor: str,
                       pairing: PairingEvidence | None) -> DlssgEligibility:
    if not evidence.dlss_framegen:
        return DlssgEligibility(DLSSG_ABSENT)
    integration = streamline_integration(evidence)
    apis = set(evidence.graphics_apis)
    has_d3d12, has_vulkan = "d3d12" in apis, "vulkan" in apis

    if apis and not has_d3d12 and not has_vulkan:
        return DlssgEligibility(DLSSG_UNSUPPORTED, blockers=(
            "DLSS frame generation needs DirectX 12 or Vulkan "
            f"(found {'/'.join(evidence.graphics_apis)})",))

    manual: list[str] = []
    if integration.status == STREAMLINE_LEGACY:
        if has_vulkan and not has_d3d12:
            return DlssgEligibility(DLSSG_UNSUPPORTED, reasons=("Streamline 1 DLSSG on Vulkan",),
                                    blockers=("Streamline 1 DLSSG on Vulkan is unsupported",))
        manual.append("Streamline 1 DLSSG needs an explicit choice")
    elif integration.status == STREAMLINE_FUTURE:
        manual.append(integration.reasons[0])
    elif integration.status == STREAMLINE_CONTRADICTORY:
        manual.append("conflicting Streamline evidence: " + "; ".join(integration.reasons))
    elif integration.status == STREAMLINE_UNCERTAIN:
        manual.append("the Streamline integration is uncertain: " + "; ".join(integration.reasons))
    elif integration.status == STREAMLINE_ABSENT:
        manual.append("no game-local Streamline interposer/plugin pair: " + "; ".join(integration.reasons))

    if vendor == INTEL:
        manual.append("DLSS frame generation is manual on Intel")

    if pairing is None or not pairing.verified:
        detail = f": {'; '.join(pairing.notes)}" if pairing and pairing.notes else ""
        manual.append(f"the component pairing is not verified{detail}")

    if vendor == AMD:
        if has_d3d12 and has_vulkan:
            manual.append("both D3D12 and Vulkan are plausible, and AMD Vulkan DLSSG is manual")
        elif has_vulkan and not has_d3d12:
            manual.append("AMD Vulkan DLSSG is manual")
        elif not apis:
            manual.append("the graphics API could not be determined")
    elif vendor == NVIDIA and not apis:
        manual.append("the graphics API could not be determined")

    if manual:
        return DlssgEligibility(DLSSG_MANUAL, reasons=(manual[0],), blockers=tuple(manual))

    if has_d3d12 and has_vulkan:
        api = "D3D12 and Vulkan"
    else:
        api = "D3D12" if has_d3d12 else "Vulkan"
    return DlssgEligibility(DLSSG_AUTOMATIC,
                            reasons=(integration.reasons[0], f"DLSSG is eligible on {api}"))


def _known_vendor(evidence: FgEvidence, vendor: str,
                  pairing: PairingEvidence | None) -> Decision:
    eligibility = _dlssg_eligibility(evidence, vendor, pairing)
    if vendor == NVIDIA:
        order = (DLSSG, FSRFG, FSRFG30, UPSCALER)
    elif vendor == AMD:
        order = (FSRFG, FSRFG30, DLSSG, UPSCALER)
    else:
        order = (FSRFG, FSRFG30, UPSCALER)  # DLSSG is never automatic on Intel
    warnings: list[str] = []
    candidates: list[str] = []
    chosen: str | None = None
    reasons: tuple[str, ...] = ()

    for name in order:
        if name == DLSSG:
            if eligibility.support != DLSSG_AUTOMATIC:
                continue
            present = True
        elif name == FSRFG:
            present = evidence.fsr_fg
        elif name == FSRFG30:
            present = evidence.fsr30_fg
        else:
            present = evidence.has_upscaler
        if not present:
            continue
        candidates.append(name)
        if chosen is not None:
            continue
        if name == DLSSG:
            chosen = name
            reasons = eligibility.reasons
            warnings.append("static DLSSG admission only: verify the active input, XeFG output, "
                            "generated frames and HUD at runtime")
            if evidence.fsr_fg or evidence.fsr30_fg:
                warnings.append("the game also ships its own FSR frame generation; "
                                "DLSSG is preferred on NVIDIA")
        elif name == FSRFG:
            chosen, reasons = name, ("game ships FSR frame generation",)
            if eligibility.support == DLSSG_AUTOMATIC:
                warnings.append("the game also ships eligible DLSS frame generation; "
                                "its own FSR FG keeps priority on AMD")
        elif name == FSRFG30:
            chosen, reasons = name, ("game ships FSR 3.0 frame generation",)
            if eligibility.support == DLSSG_AUTOMATIC:
                warnings.append("the game also ships eligible DLSS frame generation; "
                                "its own FSR 3.0 FG keeps priority on AMD")
        else:
            found = [label for label, present in (("DLSS", bool(evidence.dlss_upscaling)),
                                                  ("XESS", evidence.xess),
                                                  ("FSR31", evidence.fsr31_upscaler)) if present]
            chosen = name
            reasons = (f"upscaler input: {', '.join(found)} (OptiFG)",)
            warnings.append("FG from upscaler inputs: HUD may ghost (no HUD-less image)")

    if eligibility.support == DLSSG_MANUAL:
        candidates.append(DLSSG)  # plausible, but only by explicit choice; after every automatic input
        if chosen is not None and chosen != DLSSG:
            warnings.append("DLSSG was not chosen automatically: " + "; ".join(eligibility.blockers))

    if chosen is not None:
        return Decision(chosen, True, tuple(candidates), reasons, tuple(warnings),
                        dlssg_support=eligibility.support)

    blockers = list(eligibility.blockers) if eligibility.support != DLSSG_ABSENT else []
    if eligibility.support == DLSSG_UNSUPPORTED and not blockers:
        blockers = list(eligibility.reasons)
    if not candidates:
        if eligibility.support == DLSSG_ABSENT:
            blockers = ["no DLSS/XeSS/FSR upscaler or FSR FG evidence"]
        elif not blockers:
            blockers = ["no input qualifies automatically"]
    elif not blockers:
        blockers = ["no input qualifies automatically"]
    return Decision(None, False, tuple(candidates), warnings=tuple(warnings), blockers=tuple(blockers),
                    dlssg_support=eligibility.support)


def _unresolved_vendor(evidence: FgEvidence, pairing: PairingEvidence | None) -> Decision:
    """Recommend only when AMD, NVIDIA and Intel would all make the same choice."""
    by_vendor = {vendor: _known_vendor(evidence, vendor, pairing) for vendor in (AMD, NVIDIA, INTEL)}
    outcomes = {(d.automatic, d.fg_input) for d in by_vendor.values()}
    candidates = tuple(name for name in FG_INPUTS
                       if any(name in d.candidates for d in by_vendor.values()))
    if len(outcomes) == 1:
        first = next(iter(by_vendor.values()))
        warnings = tuple(dict.fromkeys(w for d in by_vendor.values() for w in d.warnings))
        blockers = tuple(b for b in first.blockers if all(b in d.blockers for d in by_vendor.values()))
        if not blockers and not first.automatic:
            blockers = first.blockers
        return Decision(first.fg_input, first.automatic, candidates, first.reasons,
                        warnings, blockers, first.dlssg_support)
    support = DLSSG_ABSENT
    for level in (DLSSG_AUTOMATIC, DLSSG_MANUAL, DLSSG_UNSUPPORTED):
        if any(d.dlssg_support == level for d in by_vendor.values()):
            support = level
            break
    return Decision(None, False, candidates, blockers=(
        "the GPU vendor is not resolved and changes the recommendation; "
        "choose the render adapter first",), dlssg_support=support)
