# Install the helper and set up your first game

[Back to README](../README.md)

This walkthrough installs XeMFG Helper, sets up one game under Proton, and confirms the result in game. It assumes a 64-bit game with a supported frame-generation input. [Compatibility](compatibility.md) explains the game and GPU checks, and [Usage](usage.md) covers later maintenance.

## What you need

- An x86_64 Linux system and a terminal for the AppImage. XeMFG Helper runs inside the terminal.
- Python 3.11 or newer for the Arch package, pipx, and source installs. The AppImage bundles Python.
- `bsdtar` from libarchive, or the `7z` command from 7-Zip/p7zip. XeMFG Helper uses one of them to unpack release archives.
- For this walkthrough, a 64-bit DirectX 12 or Vulkan game marked **Native FG**. A supported upscaler or eligible DLSS frame-generation route can also work, as described in [Compatibility](compatibility.md).
- A signed-in GitHub CLI (`gh`) is optional. XeMFG Helper uses its token for authenticated GitHub API requests, which have a higher rate limit.

XeMFG is the frame-generation feature that MFG Unlocker unlocks. The FSR4 DLL is the separate file that performs FSR 4 upscaling; XeMFG Helper places it in OptiScaler's folder. The setup below covers both.

## Install XeMFG Helper

### AppImage (x86_64 Linux)

The AppImage is the recommended way to run XeMFG Helper.
[Download the latest AppImage](https://github.com/DaveJV/xemfg-helper/releases/latest).
Python and its dependencies are bundled. From your download directory, make it
executable and launch it:

```sh
chmod +x xemfg-helper-0.3.2-x86_64.AppImage
./xemfg-helper-0.3.2-x86_64.AppImage
```

XeMFG Helper runs in a terminal. A compatible external AppImage manager may
integrate and launch it if the manager supports terminal applications. Install
`bsdtar` or `7z` from your distribution's repositories if neither is already
available.

AppImage users do not need a command named `xemfg`. The
[advanced command-line guide](cli.md) shows examples with the full or relative
AppImage path before the same arguments.

#### Optional verification and troubleshooting

- To verify your download, save `SHA256SUMS` alongside the AppImage and run
  `sha256sum -c SHA256SUMS`.
- If you encounter a FUSE error, install FUSE support from your distribution's
  repositories. If FUSE is unavailable in your environment, use
  `./xemfg-helper-0.3.2-x86_64.AppImage --appimage-extract-and-run` instead.

## Other installation methods

These packages are alternatives to the AppImage. They install a command named
`xemfg`; the terminal interface works the same way.

### Arch Linux and CachyOS

```sh
sudo pacman -S --needed git base-devel
git clone https://github.com/DaveJV/xemfg-helper.git
cd xemfg-helper/packaging/arch
makepkg -si
```

Run `makepkg -si` as your normal user, not as root. The package pulls in the Python dependencies and `libarchive`, which provides `bsdtar`. The `7z` command from 7-Zip or p7zip is an optional fallback extractor.

The package recipe builds the `v0.3.2` release tag. To install a source checkout instead, including an unreleased branch, install `pipx` and `libarchive` and run `pipx install .` from the repository root. Run `pipx ensurepath` and open a new terminal. Use one installation method so your shell finds the intended version.

### Debian 12 and 13, Ubuntu 24.04 and newer

```sh
sudo apt install pipx git libarchive-tools
pipx install git+https://github.com/DaveJV/xemfg-helper.git
pipx ensurepath
```

Open a new terminal after `pipx ensurepath` so the shell finds `xemfg`. Ubuntu 22.04 and Debian 11 ship Python 3.10 and 3.9, which are too old.

## Before you change a game

XeMFG Helper adds OptiScaler, MFG Unlocker, and FSR4 files to the game folder and changes OptiScaler settings. Anti-cheat software can treat those changes as cheating and ban accounts. XeMFG Helper refuses a game when it detects known anti-cheat files or folders, but detection is filename based and cannot recognise every protected game. Check the game's own rules before you install, and do not use these changes in online modes.

For an offline single-player game where detected anti-cheat is the only reason the install is refused, an explicit command-line override is available. Use it only in that case. The terminal interface does not expose the override. The choice is saved with the install, so later maintenance on that managed game can honor it. It does not make the game eligible for batch installs, and it does not override the DLSS frame generation (DLSSG) anti-cheat block when you change the input. The [advanced command-line guide](cli.md) gives the exact command and its limits. [Compatibility](compatibility.md) explains the gates.

## Set up your first game in the terminal UI

For a Steam game, select a Proton compatibility tool in the game's properties. Then launch the AppImage. With the Arch package or pipx install, start `xemfg` for the same interface.

The Library tab lists the games XeMFG Helper found in Steam, Faugus Launcher, and your custom directories. Each row shows a compatibility tier, a detected frame-generation input, and install status.

1. Select the game. `Space` marks it for install. Type in the filter field to narrow the list by name, tier, or source. If the game is not listed, add its folder or a library folder under **Custom Directories**. For an unusual layout that still does not resolve, the [advanced command-line guide](cli.md) explains passing an executable path.
2. Choose **Install selected**. For one game, XeMFG Helper offers the frame-generation input when the evidence calls for a choice, then the FSR4 DLL picker when the resolved render GPU is AMD with suitable DLLs. NVIDIA and Intel setups skip that picker and use the automatic DLL default or fallback. On a new install, it asks for a free proxy name if the default belongs to another mod and a free name is available. It downloads and verifies any missing components while it prepares the plan.
3. Review the plan. It lists the files to add or replace, the proxy name, INI changes, launch-option changes, and backups. A warning appears if another mod owns the proxy name or a component mix is unverified.
4. Choose **Install**. XeMFG Helper writes the files and records the install.

`Space` toggles selection, `i` installs, `h` hides incompatible games, `r` rescans, and `q` quits. If nothing is selected, **Install selected** uses the highlighted game.

The default loader name is `dxgi.dll`. If another mod owns it, the other accepted names are `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll`, and `winhttp.dll`.

**Dry run** previews changes without touching game or launcher files or recording an install. It skips the input, FSR4 DLL, and proxy pickers and uses applicable saved choices and defaults. It can still ask which GPU or executable to use. If you resolve an executable tie, the helper saves that choice. **Select all Native FG** selects eligible games for a batch. A multi-game install uses the same choice rules and reviews all plans together. [Usage](usage.md) explains batch eligibility.

## Finish the launcher setup

XeMFG Helper adds a Wine DLL override that makes Proton load OptiScaler. When it edits a launcher entry, it keeps unrelated launch options and removes `PROTON_USE_OPTISCALER`, which would load Proton's bundled build instead.

### Steam

XeMFG Helper writes the launch options directly to the pinned Steam account's user configuration, with a backup. If Steam is running, the preview names the account and asks separately before closing it. The helper closes Steam gracefully, waits for it to exit, re-reads the config, writes the change, and reopens Steam once. It never starts a game; close a running game first and retry. A Flatpak Steam instance without a verified graceful close is left running and the command stops with the manual path.

### Faugus Launcher

XeMFG Helper writes the launch arguments to the game's Faugus entry and backs up `games.json`. If Faugus Launcher is running, the preview asks separately before closing the tray or standalone UI. The helper uses Faugus's own Quit action, waits for it to exit, writes the change, and reopens it once. Runners, shortcuts, and backup daemons are not treated as the launcher and are never closed. If a game is running, close it first and retry.

### Games with no launcher entry

A game found only in a custom directory may have no Steam or Faugus entry to edit. XeMFG Helper prints the launch options in the install plan. The plan shows Steam's `%command%` form. For a launcher or launch script that takes environment assignments, use the assignments before `%command%` and keep your usual game command. Remove any existing `PROTON_USE_OPTISCALER` assignment from that launcher or script. The [advanced command-line guide](cli.md#launch-options-and-the-steam-queue) shows how to print the assignments separately.

## Confirm frame generation in game

Start the game and open OptiScaler's in-game menu. Check that:

- the selected frame-generation input matches the plan;
- the output is XeFG;
- generated frames are active;
- the HUD renders correctly and does not ghost.

A plan is based on local file evidence, so it cannot promise runtime behavior. If the menu shows a different input or no generated frames, start with [Troubleshooting](troubleshooting.md). [Compatibility](compatibility.md) covers input order and DLSSG conditions, and [Configuration](configuration.md) covers FSR4 and spoof settings.

## Next steps

- [Usage](usage.md): manage installs, custom directories, updates, and the frame-generation input.
- [Compatibility](compatibility.md): game tiers, GPU profiles, anti-cheat, and DLSSG admission.
- [Configuration](configuration.md): GPU selection, FSR4 DLL choices, and OptiScaler settings.
- [Troubleshooting](troubleshooting.md): diagnosis, rollback, and removal.
- [How it works](how-it-works.md): detection, downloads, state, and restoration.
- [Advanced command line](cli.md): scanning, scripted batch installs, direct executable paths, rollback, pinning, and legacy queue recovery.
