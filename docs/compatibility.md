# Compatibility

[XeMFG Helper](../README.md) checks a game folder without starting the game. This page explains what the check can establish, which games it accepts, and which GPU and frame-generation route it recommends. A pass is a static result: it says the files and APIs look usable, not that frame generation will work in a running game. Confirm the result in game, as described in [Troubleshooting](troubleshooting.md).

The terminal UI exposes these results in the Library and the Installed tab. [Configuration](configuration.md) covers the per-game controls for the frame-generation input and the FSR4 DLL. The command-line forms, including the GPU profile override and the anti-cheat install override, are in the [Advanced CLI guide](cli.md). The package and first-game steps are in [Installation](installation.md), and the checks behind these results are in [How it works](how-it-works.md).

## Game tiers

XeMFG Helper reads the executable and the files around it, then places the game in one of five tiers. The hard gates run before the tier, so a game can fail a gate even when its frame-generation files look promising.

| Tier | What the folder shows | What happens at install |
| --- | --- | --- |
| Native FG | The game ships FSR frame generation or FSR 3.0 frame interpolation. | Offers `FSRFG` or `FSRFG30`. The automatic choice follows the vendor order below. |
| Upscaler only | The game ships DLSS, XeSS, or FSR 3.1 upscaling but no FSR frame generation. | Offers `Upscaler`, which can ghost the HUD because there is no HUD-less image. Eligible DLSSG can take priority when its files are also present. |
| DLSS FG only | The game has DLSS frame generation but no FSR frame generation or usable upscaler. | Use a single-game install. The helper can recommend DLSSG when it passes the rules below. A manual DLSSG route needs explicit selection and is higher risk, especially on AMD. |
| Unknown | The graphics API or the evidence is unclear, and no input was identified. | Needs an explicit `FSRFG`, `FSRFG30`, `DLSSG`, or `Upscaler` choice. |
| Not compatible | A hard gate failed, or a known API left nothing to hook. | Refused. |

A game also needs a 64-bit Windows executable. A Linux-native build without a Windows executable is not a candidate, even when it has a Windows-looking folder layout. Beyond that, the game needs something to hook: its own FSR frame generation, FSR 3.0 frame interpolation, or a DLSS, XeSS, or FSR 3.1 upscaler. A game with only DLSS frame generation is the separate DLSS FG only tier.

## Hard gates

The gates run in this order:

1. A 32-bit executable. OptiScaler needs 64-bit, so the game is refused.
2. A known graphics API that is neither DirectX 12 nor Vulkan. A game whose imports and strings show only D3D11, D3D9, OpenGL, or another unsupported API is refused.
3. A detected anti-cheat. This is checked after the first two gates, so anti-cheat wins over a game that would otherwise be Native FG.

Missing API evidence is not the same as a known unsupported API. When the API cannot be determined, the game can be Unknown and need an explicit input choice; it is not rejected by the API gate. Automatic DLSSG admission still refuses to guess in that case, as described below.

A Vulkan-only game in the Native FG or Upscaler only tier gets a warning that XeFG works only with dashdogy's OptiScaler build. That is the build XeMFG Helper installs, so the warning is a compatibility note rather than a second setup path.

## Anti-cheat detection

XeMFG Helper looks for known anti-cheat directories and files by name, including EasyAntiCheat, BattlEye, ACE, XIGNCODE3, nProtect, GameGuard, mhyprot, Vanguard, FACEIT, and PunkBuster. Detection is filename based. It is a safety gate, not a guarantee that every protected game is recognised.

Games with detected anti-cheat are refused by default. The terminal UI has no override button. The [advanced CLI override](cli.md#the-anti-cheat-override) bypasses the anti-cheat gate on a single install. Use it only for offline single-player play when anti-cheat is the sole blocker. Anti-cheat can ban accounts for modified game files.

The override is recorded with the install, and later maintenance on that managed install can reuse it. It does not travel everywhere:

- **Select all Native FG** and the CLI's automatic batch selection exclude games with detected anti-cheat. Both skip managed XeMFG Helper installs, and the Library button also skips rows marked as already having OptiScaler. Detected anti-cheat, 32-bit executables, and games known to lack a DirectX 12 or Vulkan path never reach the Native FG tier.
- The frame-generation input switch has no equivalent option. A DLSSG switch is refused when anti-cheat is detected, even if the install recorded an override, and **FG input** offers no override.
- Ordinary **Installed → Repair** reuses a recorded override but does not add one. A reset or clean repair from the command line does not add one either.

[Installation](installation.md) describes the opt-in, and [Usage](usage.md) covers the input controls.

## How to read static evidence

The report is built from local files: the executable's imports and strings, the DLL names in the game folder, PE version resources, proxy contents, and anti-cheat names. It does not run the game or read a previous runtime log.

| XeMFG Helper can establish | XeMFG Helper cannot establish |
| --- | --- |
| Whether the executable is 64-bit and which graphics APIs its imports and strings show. | Whether the game creates a DirectX 12 or Vulkan device in a particular Proton prefix. |
| Which FSR, DLSS, XeSS, and Streamline files are present, with their readable versions. | Whether those files load, initialise, or match the running game build. |
| Whether a known anti-cheat file or folder name is present. | Whether every protected game is recognised, or whether anti-cheat will allow modified files. |
| Whether the components match a documented pairing with pinned digests. | Whether the pairing produces working frame generation on this driver and game build. |
| Which frame-generation input the policy recommends from the evidence and the physical GPU vendor. | Whether the selected input, XeFG output, generated frames, and HUD behave correctly in game. |

Read a pass as a reason to install and test, not as a support guarantee. The Library shows each game's tier, detected input, and install state. **Installed → Status** shows the recorded set, options, and health findings, and **FG input** shows the recommendation and why a DLSSG route is manual. A detailed read-only listing with the live value, recorded choice, source, recommendation, DLSSG support, and pairing verification is available from the command line; [Advanced CLI guide](cli.md) covers it.

## GPU profiles

Two ideas are often confused. The physical GPU vendor comes from the PCI vendor ID and is used for frame-generation policy: AMD, NVIDIA, Intel, or unresolved. The FSR4 profile is XeMFG Helper's classification of what the GPU can run for FSR4 upscaling. The vendor decides the input order and DLSSG eligibility. The profile decides which FSR4 model and DLL choices fit.

AMD chips are identified from the graphics core version the `amdgpu` driver exposes under `/sys/class/drm`; NVIDIA and Intel cards are identified by PCI vendor. An AMD chip that is not in the table, or a card from another vendor, is reported as `other`. When a laptop has more than one GPU, choose the adapter games actually use. A single-game install or FSR4 DLL change asks for it when no adapter is recorded, and a plan that runs records that choice, as [Configuration](configuration.md) explains. The TUI decides its FSR4 controls from that resolved physical vendor: an AMD built-in GPU does not expose them while the selected render GPU is NVIDIA or Intel.

The terminal UI has no GPU override control. The profile can be forced only with the command-line `gpu --override` option, which changes the FSR4 profile only; `gpu --clear-override` returns to detection. It does not change the physical vendor used for input order, DLSSG eligibility, or spoof proposals, and it does not turn an NVIDIA card into an AMD card for policy. XeMFG Helper warns when an override disagrees with detection, because DLLs and settings meant for another GPU can crash games or show a black picture. [Advanced CLI guide](cli.md) covers both options.

These are the profile keys that the override accepts.

| Profile | GPU class | FSR4 model | Project support | cyboman family |
| --- | --- | --- | --- | --- |
| `rdna4` | RDNA 4 graphics card (RX 9000) | FP8 | official | not offered |
| `rdna3` | RDNA 3 graphics card (RX 7000) | INT8 | official | `rx7000` |
| `strix-halo` | RDNA 3.5 built-in graphics, Strix Halo (Radeon 8050S / 8060S) | INT8 | official | `igpu-rdna3` |
| `rdna2` | RDNA 2 graphics card (RX 6000) | INT8 RDNA2 | official | `rx6000` |
| `van-gogh` | RDNA 2 built-in graphics, Van Gogh (Steam Deck, Ryzen Z2 A) | INT8 Lite | official | `igpu-rdna2` |
| `strix-point` | RDNA 3.5 built-in graphics, Strix Point (Radeon 880M / 890M) | INT8 Lite | official | `igpu-rdna3` |
| `rdna3-igpu` | RDNA 3 / 3.5 built-in graphics (Radeon 780M, 760M, 860M, and similar) | INT8 Lite | OptiScaler-enabled | `igpu-rdna3` |
| `rdna2-igpu` | RDNA 2 built-in graphics (Radeon 680M, 660M, 610M) | INT8 Lite | forced | `igpu-rdna2` |
| `rdna1-lite` | RDNA 1 graphics card, Navi 12 / Navi 14 | INT8 Lite | OptiScaler-enabled | not offered |
| `rdna1` | RDNA 1 graphics card, Navi 10 (RX 5700 / 5600) | none | none | not offered |
| `other` | Not an AMD Radeon GPU, or an unknown chip | none | none | not offered |

The support column records XeMFG Helper's project classification, not a vendor certification. Independent confirmation of AMD's official support for every row was outside this documentation. Read the labels this way:

- **official** means XeMFG Helper's table treats AMD as listing the chip for that FSR4 model. This covers RDNA 4 with FP8, RDNA 3 and Strix Halo with INT8, RDNA 2 with the INT8 RDNA2 model, and Van Gogh and Strix Point with INT8 Lite.
- **OptiScaler-enabled** means AMD does not list the chip, but OptiScaler enables FSR4 Lite itself. This covers the RDNA 3 and 3.5 built-in profiles and the Navi 12 / Navi 14 cards.
- **forced** means neither AMD nor OptiScaler enables FSR4 on that chip. On the RDNA 2 built-in profile, XeMFG Helper would set `Fsr4GpuSupport` itself, so treat it as an explicit experiment.
- **none** means there is no FSR4 model to run. Navi 10 lacks the INT8 instructions FSR4 needs. RDNA 1 cards and RDNA 4 cards have no cyboman builds. RDNA 4 uses the FP8 model; the nightly's DLL and any applicable original or keep choice remain available.

The `other` profile gets no official or cyboman FSR4 choices until an override is set. The advanced CLI picker still offers the DLL bundled with the OptiScaler nightly. The TUI hides its FSR4 selection controls on a physical non-AMD card even with an override, and leaves the automatic default, fallback, or an explicit advanced CLI choice to decide. A non-AMD card without an override is also reported as not eligible for an official or cyboman DLL.

### Model fit, DLL availability, and runtime validation

These are three separate questions, and a yes to the first two is not a yes to the third.

1. **Model fit.** The profile's model, FP8, INT8, INT8 RDNA2, or INT8 Lite, is the FSR4 model XeMFG Helper considers the hardware able to run.
2. **DLL availability.** Official releases carry different model sets. The newest official release in the tracked table, 4.1.2.4555, carries all four models; older releases carry fewer. The nightly's bundled DLL is always offered. cyboman builds exist only for the GPU families listed above.
3. **Runtime validation.** A fitting DLL can still crash or show a black picture on a particular driver, game, or Proton version. Only running the game confirms the result.

An explicit `official` or `cyboman` choice that does not fit fails instead of falling back. An implicit default that cannot find a fitting official DLL keeps a DLL already in the slot, when it was pre-existing or marked `keep`, or uses the nightly's DLL. [Configuration](configuration.md) covers the choices, fallback, and replacement rules.

## Frame-generation input order

The recommendation follows the physical GPU vendor, not the FSR4 profile override.

| Physical vendor | Automatic order |
| --- | --- |
| AMD | `FSRFG`, `FSRFG30`, eligible `DLSSG`, `Upscaler` |
| NVIDIA | eligible `DLSSG`, `FSRFG`, `FSRFG30`, `Upscaler` |
| Intel | `FSRFG`, `FSRFG30`, `Upscaler`. `DLSSG` is manual only. |
| Unresolved | `FSRFG`, `FSRFG30`, or `Upscaler` if all three vendors would choose the same input. If the vendor changes the recommendation, choose the render adapter first. |

An eligible DLSSG route is one that passed the admission checks below. A manual DLSSG candidate is listed after the automatic inputs and is never promoted automatically. On AMD, the game's own FSR frame generation keeps priority over DLSSG. On NVIDIA, an eligible DLSSG route is preferred even when the game also ships FSR frame generation. Intel never gets an automatic DLSSG choice, and an unresolved vendor gets no automatic DLSSG at all.

An explicit input can differ from the recommendation, but it is still a static choice. The game confirms whether it works.

## DLSSG admission

DLSSG is the frame-generation input that uses the game's DLSS frame-generation files. It is separate from DLSS upscaling. Automatic admission is deliberately conservative and requires all of the following:

1. Game-local DLSS frame-generation evidence: `nvngx_dlssg.dll` or `sl.dlss_g.dll`.
2. Exactly one `sl.interposer.dll` and exactly one `sl.dlss_g.dll` in the same directory. Duplicate copies or files in different directories make the pair ambiguous.
3. Both files have readable FileVersion resources with major 2, and no readable companion `sl.*.dll` in that directory reports a different major. Missing versions, major 0, and contradictory majors make the evidence uncertain or contradictory.
4. The components to install are a verified pairing. The nightly, dashdogy OptiScaler, and MFG Unlocker identities and every pinned digest for them, including `MFGUnlocker.dll`, must match XeMFG Helper's bundled manifest. A custom mix is not verified.
5. The API is eligible: DirectX 12 on AMD or NVIDIA, and Vulkan only on NVIDIA. When both DirectX 12 and Vulkan are plausible, automatic admission requires the route to be eligible on both.

These are the policy outcomes for the remaining cases.

| Case | Result |
| --- | --- |
| Streamline 2 pair, verified pairing, eligible API | Automatic |
| Streamline 1 on a Vulkan-only game | Unsupported |
| Streamline 1 on DirectX 12 | Manual |
| A later Streamline major | Manual |
| Missing, duplicate, uncertain, or contradictory Streamline evidence | Manual |
| Missing or unverified component pairing | Manual |
| Intel | Manual |
| Unresolved vendor | No automatic DLSSG |
| AMD Vulkan, or AMD with both DirectX 12 and Vulkan plausible | Manual |
| Missing API evidence | Manual |
| A known API other than DirectX 12 or Vulkan | Unsupported |

For a fresh install, choose DLSSG if the single-game input picker offers it. DLSS FG only and Unknown rows cannot be marked with `Space`. Show them with `h` if hidden, clear any marked games, then highlight the row and choose **Install selected**. If the picker does not appear and you need an explicit input, use the [advanced CLI guide](cli.md#preview-and-install). The install still applies the compatibility gates. To change a managed install, use **Installed → FG input**.

Switching an existing install to DLSSG requires its managed INI, proxy, and MFG Unlocker plugin on disk. It is refused when the game has no local DLSS frame-generation evidence, when the DLSSG support level is absent or unsupported, when anti-cheat is detected, when the executable is 32-bit, when a foreign proxy holds the managed name, when a second OptiScaler proxy is present, or when the compatibility tier is Not compatible. A known API that is neither DirectX 12 nor Vulkan is refused; missing API evidence is not, so that route stays manual and needs an in-game check.

Spoof keys are proposed for a selected DLSSG route on a verified pairing with DirectX 12 or Vulkan evidence and a resolved AMD or NVIDIA physical GPU. Intel, an unresolved vendor, an unverified pairing, and a non-DLSSG input get no new automatic spoofing. [Configuration](configuration.md#dlssg-spoof-settings) covers the exact keys and the ownership rules.

## Confirm the result in game

After installation, run the game and open OptiScaler's menu. Check that the selected input matches the intended route, that the output is XeFG with generated frames active, and that the HUD renders without ghosting. Then choose **Installed → Diagnose** to read the latest `RTXMFG-*.log` and `OptiScaler.log` and show what actually loaded. That is observed runtime evidence, separate from the static report. The same diagnosis is available from the command line; see the [Advanced CLI guide](cli.md). [Troubleshooting](troubleshooting.md) explains how to read the result and what to try next.
