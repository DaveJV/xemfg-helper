# Installation

[Back to README](../README.md)

This page covers dependencies, installing xemfg, and setting up the first game. For day-to-day commands, see [Usage](usage.md). For GPU and input settings, see [Configuration](configuration.md).

## Requirements

- Python 3.11 or newer.
- The Python packages typer, textual, rich, pefile, rapidfuzz, httpx and tomli-w. The package manager or pipx installs these.
- `bsdtar` (libarchive) or 7-Zip, to unpack downloaded release archives.
- A 64-bit DirectX 12 or Vulkan game with FSR frame generation or a supported upscaler. [Compatibility](compatibility.md) explains the game and GPU checks.

Optional:

- GitHub CLI (`gh`), signed in. xemfg uses its token for authenticated GitHub API requests, which avoids the anonymous rate limit. Sign in before the first download.

## Arch and CachyOS

```sh
sudo pacman -S --needed git base-devel
git clone https://github.com/DaveJV/xemfg-helper.git
cd xemfg-helper/packaging/arch
makepkg -si
```

Run `makepkg -si` as your normal user, not root. The package installs xemfg's Python dependencies. 7-Zip is available as an optional fallback extractor.

## Debian 12 and 13, Ubuntu 24.04 and newer

```sh
sudo apt install pipx git libarchive-tools
pipx install git+https://github.com/DaveJV/xemfg-helper.git
pipx ensurepath
```

Open a new terminal afterwards so the updated PATH includes the pipx binary directory. Ubuntu 22.04 and Debian 11 are too old because they ship Python 3.10 and 3.9.

Anonymous GitHub API requests still work, but they are rate limited. Signing in to GitHub CLI raises that limit.

## First run in the TUI

```sh
xemfg
```

The terminal UI opens on the Library tab.

1. Review the detected Steam and Faugus games and their compatibility tiers.
2. Select a game and choose **Install selected**. A single-game install asks for the frame-generation input when the evidence offers a choice, then for the FSR4 DLL.
3. Review the preview, which lists files, the proxy name and launch-option changes, and confirm.

Use **Select all Native FG** for the batch flow, or **Dry run** to preview without writing. Batch selection follows the Native FG rules described in [Usage](usage.md#install-every-eligible-game).

## First run on the command line

```sh
xemfg scan
xemfg install ff16
```

`xemfg scan` is read-only and shows each game's tier, detected input and current install state. `xemfg install` builds a plan first. When run in a terminal without `--fsr4` or `--yes`, it asks which FSR4 DLL to use.

To preview without writing:

```sh
xemfg install ff16 --dry-run
```

If another mod already uses `dxgi.dll`, xemfg asks for another proxy name. You can choose one directly with `--proxy`. The accepted names are `dxgi.dll`, `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll` and `winhttp.dll`.

## Launch options

xemfg adds a Wine DLL override so Proton loads OptiScaler, and leaves your other launch options in place. For Steam games, select a Proton compatibility tool in the game's properties first.

### Steam

Close Steam before installing when possible. With Steam closed, xemfg writes the game's launch options directly.

If Steam is running, xemfg queues the change and tells you. Steam rewrites its user configuration on exit, so apply the queue only after closing it:

```sh
xemfg launch-opts --apply-queued
```

`xemfg doctor` also reports queued Steam launch options.

### Faugus Launcher

xemfg writes the launch arguments to the Faugus entry. Close Faugus before launching the game so it reads the updated entry.

### Custom directories and non-Steam entries

A game found only in a custom directory may have no launcher entry for xemfg to edit. Show the launch options and add them in your launcher or launch script:

```sh
xemfg launch-opts '<game>'
```

The output includes the individual Faugus lines and the Steam `%command%` form. See [Usage](usage.md#custom-directories) for adding and removing roots.

## Anti-cheat games

OptiScaler changes game files, so xemfg refuses games with detected anti-cheat. The `xemfg install --allow-anticheat` option is an override for one case: a detected anti-cheat is the only thing blocking an offline single-player install.

Anti-cheat can ban accounts for these changes. Use the override only for offline single-player play, and do not use it in online modes.

The opt-in is saved with the install. Later maintenance on that managed install can honor it. It does not make the game eligible for `xemfg install --all-compatible`, and `xemfg fg-input set` has no equivalent override. See [Usage](usage.md#frame-generation-input) for the DLSSG restriction.

## Next steps

- [Usage](usage.md): recurring TUI and CLI workflows, updates, pinning and FSR4 swaps.
- [Configuration](configuration.md): GPU profiles, frame-generation pairing and vendor conditions.
- [Troubleshooting](troubleshooting.md): diagnosis, rollback and removal.
- [Compatibility](compatibility.md): game and GPU support.
- [Internals](how-it-works.md): detection, downloads, state and restoration.
