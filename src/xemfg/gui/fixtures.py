"""SYNTHETIC FIXTURE DATA for the GUI prototype. Nothing here describes a real game or a real scan.

Game titles, folders, executables, evidence and install states are invented. They exist only to
exercise the layout (long names, long paths, every compatibility tier, AMD-only FSR4 visibility).
They make no claim that any game or setup works.

The selector values reuse existing xemfg concepts so a backend can later fill the same shapes:
FG input tokens from `xemfg.core.fginput`, FSR4 choice strings from `xemfg.core.fsr4choice`, the
official FSR4 versions of `xemfg.core.fsr4.OFFICIAL` for an INT8 (RDNA 3) GPU, and cyboman
variants of the rx7000 family with the trade-off wording of `fsr4choice.cyboman_tradeoff`.

`FixtureBackend` reads only these constants: no file system, network, registry or process access.
"""
from __future__ import annotations

from .contracts import (BLOCKER, FOUND, MISSING, WARNING, ApplyResult, ChoiceOption, Compatibility, ConfigSelection,
                        EvidenceItem, GameEntry, OptiScalerStatus, RenderGpu, Snapshot)

SYNTHETIC = True  # every value in this module is made up

# ------------------------------------------------------------------ render GPUs

GPU_AMD = RenderGpu("Synthetic AMD Radeon RX 7800 XT (RDNA 3)", "AMD", fsr4_eligible=True)
GPU_NVIDIA = RenderGpu("Synthetic NVIDIA GeForce RTX 4070", "NVIDIA", fsr4_eligible=False)
GPUS = {"amd": GPU_AMD, "nvidia": GPU_NVIDIA}

# ------------------------------------------------------------------ selector options

DMFG_TARGETS = (171, 144, 120)  # 171 is xemfg's --dmfg-target default


def frame_generation_options() -> tuple[ChoiceOption, ...]:
    return tuple(ChoiceOption(
        f"dmfg:{fps}",
        f"Dynamic MFG, {fps} FPS target" + (" (default)" if i == 0 else ""),
        f"Dynamic MFG aims for {fps} FPS.\nSetting: [XeFG] DynamicMFG=true, FramerateTargetDMFG={fps}",
        default=i == 0) for i, fps in enumerate(DMFG_TARGETS))


INPUT_LABELS = {
    "FSRFG": "Game's FSR frame generation",
    "FSRFG30": "Game's FSR 3.0 frame generation",
    "DLSSG": "Game's DLSS frame generation (manual)",
    "Upscaler": "Upscaler input (OptiFG)",
}


def input_options(detected: dict[str, str], recommended: str | None) -> tuple[ChoiceOption, ...]:
    """`detected` maps FG input tokens found in the (synthetic) folder to the evidence for them."""
    out = []
    for token, label in INPUT_LABELS.items():
        found = token in detected
        tip = (detected[token] if found else "Not detected in this game.") + f"\nSetting: [FrameGen] FGInput={token}"
        out.append(ChoiceOption(token, label + (" (recommended)" if token == recommended else ""), tip,
                                enabled=found, default=token == recommended))
    return tuple(out)


FSR4_FILE = "amd_fidelityfx_upscaler_dx12.dll"


def fsr4_options_int8(game_ships_dll: bool) -> tuple[ChoiceOption, ...]:
    """The FSR4 picker for an INT8 (RDNA 3 card) GPU on a DirectX 12 game, newest official first."""
    opts = [
        ChoiceOption("official", "AMD official, newest (4.1.2.4555)",
                     f"AMD's own DLL from FSR SDK v2.4.0, INT8 model.\nFile: {FSR4_FILE}\nChoice: official",
                     default=True),
        ChoiceOption("official:4.1.1.2740", "AMD official, older (4.1.1.2740)",
                     f"AMD's own DLL from FSR SDK v2.3.0, INT8 model.\nFile: {FSR4_FILE}\nChoice: official:4.1.1.2740"),
        ChoiceOption("cyboman:exact", "cyboman Exact: faster, same picture",
                     "Faster than AMD's DLL, same picture as AMD's full FSR 4 (byte for byte).\n"
                     f"rx7000 archive, AMD 4.1.1.2740 base.\nFile: {FSR4_FILE}\nChoice: cyboman:exact"),
        ChoiceOption("cyboman:lossy", "cyboman Lossy: fastest, picture close to AMD's",
                     "Faster again; picture close to AMD's, not the same. Changes the picture.\n"
                     f"File: {FSR4_FILE}\nChoice: cyboman:lossy"),
        ChoiceOption("cyboman:4.1.2l-exact", "cyboman Lite Exact: smaller FSR 4.1.2 Lite model",
                     "FSR 4.1.2 Lite network (AMD's smaller model): a different, less detailed picture.\n"
                     f"File: {FSR4_FILE}\nChoice: cyboman:4.1.2l-exact"),
        ChoiceOption("cyboman:4.1.2l-lossy", "cyboman Lite Lossy: smaller model, picture differs",
                     f"FSR 4.1.2 Lite network, lossy build.\nFile: {FSR4_FILE}\nChoice: cyboman:4.1.2l-lossy"),
    ]
    if game_ships_dll:
        opts.append(ChoiceOption("original", "Original: the game's own copy",
                                 "Leave OptiScaler's FSR4 slot empty; OptiScaler then runs the game's own DLL.\n"
                                 "Choice: original"))
    opts.append(ChoiceOption("nightly", "OptiScaler's bundled DLL",
                             "The DLL that came with the OptiScaler nightly; OptiScaler detects the FSR4 model "
                             "(Fsr4GpuSupport/Fsr4Model auto).\nChoice: nightly"))
    return tuple(opts)


# ------------------------------------------------------------------ games

_LIB = "D:\\SteamLibrary\\steamapps\\common"
_NOT_INSTALLED = OptiScalerStatus(False, "Not installed")


def _game(key: str, title: str, folder: str, exe: str, apis: tuple[str, ...], tier: str, summary: str,
          evidence: tuple[EvidenceItem, ...], *, seed: int, inputs: dict[str, str] | None = None,
          recommended: str | None = None, fsr4: bool = False, ships_fsr4: bool = False,
          optiscaler: OptiScalerStatus = _NOT_INSTALLED, current: ConfigSelection | None = None) -> GameEntry:
    configurable = tier in ("native-fg", "upscaler")
    fsr4_opts = fsr4_options_int8(ships_fsr4) if fsr4 else ()
    if configurable and current is None:
        current = ConfigSelection("dmfg:171", recommended or "Upscaler", "official" if fsr4 else None)
    return GameEntry(
        key=key, title=title, apis=apis, executable=exe, install_dir=f"{_LIB}\\{folder}",
        compatibility=Compatibility(tier, summary, evidence), optiscaler=optiscaler,
        frame_generation_options=frame_generation_options() if configurable else (),
        input_options=input_options(inputs or {}, recommended) if configurable else (),
        fsr4_options=fsr4_opts if configurable else (), current=current if configurable else None,
        art_seed=seed)


GAMES: tuple[GameEntry, ...] = (
    _game("synthetic-aurora-drift", "Aurora Drift", "Aurora Drift", "Binaries\\Win64\\AuroraDrift-Win64-Shipping.exe",
          ("DirectX 12",), "native-fg", "Game ships FSR frame generation",
          (EvidenceItem("FSR 3.1 frame generation DLL in the game folder", FOUND),
           EvidenceItem("Executable imports d3d12.dll", FOUND),
           EvidenceItem("Unreal Engine 5 layout"),
           EvidenceItem("No anti-cheat folder found", MISSING)),
          seed=1, inputs={"FSRFG": "Game ships FSR frame generation", "Upscaler": "Upscaler input: FSR 3.1, XeSS"},
          recommended="FSRFG", fsr4=True, ships_fsr4=True,
          optiscaler=OptiScalerStatus(True, "Installed, managed by XeMFG Helper",
                                      "Loaded as dxgi.dll (synthetic)"),
          current=ConfigSelection("dmfg:144", "FSRFG", "cyboman:exact")),
    _game("synthetic-hollow-meridian",
          "Hollow Meridian: The Complete Expedition Chronicles \u2013 Definitive Anniversary Edition",
          "Hollow Meridian The Complete Expedition Chronicles Definitive Anniversary Edition",
          "HollowMeridian\\Binaries\\Win64\\HollowMeridian-Win64-Shipping-DefinitiveAnniversary.exe",
          ("DirectX 12",), "upscaler", "No frame generation in the game; an upscaler can feed OptiFG",
          (EvidenceItem("DLSS upscaler DLL (nvngx_dlss.dll 3.7)", FOUND),
           EvidenceItem("XeSS upscaler DLL", FOUND),
           EvidenceItem("No FSR or DLSS frame generation DLL", MISSING),
           EvidenceItem("OptiFG quality depends on the game's UI and motion vectors", WARNING)),
          seed=2, inputs={"Upscaler": "Upscaler input: DLSS, XeSS (OptiFG)"}, recommended="Upscaler", fsr4=True),
    _game("synthetic-ironvale", "Ironvale Tactics", "Ironvale Tactics", "ironvale.exe", ("Vulkan",), "native-fg",
          "Game ships FSR frame generation",
          (EvidenceItem("FSR 3.1 frame generation in the game folder", FOUND),
           EvidenceItem("Executable imports vulkan-1.dll", FOUND),
           EvidenceItem("No official FSR4 DLL choice for Vulkan in this prototype", WARNING)),
          seed=3, inputs={"FSRFG": "Game ships FSR frame generation", "Upscaler": "Upscaler input: FSR 3.1"},
          recommended="FSRFG"),
    _game("synthetic-cinder-fable", "Cinder & Fable", "Cinder and Fable", "bin\\CinderFable_dx12.exe",
          ("DirectX 12", "DirectX 11"), "native-fg", "Game ships FSR 3.0 frame generation",
          (EvidenceItem("FSR 3.0 frame interpolation DLL", FOUND),
           EvidenceItem("Both d3d11.dll and d3d12.dll imported; DirectX 12 assumed", WARNING)),
          seed=4, inputs={"FSRFG30": "Game ships FSR 3.0 frame generation", "Upscaler": "Upscaler input: FSR 3.0"},
          recommended="FSRFG30", fsr4=True),
    _game("synthetic-neon-cartographer", "Neon Cartographer", "Neon Cartographer", "NeonCartographer.exe",
          ("DirectX 12",), "dlssg-only", "Only DLSS frame generation (Streamline); needs spoofing",
          (EvidenceItem("Streamline sl.interposer.dll and sl.dlss_g.dll (2.x)"),
           EvidenceItem("Only DLSS frame generation was found, which this window cannot set up.", BLOCKER),
           EvidenceItem("No FSR frame generation", MISSING),
           EvidenceItem("DLSS frame generation input is a manual choice on AMD", WARNING)),
          seed=5),
    _game("synthetic-saltmarsh", "Saltmarsh Requiem", "Saltmarsh Requiem", "Saltmarsh.exe", ("DirectX 12",),
          "incompatible", "Anti-cheat found",
          (EvidenceItem("Anti-cheat detected: EasyAntiCheat.", BLOCKER),
           EvidenceItem("Injecting into games with anti-cheat can get an account banned", WARNING)),
          seed=6),
    _game("synthetic-static-bloom", "Static Bloom", "Static Bloom", "StaticBloom.exe", ("DirectX 11",),
          "incompatible", "DirectX 11 only; XeFG needs DirectX 12",
          (EvidenceItem("Needs DirectX 12 or Vulkan; found DirectX 11.", BLOCKER),
           EvidenceItem("Executable imports d3d11.dll"),
           EvidenceItem("No d3d12.dll or vulkan-1.dll import", MISSING)),
          seed=7),
    _game("synthetic-quiet-orbit", "Quiet Orbit", "QuietOrbit", "", (), "unknown", "Game executable not found",
          (EvidenceItem("No executable matched the library entry", MISSING),),
          seed=8),
    _game("synthetic-lantern-keep", "Lantern Keep", "Lantern Keep", "LanternKeep\\Binaries\\Win64\\LanternKeep.exe",
          ("DirectX 12",), "native-fg", "Game ships FSR frame generation",
          (EvidenceItem("FSR 3.1 frame generation DLL", FOUND),
           EvidenceItem("Another loader (winmm.dll) is already present", WARNING)),
          seed=9, inputs={"FSRFG": "Game ships FSR frame generation", "Upscaler": "Upscaler input: FSR 3.1, DLSS"},
          recommended="FSRFG", fsr4=True,
          optiscaler=OptiScalerStatus(True, "Found, not managed by XeMFG Helper",
                                      "OptiScaler loaded as winmm.dll (synthetic)")),
    _game("synthetic-tidewright", "Tidewright", "Tidewright", "Tidewright.exe", ("DirectX 12",), "upscaler",
          "No frame generation in the game; an upscaler can feed OptiFG",
          (EvidenceItem("FSR 3.1 upscaler DLL", FOUND),
           EvidenceItem("No frame generation DLL", MISSING)),
          seed=10, inputs={"Upscaler": "Upscaler input: FSR 3.1 (OptiFG)"}, recommended="Upscaler", fsr4=True,
          ships_fsr4=True),
)


class FixtureBackend:
    """A `contracts.GuiBackend` over the synthetic GAMES. It never reads or writes anything."""

    def __init__(self, gpu: str = "amd") -> None:
        self.gpu = GPUS[gpu]

    def scan(self) -> Snapshot:
        return Snapshot(GAMES, self.gpu, synthetic=True)

    def apply(self, game: GameEntry, selection: ConfigSelection) -> ApplyResult:
        return ApplyResult(True, f"Prototype: {game.title} configuration kept in memory only; nothing was written",
                           written=False)
