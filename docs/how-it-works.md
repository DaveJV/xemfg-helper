# How it works

XeMFG Helper prepares a Windows game folder and its launcher entry for XeSS Multi Frame Generation under Proton. A game install starts with discovery and a check of the game files. The helper selects components and a frame-generation input, shows the plan, and records the changes after you confirm. The terminal UI drives these steps; the same core operations are available from the command line, as described in the [Advanced CLI guide](cli.md).

The eligibility rules are in [Compatibility](compatibility.md), and diagnosis or recovery is in [Troubleshooting](troubleshooting.md). The terminal UI and everyday maintenance workflows are in [Usage](usage.md).

## The operation in order

1. Discovery merges games from Steam, Faugus Launcher, and registered custom directories.
2. The executable for each game is identified, or left unresolved when the layout is ambiguous.
3. Static evidence from the game folder produces a compatibility tier and the available frame-generation inputs.
4. A component pairing and an FSR4 DLL are chosen for the selected GPU profile.
5. The physical GPU vendor and the pairing determine whether a frame-generation input can be recommended automatically.
6. The plan lists every file, INI, and launch-option change, with its warnings.
7. Confirmation executes the plan. A later game launch produces runtime evidence that is separate from the static result.

Discovery and compatibility checks leave game files and launcher entries alone. Preparing the plan may download and verify archives into the cache before you confirm. An install dry run skips component downloads, so its file list and INI preview can be less detailed when the cache is empty. If you resolve an executable tie during install planning, the helper saves that choice in its own configuration, including during a dry run.

## Discovery and precedence

XeMFG Helper merges three sources:

1. Steam libraries and their app manifests.
2. Faugus Launcher entries, including games found inside its prefixes.
3. Custom directories registered as roots.

The sources are merged in that order. Steam and Faugus entries take precedence over a custom result for the same game, and both launcher entries are kept when they point at a shared install. An unregistered custom result is dropped when a launcher already covers its directory or executable. A custom result that belongs to a registered install stays in the Library.

A custom root can be one game folder or a library folder containing several games. Missing or inaccessible roots are reported during a scan and stay registered until they are removed. Removing a root stops future scans but keeps the game's files and its XeMFG Helper install record. [Usage](usage.md) covers adding and removing roots with **Library → Custom Directories**.

## Finding the executable

For a custom root, the scan looks at the registered folder and up to five levels below it for installs. Each install then gets an executable search of up to six levels. The search recognises common layouts such as `bin/x64`, Unreal's `Binaries/Win64`, and Unity's `UnityPlayer.dll`, and skips redistributable, engine, tool, launcher, and backup folders.

Executable ranking prefers an Unreal `*-Shipping.exe` outside the `Engine` folder, then a Unity executable next to `UnityPlayer.dll`, then the largest remaining executable. If two candidates are within 10 percent of each other in size and sit in different folders, the choice is treated as a tie and left unresolved. A launcher entry that points at a launcher or a small stub is resolved to the real game executable where the layout allows it.

An unresolved executable is not guessed. The game can still appear in the Library with a note, but an install needs a real executable. When candidates tie, **Install selected** asks which executable is the game and saves the answer. The terminal UI has no direct control to enter a different executable path for an unusual layout; the command line accepts the full executable path, as the [Advanced CLI guide](cli.md) explains.

## Static evidence and recommendation

The compatibility pass reads the executable's machine type, imports, and strings; the DLL names in the game folder; PE FileVersion resources; Streamline copies and their directories; proxy contents; and anti-cheat names. The folder walk is bounded to eight levels and 60,000 files. The result is a tier and a set of inputs, not a runtime test. [Compatibility](compatibility.md) explains the gates and tiers.

The evidence is split into two parts. The game-local part describes what the folder ships: the game's own FSR frame generation, FSR 3.0 frame interpolation, an upscaler, DLSS frame-generation files, and Streamline plugins. The machine part adds the physical GPU vendor and whether the components to install are a pairing XeMFG Helper can verify. Only then does the policy recommend an input or explain why none is automatic.

Automatic DLSSG admission needs a game-local Streamline 2 pair with readable versions, a verified component pairing, and an API on which the route is eligible. A route can pass every file and API check and still need a runtime test. The exact conditions and the manual cases are in [Compatibility](compatibility.md).

After the game has run, **Installed → Diagnose** reads the latest `RTXMFG-*.log` and `OptiScaler.log` in the game folder. It reports the OptiScaler route and version, the MFG Unlocker build, whether the plugin API was accepted, launch-option faults, and any recorded crash stack. Those log facts are observed runtime evidence, not part of the static report. The command line offers the same diagnosis through the [Advanced CLI guide](cli.md).

## Components and the FSR4 DLL

The manifest records complete component sets: MFG Unlocker, the dashdogy OptiScaler DLL it pairs with, the OptiScaler nightly, and a cyboman release. A manifest refresh reads MFG Unlocker's own pairing document, so those components follow the pairing upstream documents rather than a newest-version guess. The cyboman release is tracked separately because its DLLs do not depend on that pairing.

A fresh install takes the newest known set. An update moves unpinned components to the newest versions. A rollback uses the game's recorded history to restore a previous version or combination. A mix that upstream does not document is flagged as an unverified combination that may crash before it is installed.

FSR4 is upscaling, not XeMFG frame generation. The FSR4 DLL goes into OptiScaler's FSR4 slot and supplies the upscaler model for the selected GPU profile. It does not decide which frame-generation input is used. The choices are an official AMD DLL, a specific official version, the nightly's bundled DLL, the file that was in the slot before XeMFG Helper, a DLL you keep yourself, or a cyboman build for the GPU family. The implicit default takes the newest official DLL that fits the profile. If none fits, it keeps a pre-existing or kept slot DLL, or uses the nightly's DLL; an explicit choice that does not fit fails instead. [Configuration](configuration.md) covers the choices and fallback.

The same manifest is the trust anchor for DLSSG pairing checks. The nightly, dashdogy OptiScaler, and MFG Unlocker identities and every pinned digest, including `MFGUnlocker.dll`, must match the bundled manifest. A user manifest can add versions, but it cannot make a custom mix count as verified.

## Downloads and hash provenance

Downloads are cached under `~/.cache/xemfg/` by default, by component, tag, and hash prefix. A file is used only after its SHA-256 matches the recorded value. A mismatch deletes the download and stops the operation, and an archive containing a symlink is refused.

| Component | Where the digest comes from |
| --- | --- |
| MFG Unlocker | The release's `SHA256SUMS.txt`, including the `MFGUnlocker.dll` inside the zip. |
| cyboman | The release's `SHA256SUMS`, with archive hashes and per-variant DLL hashes. |
| dashdogy OptiScaler.dll | The published GitHub asset digest when there is one; otherwise the hash of the first download, recorded in the manifest. |
| OptiScaler nightly | The published GitHub asset digest when there is one; otherwise the hash of the first download, recorded in the manifest. |
| Official AMD FSR4 DLLs | The file at a FidelityFX SDK release commit, checked against the git blob hash GitHub lists, then recorded by SHA-256 with its version and FSR4 models. |

The dashdogy DLL and the nightly are the first-download trust cases. When a release publishes no digest, XeMFG Helper downloads the asset, hashes it once, records that hash in the manifest, and requires later downloads to match it.

Files already verified in an older XeMFG Helper or `xemfg-linux.sh` cache, or kept in the FSR4 DLL store, are reused only when their hash matches. This lets rollback and a repeated install work without a new download.

## Placement and proxy conflicts

Files go next to the game executable:

```text
<game exe folder>/
  dxgi.dll                                  OptiScaler loader, or another supported name
  OptiScaler.ini
  OptiScaler/
    ...                                     files from the paired nightly
    plugins/MFGUnlocker.asi
    amd_fidelityfx_upscaler_dx12.dll        FSR4 slot
    amd_fidelityfx_upscaler_vk.dll          FSR4 Vulkan slot, when the official release has one
```

For a cyboman DLL, the stock AMD file is also placed beside it as `amd_fidelityfx_upscaler_dx12.dll.orig`, as cyboman's README describes. `OptiScaler.ini` is created from the paired nightly's template when it is missing or reset, and edited in place otherwise.

OptiScaler is loaded under one of the names its setup scripts use: `dxgi.dll` by default, then `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll`, or `winhttp.dll`. XeMFG Helper identifies the holder by content. If another mod such as ReShade, Special K, an ASI loader, or DXVK holds the name, the helper leaves it in place. For a fresh install in the TUI, it asks which free name to use, while a multi-game install or a dry run uses the first available one and shows it in the plan. Moving the proxy for an existing install requires [advanced CLI repair](cli.md#repair-and-clean-up). Finding a second OptiScaler under another name can cause planning to stop with a conflict.

## Launch options

The launch option is a `WINEDLLOVERRIDES` entry for the loader name, for example `WINEDLLOVERRIDES="dxgi=n,b" %command%` on Steam. XeMFG Helper keeps the other launch entries, removes `PROTON_USE_OPTISCALER` because it would replace XeMFG Helper's files with Proton's built-in OptiScaler, and writes the result to Steam or Faugus.

For Faugus, it writes the entry's launch arguments and backs up `games.json`. If Faugus Launcher is running, the preview asks separately before closing its tray or standalone UI through Faugus's own Quit action. The helper first verifies the unique D-Bus owner, its process ID and the quit capability; an older instance without that control stops with the manual exit path. It reopens the launcher once and does not close runners, shortcuts, or backup daemons.

For Steam, it writes the pinned account's `localconfig.vdf` with a backup. If Steam is running, the preview names the account and asks separately before the helper invokes Steam's graceful shutdown, waits for it to exit, re-reads the config, and reopens it once. No game is started. A Flatpak instance or an unverified layout is left alone with a manual path.

A game found only in a custom directory may have no launcher entry to edit. In that case the install plan prints the Steam-form launch line. Use the environment assignments from that line with your usual game command. For the separate assignments, see the [advanced CLI guide](cli.md).

## Planning, confirmation, and failure handling

The plan lists file copies and deletes, INI diffs, and launch-option changes. Rendering the plan is also the dry-run output. Before writing, the plan checks for conflicting destinations. The frame-generation input switch also binds its preview to the exact INI, state, and registry bytes it read, so a file changed in between rejects that plan instead of overwriting the newer content.

The terminal UI and the command line use the same core operations. The terminal UI shows a plan and asks for confirmation before writing. When a launcher must close, the preview names it and the apply button states that, or a separate modal asks if it opened after the preview. The command line can skip the ordinary confirmation for scripts, but never the launcher-close question. A batch such as install, update, ordinary repair, or clean repair shares one launcher session: each affected launcher is closed and reopened at most once, and each game still commits or rolls back on its own. A rebuilt launcher change must match the preview exactly. Loss of launcher safety or an incomplete rollback stops the remaining games. The plan journals file replacements, deletions, and launcher configuration so it can undo them if execution fails. There is no lock against other processes; the helper rechecks the launcher and config immediately before writing and stops rather than overwrite a newer change.

## State, backups, and restoration

Each game gets `.xemfg/state.json` next to its executable. It records the selected set, options, component versions, the GPU the FSR4 choice was made for, launch state, and history. Every managed file is recorded as `added`, `replaced`, or `kept`, with the installed SHA-256, the component, and, for a replacement, the backup path. The first schema 2 write also keeps the old file as `state.v1.json`.

Replaced files are copied to `.xemfg/backups/<timestamp>/` before the new file is written. The INI is backed up with the game state, and Steam and Faugus configuration files are backed up in XeMFG Helper's data directory. The global registry at `~/.local/share/xemfg/registry.json` by default tracks installed games, previous sets, and legacy queued entries kept for recovery.

This recorded ownership is what repair and removal use:

- **Installed → Repair** restores managed files, the INI keys it owns, and launch options to the recorded set. The [advanced CLI guide](cli.md#repair-and-clean-up) covers resetting the INI from the paired nightly and removing and reinstalling with the recorded options.
- `rollback` restores a previous component version or combination from the game's history. It is command-line only and has no terminal UI control. It cannot restore a combination that was never recorded, and it does not restore the game's pre-install files.
- **Installed → Uninstall** removes files XeMFG Helper added, restores files it replaced from their backups, leaves `kept` files alone, restores recorded INI values or removes an INI it created, handles launcher cleanup, and deletes `.xemfg`. See [removal steps](troubleshooting.md#remove-xemfg-from-a-game) for Steam and manual launch options.
- A file changed by another mod or a game update is detected by hash and left in place with a warning. A missing backup leaves the current file rather than guessing.
- **Cleanup → GC** removes cache sets, downloads, and backups that no install, history entry, pin, or current set needs, after showing its plan.

Pinning with `pin` and `unpin`, targeted updates with `update --only`, and rollback are command-line operations. The **Updates** tab offers **Check again** and **Update all** only; **Update all** moves components that are not pinned, and its text points to the command for pinning. Read-only Doctor, cache cleanup, and registry pruning are available in **Cleanup** without a shell command. [Troubleshooting](troubleshooting.md) covers diagnosis, rollback, and removal in detail.

## Related guides

- [Installation](installation.md)
- [Usage](usage.md)
- [Configuration](configuration.md)
- [Troubleshooting](troubleshooting.md)
- [Compatibility](compatibility.md)
- [Advanced CLI guide](cli.md)
- [README](../README.md)
