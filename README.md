# XeMFG Helper

XeMFG Helper brings Intel XeSS Multi Frame Generation (XeMFG) to compatible
Windows games running under Proton on Linux, including setups with AMD, NVIDIA,
or Intel GPUs. It finds your games, recommends a frame-generation input based on
the game and your GPU, and handles the mod setup for you.

[Install XeMFG Helper and set up your first game](#get-started)

![Final Fantasy XVI with the OptiScaler overlay showing XeFG active at 3x](docs/ffxvi-xemfg.png)

*Final Fantasy XVI running under Proton on an AMD Radeon RX 7600 XT, with Dynamic
Multi Frame Generation active at 3×.*

## Find a compatible game

The helper looks for Windows games in Steam, Faugus Launcher, and any game
folders you register. It identifies your GPU and checks the game files for
features it can use as a frame-generation input. If your system has more than
one GPU, XeMFG Helper asks which one runs your games when it needs a
GPU-specific choice.

Look for a 64-bit DirectX 12 or Vulkan game with an eligible input. The Library
marks games that ship FSR frame generation as **Native FG** when they pass its
initial checks. Some games can also use DLSS frame generation or a supported
upscaler as the input. The recommendation depends on both the game and the GPU,
so the same game may use a different input on another system.

These checks happen before the game runs. Use them to choose a game to try,
then confirm frame generation in the game itself. The
[game and GPU compatibility guide](docs/compatibility.md) explains what the
helper can detect and which inputs it can recommend.

## Preview and manage installs

After installation, start XeMFG Helper to open the terminal interface. The
Library shows your games, their compatibility labels, and which ones already
have a setup. Select a game and choose **Dry run** to see which files and
launcher settings an install would change.

![The xemfg Library listing games, launchers, compatibility labels, and install status](docs/xemfg-tui.png)

During setup, the helper checks download hashes and backs up files it
replaces. Afterward, the **Installed** tab offers **Repair** to restore managed
files and settings, plus **Diagnose**, **Status**, **FG input**, and
**Uninstall**. An **FSR4 DLL** action appears only when the render GPU is an AMD
card with FSR4 DLL choices. The **Updates** tab checks upstream and offers
**Update all** for unpinned components.

Rollback restores recorded component versions, and pinning keeps a component
at its current version. Both are advanced command-line actions in the
[advanced command-line guide](docs/cli.md). Uninstall is different: it removes
managed changes and uses available backups to restore files the helper
replaced.

## Get started

The setup uses community mods that change files in the game directory. Avoid
using them with online anti-cheat, where they can lead to account bans. The
helper blocks installation by default when it finds known anti-cheat files.
Detection relies on filenames, so a clear scan gives no assurance that a game
is safe to mod.

### Install the helper

**AppImage (x86_64 Linux, recommended)**

[Download the latest AppImage](https://github.com/DaveJV/xemfg-helper/releases/latest).
Make it executable and launch it from a terminal:

```sh
cd ~/Downloads
chmod +x xemfg-helper-0.3.1-x86_64.AppImage
./xemfg-helper-0.3.1-x86_64.AppImage
```

A compatible external AppImage manager may integrate and launch it if the
manager supports terminal applications. Python is bundled. Game archive
extraction requires `bsdtar` or `7z` on the host. See the
[installation guide](docs/installation.md#appimage-x86_64-linux) for optional
download verification and FUSE troubleshooting.

**Other installation methods**

The Arch/CachyOS package and a pipx install are alternatives to the AppImage.
The [installation guide](docs/installation.md) has their commands and
requirements.

### Set up a game

1. For a Steam game, select a Proton compatibility tool in the game's
   properties and close Steam before installing the mod. Close Faugus Launcher
   as well if the game is listed there.
2. Open XeMFG Helper, select a **Native FG** game in the Library, and choose
   **Install selected**. Follow the prompts, review the proposed changes, and
   confirm. A single-game install can prompt for the frame-generation input;
   on an AMD render GPU with suitable DLLs it also prompts for the FSR4 DLL.
   NVIDIA and Intel setups skip that picker. On a new install, it asks you to
   choose a free proxy name if another mod holds the default and a free name is
   available.
3. Launch the game as usual. In the OptiScaler overlay, check the active input
   and XeFG output, then look for generated frames and check how the HUD behaves.

If Steam was open during setup, any launch-option change is queued. Close
Steam, then apply the queue with the command in the
[advanced command-line guide](docs/cli.md#launch-options-and-the-steam-queue).
The **Cleanup** tab's **Doctor** reports the queue. For a custom launcher, use
the launch options shown in the install plan or the advanced guide's
launch-options command. The
[first-game setup guide](docs/installation.md) covers Faugus Launcher and
custom launch options in detail.

## Where to go next

- [Install the helper and set up your first game](docs/installation.md) with
  Steam, Faugus Launcher, or a launcher you configure yourself.
- [Check game and GPU compatibility](docs/compatibility.md) to understand the
  Library ratings and when an input needs manual selection.
- [Manage your games](docs/usage.md) to add game folders, install in batches,
  update components, and switch inputs.
- [Choose GPU and game settings](docs/configuration.md) for adapter selection,
  Dynamic Multi Frame Generation, and FSR4 options.
- [Diagnose and recover a setup](docs/troubleshooting.md) when a game fails to
  load the mod or you need to repair, roll back, or remove it.
- [See what the helper changes](docs/how-it-works.md) for details on discovery,
  downloads, game files, and launcher settings.
- [Advanced CLI](docs/cli.md) for scripts, targeted updates, direct executable
  paths, rollback, pinning, and queued Steam changes.

## Credits

XeMFG Helper is an independent installer and manager. It downloads and verifies
upstream files as needed and distributes the helper itself under the MIT license.
See [LICENSE](LICENSE).

The AppImage runtime uses libfuse 3.15.0 under LGPL 2.1. Use `--appimage-extract`
to access the [runtime sources and relinking instructions](packaging/appimage/runtime-source/README.md).

- [OptiScaler](https://github.com/optiscaler/OptiScaler) and its [nightly builds](https://github.com/optiscaler/OptiScaler-nightly).
- dashdogy's [MFG Unlocker](https://github.com/dashdogy/MFG-Unlocker) and the [OptiScaler build](https://github.com/dashdogy/OptiScaler) it pairs with.
- AMD's [FidelityFX SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK), the source of official FSR4 DLLs.
- cyboman and zgauthier2000's [FSR4 shader performance overrides](https://github.com/zgauthier2000/fsr4-shader-performance-overrides).
