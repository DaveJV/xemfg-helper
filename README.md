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
one GPU, you can tell it which one runs your games.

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

Run `xemfg` to open the terminal interface. The Library shows your games,
their compatibility labels, and which ones already have a setup. Select a
game and choose **Dry run** to see which files and launcher settings an
install would change.

![The xemfg Library listing games, launchers, compatibility labels, and install status](docs/xemfg-tui.png)

During setup, the helper checks download hashes and backs up files it
replaces. Afterward, you can check the installation, update components, or
change the frame-generation input. Rollback returns to recorded component
versions. Uninstall removes managed changes and uses available backups to
restore files the helper replaced.

## Get started

The setup uses community mods that change files in the game directory. Avoid
using them with online anti-cheat, where they can lead to account bans. The
helper blocks installation by default when it finds known anti-cheat files.
Detection relies on filenames, so a clear scan gives no assurance that a game
is safe to mod.

### Install the helper

The AppImage is the primary download for x86_64 Linux. It bundles Python, so it
does not need a separate Python install. The Arch package and pipx install from
source and need Python 3.11 or newer. Every method needs an archive extractor
(`bsdtar` or the `7z` command from 7-Zip/p7zip) to unpack game components.

**AppImage (x86_64 Linux)**

Download `xemfg-helper-0.3.0-x86_64.AppImage` and `SHA256SUMS` from the
[latest release](https://github.com/DaveJV/xemfg-helper/releases/latest) into
the same directory, then verify and run it from a terminal:

```sh
cd ~/Downloads
sha256sum -c SHA256SUMS
chmod +x xemfg-helper-0.3.0-x86_64.AppImage
./xemfg-helper-0.3.0-x86_64.AppImage
```

XeMFG Helper is a terminal application, not a GUI desktop app. If FUSE is not
available on the host, use the extract-and-run fallback:

```sh
./xemfg-helper-0.3.0-x86_64.AppImage --appimage-extract-and-run
```

Pass commands after the AppImage path. For example, this lists your games
without changing anything:

```sh
./xemfg-helper-0.3.0-x86_64.AppImage scan
```

The instructions below use `xemfg` for commands. If you installed the AppImage,
substitute the AppImage path and keep the arguments, as in the example above.

The AppImage runtime uses libfuse 3.15.0 under LGPL 2.1. Use `--appimage-extract`
to access the [runtime sources and relinking instructions](packaging/appimage/runtime-source/README.md).

**Arch Linux and CachyOS**

```sh
sudo pacman -S --needed git base-devel
git clone https://github.com/DaveJV/xemfg-helper.git
cd xemfg-helper/packaging/arch
makepkg -si
```

Run `makepkg` as your regular user. The package builds the tagged release.
The [installation guide](docs/installation.md#arch-linux-and-cachyos) explains
how to install the source checkout for newer features.

**Debian 12 and 13, Ubuntu 24.04 or newer**

```sh
sudo apt install pipx git libarchive-tools
pipx install git+https://github.com/DaveJV/xemfg-helper.git
pipx ensurepath
```

Open a new terminal after running `pipx ensurepath`.

### Set up a game

1. For a Steam game, select a Proton compatibility tool in the game's
   properties and close Steam before installing the mod.
2. Run `xemfg`, select a **Native FG** game in the Library, and choose
   **Install selected**. Follow the prompts, review the proposed changes,
   and confirm.
3. Launch the game as usual. In the OptiScaler overlay, check the active input
   and XeFG output, then look for generated frames and check how the HUD behaves.

If Steam was open during setup, close it and run
`xemfg launch-opts --apply-queued` before relaunching Steam. The
[first-game setup guide](docs/installation.md) covers Faugus Launcher and
games that need launch options configured by hand.

Prefer the command line? Run `xemfg scan` to list games. For example,
`xemfg install ff16` shows the install plan for Final Fantasy XVI before asking
you to confirm. The [usage guide](docs/usage.md#install-every-eligible-game)
covers batch installation.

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

## Credits

XeMFG Helper is an independent installer and manager. It downloads and verifies
upstream files as needed and distributes the helper itself under the MIT license.
See [LICENSE](LICENSE).

- [OptiScaler](https://github.com/optiscaler/OptiScaler) and its [nightly builds](https://github.com/optiscaler/OptiScaler-nightly).
- dashdogy's [MFG Unlocker](https://github.com/dashdogy/MFG-Unlocker) and the [OptiScaler build](https://github.com/dashdogy/OptiScaler) it pairs with.
- AMD's [FidelityFX SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK), the source of official FSR4 DLLs.
- cyboman and zgauthier2000's [FSR4 shader performance overrides](https://github.com/zgauthier2000/fsr4-shader-performance-overrides).
