"""Data the GUI prototype consumes, and the backend interface it expects. No Qt here.

These are proposals for the interface contract between the GUI and `xemfg.core`. They mirror
existing core concepts without importing them, so the prototype stays decoupled until the
contract is agreed:

* `Compatibility.tier` uses the values of `xemfg.core.models.Tier`.
* `ConfigSelection.fg_input` uses the FG input tokens of `xemfg.core.fginput` (FSRFG, FSRFG30,
  DLSSG, Upscaler).
* `ConfigSelection.fsr4` uses the FSR4 choice strings of `xemfg.core.fsr4choice` (official,
  official:<version>, cyboman:<variant>, original, keep, nightly).
* `ConfigSelection.frame_generation` names a Dynamic MFG target FPS preset, after the existing
  `--dmfg-target` option ([XeFG] FramerateTargetDMFG).

Labels are human-readable. File names (for example the FSR4 DLL name) belong in tooltips only.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# Tier values (xemfg.core.models.Tier) with their display label and sort rank
TIER_LABELS = {
    "native-fg": "Native FG",
    "upscaler": "Upscaler only",
    "dlssg-only": "DLSS FG only",
    "unknown": "Unknown",
    "incompatible": "Not compatible",
}
TIER_RANK = {"native-fg": 0, "upscaler": 1, "dlssg-only": 2, "unknown": 3, "incompatible": 4}
READY_TIERS = frozenset({"native-fg", "upscaler"})  # the tiers xemfg installs without extra steps

# Evidence kinds. Only FOUND is observed support; nothing else may be drawn as a passed check.
FOUND = "found"  # observed in the game folder and supports compatibility
INFO = "info"  # a neutral fact
MISSING = "missing"  # not detected, or could not be determined
WARNING = "warning"
BLOCKER = "blocker"  # prevents setup

# Setup (installation readiness) states. Separate from the compatibility estimate above.
REVIEW = "review"  # live checks found no blocker; more checks run before any write
CAUTION = "caution"  # no blocker, but something deserves a look first
UNCHECKED = "unchecked"  # no scan-time checks here; they run when applying
NOT_CHECKED = "not-checked"  # no setup check at all (demo data)
CHOOSE = "choose"  # the user has to pick an executable
BLOCKED = "blocked"  # something prevents applying now
UNSUPPORTED = "unsupported"  # compatibility does not allow setup from this window
LOCKED = "locked"  # this context cannot write at all
READINESS_LABELS = {REVIEW: "Ready to preview", CAUTION: "Check warnings", UNCHECKED: "Checked on apply",
                    NOT_CHECKED: "Not checked",
                    CHOOSE: "Choose .exe", BLOCKED: "Blocked", UNSUPPORTED: "Not available", LOCKED: "View only"}
READINESS_RANK = {state: rank for rank, state in enumerate(
    (REVIEW, CAUTION, UNCHECKED, NOT_CHECKED, CHOOSE, BLOCKED, UNSUPPORTED, LOCKED))}


@dataclass(frozen=True)
class EvidenceItem:
    """One observation from the read-only folder scan. Evidence, not a promise."""

    text: str
    kind: str = INFO  # FOUND | INFO | MISSING | WARNING | BLOCKER
    next_step: str = ""  # what the user can do about a warning or blocker, when known
    affects_setup: bool = True  # False: a warning about results, not about applying


@dataclass(frozen=True)
class Issue:
    """One blocker or warning that matters for applying."""

    text: str
    next_step: str = ""
    kind: str = BLOCKER  # BLOCKER | WARNING


@dataclass(frozen=True)
class Readiness:
    """Whether the setup can be previewed now, and why not. A snapshot, never a guarantee."""

    state: str  # a READINESS_LABELS key
    headline: str
    issues: tuple[Issue, ...] = ()  # blockers first
    technical: tuple[str, ...] = ()  # raw backend wording, for the details dialog only

    @property
    def label(self) -> str:
        return READINESS_LABELS.get(self.state, self.state)

    @property
    def rank(self) -> int:
        return READINESS_RANK.get(self.state, len(READINESS_RANK))


@dataclass(frozen=True)
class Compatibility:
    tier: str  # a TIER_LABELS key
    summary: str  # one line: why this tier
    evidence: tuple[EvidenceItem, ...] = ()
    technical: tuple[str, ...] = ()  # raw scan output, shown only in the details dialog

    @property
    def label(self) -> str:
        return TIER_LABELS.get(self.tier, self.tier)

    @property
    def rank(self) -> int:
        return TIER_RANK.get(self.tier, len(TIER_RANK))

    @property
    def ready(self) -> bool:
        return self.tier in READY_TIERS


@dataclass(frozen=True)
class ChoiceOption:
    """One entry of a selector. `value` is the backend token; `label` is what people read."""

    value: str
    label: str
    tooltip: str = ""  # may name underlying files or ini keys
    enabled: bool = True
    default: bool = False


@dataclass(frozen=True)
class OptiScalerStatus:
    installed: bool
    summary: str  # human-readable, e.g. "Not installed" or "Managed by XeMFG Helper"
    detail: str = ""  # e.g. the loader file name, shown as a tooltip
    manual_xemfg: bool = False  # recognized manual XeMFG files, still unmanaged
    openfg: bool = False  # a separate OpenFG setup occupies this folder
    adoptable: bool = False  # Adopt existing setup is possible for this game
    set_id: str = ""  # the recognized manifest set, when any
    import_status: str = ""  # automatic import this scan: imported | deferred | unsupported | ""
    update: str = ""  # managed update state: "" | current | available | unknown (local metadata only)
    repair: tuple[str, ...] = ()  # recorded files or keys that no longer match (core health evidence)
    update_rows: tuple[tuple[str, str, str], ...] = ()  # (component label, installed, newest) that differ
    foreign: str = ""  # an OptiScaler copy XeMFG does not recognize as its own (loader file name)


@dataclass(frozen=True)
class ConfigSelection:
    frame_generation: str
    fg_input: str
    fsr4: str | None = None  # None when no FSR4 choice applies
    gpu_spoof: str | None = None  # true | false | auto; live value, not inferred


@dataclass(frozen=True)
class GameEntry:
    key: str  # stable id (a real backend could use the Steam appid or the folder)
    title: str
    apis: tuple[str, ...]  # display names: "DirectX 12", "Vulkan", ...
    executable: str  # relative to install_dir
    install_dir: str
    compatibility: Compatibility
    optiscaler: OptiScalerStatus
    frame_generation_options: tuple[ChoiceOption, ...] = ()
    input_options: tuple[ChoiceOption, ...] = ()
    fsr4_options: tuple[ChoiceOption, ...] = ()  # empty: no FSR4 choice for this game
    current: ConfigSelection | None = None  # None: not configurable (e.g. not compatible)
    header_art: str = ""
    portrait_art: str = ""
    art_seed: int = 0  # picks the placeholder artwork colours
    art_portrait: str | None = None  # local library_600x900 art; None draws the placeholder
    art_header: str | None = None  # local header art; None draws the placeholder
    executable_candidates: tuple[str, ...] = ()  # absolute paths when detection was a tie
    anticheat: tuple[str, ...] = ()  # anti-cheat names the scan found (a hard stop)
    bits32: bool = False  # the executable is 32-bit
    source: str = ""  # human launcher name ("Steam", "Epic Games", "Added by you")

    target_summary: str = ""
    write_enabled: bool = False  # Linux backend or explicit native fixture capability only
    readiness: Readiness | None = None  # None: no scan-time setup check (demo data)

    @property
    def api_text(self) -> str:
        return ", ".join(self.apis) if self.apis else "Not detected"

    @property
    def show_setup_status(self) -> bool:
        """The Setup column always says something truthful: update state or the setup check."""
        return True

    @property
    def setup_label(self) -> str:
        """Setup column: warnings first, then update state for managed games, else readiness."""
        if self.optiscaler.installed:
            if self.setup.issues or self.setup.state not in (REVIEW, UNCHECKED, NOT_CHECKED):
                return self.setup.label
            return {"current": "Up to date", "available": "Update available"}.get(
                self.optiscaler.update, "Update status unknown")
        return self.readiness_label()

    def readiness_label(self, *, pending: bool = False, failed: bool = False,
                        stale: bool = False) -> str:
        """Visible setup-check label; only uninstalled review-ready games are ready to install.

        A managed install whose scan is clean and whose components are verified against the known
        versions is already installed, not a preview. Unapplied configuration edits keep the preview
        wording, and an available or unverified update never claims the install is up to date. A
        failed operation or a change whose rescan did not finish never claims the setup is current.
        """
        if self.setup.state == REVIEW:
            if not self.optiscaler.installed:
                return "Ready to install"
            if failed:
                return "Last attempt did not complete"
            if pending:
                return "Ready to preview"
            if stale:
                return "Rescan needed"
            if self.optiscaler.update == "current":
                return "Installed and up to date"
        return self.setup.label

    @property
    def configurable(self) -> bool:
        return self.current is not None and self.compatibility.ready

    @property
    def setup_blocked(self) -> bool:
        """A scan-time setup blocker stops Apply; warnings (caution) never do.

        ``UNSUPPORTED`` is the scan's hard-blocker state for a reason other than
        anti-cheat (for example a game file conflict); it stops Apply exactly like
        ``BLOCKED``.
        """
        return self.setup.state in (BLOCKED, UNSUPPORTED)

    @property
    def setup(self) -> Readiness:
        """The scan-time setup status; without one, never better than "not checked"."""
        if self.readiness is not None:
            return self.readiness
        if self.compatibility.ready:
            return Readiness(NOT_CHECKED, "Setup checks have not run for this game.")
        return Readiness(UNSUPPORTED, self.compatibility.summary, (Issue(self.compatibility.summary),))


@dataclass(frozen=True)
class RenderGpu:
    """The render adapter the configuration targets."""

    label: str
    vendor: str  # "AMD" | "NVIDIA" | "Intel" | "unknown" (the physical PCI vendor)
    fsr4_eligible: bool  # an FSR4 model fits this GPU (xemfg.core.gpu.Profile.model is set)
    needs_selection: bool = False  # several GPUs and none chosen: the user must pick, never a guess


@dataclass(frozen=True)
class SettingsSnapshot:
    """Read-only view of the machine-wide options the GUI may show or change explicitly.

    The defaults mirror `xemfg config set`, plus the render GPU chosen with `xemfg gpu --pick`.
    They affect new plans only; changing one never writes a game file.
    """

    dmfg_target: int = 171
    dmfg_mode: str = "manual"
    target_display: str = ""
    target_vrr: str = "auto"
    displays: tuple = ()
    target_summary: str = ""
    default_proxy: str = "dxgi.dll"
    fsr4: str = "official"
    gpu: str = ""  # chosen render PCI slot; "" means ask instead of guessing
    gpu_options: tuple[tuple[str, str], ...] = ()  # (human label, PCI slot), distinct iGPU/dGPU entries
    roots: tuple[str, ...] = ()  # configured custom library/game folders
    proxy_options: tuple[str, ...] = ()
    fsr4_options: tuple[ChoiceOption, ...] = ()
    config_path: str = ""
    data_path: str = ""
    cache_path: str = ""


@dataclass(frozen=True)
class UpdateItem:
    """One component's installed and available release, or one game's row for it.

    ``component`` is the manifest component name; ``label`` names the upstream
    project so the MFG Unlocker component is never mistaken for this application's
    own version. ``version`` is the manifest token an explicit update would install.
    """

    component: str
    label: str
    installed: str
    available: str
    status: str  # current | update | pinned | info
    version: str = ""  # manifest version token when status is update
    game_key: str = ""
    game_title: str = ""


@dataclass(frozen=True)
class UpdateRequest:
    """One explicit component update chosen from the Updates page."""

    key: str
    component: str
    version: str


@dataclass(frozen=True)
class LocalStatus:
    """Read-only metadata for the Updates page; ``live`` marks a checked upstream result."""

    available: bool
    summary: str
    details: tuple[str, ...] = ()
    app_version: str = ""
    upstream: tuple[UpdateItem, ...] = ()
    games: tuple[UpdateItem, ...] = ()
    error: str = ""
    live: bool = False


@dataclass(frozen=True)
class SgdbStatus:
    """Local-only state of the optional SteamGridDB integration. Never implies a download."""

    configured: bool = False
    key_present: bool = False
    storage: str = "Session only: not saved to disk"
    opt_in: bool = False
    matched: int = 0
    cached: int = 0
    summary: str = "No SteamGridDB key."


@dataclass(frozen=True)
class SgdbGame:
    """One SteamGridDB search result; `id` is SteamGridDB's own game id."""

    id: int
    name: str
    verified: bool = False


@dataclass(frozen=True)
class SgdbArtwork:
    """One SteamGridDB grid candidate for a kind. `url` is validated CDN HTTPS."""

    id: int
    kind: str  # "portrait" | "header"
    url: str
    thumb: str = ""
    score: float = 0.0
    style: str = ""

    @property
    def label(self) -> str:
        style = f" · {self.style}" if self.style else ""
        return f"#{self.id} · score {self.score:g}{style}"


@dataclass(frozen=True)
class SgdbMatchChoice:
    game_key: str
    game_id: int
    name: str


@dataclass(frozen=True)
class SgdbArtRequest:
    game_key: str
    kind: str  # "portrait" | "header"


@dataclass(frozen=True)
class SgdbArtChoice:
    game_key: str
    kind: str
    url: str
    art_id: int | None = None


@dataclass(frozen=True)
class Snapshot:
    games: tuple[GameEntry, ...]
    gpu: RenderGpu
    synthetic: bool = False  # True for fixture data; the UI says so
    settings: SettingsSnapshot | None = None
    updates: LocalStatus | None = None
    sgdb: SgdbStatus | None = None
    writes_ok: bool = True  # this machine can write game files at all (False: read only)
    write_reason: str = ""  # why not, in one phrase
    imported: tuple[str, ...] = ()  # titles whose existing setup was imported by this scan
    deferred: tuple[str, ...] = ()  # recognized setups whose import waits for the next safe scan


@dataclass(frozen=True)
class ApplyResult:
    ok: bool
    message: str
    written: bool = False  # True only when a backend changed something on disk


@dataclass(frozen=True)
class ChangeResult:
    """The outcome of one explicit configuration change (a folder, an executable, a default)."""

    ok: bool
    message: str


@dataclass(frozen=True)
class SettingsChange:
    dmfg_target: int | None = None
    default_proxy: str | None = None
    fsr4: str | None = None
    gpu: str | None = None
    dmfg_mode: str | None = None
    target_display: str | None = None
    target_vrr: str | None = None


@dataclass(frozen=True)
class ExecutableChoice:
    key: str  # game key
    path: str  # an executable inside that game's install folder


class GuiBackend(Protocol):
    """What the GUI needs from a backend. The prototype ships only `fixtures.FixtureBackend`."""

    def scan(self) -> Snapshot:
        """Read-only: find games and their compatibility."""
        ...

    def apply(self, game: GameEntry, selection: ConfigSelection) -> ApplyResult:
        """Write the selection for one game. A real backend shows its plan before writing."""
        ...


@dataclass(frozen=True)
class GameChange:
    key: str
    selection: ConfigSelection | None = None


@dataclass(frozen=True)
class UpdateGame:
    """Update the components of one managed game. Empty ``items`` means every newer local component."""

    key: str
    items: tuple[tuple[str, str], ...] = ()  # (manifest component, version)


@dataclass(frozen=True)
class ReportRequest:
    key: str
    kind: str  # status | diagnose


@dataclass(frozen=True)
class Report:
    """Read-only text for the report dialogs: titled sections of plain lines."""

    title: str
    sections: tuple[tuple[str, tuple[str, ...]], ...] = ()
    ok: bool = True
    message: str = ""
