# Compatibility

[Back to README](../README.md)

xemfg checks a game folder without running the game. The result is static evidence: it can show
which files and APIs are present and which gates pass, not that a particular frame-generation
input will work at runtime. See [How it works](how-it-works.md) for the checks and the difference
between static evidence and logs from a real run.

## What a game needs

- A 64-bit Windows executable. OptiScaler needs 64-bit, so a 32-bit game is refused.
- DirectX 12 or Vulkan. A game whose imports show only D3D11, D3D9 or OpenGL is refused.
- Something to hook: the game's own FSR frame generation, FSR 3.0 frame interpolation, or a DLSS,
  XeSS or FSR 3.1 upscaler. A game with only DLSS frame generation is handled separately.
- No detected anti-cheat, unless you explicitly override that for offline single-player.

If the graphics API cannot be determined and none of those inputs is found, the game is
**Unknown** and needs an explicit input choice. A game with a known API but no usable input is
**Not compatible**.

| Tier | Meaning | Install behaviour |
| --- | --- | --- |
| Native FG | The game ships FSR frame generation or FSR 3.0 frame interpolation. | Installs normally. |
| Upscaler only | The game ships DLSS, XeSS or FSR 3.1, so frame generation comes from the upscaler inputs. | Installs with a warning that the HUD may ghost because there is no HUD-less image. |
| DLSS FG only | The game has DLSS frame generation but no FSR frame generation or upscaler. | Installs automatically only when the DLSSG route is eligible below. Otherwise it needs an explicit `--input DLSSG`, which is risky on AMD. |
| Unknown | The graphics API or the evidence is unclear. | Needs an explicit `--input FSRFG`, `FSRFG30`, `DLSSG` or `Upscaler`. |
| Not compatible | A hard gate failed, such as 32-bit, another API only, anti-cheat, or nothing to hook. | Refused. |

The hard gates run before the frame-generation tier. A 32-bit game and a game whose detected API
is something other than D3D12 or Vulkan are rejected first. Anti-cheat is checked next, so it wins
over a game that would otherwise be Native FG.

## Anti-cheat detection

xemfg looks for known anti-cheat files and folders by name, including EasyAntiCheat, BattlEye,
ACE, XIGNCODE3, nProtect, GameGuard, mhyprot, Vanguard, FACEIT and PunkBuster. Detection is
filename based, so it is a safety gate, not a guarantee that every protected game is recognised.

Games with detected anti-cheat are refused. `xemfg install <game> --allow-anticheat` overrides
that for offline single-player only, and the choice is recorded for later repairs. Anti-cheat can
ban accounts, so do not use it for online play. The override does not apply everywhere:

- `xemfg install --all-compatible` selects only uninstalled Native FG games and excludes detected
  anti-cheat, 32-bit and unsupported-API cases.
- `xemfg fg-input set <game> DLSSG` still refuses a game with detected anti-cheat, even when an
  install override was recorded.
- `xemfg repair` reuses a recorded anti-cheat override, but it does not add one.

## Vulkan games

A Vulkan-only game that passes the other gates gets a warning that XeFG works only with
dashdogy's OptiScaler build. That is the build xemfg installs, so the warning is a compatibility
note, not a second setup path. DLSSG on Vulkan has its own limits below.

## GPU profiles

GPU support and DLL provenance are separate. The profile table says which FSR4 model the hardware
can run and how that support is enabled. The DLL actually placed in OptiScaler's slot can still be
AMD's official DLL, the nightly's bundled copy, a cyboman build, the original file or one you keep
yourself. See [Configuration](configuration.md#fsr4-dll-choices).

The GPU is selected with `xemfg gpu --pick`; a profile can be forced with
`xemfg gpu --override <profile>`. The keys below are the values `--override` accepts.

| Profile | GPU class | FSR4 model | Support | cyboman family |
| --- | --- | --- | --- | --- |
| `rdna4` | RDNA 4 graphics card (RX 9000) | FP8 | official | not offered |
| `rdna3` | RDNA 3 graphics card (RX 7000) | INT8 | official | `rx7000` |
| `strix-halo` | RDNA 3.5 built-in graphics, Strix Halo (Radeon 8050S / 8060S) | INT8 | official | `igpu-rdna3` |
| `rdna2` | RDNA 2 graphics card (RX 6000) | INT8 RDNA2 | official | `rx6000` |
| `van-gogh` | RDNA 2 built-in graphics, Van Gogh (Steam Deck, Ryzen Z2 A) | INT8 Lite | official | `igpu-rdna2` |
| `strix-point` | RDNA 3.5 built-in graphics, Strix Point (Radeon 880M / 890M) | INT8 Lite | official | `igpu-rdna3` |
| `rdna3-igpu` | RDNA 3 / 3.5 built-in graphics (Radeon 780M, 760M, 860M, ...) | INT8 Lite | OptiScaler-enabled | `igpu-rdna3` |
| `rdna2-igpu` | RDNA 2 built-in graphics (Radeon 680M, 660M, 610M) | INT8 Lite | forced | `igpu-rdna2` |
| `rdna1-lite` | RDNA 1 graphics card, Navi 12 / Navi 14 | INT8 Lite | OptiScaler-enabled | not offered |
| `rdna1` | RDNA 1 graphics card, Navi 10 (RX 5700 / 5600) | none | none | not offered |
| `other` | Not an AMD Radeon GPU, or an unknown chip | none | none | not offered |

How to read the support column:

- **Official** means AMD lists the GPU for that FSR4 model. Van Gogh and Strix Point are official
  Lite models, while Strix Halo is the official INT8 model.
- **OptiScaler-enabled** means AMD does not list the chip, but OptiScaler enables FSR4 Lite itself.
  This covers the RDNA 3 / 3.5 built-in profiles and the Navi 12 / Navi 14 RDNA 1 cards.
- **Forced** means neither AMD nor OptiScaler enables FSR4 on that chip. On the RDNA 2 built-in
  profile, xemfg would have to set `Fsr4GpuSupport` itself, so treat it as an explicit experiment.
- **None** means there is no FSR4 model to run. Navi 10 lacks the INT8 instructions FSR4 needs.
  RDNA 1 cards also have no cyboman builds. RDNA 4 cards are official FP8 only, and cyboman's
  DLLs are not offered for them.

`other` gets no official or cyboman FSR4 choices until you set an override. The FSR4 picker still
offers the DLL bundled with the OptiScaler nightly. A non-AMD card without an override is also
reported as not eligible for an official or cyboman DLL.

## DLSSG eligibility

DLSSG is admitted automatically only when all of these are true:

1. The game has a game-local DLSS frame-generation DLL and a complete Streamline pair:
   exactly one `sl.interposer.dll` and exactly one `sl.dlss_g.dll`, in the same directory.
2. Both files have readable FileVersion resources with major 2, and no readable companion
   `sl.*.dll` in that directory reports a different major. Missing versions, duplicate copies,
   different directories and contradictory majors make the evidence uncertain or contradictory.
3. The components being installed are a verified pairing. The nightly, OptiScaler and MFG Unlocker
   identities and every pinned digest for them, including `MFGUnlocker.dll`, must match xemfg's
   bundled manifest. A custom mix is not verified.
4. The API is eligible: D3D12 on AMD or NVIDIA, and Vulkan only on NVIDIA.

Mixed API evidence is treated conservatively. If both D3D12 and Vulkan are plausible, automatic
admission works only when the route is eligible on both. That leaves AMD Vulkan and mixed-API AMD
cases manual. A missing API also makes DLSSG manual.

These cases stay manual or unsupported:

- Streamline 1 on a Vulkan-only game is unsupported. Streamline 1 on D3D12 is manual.
- A later Streamline major, an uncertain or contradictory pair, a missing interposer or plugin, or
  an unverified component pairing is manual.
- Intel is manual. An unresolved vendor gets no automatic DLSSG, because the recommendation would
  depend on the adapter.

A manual DLSSG choice can still be selected explicitly with
`xemfg fg-input set <game> DLSSG` after the hard gates pass. Treat that as something to verify in
the game, not as a guarantee.

## Frame-generation input order

The recommendation order follows the physical GPU vendor, not the FSR4 profile override.

| Vendor | Order |
| --- | --- |
| AMD | `FSRFG`, `FSRFG30`, eligible `DLSSG`, `Upscaler` |
| NVIDIA | eligible `DLSSG`, `FSRFG`, `FSRFG30`, `Upscaler` |
| Intel | `FSRFG`, `FSRFG30`, `Upscaler`; `DLSSG` is manual only |
| Unresolved | A recommendation only when AMD, NVIDIA and Intel would all make the same choice. Otherwise pick the render adapter first. |

An eligible DLSSG route is one that passed the checks above. A manual DLSSG candidate is listed
after the automatic inputs and is never promoted automatically. On AMD, the game's own FSR frame
generation keeps priority over DLSSG.
