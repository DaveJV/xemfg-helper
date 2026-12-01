# Advanced command line

[Back to README](../README.md)

The AppImage opens the terminal UI for normal setup and maintenance. See [Installation](installation.md) for your first game and [Usage](usage.md) for routine management. Use this guide for scripting, batch commands, and advanced operations.

## Run the AppImage or an installed package

With the AppImage, put its full or relative path first, then the arguments. Quote the path if it contains spaces:

```sh
cd ~/Downloads
./xemfg-helper-0.3.2-x86_64.AppImage scan
./xemfg-helper-0.3.2-x86_64.AppImage install ff16 --dry-run
./xemfg-helper-0.3.2-x86_64.AppImage --help
```

The AppImage runs directly from its path and bundles Python. Game archive extraction requires `bsdtar` or `7z` on the host.

The Arch package and pipx installations provide a command named `xemfg`, so the examples below use that spelling. With the AppImage, replace `xemfg` with the AppImage path and keep the rest of the command. The [installation guide](installation.md) covers package installation, optional checksum verification, and FUSE troubleshooting.

Running `xemfg` with no command opens the TUI. Adding a command runs it without the TUI. `xemfg --help` lists the commands, and `xemfg <command> --help` lists that command's arguments and flags. Replace quoted placeholders such as '<version>' with the value for your setup.

Game install and maintenance commands show a plan and ask for confirmation. `--dry-run` previews where the command supports it. `--yes` or `-y` skips the ordinary confirmation for scripts; it never authorizes closing Steam or Faugus Launcher. Closing a running launcher always needs its own confirmation, and a noninteractive run that would need one stops with an actionable error. Use an unambiguous game selector and resolve choices with flags in that case.

## Select games and read state

Commands that take a game accept a fuzzy title or short name, a Steam appid, or a path to the executable:

```sh
xemfg status ff16
xemfg status 123456
xemfg status "/home/me/Games/FF16/game.exe"
```

`ff16` is a short name for Final Fantasy XVI. Replace `123456` with your game's Steam appid. If a query matches several games, XeMFG Helper opens a picker. When discovery finds tied executable candidates, the helper can prompt for the correct one and save the choice. The TUI has no field for a specific executable path. Installing by path treats the game as custom and leaves the launcher entry untouched. Use the launcher entry's selector for maintenance on installs linked to Steam or Faugus.

These commands are read-only for game files and launcher entries:

```sh
xemfg scan
xemfg scan --new
xemfg scan --all
xemfg list
xemfg list --all
xemfg status ff16
xemfg check
xemfg doctor
xemfg diagnose ff16
```

- `scan` prints the Library with compatibility tiers, detected input, and install status. `--new` limits it to games added since the last scan. The first scan establishes the baseline. The command also accepts `--all`, but this revision produces the same results as a scan without the flag. It does not change game files or launcher entries, but it updates XeMFG Helper's own library snapshot so later scans can report new and missing games.
- `list` shows registered installs with health, set, FSR4 DLL, proxy, frame-generation input, and launcher. `list --all` also includes entries marked removed.
- `status` adds detail for one game: the detected executable, runner and prefix, tier, current launcher text, FSR4 report, recorded components and options, a hash-match count with individual results for key or mismatched files, and health. The TUI **Status** dialog summarizes the findings.
- `check` compares each installed component with the newest upstream versions and reports unverified combinations. It changes nothing. If upstream cannot be read, it says so and compares with the local manifest.
- `doctor` checks active installs and prints findings with a suggested fix. It also reports legacy queued Steam launch options and can point out where a missing game has moved. It writes nothing.
- `diagnose` checks the launcher settings and INI. When the game has an `RTXMFG-*.log`, it also reads the latest one and checks `OptiScaler.log` for errors and the game folder for recent crash dump filenames. It maps findings to fixes and writes nothing.

### Add custom directories

A custom root can be one game folder or a library folder containing several games:

```sh
xemfg config add-root ~/Games
xemfg config list-roots
xemfg config remove-root ~/Games
```

`add-root` needs a directory it can open and rescans after registering it. Removing a root stops future scans but keeps the game's files and install record. A missing or inaccessible root stays registered until you remove it. Steam and Faugus entries take precedence over a custom result for the same game. The TUI offers the same actions under **Library** then **Custom Directories**; the commands are useful in scripts.

## Preview and install

```sh
xemfg install ff16 --dry-run
xemfg install ff16
xemfg install "/path/to/game.exe"
```

The install builds a plan before changing the game or its launch options. The plan lists files to add or replace, the proxy name, INI changes, launch-option changes, and backups. `--dry-run` stops after the preview and skips component downloads. A normal install asks for confirmation unless `--yes` is passed.

For a single-game install in an interactive terminal, `install` offers the FSR4 DLL picker unless you pass `--fsr4` or `--yes`. This is the advanced CLI behavior: the picker and explicit choices remain available even when only the nightly DLL fits. The TUI limits its FSR4 picker to a resolved AMD render GPU. For frame generation, the CLI uses a supported live or recorded input before falling back to an admitted recommendation. Pass `--input` to choose explicitly, including when the game requires an explicit input. For unattended runs, pass `--yes` plus any choice flags you need.

```sh
xemfg install ff16 --input FSRFG
xemfg install ff16 --proxy winmm.dll
xemfg install ff16 --fsr4 official
xemfg install ff16 --fsr4 cyboman:exact
xemfg install ff16 --dmfg-target 120
```

`--input` accepts `FSRFG`, `FSRFG30`, `DLSSG`, or `Upscaler`. `--proxy` accepts `dxgi.dll`, `winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll`, or `winhttp.dll`. On a new install, if another mod owns the default proxy, the CLI can ask for a free name or take the first free one with `--yes` or non-terminal input. Pass `--proxy` to choose a specific free name. `--fsr4` choices, GPU fit, and the DLL fallback rules are in [Configuration](configuration.md). `--dmfg-target` sets and records the Dynamic MFG target. A new install defaults to 171 unless you changed the machine default. `--replace-kept` is needed to replace an FSR4 DLL that a managed install has recorded as kept.

In the TUI, a single **Install selected** run offers the frame-generation input when the evidence supports a choice, then the FSR4 DLL picker only when the resolved render GPU is AMD with suitable choices, then the plan. NVIDIA, Intel, unknown, stale, and unresolved selections skip that picker and use the automatic default or fallback. **Dry run** uses applicable saved choices and defaults without opening those pickers. To preview explicit choices, use the CLI with `--dry-run` and `--input` or `--fsr4`. The CLI preview can still prompt for choices you leave unspecified.

### Install every eligible game

```sh
xemfg install --all-compatible
xemfg install --all-compatible --dry-run
```

The batch selects a game only when all of these are true:

- XeMFG Helper resolved the game's executable.
- Compatibility classifies the game as Native FG.
- The game has no managed XeMFG Helper install state yet.
- No anti-cheat was detected.
- The executable is not a known 32-bit build.
- The game is not known to be limited to an unsupported graphics API.

Each game gets a plan, the batch asks once for the whole set unless `--yes` is passed, and failures do not stop the remaining installs. A dry run prints the plans and skips the confirmation. A game whose proxy name is already held gets the first free name, and its plan says so. Detected anti-cheat stays excluded even with `--allow-anticheat`. Games with only an upscaler input or only DLSS frame generation are not part of this batch. In the TUI, **Select all Native FG** follows the Native FG tier but also skips rows whose status already starts with `xemfg` or `OptiScaler`, so an existing OptiScaler setup is not selected.

### The anti-cheat override

```sh
xemfg install ff16 --allow-anticheat
```

The setup changes game files, and anti-cheat software can treat those changes as cheating and ban accounts. Detection is filename based, so a clear scan is not a safety guarantee. Use `--allow-anticheat` only for an offline single-player game where detected anti-cheat is the only blocker. The choice is recorded with the install, and later maintenance on that managed game can reuse it. It does not make the game eligible for `install --all-compatible`, and it does not override the DLSSG anti-cheat block in `fg-input set`. [Compatibility](compatibility.md#anti-cheat-detection) explains the gates. The TUI has no anti-cheat override control.

## Switch the frame-generation input

```sh
xemfg fg-input list
xemfg fg-input list ff16
xemfg fg-input set ff16 FSRFG --dry-run
xemfg fg-input set ff16 FSRFG
xemfg fg-input set '<game>' DLSSG --dry-run
```

`fg-input list` is read-only. With no game it covers every installed game; with a game it reports the live `[FrameGen] FGInput` value, the recorded choice, where the choice came from, the recommendation, DLSSG support, and whether the installed pairing is verified.

The supported values are `FSRFG`, `FSRFG30`, `DLSSG`, and `Upscaler`. Matching is case-insensitive. A switch needs a managed install with its INI, OptiScaler proxy, and MFG Unlocker plugin present. It edits only `OptiScaler.ini`, the scoped spoof keys xemfg owns, state, and registry metadata; it downloads nothing and leaves FSR4 keys, unrelated INI keys, files, and launch options alone. Resolve a conflicting proxy before switching.

For DLSSG, the switch is refused when the game has no local DLSS frame-generation evidence, an unsupported DLSSG configuration, detected anti-cheat, a 32-bit executable, a known graphics API that is neither DirectX 12 nor Vulkan, an incompatible tier, or a conflicting proxy. Missing API evidence leaves DLSSG manual with a warning rather than refusing it. There is no anti-cheat override for this command. [Compatibility](compatibility.md#dlssg-admission) gives the full admission rules, and [Configuration](configuration.md) covers the spoof keys.

The switch binds its preview to the exact INI, state, and registry bytes it read. If one of those files changes before confirmation, the plan is rejected rather than overwriting the newer content. The TUI **Installed** tab offers an FG input picker and a confirmed plan; the CLI is the way to script a switch or name the exact token.

## Choose the FSR4 DLL

```sh
xemfg fsr4 list ff16
xemfg fsr4 set ff16 cyboman:exact
xemfg fsr4 set ff16 official:4.1.1.2740
xemfg fsr4 set ff16 cyboman:exact --replace-kept
xemfg fsr4 set --all nightly
xemfg fsr4 store
```

`fsr4 list` is read-only. It shows the choices that fit the selected GPU, the default, the installed choice, each trade-off, and choices that do not fit with the reason. `fsr4 set` swaps the DLL without reinstalling. Pass multiple game selectors before the choice to swap several games, or use `--all` for every resolved install. `fsr4 store` lists the DLLs xemfg has kept for going back.

The choices are `official`, `official:<version>`, `nightly`, `original`, `keep`, and `cyboman:<variant>`. The implicit default takes the newest official DLL that fits the profile. If none fits, it keeps a pre-existing or `keep` DLL, or uses the nightly's DLL. An explicit `official` or `cyboman` choice that does not fit fails instead of falling back. A DLL recorded as `keep` is protected: update and repair do not replace it, and an explicit swap needs `--replace-kept`; the existing file is backed up first. [Configuration](configuration.md#fsr4-dll-choices) covers the variants and fallback rules.

Set the default for new installs with:

```sh
xemfg config set fsr4 official
```

The TUI **Installed** tab has an FSR4 DLL picker and a confirmed plan for one game when the resolved render GPU is an eligible AMD card; the action is hidden otherwise. It does not offer the `--all` form or a `--replace-kept` control; use the CLI to replace a kept DLL or to set a choice on another GPU.

## GPU and machine settings

```sh
xemfg gpu
xemfg gpu --pick
xemfg gpu --override rdna3
xemfg gpu --clear-override
```

`xemfg gpu` lists the detected devices and the current selection. `--pick` records the PCI slot of the adapter games run on; the slot survives device renumbering. `--override <profile>` treats the GPU as another FSR4 profile, and `--clear-override` returns to the detected profile. Profile keys are listed in [Compatibility](compatibility.md#gpu-profiles).

An override changes the FSR4 profile only. It does not change the physical GPU vendor used for frame-generation priority, DLSSG eligibility, or spoof proposals. XeMFG Helper warns when an override disagrees with detection, because DLLs and settings meant for another GPU can crash a game or show a black picture.

When several GPUs are present and no adapter has been recorded, an install, update, repair, or FSR4 operation can ask which GPU to use. A fresh single-game TUI install asks before it decides whether to show its FSR4 controls, and the TUI hides those controls until the adapter is resolved. The answer is used for that operation and, when the plan runs, its PCI slot is saved as the adapter choice. A dry run or a cancelled plan does not save it. This picker chooses the adapter; it does not set a profile override. Use `xemfg gpu --pick` when you want to choose outside an operation. A stale recorded card is reported instead of silently replaced.

Machine settings:

```sh
xemfg config show
xemfg config set dmfg_target 120
xemfg config set default_proxy winmm.dll
xemfg config set fsr4 official
```

`config show` prints the machine configuration, including custom roots and the recorded GPU fields. `config set` accepts only `dmfg_target`, `default_proxy`, and `fsr4`. The GPU is changed with `xemfg gpu`, not `config set`. `dmfg_target` and `default_proxy` apply to new installs; an existing game keeps its recorded value. The loader names accepted by `default_proxy` are the same ones listed for `--proxy`.

The TUI has no settings tab, no standalone GPU picker, and no profile override control. These commands are the way to change machine-wide defaults outside an operation.

## Update, pin, and roll back

```sh
xemfg check
xemfg update ff16
xemfg update --all
xemfg update ff16 --only nightly,mfgu
xemfg update ff16 --only nightly --to '<version>'
xemfg update ff16 --dry-run
```

`update` moves unpinned components to the newest versions. With no game argument it asks which installed game to use; `--all` covers every install. `--only` limits the update to the named components and accepts `nightly`, `optiscaler`, `mfgu`, `cyboman`, and `fsr4`; without `--to`, `fsr4` selects a newer official DLL only if the slot already holds an official build. Use `cyboman` to update a slot that holds a cyboman build. `--to` needs exactly one component in `--only` and bypasses its pin. For `fsr4`, use a choice such as `official:4.1.1.2740`.

By default `update` refreshes the manifest first. `--dry-run`, `--to`, and `--no-refresh` skip that refresh. `--allow-unverified` accepts a component mix that upstream does not document; with `--yes` it is required for such a mix.

`update --all` reviews one batch, asks once, and rebuilds each game before writing. A launcher named by the preview is closed and reopened at most once for the whole batch. If a rebuilt launch change no longer matches what the preview showed, nothing in the batch is written. A normal failure does not stop later games; losing launcher safety or an incomplete rollback stops the remaining games.

A release that is not yet in the manifest can be resolved from upstream first. `check` prints the suggestion when it finds a newer nightly:

```sh
xemfg manifest show
xemfg manifest refresh
xemfg manifest add '<component>' '<tag>'
```

`manifest show` lists the pairings and known versions of the nightly, OptiScaler, MFG Unlocker, and cyboman components. Use `fsr4 list` to see DLL choices for a game. `manifest refresh` resolves the current pairing from upstream and saves it. `manifest add` resolves one release of one component with its hashes. For an official FSR4 DLL, pass the AMD FidelityFX SDK release tag, then use the reported DLL version with `fsr4 set`. The trust and hash rules are in [How it works](how-it-works.md).

### Pin components

```sh
xemfg pin ff16 --component nightly --component mfgu
xemfg unpin ff16 --component nightly
xemfg pin --all --component fsr4
```

Pinning keeps a component at its current version. `update` skips it and `check` stops suggesting a newer one. Repeat `--component` for several components, or use `--all` for every install. Pinnable names are `nightly`, `optiscaler`, `mfgu`, and `fsr4`. Pinning is metadata only and changes no game file.

The TUI **Updates** tab has **Check again** and **Update all** only. It does not offer per-component updates, a version target, manifest controls, or pin and unpin controls. It leaves pinned components alone, shows unverified combinations in the review, and points to the CLI pin command. **Update all** reviews one batch, rebuilds each plan before writing, and closes and reopens a named launcher at most once for the batch.

### Roll back

```sh
xemfg rollback ff16 --dry-run
xemfg rollback ff16
xemfg rollback ff16 --component fsr4
xemfg rollback ff16 --component nightly --to '<version>'
xemfg rollback ff16 --to '<set-id>'
```

`rollback` uses the game's install history to pick a previous combination or component version. An explicit `--component` with `--to` can also name any known version, or an FSR4 choice for `--component fsr4`. Without `--component`, `--to` names a recorded set.

Rollback is not uninstall and does not restore the game's pre-xemfg files. Use uninstall for removal. No-history errors are expected when the game has only one recorded install: `no previous combination recorded` means there is no earlier combination, and `no earlier nightly version in this game's history` means that component has no earlier recorded version. A named set must exist in the manifest and be the current set or one previously installed in this game. The TUI has no rollback control. [Troubleshooting](troubleshooting.md#roll-back-a-component-or-combination) covers recovery choices.

## Repair and clean up

```sh
xemfg repair ff16 --dry-run
xemfg repair ff16
xemfg repair ff16 --reset-ini
xemfg repair ff16 --clean
xemfg repair ff16 --proxy winmm.dll
xemfg repair --all
xemfg repair --all --clean
```

Ordinary repair restores managed files, the INI keys xemfg owns, and launch options to the recorded set. It keeps the current component versions. Use it for missing files or drifted keys.

`--reset-ini` backs up `OptiScaler.ini`, rebuilds it from the paired nightly's template, writes xemfg's keys again, and resets the scoped spoof ownership records. Other INI edits are replaced by the template. `--clean` removes the managed install, then installs again with the recorded options using the latest versions in the local manifest. Its dry run shows the removal plan, plus the net launch-option change when one is needed. Reset and clean repair require a supported frame-generation input. If the live value is unsupported, choose a supported input with `fg-input set` first.

`--proxy` moves OptiScaler to the named loader when another mod has taken the old name. `--all` repairs every install. `repair --all --clean` reviews the batch and remembers each game's net launch change, then closes a launcher at most once and reopens it at most once. Each game is restored and reinstalled separately; a later failure does not undo an earlier game. Loss of launcher safety or an incomplete rollback stops the remaining games, and an incomplete rollback leaves the launcher closed. [Troubleshooting](troubleshooting.md#recover-in-order) explains when to use each step.

The TUI **Installed** tab has **Repair** for the highlighted game and the ordinary repair only. It has no repair-all, reset-INI, clean repair, or proxy repair control.

### Prune and cache cleanup

```sh
xemfg prune --dry-run
xemfg prune
xemfg gc --dry-run
xemfg gc
```

`prune` looks for moved games, offers to re-point their registry entries, and offers to drop entries whose folders are gone. `--dry-run` previews the choices; `--yes` accepts them.

`gc` deletes cache sets, stale downloads, and backups that no install, history entry, pin, or current set needs. It prints what it keeps and how much space the plan frees before asking. `--dry-run` previews and `--yes` skips confirmation. The TUI **Cleanup** tab offers **Doctor**, **Prune**, and **GC**; Prune and GC show their plan before applying.

## Launch options and the Steam queue

```sh
xemfg launch-opts ff16
xemfg launch-opts '<game>'
```

`launch-opts` prints the Faugus lines and the Steam `%command%` form. For a game found only in a custom directory, there may be no launcher entry to edit; use the printed environment assignments with your usual game command in your launcher or script. The Steam form ends with Steam's `%command%` placeholder.

Install, update, repair, rollback, swap, and uninstall write launch options themselves. If Steam or Faugus Launcher is running and owns the config, the preview names it and asks separately before closing it. XeMFG Helper then closes it gracefully, waits for it to exit, re-reads the config, applies the change and reopens it once. It never starts a game or terminates one. If a game is known to be running, close it first and retry. A Flatpak launcher or an instance without a verified graceful close is left alone and the command stops with the manual path.

### Legacy queued entries

Versions 0.3.0 and 0.3.1 could leave a queued Steam launch-option entry when Steam was open. Normal repair can reconstruct that change from the installed state and replace the entry. To recover a remaining entry directly, close Steam and run:

```sh
xemfg launch-opts --apply-queued
```

The command reconstructs the managed change from the installed state instead of replaying stale queued text, shows the pinned account and the exact new text, and rechecks that Steam is still closed before each write. It clears each entry only after the written value verifies; ambiguous, orphaned, removed, or unreadable entries stay in the registry for review. `xemfg doctor` reports remaining entries. With the AppImage, use the AppImage path in place of `xemfg`.

## Uninstall and adopt

```sh
xemfg uninstall ff16 --dry-run
xemfg uninstall ff16
xemfg adopt ff16 --dry-run
xemfg adopt ff16
```

Uninstall removes managed files that xemfg added and restores replaced files from available backups. It deletes an INI recorded as created by xemfg. For an existing INI it restores recorded previous values and undoes scoped spoof changes where it still owns them. Ordinary keys that had no previous value can remain. Uninstall removes the game's `.xemfg` state, backups, and journals, cleans up managed launch changes, and marks the registry entry removed. Managed DLLs changed by another mod or a game update are left in place, and a missing backup leaves the current file. If Steam or Faugus Launcher is running, uninstall asks before closing it and reopens it once afterwards. If the game has no managed launch change, a legacy queued entry is kept for review instead of being dropped. `xemfg list --all` shows removed entries, and `xemfg prune` can drop an entry after its folder is gone.

`adopt` takes over an existing OptiScaler setup that matches a known set, such as one made by `xemfg-linux.sh`. At adoption it writes only `.xemfg/state.json` and the registry. A later uninstall can remove the adopted files, including `OptiScaler.ini` if adoption found no earlier INI backup. Save any configuration you want to keep before uninstalling. Adoption requires an existing INI and refuses a setup that is already managed or whose files do not match a known set. `status` suggests adoption when the unmanaged files match a known set. The TUI has no adoption button.

## Notes for scripts

- Pass `--yes` with an unambiguous game selector and every choice you need, such as `--fsr4`, `--input`, or `--proxy`. A non-terminal run does not answer prompts.
- `--dry-run` leaves game and launcher files alone. Install dry runs skip component downloads. Resolving an executable tie can still save that choice in the helper's machine configuration. Some previews use the local manifest rather than refreshing upstream, as noted for `update`.
- Do not run two operations against the same game at once. Plans journal file replacements and deletions so a failed run can undo them. Some launcher and registry writes happen outside that journal, there is no cross-process lock, and a crash does not roll back automatically.
- A static check or a successful install does not prove runtime behavior. Confirm the selected input, XeFG output, generated frames, and HUD in the game. [Troubleshooting](troubleshooting.md) covers that check.

## Source and license

XeMFG Helper is distributed under the MIT license. See [LICENSE](../LICENSE). Credits and upstream projects are listed in the [README](../README.md#credits).

The AppImage runtime uses libfuse 3.15.0 under LGPL 2.1. Use `--appimage-extract` to access the [runtime sources and relinking instructions](../packaging/appimage/runtime-source/README.md).

## Related guides

- [Installation](installation.md): install XeMFG Helper and set up your first game.
- [Usage](usage.md): the terminal UI and everyday management.
- [Configuration](configuration.md): GPU, FSR4, frame-generation input, and OptiScaler settings.
- [Compatibility](compatibility.md): tiers, hard gates, GPU profiles, and DLSSG admission.
- [Troubleshooting](troubleshooting.md): diagnosis, recovery, rollback, and removal.
- [How it works](how-it-works.md): discovery, downloads, state, and restoration.
