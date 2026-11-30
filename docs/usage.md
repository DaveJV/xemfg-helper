# Usage

[Back to README](../README.md)

This page covers recurring TUI and command-line workflows. Installation and first setup are in [Installation](installation.md). GPU and frame-generation pairing conditions are in [Configuration](configuration.md).

## The terminal UI

```sh
xemfg
```

Every TUI action uses the same core operations as its command-line equivalent, shows the plan, and asks before writing.

- **Library** lists detected games and compatibility. Use **Rescan**, **Custom Directories**, **Select all Native FG**, **Install selected**, or **Dry run**. `Space` selects the highlighted game, `i` installs the selection, `h` toggles hiding incompatible games, and `q` quits.
- **Installed** offers **Repair**, **Diagnose**, **Status**, **FG input**, **FSR4 DLL** and **Uninstall** for the highlighted game.
- **Updates** checks upstream and offers **Update all**. Pinned components are skipped.
- **Cleanup** offers **Doctor**, **Prune** and **GC**. Prune re-points moved games before offering to drop entries whose folders are gone.

**FG input** opens the evidence-backed input choices for the highlighted game. **FSR4 DLL** opens the FSR4 picker.

Use the command line for pinning and for scripts. The rest of this page uses `ff16` as a short game name.

## Choose a game

Commands that take a game accept a fuzzy title or short name, a Steam appid, or a path to the executable:

```sh
xemfg status ff16
xemfg status 123456  # example Steam appid
xemfg status "/home/me/Games/FF16/game.exe"
```

If a query matches several games, xemfg opens a picker. A layout it cannot resolve gets an executable-choice prompt the first time. For an unusual install, pass the full executable path.

## Install one game

```sh
xemfg scan
xemfg install ff16
```

`scan` is read-only. `install` previews its file, proxy and launch-option changes, then asks for confirmation. Add `--dry-run` to stop after the preview, or `--yes` to skip prompts in a script.

In the TUI, a single-game install first offers the frame-generation input when the evidence supports a choice, then the FSR4 picker. In an interactive terminal, the command-line install shows the FSR4 picker unless you pass `--fsr4` or `--yes`.

Useful install options:

```sh
xemfg install ff16 --proxy winmm.dll
xemfg install ff16 --fsr4 cyboman:exact
xemfg install ff16 --input FSRFG30
xemfg install ff16 --dmfg-target 120
```

The FSR4 choice syntax and GPU fit are covered in [Configuration](configuration.md). If another mod owns the default `dxgi.dll`, let xemfg choose a free proxy name or pass `--proxy` yourself.

### Anti-cheat override

`--allow-anticheat` belongs to `xemfg install`, and only for an offline single-player game whose only blocker is detected anti-cheat. OptiScaler changes game files; anti-cheat can ban accounts for that. Do not use it for online play.

The choice is recorded with the install, so later maintenance on that managed game can honor it. It does not make the game eligible for a batch install, and it does not override the DLSSG anti-cheat block in `xemfg fg-input set`.

## Install every eligible game

```sh
xemfg install --all-compatible
```

This selects games that meet all of these conditions:

- xemfg resolved the game's executable.
- The game has no managed xemfg install state yet.
- Compatibility classifies it as Native FG.
- No anti-cheat was detected.
- The executable is not a known 32-bit build.
- The game is not known to be limited to an unsupported graphics API.

Detected anti-cheat, 32-bit games and games with no DirectX 12 or Vulkan path are excluded even with `--allow-anticheat`. Games with only an upscaler input or only DLSS frame generation are not part of this batch.

The batch shows every plan, asks once for the whole set, then reports each game separately. A failure in one game does not stop the rest. Combine with `--dry-run` to preview:

```sh
xemfg install --all-compatible --dry-run
```

## Custom directories

Add a single game folder or a library folder that contains several games:

```sh
xemfg config add-root ~/Games
xemfg config list-roots
xemfg config remove-root ~/Games
```

In the TUI, open **Library → Custom Directories**, enter a path, and choose **Add**. To remove one, highlight it and choose **Remove selected**. The Library rescans after either change.

Removing a root stops xemfg from scanning that folder. It keeps the game's files and its xemfg install record. A game still covered by another custom root, Steam or Faugus stays in the Library. Missing or inaccessible roots are skipped during a scan and stay registered until you remove them. Steam and Faugus entries take precedence over a custom result for the same game.

## List, check and update

```sh
xemfg list
xemfg list --all
xemfg status ff16
xemfg check
xemfg update ff16
xemfg update --all
```

- `list` shows registered installs with health, set, FSR4 DLL, proxy, input and launcher. `--all` includes entries marked removed.
- `status` shows versions, per-file hash results, runner, launch options and health for one game.
- `check` compares each installed component with the newest upstream versions and reports unverified combinations. It changes nothing.
- `update` moves components to the newest versions. With no game argument it asks which installed game to use; `--all` covers every install.

Limit an update to chosen components:

```sh
xemfg update ff16 --only nightly,mfgu
```

Use `--dry-run` to preview and `--allow-unverified` to accept a mix that upstream does not document without being asked again.

## Pin and unpin components

Pinning keeps a component at its current version. `update` skips it and `check` stops suggesting a newer one.

```sh
xemfg pin ff16 --component nightly --component mfgu
xemfg unpin ff16 --component nightly
xemfg pin --all --component fsr4
```

Pinnable names are `nightly`, `optiscaler`, `mfgu` and `fsr4`. Metadata only; no game file changes when you pin or unpin.

## FSR4 DLLs

List the choices for an installed game, then switch without reinstalling:

```sh
xemfg fsr4 list ff16
xemfg fsr4 set ff16 official
xemfg fsr4 set ff16 'official:<version>'
xemfg fsr4 set ff16 cyboman:exact
xemfg fsr4 set ff16 keep
```

`fsr4 list` shows the choices available for the detected GPU, the default, the installed DLL and each trade-off. Unavailable choices are listed separately.

The common choices are:

- `official`: the newest official AMD DLL that fits the GPU.
- `official:<version>`: a specific official version.
- `cyboman:exact`, `cyboman:lossy`, `cyboman:4.1.2l-exact`, `cyboman:4.1.2l-lossy`: cyboman's builds, where offered for the GPU.
- `original`: what was in the slot before xemfg, or the game's own copy if there was none.
- `keep`: leave a DLL you placed there yourself.
- `nightly`: use the DLL bundled with the OptiScaler nightly.

Use `--dry-run` to preview. To change every install at once, omit the game names and pass `--all`; then the last argument is the choice:

```sh
xemfg fsr4 set --all official
```

GPU fit and the exact DLL trade-offs are in [Configuration](configuration.md).

## Frame-generation input

Inspect the live input and the evidence for one game or every install:

```sh
xemfg fg-input list
xemfg fg-input list ff16
```

The listing is read-only. It reports the live `[FrameGen] FGInput` value, the recorded choice, the recommendation, DLSSG support, and whether the installed component pairing is verified.

Switch one managed game:

```sh
xemfg fg-input set ff16 FSRFG --dry-run
xemfg fg-input set ff16 DLSSG
xemfg fg-input set ff16 Upscaler
```

Choices are `FSRFG`, `FSRFG30`, `DLSSG` and `Upscaler`. The switch edits `OptiScaler.ini` and the recorded metadata only. It does not download files, replace binaries or write launch options.

`DLSSG` must be named explicitly. It is refused when the game has no local DLSS frame-generation evidence, when its configuration is unsupported, when anti-cheat is detected, when the executable is 32-bit, when the game has no DirectX 12 or Vulkan path, when a proxy conflict exists, or when compatibility is otherwise incompatible. There is no switching override for a detected anti-cheat block.

An explicit switch is honored even when the game evidence points elsewhere, but it does not assure spoof keys. xemfg proposes DLSSG spoof keys only for a verified component pairing on a known AMD or NVIDIA physical GPU. An uncertain vendor or pairing gets no new automatic spoofing. [Configuration](configuration.md) covers the exact pairing, API and vendor conditions.

Runtime behavior is not guaranteed by the switch. Confirm the selected input, XeFG output, generated frames and HUD in the game; [Troubleshooting](troubleshooting.md#no-frame-generation-in-game) covers that check.

## Related guides

- [Installation](installation.md)
- [Configuration](configuration.md)
- [Troubleshooting](troubleshooting.md)
- [Compatibility](compatibility.md)
- [Internals](how-it-works.md)
