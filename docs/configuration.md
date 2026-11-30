# Configuration

[Back to README](../README.md)

xemfg keeps machine settings in `~/.config/xemfg/config.toml` by default and per-game settings in
the game's `.xemfg/state.json` and `OptiScaler.ini`. Prefer the commands below; they validate values
and keep the recorded state consistent. Use `xemfg config show` to print the current settings.

## Choose the GPU

xemfg reads the GPUs under `/sys/class/drm`. With one GPU it uses it automatically. With several,
choose the one games actually run on:

```bash
xemfg gpu
xemfg gpu --pick
```

`--pick` records the PCI slot. Without a recorded choice, an install or repair asks; a
non-interactive run needs `--pick` first.

If detection is wrong or the chip is not in xemfg's table, set a profile explicitly:

```bash
xemfg gpu --override rdna3
xemfg gpu --clear-override
```

`--clear-override` returns to the detected profile. The profile keys and what each one can run
are listed in [Compatibility](compatibility.md#gpu-profiles).

An override changes the FSR4 profile only. It does not change the physical GPU vendor used for
frame-generation policy, DLSSG eligibility or spoof proposals. xemfg warns when an override
disagrees with detection because DLLs and settings meant for another GPU can crash games or show
a black picture.

## FSR4 DLL choices

The FSR4 DLL is the file that performs FSR 4 upscaling. xemfg places it in OptiScaler's slot and
records which choice was used. Set it at install time or swap it later:

```bash
xemfg install ff16 --fsr4 official
xemfg fsr4 list ff16
xemfg fsr4 set ff16 cyboman:exact
xemfg fsr4 set ff16 official:4.1.1.2740
```

`xemfg fsr4 list` is read-only and shows which choices fit the selected GPU, which is the default,
and which is installed. `xemfg fsr4 set --all <choice>` applies one choice to every install.

| Choice | Meaning |
| --- | --- |
| `official` | The newest official AMD DLL that has the FSR4 model the selected GPU runs. This is the default. |
| `official:<version>` | A specific official AMD DLL version, for example `official:4.1.1.2740`. |
| `nightly` | The DLL that came with the paired OptiScaler nightly. OptiScaler detects the FSR4 model. |
| `original` | What was in OptiScaler's FSR4 slot before xemfg. If there was nothing, OptiScaler runs the game's own copy. |
| `keep` | A DLL you put there yourself. xemfg leaves it alone. |
| `cyboman:<variant>` | A cyboman build from the archive for the selected GPU family. |

The source lists these cyboman variant names: `exact`, `lossy`, `4.1.2l-exact` and
`4.1.2l-lossy`. Which variants exist depends on the release and GPU family. cyboman builds are not
offered for RDNA 4, Navi 10 or unknown GPUs, and not for Navi 12 / Navi 14. The names and
availability come from the source; read the project's own README and any `WARNING.txt` that ships
with the archive for what a build changes.

If the implicit default cannot find a fitting official DLL, xemfg keeps a DLL already in the slot
or falls back to the nightly's own DLL. An explicit `official` or `cyboman` choice that does not fit
fails instead of falling back.

A DLL recorded as `keep` is protected. xemfg will not replace it during update or repair, and an
explicit swap needs `--replace-kept`; the file is backed up first.

Set the default for new installs with:

```bash
xemfg config set fsr4 official
```

## Frame generation input

The input is stored in OptiScaler's `[FrameGen] FGInput`. Inspect it without writing anything:

```bash
xemfg fg-input list
xemfg fg-input list ff16
```

The listing shows the live INI value, the recorded value, where the choice came from, the
recommendation, DLSSG support and the component pairing. Switch one managed game with:

```bash
xemfg fg-input set ff16 FSRFG
xemfg fg-input set ff16 DLSSG
```

Supported values are `FSRFG`, `FSRFG30`, `DLSSG` and `Upscaler`. `xemfg install --input <value>`
sets the input during a fresh install. The selection order is explicit request, then a recognized
live value, then the recorded value, then the automatic recommendation.

`xemfg fg-input set` is deliberately narrow. It requires a managed install, changes only
`FGInput`, scoped spoof keys it owns, state and registry metadata, and leaves FSR4 keys, other INI
keys, files and launch options alone. It does not download anything.

A live `FGInput` outside the four supported tokens is preserved as unmanaged. A reset or clean
repair then needs an explicit supported input.

DLSSG has extra gates even when chosen explicitly. It refuses anti-cheat, a 32-bit game, a game
without D3D12 or Vulkan evidence, an incompatible tier, missing or unsupported DLSSG evidence, a
foreign proxy, or a second OptiScaler proxy. A manual DLSSG choice is allowed with a warning;
verify the active input, XeFG output, generated frames and HUD in the game.

## Scoped DLSSG spoof keys

xemfg proposes spoof keys only for an explicit DLSSG route on a verified component pairing, with
D3D12 or Vulkan evidence, and a resolved AMD or NVIDIA physical GPU. Nothing is proposed for
Intel, an unresolved vendor, an unverified pairing, or a non-DLSSG input.

| Physical GPU | Proposed keys |
| --- | --- |
| AMD | `[Spoofing] Dxgi=false` and `[Spoofing] StreamlineSpoofing=true` |
| NVIDIA | `[Spoofing] Dxgi=false` only |

`StreamlineSpoofing` and `SpoofHAGS` stay on upstream `auto` for NVIDIA. AMD's pair lets
Streamline see a spoofed adapter while whole-game DXGI spoofing is off. On a Vulkan-only AMD
route the proposal is the same, and Vulkan identity keys stay at their upstream defaults. These
are the only keys proposed: xemfg adds no vendor or device IDs, Vulkan identity keys, extension
spoofing or FSR settings.

Explicit user values win. xemfg adopts a spoof key only when it is missing or set to `auto`. A
different existing value is left untouched and reported as a conflict. If you edit a key xemfg
manages, ownership is released and the value is never restored over yours. A fresh FSR frame
generation install can also set `[Spoofing] Dxgi=false` once where the key is missing or `auto`.

## OptiScaler.ini settings

xemfg writes the keys the install needs and records their original values so repair and removal
can put them back. These are the main ones:

| Section | Key | Value and meaning |
| --- | --- | --- |
| `Plugins` | `LoadAsiPlugins` | `true`, so OptiScaler loads the MFG Unlocker plugin. |
| `FrameGen` | `Enabled` | `true`, enables frame generation. |
| `FrameGen` | `FGInput` | `FSRFG`, `FSRFG30`, `DLSSG` or `Upscaler`. |
| `FrameGen` | `FGOutput` | `XeFG`, the output path xemfg sets. |
| `XeFG` | `DynamicMFG` | `true` on a fresh install where the key is missing. |
| `XeFG` | `FramerateTargetDMFG` | Dynamic MFG target; the default for new installs is `171`. |
| `FSR` | `UpscalerIndex` | `0`, the default FSR slot where the key is missing. |
| `FSR` | `Fsr4GpuSupport` | `0` or `auto`, `1` FP8, `2` INT8, `3` INT8 RDNA2 or `4` INT8 Lite. |
| `FSR` | `Fsr4Model` | `auto`, `0` FP8, `1` INT8, `2` INT8 RDNA2 or `3` INT8 Lite. |
| `FSR` | `Fsr4EnableWatermark` | Fresh-install default; set to `true` for cyboman or `auto` otherwise, only over an `auto` or missing value. |

`DynamicMFG`, `FramerateTargetDMFG` and `UpscalerIndex` are treated as user preferences. An
existing value is kept, and a default is written only where the key is missing. For an official
DLL, xemfg writes the support level and model that match the selected profile. A cyboman DLL uses
`Fsr4GpuSupport=2` and `Fsr4Model=1`, the INT8 model. `nightly` leaves both on `auto`.

Change the Dynamic MFG target for a new install with:

```bash
xemfg install ff16 --dmfg-target 120
xemfg config set dmfg_target 120
```

The first form writes the value for that install. The second changes the default for new installs;
an existing game keeps its recorded value. Dynamic MFG is on by default; the target is the
frame-rate goal it uses.

## Other settings

```bash
xemfg config show
xemfg config set default_proxy winmm.dll
```

`default_proxy` is the loader name for new installs. The supported names are `dxgi.dll` (the
default), `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll` and `winhttp.dll`.
If another mod already holds that name, xemfg asks for a free one instead of overwriting it. Use
`xemfg gpu` for the GPU; `xemfg config set` does not accept a GPU key.
