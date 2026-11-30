# Manage your games

[Back to README](../README.md)

This page covers recurring work after the first install: finding games, previewing changes, installing one game or a batch, managing custom directories, checking status, updating and pinning components, and switching the frame-generation input. [Installation](installation.md) walks through the first setup. [Compatibility](compatibility.md) owns the eligibility rules, and [Configuration](configuration.md) owns GPU, FSR4, and OptiScaler settings.

## Use the terminal UI

```sh
xemfg
```

Install and maintenance actions use the same core operations as the command line. File-change plans ask for confirmation. **Status** and **Doctor** report what they find.

- **Library** lists detected games. Use **Custom Directories**, **Select all Native FG**, **Install selected**, or **Dry run**. `Space` selects the highlighted game, `i` installs the selection, `h` hides incompatible games, `r` rescans, and `q` quits.
- **Installed** offers **Repair**, **Diagnose**, **Status**, **FG input**, **FSR4 DLL**, and **Uninstall** for the highlighted game. [Troubleshooting](troubleshooting.md) covers repair, diagnosis, and removal; [Configuration](configuration.md) covers FSR4 choices.
- **Updates** checks upstream and offers **Update all**. Pinned components are skipped.
- **Cleanup** offers **Doctor**, **Prune**, and **GC**. Prune re-points moved games before offering to drop entries whose folders are gone.

## Choose a game

Commands that take a game accept a fuzzy title or short name, a Steam appid, or a path to the executable:

```sh
xemfg status ff16
xemfg status 123456
xemfg status "/home/me/Games/FF16/game.exe"
```

`ff16` is a short name for Final Fantasy XVI, and `123456` stands for the game's Steam appid. Commands that work on managed installs also require a matching install.

If a query matches several games, XeMFG Helper opens a picker. A layout it cannot resolve gets an executable-choice prompt the first time. For an unusual install, pass the full executable path.

## Preview and install one game

```sh
xemfg install ff16
xemfg install ff16 --dry-run
```

The install builds a plan before changing the game or its launch options. The plan lists files to add or replace, the proxy name, INI changes, launch-option changes, and backups. `--dry-run` stops after the preview. `--yes` skips confirmation. For scripts, supply an unambiguous game selector and resolve any required choices in advance.

In an interactive terminal, `xemfg install` asks which FSR4 DLL to use unless you pass `--fsr4` or `--yes`. A single-game install in the TUI first offers the frame-generation input when the evidence supports a choice. [Installation](installation.md) shows the first-run sequence.

Useful options:

```sh
xemfg install ff16 --proxy winmm.dll
xemfg install ff16 --fsr4 cyboman:exact
xemfg install ff16 --input FSRFG
xemfg install ff16 --dmfg-target 120
```

`--fsr4` choices and GPU fit are in [Configuration](configuration.md). If another mod owns the default `dxgi.dll`, XeMFG Helper offers a free proxy name, or you can pass `--proxy`; the accepted names are in [Installation](installation.md).

## Install every eligible game

```sh
xemfg install --all-compatible
```

The batch selects a game only when all of these are true:

- XeMFG Helper resolved the game's executable.
- Compatibility classifies the game as Native FG.
- The game has no managed XeMFG Helper install state yet.
- No anti-cheat was detected.
- The executable is not a known 32-bit build.
- The game is not known to be limited to an unsupported graphics API.

Detected anti-cheat stays excluded even with `--allow-anticheat`. Games with only an upscaler input or only DLSS frame generation are not part of this batch. In the TUI, **Select all Native FG** follows the Native FG tier but also skips rows whose status already starts with `xemfg` or `OptiScaler`, so an existing OptiScaler setup is not selected.

The batch shows every plan, asks once for the whole set, then reports each game separately. A failure in one game does not stop the rest. Combine it with `--dry-run` to preview:

```sh
xemfg install --all-compatible --dry-run
```

## Add and manage custom directories

Add a single game folder or a library folder that contains several games:

```sh
xemfg config add-root ~/Games
xemfg config list-roots
xemfg config remove-root ~/Games
```

In the TUI, open **Library → Custom Directories**, enter a path, and choose **Add**. To remove one, highlight it and choose **Remove selected**. The Library rescans after either change.

Removing a root stops XeMFG Helper from scanning that folder. It keeps the game's files and its install record. A game still covered by another custom root, Steam, or Faugus stays in the Library. Missing or inaccessible roots are skipped during a scan and stay registered until you remove them. Steam and Faugus entries take precedence over a custom result for the same game.

To refresh discovery, run `xemfg scan` or press `r` in the Library. `xemfg scan` does not change game files or launcher entries, but it does update XeMFG Helper's own library snapshot so later scans can report new and missing games.

## Check status and health

```sh
xemfg list
xemfg list --all
xemfg status ff16
xemfg check
```

- `list` shows registered installs with health, set, FSR4 DLL, proxy, frame-generation input, and launcher.
- `list --all` includes entries marked removed.
- `status` shows versions, per-file hash results, runner, launch options, and health for one game.
- `check` compares each installed component with the newest upstream versions and reports unverified combinations. It changes nothing.

## Update and pin components

```sh
xemfg update ff16
xemfg update --all
xemfg update ff16 --only nightly,mfgu
xemfg update ff16 --dry-run
```

`update` moves unpinned components to the newest versions. With no game argument it asks which installed game to use; `--all` covers every install. `--only` limits the update to the named components. `--allow-unverified` accepts a mix that upstream does not document without asking again. Use `--dry-run` to preview.

Pinning keeps a component at its current version. `update` skips it and `check` stops suggesting a newer one.

```sh
xemfg pin ff16 --component nightly --component mfgu
xemfg unpin ff16 --component nightly
xemfg pin --all --component fsr4
```

Pinnable names are `nightly`, `optiscaler`, `mfgu`, and `fsr4`. Pinning is metadata only; it changes no game file.

To swap the FSR4 upscaling DLL without reinstalling, use `xemfg fsr4 list <game>` and `xemfg fsr4 set <game> <choice>`. [Configuration](configuration.md) explains the choices.

## Switch the frame-generation input

Inspect the live input and the evidence for one game or every install:

```sh
xemfg fg-input list
xemfg fg-input list ff16
```

The listing is read-only. It reports the live `[FrameGen] FGInput` value, the recorded choice, the recommendation, DLSS frame generation (`DLSSG`) support, and whether the installed component pairing is verified.

Switch one managed game, previewing first:

```sh
xemfg fg-input set ff16 FSRFG --dry-run
xemfg fg-input set ff16 FSRFG
```

Choices are `FSRFG`, `FSRFG30`, `DLSSG`, and `Upscaler`. A switch needs a managed install with its INI, OptiScaler proxy, and MFG Unlocker plugin present. Resolve any conflicting proxy before switching. The switch only edits `OptiScaler.ini` and the recorded metadata.

To try DLSS frame generation on a game that ships it, replace `<game>` with that game's selector in `xemfg fg-input set <game> DLSSG --dry-run`. The switch requires an explicit input. It refuses DLSSG when:

- the game has no local DLSS frame-generation evidence;
- its DLSS frame-generation setup is unsupported;
- anti-cheat is detected;
- the executable is 32-bit;
- the detected graphics API is neither DirectX 12 nor Vulkan;
- another mod or a second OptiScaler copy owns the proxy;
- compatibility is otherwise incompatible.

There is no switching override for a detected anti-cheat block.

A missing graphics API does not block an explicit DLSSG choice by itself. It leaves DLSSG manual, with a warning, while a detected unsupported API blocks the switch. [Compatibility](compatibility.md) explains the admission rules.

For other inputs, you can switch even if the game evidence points elsewhere. XeMFG Helper proposes DLSSG spoof keys only when it verifies the pairing, finds DirectX 12 or Vulkan evidence, and resolves the physical GPU to AMD or NVIDIA. [Configuration](configuration.md#dlssg-spoof-settings) covers the exact conditions.

Runtime behavior is not guaranteed by the switch. Confirm the selected input, XeFG output, generated frames, and HUD in the game; [Troubleshooting](troubleshooting.md) covers that check.

## Related guides

- [Installation](installation.md): install XeMFG Helper and set up your first game.
- [Compatibility](compatibility.md): game tiers, GPU profiles, anti-cheat, and DLSSG admission.
- [Configuration](configuration.md): GPU selection, FSR4 DLL choices, and OptiScaler settings.
- [Troubleshooting](troubleshooting.md): diagnosis, rollback, and removal.
- [How it works](how-it-works.md): detection, downloads, state, and restoration.
