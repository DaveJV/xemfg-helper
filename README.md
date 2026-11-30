# xemfg-helper

Installs and maintains XeMFG (Intel's XeSS multi frame generation, unlocked for AMD and other GPUs by
MFG Unlocker) through OptiScaler, for Windows games running under Proton. It finds your Steam and Faugus
Launcher games and your own game folders, works out which frame-generation input the game and GPU can
use, and sets everything up from a terminal UI or a command line.

<p align="center">
  <img src="docs/ffxvi-xemfg.png" alt="OptiScaler menu in Final Fantasy XVI showing XeFG at 3x with Dynamic MFG on a Radeon RX 7600 XT" width="900">
  <br>
  <em>Final Fantasy XVI under Proton on an RX 7600 XT: XeMFG with Dynamic MFG at 3x, set up through OptiScaler.</em>
</p>

## What it does

- Detects your GPU. AMD chips are identified from the graphics core version the `amdgpu` driver
  exposes; NVIDIA and Intel cards are identified by PCI vendor. Laptops with two GPUs let you pick
  the one games run on.
- Finds games in Steam, Faugus Launcher, and custom directories, and reports which ones can use XeMFG.
- Configures the OptiScaler and MFG Unlocker backend next to the game, and chooses an eligible
  frame-generation input from the game's files and your GPU.
- Installs into one game, or every compatible Native FG game not already installed with
  `xemfg install --all-compatible`. Games with anti-cheat, 32-bit executables, or no DirectX 12 or
  Vulkan support are excluded.
- Uses the newest official FSR4 DLL for your GPU by default, and lets you switch at any time.
- Updates each component on its own, with pinning, rollback, and full removal.
- Verifies downloads, previews changes, backs up replaced files, and repairs broken installs, from a
  terminal UI or command line.

The frame-generation input is picked from local evidence: what the game folder ships, the detected
GPU, and whether xemfg can verify the installed component pairing. On NVIDIA it prefers eligible DLSSG,
then the game's own FSR frame generation and upscaler routes. On AMD it prefers the game's own FSR
frame generation, then eligible DLSSG and upscaler routes. On Intel it can automatically use FSR frame
generation or an upscaler; DLSSG requires an explicit choice where it is eligible. [Compatibility](docs/compatibility.md)
has the exact rules.

A recommendation is not a promise. Detection and recommendations come from local evidence, and working
frame generation is confirmed in game: check the selected input, XeFG output, generated frames, and HUD.

## GPU support

FSR4 DLL choices depend on the GPU profile:

- **Official AMD support:** RDNA 4 (RX 9000) uses the FP8 model and official DLLs only. RDNA 3
  (RX 7000) uses INT8, and RDNA 2 (RX 6000) uses the INT8 RDNA2 model. Strix Halo built-in graphics
  are official with INT8. Strix Point, Steam Deck, and Ryzen Z2 A are official too, using the Lite
  model.
- **OptiScaler-enabled Lite:** RDNA 3 and 3.5 built-in graphics such as the Radeon 780M, 760M, and
  860M, plus RDNA 1 cards Navi 12 and Navi 14. AMD does not list these for FSR4, so OptiScaler enables
  the Lite model.
- **Forced Lite:** RDNA 2 built-in graphics such as the Radeon 680M, 660M, and 610M. Neither AMD nor
  OptiScaler enables FSR4 there, so xemfg writes the support setting itself.
- **No FSR4:** RDNA 1 Navi 10 cards lack the INT8 instructions FSR4 needs.
- **Other or unknown GPUs:** xemfg does not guess and offers no official FSR4 choices.

Run `xemfg gpu` to see the detected profile and its choices, `xemfg gpu --pick` to choose the GPU games
run on when several are present, and `xemfg gpu --override <profile>` to treat the card as a different
profile when detection is wrong. DLLs meant for another GPU can crash games or show a black picture.
[Configuration](docs/configuration.md) lists the profile keys and the rest of the GPU settings.

## Quick start

<table>
  <tr>
    <td width="48%">
      <img src="docs/xemfg-tui.png" alt="xemfg terminal UI listing detected games with compatibility, installed components, and health" width="100%">
    </td>
    <td>
      <ol>
        <li>Install xemfg. See <a href="docs/installation.md">Installation</a> for the package and game setup steps.</li>
        <li>Run <code>xemfg</code> to open the terminal UI.</li>
        <li>Scan for games and choose one to install.</li>
        <li>Start the game and confirm that frame generation works.</li>
      </ol>
    </td>
  </tr>
</table>

The same path from the command line:

```sh
xemfg          # open the terminal UI
xemfg scan     # find games and check compatibility
xemfg install ff16
```

`ff16` is a short name for Final Fantasy XVI. Games can be given by title, short name, or Steam appid.

## Before you install

- **What it changes.** It adds files next to the game's exe, backs up anything it replaces, and sets a
  launch option. [How it works](docs/how-it-works.md) covers placement, downloads, and state.
- **Anti-cheat.** OptiScaler changes game files. xemfg refuses games with anti-cheat.
  `xemfg install --allow-anticheat` overrides that for offline single-player only: anti-cheat can ban
  accounts for it. The flag exists on `xemfg install` only. `xemfg fg-input set` has no override and
  refuses a DLSSG switch where anti-cheat is detected. [Installation](docs/installation.md) and
  [Usage](docs/usage.md) give the precise rules.
- **These are unofficial mods.** MFG Unlocker, dashdogy's OptiScaler build, and cyboman's DLLs are
  community projects.
- **Recovery.** `xemfg rollback <game>` goes back to a recorded previous component combination, or one
  component's previous version. `xemfg uninstall <game>` removes the changes xemfg manages and
  restores the backups it still has. [Troubleshooting](docs/troubleshooting.md) covers diagnosis and
  recovery.

To change the frame-generation input of an installed game, use `xemfg fg-input list <game>` to see
the live input, evidence, and recommendation, then `xemfg fg-input set <game> <input>`. DLSSG is
automatic only with unambiguous game-local Streamline evidence and a verified component pairing.
Otherwise it remains an explicit choice: it still needs a 64-bit game with DirectX 12 or Vulkan, and
spoof keys are proposed only for a known AMD or NVIDIA card. See [Usage](docs/usage.md).

## Guides

- [Installation](docs/installation.md): packages, dependencies, and first-time game setup.
- [Usage](docs/usage.md): terminal UI and command-line workflows.
- [Troubleshooting](docs/troubleshooting.md): diagnosis, rollback, and removal.
- [Compatibility](docs/compatibility.md): game, GPU, and anti-cheat rules.
- [Configuration](docs/configuration.md): GPU profiles, inputs, and settings.
- [How it works](docs/how-it-works.md): detection, downloads, state, and restoration.

## Credits

- [OptiScaler](https://github.com/optiscaler/OptiScaler) and its
  [nightly builds](https://github.com/optiscaler/OptiScaler-nightly)
- dashdogy: [MFG Unlocker](https://github.com/dashdogy/MFG-Unlocker) and the
  [OptiScaler build](https://github.com/dashdogy/OptiScaler) it pairs with
- AMD: [FidelityFX SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK), source of the
  official FSR4 DLLs
- cyboman and zgauthier2000: [FSR4 shader performance overrides](https://github.com/zgauthier2000/fsr4-shader-performance-overrides)

xemfg downloads their releases and checks their hashes; it ships none of their files.

## License

MIT. See [LICENSE](LICENSE).
