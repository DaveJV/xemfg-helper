# Install the helper and set up your first game

[Back to README](../README.md)

This walkthrough installs XeMFG Helper, sets up one game under Proton, and confirms the result in game. It assumes a 64-bit game with a supported frame-generation input. [Compatibility](compatibility.md) explains the game and GPU checks, and [Usage](usage.md) covers later maintenance.

## What you need

- An x86_64 Linux system and a terminal for the AppImage. XeMFG Helper is a terminal application, not a GUI desktop app.
- Python 3.11 or newer for the Arch package, pipx, and source installs. The AppImage bundles Python.
- `bsdtar` from libarchive, or the `7z` command from 7-Zip/p7zip. XeMFG Helper uses one of them to unpack release archives.
- A 64-bit DirectX 12 or Vulkan game with FSR frame generation or a supported upscaler.
- A signed-in GitHub CLI (`gh`) is optional. XeMFG Helper uses its token for authenticated GitHub API requests, which have a higher rate limit.

XeMFG is the frame-generation feature that MFG Unlocker unlocks. The FSR4 DLL is the separate file that performs FSR 4 upscaling; XeMFG Helper places it in OptiScaler's folder. The setup below covers both.

## Install XeMFG Helper

### AppImage (x86_64 Linux)

The AppImage is the primary download. It bundles Python and the Python packages XeMFG Helper needs, so you do not need a system Python install. It uses the host's `bsdtar` or `7z` command to unpack game components.

Download `xemfg-helper-0.3.0-x86_64.AppImage` and `SHA256SUMS` from the [latest release](https://github.com/DaveJV/xemfg-helper/releases/latest) into the same directory. From that directory, verify the download, make it executable, and start the terminal interface:

```sh
sha256sum -c SHA256SUMS
chmod +x xemfg-helper-0.3.0-x86_64.AppImage
./xemfg-helper-0.3.0-x86_64.AppImage
```

Run it from a terminal. If FUSE is not available, use the extract-and-run fallback:

```sh
./xemfg-helper-0.3.0-x86_64.AppImage --appimage-extract-and-run
```

Pass commands after the AppImage path. For example, this prints the install plan for Final Fantasy XVI and stops before changing anything:

```sh
./xemfg-helper-0.3.0-x86_64.AppImage install ff16 --dry-run
```

The rest of this guide writes commands as `xemfg`. If you use the AppImage, substitute the AppImage path and keep the arguments, as in the example above.

### Arch Linux and CachyOS

```sh
sudo pacman -S --needed git base-devel
git clone https://github.com/DaveJV/xemfg-helper.git
cd xemfg-helper/packaging/arch
makepkg -si
```

Run `makepkg -si` as your normal user, not as root. The package pulls in the Python dependencies and `libarchive`, which provides `bsdtar`. The `7z` command from 7-Zip or p7zip is an optional fallback extractor.

The package recipe builds the `v0.3.0` release tag. To install a source checkout instead, including an unreleased branch, install `pipx` and `libarchive` and run `pipx install .` from the repository root. Run `pipx ensurepath` and open a new terminal. Use one installation method so your shell finds the intended version.

### Debian 12 and 13, Ubuntu 24.04 and newer

```sh
sudo apt install pipx git libarchive-tools
pipx install git+https://github.com/DaveJV/xemfg-helper.git
pipx ensurepath
```

Open a new terminal after `pipx ensurepath` so the shell finds `xemfg`. Ubuntu 22.04 and Debian 11 ship Python 3.10 and 3.9, which are too old.

## Before you change a game

XeMFG Helper adds OptiScaler, MFG Unlocker, and FSR4 files to the game folder and changes OptiScaler settings. Anti-cheat software can treat those changes as cheating and ban accounts. XeMFG Helper refuses a game when it detects known anti-cheat files or folders, but detection is filename based and cannot recognise every protected game. Check the game's own rules before you install, and do not use these changes in online modes.

For an offline single-player game where detected anti-cheat is the only reason the install is refused, `xemfg install <game> --allow-anticheat` overrides that gate. Use it only in that case. The choice is saved with the install, so later maintenance on that managed game can honor it. It does not make the game eligible for `xemfg install --all-compatible`, and it does not override the DLSS frame generation (DLSSG) anti-cheat block in `xemfg fg-input set`. [Compatibility](compatibility.md) explains the gates.

## Set up your first game in the terminal UI

Start the terminal UI:

```sh
xemfg
```

The Library tab lists the games XeMFG Helper found in Steam, Faugus Launcher, and your custom directories. Each row shows a compatibility tier, a detected frame-generation input, and install status.

1. Select the game. `Space` marks it for install. If the game is not listed, add its folder under **Custom Directories**, or use the command line in the next section.
2. Choose **Install selected**. For one game, XeMFG Helper first offers the frame-generation input when the evidence calls for a choice, then the FSR4 DLL picker. It downloads and verifies any missing components while it prepares the plan.
3. Review the plan. It lists the files to add or replace, the proxy name, INI changes, launch-option changes, and backups. A warning appears if another mod owns the proxy name or a component mix is unverified.
4. Choose **Install**. XeMFG Helper writes the files and records the install.

**Dry run** builds a plan without writing. **Select all Native FG** selects eligible games for a batch; [Usage](usage.md) explains batch eligibility and the command-line equivalent.

## Set up the same game from the command line

```sh
xemfg scan
xemfg install ff16
```

`xemfg scan` prints each game's tier, detected frame-generation input, and install status. It leaves game files and launcher entries alone. [Usage](usage.md) covers rescanning and the library snapshot.

`xemfg install ff16` builds a plan and asks for confirmation. In an interactive terminal without `--fsr4` or `--yes`, it also asks which FSR4 DLL to use. For a fresh setup with no existing input, the CLI uses the automatic recommendation when available. Pass `--input` to choose explicitly. Add `--dry-run` to stop after the preview:

```sh
xemfg install ff16 --dry-run
```

`ff16` is a short name for Final Fantasy XVI. Commands that take a game accept a fuzzy title or short name, a Steam appid, or a path to the executable; [Usage](usage.md) explains the selectors.

If another mod already uses `dxgi.dll`, XeMFG Helper asks for another proxy name. Pass one with `--proxy`. The accepted names are `dxgi.dll`, `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll`, and `winhttp.dll`.

## Finish the launcher setup

For a Steam game, choose a Proton compatibility tool in the game's properties before the first launch. XeMFG Helper writes a Wine DLL override that makes Proton load OptiScaler, and it keeps your other launch options.

### Steam

Close Steam before installing when possible. With Steam closed, XeMFG Helper writes the launch options directly to Steam's user configuration, with a backup.

If Steam is running, XeMFG Helper queues the change and says so, because Steam rewrites its user configuration on exit. Close Steam, then apply the queue:

```sh
xemfg launch-opts --apply-queued
```

`xemfg doctor` also reports a queued change.

### Faugus Launcher

Close Faugus Launcher before installing. XeMFG Helper writes the launch arguments to the game's Faugus entry and backs up `games.json`. An open launcher may overwrite that file. Reopen Faugus after setup so it reads the updated entry.

### Games with no launcher entry

A game found only in a custom directory may have no Steam or Faugus entry to edit. XeMFG Helper prints the launch options instead of writing them. Add the printed line in your launcher or launch script:

```sh
xemfg launch-opts '<game>'
```

The output includes the individual Faugus lines and the Steam `%command%` form.

## Confirm frame generation in game

Start the game and open OptiScaler's in-game menu. Check that:

- the selected frame-generation input matches the plan;
- the output is XeFG;
- generated frames are active;
- the HUD renders correctly and does not ghost.

A plan is based on local file evidence, so it cannot promise runtime behavior. If the menu shows a different input or no generated frames, start with [Troubleshooting](troubleshooting.md). [Compatibility](compatibility.md) covers input order and DLSSG conditions, and [Configuration](configuration.md) covers FSR4 and spoof settings.

## Next steps

- [Usage](usage.md): manage installs, custom directories, updates, pins, and the frame-generation input.
- [Compatibility](compatibility.md): game tiers, GPU profiles, anti-cheat, and DLSSG admission.
- [Configuration](configuration.md): GPU selection, FSR4 DLL choices, and OptiScaler settings.
- [Troubleshooting](troubleshooting.md): diagnosis, rollback, and removal.
- [How it works](how-it-works.md): detection, downloads, state, and restoration.
