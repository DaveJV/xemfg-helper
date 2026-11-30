# Choose GPU and game settings

[Back to README](../README.md)

XeMFG Helper keeps machine-wide choices in one small configuration file and records per-game choices beside the game. Use **Installed** to change a game's frame-generation input, and on an AMD render GPU its FSR4 DLL. Machine-wide defaults and the FSR4 profile override are command-line only; the [Advanced CLI guide](cli.md) covers those commands and the explicit GPU selection. [Usage](usage.md) covers the everyday workflows that use these settings, and [Compatibility](compatibility.md) lists the GPU profiles and frame-generation rules referenced here.

## Where settings live

| Scope | Default location | What it holds |
| --- | --- | --- |
| Machine | `~/.config/xemfg/config.toml`, or `$XDG_CONFIG_HOME/xemfg/config.toml` | Render adapter, FSR4 default for new installs, Dynamic MFG target, default proxy name, custom roots |
| Game | `<game folder>/.xemfg/state.json` | Component versions, recorded options, INI ownership, install history |
| Game | `<game folder>/OptiScaler.ini` | The settings OptiScaler reads at launch |

Game state and the INI belong to the managed install. **Installed → Repair** restores the parts xemfg owns, and **Installed → Uninstall** removes or restores them. [How it works](how-it-works.md) explains the ownership records and backups.

The terminal UI has four tabs: Library, Installed, Updates, and Cleanup. It has no settings tab for the machine-wide defaults or the GPU profile override.

## Choose the render adapter

XeMFG Helper reads the graphics devices under `/sys/class/drm`. It identifies AMD chips from the graphics core version the `amdgpu` driver exposes, and NVIDIA and Intel cards from the PCI vendor. With one GPU, that device is used automatically. With several, for example a laptop with built-in and discrete graphics, an install or an FSR4 DLL change asks **Which GPU do your games run on?** when it needs the adapter and uses the answer for that operation. A fresh single-game TUI install asks before deciding whether to show its FSR4 controls, so an AMD built-in GPU does not expose them when the selected render GPU is NVIDIA or Intel.

The initial frame-generation input picker uses any adapter already selected. If no adapter is resolved yet, the core operation can ask later and reuse the answer for its GPU-dependent decisions. The same prompt can appear during repair or update when the plan needs it. Applying a plan saves the chosen PCI slot in the machine configuration. A dry run or cancelled plan leaves the saved adapter unchanged. The Installed **FSR4 DLL** action refreshes after that save and stays hidden until the resolved adapter is an eligible AMD card; with several GPUs and no saved choice it stays hidden rather than choosing one of them. The **FG input** switch on an installed game uses the saved adapter or the only detected GPU. With several GPUs and no saved choice, select the adapter before switching if the route depends on its vendor.

The terminal UI has no separate GPU settings control. Choosing the adapter ahead of time, viewing the detected devices, and setting or clearing a profile override are command-line operations in the [Advanced CLI guide](cli.md), using the `gpu --pick`, `gpu --override`, and `gpu --clear-override` options. An explicit choice records the PCI slot, not the card number, so it survives device renumbering. xemfg never silently substitutes another adapter when the recorded card is gone; the advanced GPU command reports the stale selection and lets you choose again. For a scripted operation that needs a GPU-specific FSR4 DLL or a vendor-dependent input, record the adapter first so the command does not stop to ask.

If detection is wrong or the chip is missing from xemfg's table, the advanced commands can force a profile with an override and later clear it. Use the matching key from the [compatibility matrix](compatibility.md#gpu-profiles). For example, an RDNA 3 graphics card that needs an override uses the `rdna3` key.

An override changes the FSR4 profile only. It does not change the physical GPU vendor used for frame-generation priority, DLSSG eligibility, or spoof proposals. xemfg warns when an override disagrees with detection, because DLLs and settings meant for another GPU can crash a game or show a black picture.

### Profile classification and DLL availability

The profile table answers two separate questions. Classification says which FSR4 model a GPU class can run and how that support comes about: official, OptiScaler-enabled, or forced. Availability says whether a known official AMD DLL in xemfg's catalog actually contains that model and has no recorded issue for it.

A GPU can therefore be classified as officially supported while no catalogued official DLL carries its model, or every build that carries it has a recorded issue. The picker uses availability for its default; it does not assume that an official profile always has a fitting official DLL. The same distinction applies to cyboman builds, which exist only for some GPU families and releases.

## Switch the frame-generation input

The input is stored in OptiScaler's `[FrameGen] FGInput` key. Open **Installed**, highlight a game, and choose **FG input**. The picker lists `FSRFG`, `FSRFG30`, `DLSSG`, and `Upscaler` with any recommendation, the current choice, and whether a DLSSG route is manual or unsupported. Choosing an input builds a plan; review it and confirm. A refused switch explains why instead of writing.

A single-game install through **Install selected** may first show the same picker when the evidence supports a choice beyond the tier default. A dry run and a multi-game install do not ask; they use the automatic choice, which the plan shows.

The four supported values are `FSRFG`, `FSRFG30`, `DLSSG`, and `Upscaler`. Matching is case-insensitive, and an unsupported value is rejected before anything is written.

XeMFG Helper chooses the input in this order, highest priority first:

1. The explicit supported request.
2. The live `FGInput` value when it is one of the four supported tokens.
3. The recorded supported choice from the game's state.
4. The automatic recommendation from the game's evidence, and only when that recommendation is admitted.

A missing key or missing INI file skips the live value. A recorded `DLSSG` stays a recorded choice, not a new automatic recommendation.

During ordinary maintenance, a live value outside the four tokens is preserved exactly and marked unmanaged. xemfg keeps its text and does not apply new spoof keys. A reset INI or clean repair stops unless a supported input is supplied first. A fresh install may replace an unknown pre-existing token, because it is creating the managed settings rather than maintaining them.

The switch is deliberately narrow. It requires a managed install, changes only `FGInput`, the scoped spoof keys it owns, state, and registry metadata, and leaves FSR4 keys, unrelated INI keys, files, and launch options alone. It never downloads anything.

The automatic recommendation follows the physical GPU vendor and the game's own files, not the FSR4 profile override. [Compatibility](compatibility.md) gives the vendor order and the full DLSSG admission rules. A recommendation is static evidence, not proof that the route works at runtime.

DLSSG has hard gates even when named explicitly. The switch is refused when the game has no local DLSS frame-generation evidence, an unsupported DLSSG configuration, detected anti-cheat, a 32-bit executable, a known graphics API that is neither DirectX 12 nor Vulkan, an incompatible tier, or a conflicting proxy. A missing API signal makes DLSSG manual rather than a hard refusal, and an explicit manual choice can still proceed with a warning. There is no anti-cheat override for **FG input** in the terminal UI or the switch command. An anti-cheat override belongs only to an install and is described in [Compatibility](compatibility.md). Confirm the active input, XeFG output, generated frames, and HUD in the game; [Troubleshooting](troubleshooting.md) covers the check.

## DLSSG spoof settings

Spoof keys are proposed only for a DLSSG route when all of these are true:

- the installed components are a pairing xemfg verifies;
- the game has DirectX 12 or Vulkan evidence;
- the physical GPU vendor is a known AMD or NVIDIA adapter.

Nothing is proposed for Intel, an unresolved vendor, an unverified pairing, or a non-DLSSG input. The terminal UI has no separate spoof control; a proposal follows the selected route and appears in the plan.

| Physical GPU | Proposed keys |
| --- | --- |
| AMD | `[Spoofing] Dxgi=false` and `[Spoofing] StreamlineSpoofing=true` |
| NVIDIA | `[Spoofing] Dxgi=false` only |

For NVIDIA, `StreamlineSpoofing` and `SpoofHAGS` stay on their upstream `auto` values. AMD's pair lets Streamline see a spoofed adapter while whole-game DXGI spoofing is off. A Vulkan-only AMD route gets the same proposal, and Vulkan identity keys stay at their upstream defaults. These are the only keys proposed: no vendor or device IDs, Vulkan identity keys, extension spoofing, or FSR settings are added.

Explicit user values win. xemfg adopts a spoof key only when it is missing or set to `auto`. An existing explicit value that already equals the proposal stays the user's and is not adopted. A different existing value is left untouched and reported as a conflict. If you edit a key xemfg owns, ownership is released when xemfg next observes the change, and the value is never restored over yours. A recorded key can be updated only while its current value still matches the helper's last write.

A fresh FSR frame-generation install can also set `[Spoofing] Dxgi=false` once, where the key is missing or `auto`. That default is not part of the scoped DLSSG ownership, and repair does not reset it.

[How it works](how-it-works.md) describes how ownership is stored, and [Troubleshooting](troubleshooting.md) covers a DLSSG route that still does not generate frames.

## Set Dynamic Multi Frame Generation

Dynamic MFG adjusts generated frames toward a frame-rate target. A new install writes `[XeFG] DynamicMFG=true` where the key is missing and sets `[XeFG] FramerateTargetDMFG` to `171` unless the machine default was changed. The target is a goal, not a measured performance promise.

Both keys are treated as user preferences. Update and ordinary repair keep existing values and do not reset them. A reset INI rebuilds the file from the paired nightly's template and writes xemfg's defaults again. An explicit target chosen for an install still writes the value you name.

The terminal UI has no Dynamic MFG target control. The advanced CLI can set the [per-install target](cli.md#preview-and-install) or the [machine default for new installs](cli.md#gpu-and-machine-settings). For an existing game, you can also edit `[XeFG] FramerateTargetDMFG` in `OptiScaler.ini`.

To turn Dynamic MFG off for a test, set `[XeFG] DynamicMFG=false` in the game's `OptiScaler.ini`. The terminal UI has no control for this, so it is a manual file edit. Troubleshooting uses that as one of the single-change crash tests.

## FSR4 DLL choices

The FSR4 DLL is the file that performs FSR 4 upscaling. xemfg places it in OptiScaler's slot and records which choice was used. A single-game install offers the FSR4 DLL picker after the frame-generation input step when the resolved render GPU is physically AMD and suitable choices exist. NVIDIA, Intel, unknown, stale, and unresolved selections skip the picker and let the automatic default or fallback decide. A multi-game install or a dry run also skips the picker and shows the recorded choice or machine default and any applicable fallback in the plan. To swap the DLL later without reinstalling, open **Installed**, highlight the game, and choose **FSR4 DLL** on an eligible AMD render GPU. The picker lists the choices that fit the selected GPU, the default, the installed choice, and each trade-off. Review the plan and confirm. The advanced CLI still offers its picker and explicit choices on other GPUs; the command-line listing is read-only and also shows choices that do not fit and the reason for each. The command-line set form can apply one choice to every install. [Advanced CLI guide](cli.md) covers both forms.

| Choice | Meaning |
| --- | --- |
| `official` | The newest official AMD DLL that contains the FSR4 model the selected profile runs and has no recorded issue for it. This is the default for new installs. |
| `official:<version>` | One specific official AMD DLL version, for example `official:4.1.1.2740`. |
| `nightly` | The DLL that came with the paired OptiScaler nightly. OptiScaler detects the FSR4 model. |
| `original` | What was in OptiScaler's FSR4 slot before xemfg. If there was nothing, OptiScaler runs the game's own copy. |
| `keep` | A DLL you put there yourself. xemfg leaves it exactly as it is. |
| `cyboman:<variant>` | A cyboman build from the archive for the selected GPU family. |

The cyboman variants in the source are `exact`, `lossy`, `4.1.2l-exact`, and `4.1.2l-lossy`; which ones exist depends on the release and GPU family. cyboman builds are not offered for RDNA 4, Navi 10, Navi 12, Navi 14, or an unknown GPU. Read the project's own README and any `WARNING.txt` in the archive for what a build changes.

The implicit default has a fallback. If `official` cannot find a fitting official DLL, xemfg keeps a DLL that was already in OptiScaler's slot, or one you explicitly recorded as `keep`, and otherwise uses the nightly's DLL. A DLL xemfg installed itself is not protected this way, so it is replaced by the nightly in that situation.

An explicit choice does not fall back. Naming an unavailable `official`, `official:<version>`, or `cyboman:<variant>` fails with the reason instead of quietly choosing another DLL.

A DLL recorded as `keep` is protected. Update and repair never replace it. The terminal UI offers no replacement control for a kept DLL; an explicit swap needs the advanced `--replace-kept` option, and the existing file is backed up first.

The machine-wide default for new installs is `official`. See the [advanced CLI guide](cli.md) to change it. In the interactive FSR4 picker, an available **keep your DLL** choice takes precedence over the newest fitting official DLL. If neither is available, the picker marks the nightly DLL as the default.

The FSR4 keys follow the DLL and the profile. For an official DLL, xemfg writes the support level and model that match the selected profile. A cyboman DLL uses `Fsr4GpuSupport=2` and `Fsr4Model=1`, the INT8 model. `nightly`, `original`, and `keep` set both keys to `auto` and do not impose a model.

## Keys xemfg writes

xemfg writes the keys the install needs and records their original values so repair and removal can put them back. These are the main ones:

| Section | Key | Value and ownership |
| --- | --- | --- |
| `Plugins` | `LoadAsiPlugins` | `true`, so OptiScaler loads the MFG Unlocker plugin. Recorded and restored. |
| `FrameGen` | `Enabled` | `true`, which enables frame generation. Recorded and restored. |
| `FrameGen` | `FGInput` | `FSRFG`, `FSRFG30`, `DLSSG`, or `Upscaler`. Recorded and restored, unless the live value is unmanaged. |
| `FrameGen` | `FGOutput` | `XeFG`, the output path xemfg sets. Recorded and restored. |
| `XeFG` | `DynamicMFG` | `true` on a fresh install where the key is missing. Existing value is a user preference. |
| `XeFG` | `FramerateTargetDMFG` | Dynamic MFG target; default `171` for new installs, then a user preference. |
| `FSR` | `UpscalerIndex` | `0`, the default FSR slot where the key is missing. Existing value is a user preference. |
| `FSR` | `Fsr4GpuSupport` | `0` or `auto` for detection, `1` FP8, `2` INT8, `3` INT8 RDNA2, `4` INT8 Lite. Follows the DLL and profile. |
| `FSR` | `Fsr4Model` | `auto`, `0` FP8, `1` INT8, `2` INT8 RDNA2, `3` INT8 Lite. Follows the DLL and profile. |
| `FSR` | `Fsr4EnableWatermark` | A fresh-install default: `true` for cyboman, otherwise `auto`, and only over an `auto` or missing value. |

[How it works](how-it-works.md) explains the recorded originals, backups, and scoped spoof ownership in detail.

## Other persistent defaults

Custom roots are also stored in the machine configuration. Manage them from **Library → Custom Directories**, where **Add** registers a game folder or a library folder and **Remove selected** stops future scans. [Usage](usage.md) covers the behaviour of roots. The advanced guide lists the equivalent configuration commands.

`default_proxy` is the loader name for new installs. The supported names are `dxgi.dll` (the default), `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll`, and `winhttp.dll`. If another mod already holds that name, the TUI asks for a free one on a single fresh install and selects the first available name in a multi-game or dry-run plan. The machine-wide default is command-line only. The terminal UI has no proxy repair control. See the [advanced CLI guide](cli.md#repair-and-clean-up) to move an existing install to another loader name.

The render adapter is not a `config set` key. Use the advanced GPU commands for the adapter and the profile override.
