# Diagnose and recover a setup

[Back to README](../README.md)

When a game misbehaves, collect evidence before changing files. The first commands in this guide are read-only, and the recovery steps are ordered from the least invasive change to the most. Change one thing per launch so the result tells you something. [Usage](usage.md) covers routine management, and [How it works](how-it-works.md) explains the ownership and backup rules behind repair and removal.

## Gather evidence first

```bash
xemfg doctor
xemfg status ff16
xemfg diagnose ff16
```

`xemfg doctor` checks every registered install and prints findings with a suggested fix where it has one. It also reports queued Steam launch options and can point out where a missing game has moved. It writes nothing.

`xemfg status ff16` adds detail for one game: the detected executable, its runner and prefix, the compatibility tier, the current launcher text, the FSR4 DLL report, recorded components and options, per-file hash results, and health. Include that output when you ask for help.

`xemfg diagnose ff16` reads the latest `RTXMFG-*.log` in the game folder, the launch environment, `OptiScaler.log`, and any recent crash dumps. It reports which OptiScaler build and MFG Unlocker build actually ran, whether the plugin API was accepted, whether the last session ended normally, and any fault stack. It maps what it finds to fixes and writes nothing.

Diagnosis needs a log from a real run. If there is no `RTXMFG` log after a launch, first check the launch option and `[Plugins] LoadAsiPlugins=true`.

## A game is missing from the library

Start with the registered custom directories:

```bash
xemfg config list-roots
xemfg scan
```

If the game lives outside Steam and Faugus, add its folder or a library root:

```bash
xemfg config add-root ~/Games
```

`add-root` needs a directory it can open and rescans after registering it. A scan checks several levels below a root for installs and then searches each install for its executable. A missing or inaccessible root is reported and stays registered until you remove it. Steam and Faugus entries take precedence over a custom result for the same game.

For an unusual layout, pass the executable path directly:

```bash
xemfg install "/path/to/game.exe"
```

If `xemfg scan` lists a game without an executable, use the notes column to check for an ambiguous layout or a missing executable.

If an installed game has moved, `xemfg prune` looks for it, offers to re-point the registry entry, and only then offers to drop entries whose folders are gone. Preview the choices first:

```bash
xemfg prune --dry-run
```

## The game starts but OptiScaler does not load

Show the launch options xemfg expects:

```bash
xemfg launch-opts ff16
```

The output gives the Faugus lines and the Steam `%command%` form. `xemfg status ff16` shows the launcher text currently recorded for the game, and `xemfg doctor` compares it with the managed override. A missing override is reported as drifted.

If Steam was running during install, the change was queued. Close Steam first, then apply the queue:

```bash
xemfg launch-opts --apply-queued
```

Steam rewrites its user configuration on exit, so applying the queue while Steam is open is not safe. If the queue is empty, add the launch option printed by `xemfg launch-opts ff16` in the game's Steam properties yourself.

Restore the recorded launch options and managed files:

```bash
xemfg repair ff16 --dry-run
xemfg repair ff16
```

If another mod took over the proxy name, move OptiScaler to a free name:

```bash
xemfg repair ff16 --proxy winmm.dll
```

Also check that the game has a Proton compatibility tool selected in Steam, and that no other DirectX 12 overlay or hook loads first. A game found only in a custom folder may have no launcher entry for xemfg to edit, so apply the printed line in your launcher or script. [Installation](installation.md) covers the launcher side of first-time setup.

## No frame generation in game

Confirm what OptiScaler is actually using:

```bash
xemfg fg-input list ff16
```

The listing shows the live input, the recorded choice, where the choice came from, the recommendation, DLSSG support, and whether the installed pairing is verified. A live value that does not match the intended choice explains the result. xemfg can recommend a route without proving it works in the game.

Then check the output path. XeMFG Helper requires `[FrameGen] FGOutput` set to `XeFG`. `xemfg diagnose ff16` reports a different value as drifted, and `xemfg repair ff16` restores xemfg's keys.

Open OptiScaler's in-game menu and check that:

- the selected frame-generation input matches the intended input;
- the output is XeFG, with generated frames active;
- the HUD renders correctly and does not ghost.

Frame generation from upscaler inputs can ghost the HUD because there is no HUD-less image. That is a known trade-off of the route, not necessarily a broken install.

For DLSSG, an explicit switch does not guarantee spoof keys. xemfg proposes them only for a verified pairing on a known AMD or NVIDIA physical GPU. If the game still does not generate frames, return to `xemfg fg-input list` and read the pairing and vendor notes. [Configuration](configuration.md) gives the exact conditions.

If an FSR4 DLL looks wrong, or the game reports an unsupported GPU path or shows a black picture, list the choices and compare the installed one:

```bash
xemfg fsr4 list ff16
```

The listing shows which choices fit the selected profile and which one is installed. [Configuration](configuration.md) explains the fit and fallback rules. `xemfg check` also reports installed FSR4 DLLs that are older than the current choice or intended for another GPU.

## The game crashes or hangs

Run `xemfg diagnose ff16` and read the fault stack and suggested fixes. The suggestions are deliberately ordered, and you should try one per launch:

1. Turn Dynamic MFG off with `[XeFG] DynamicMFG=false`.
2. Remove other DirectX 12 hooks and overlays, including Special K, RTSS, and MangoHud's DirectX 12 layer.
3. Disable ReShade if it is installed.
4. Move `OptiScaler/plugins/MFGUnlocker.asi` to `MFGUnlocker.asi.off` to test OptiScaler alone.

If a crash or black picture started after an FSR4 change, treat the DLL as the suspect. A DLL meant for another GPU can crash the game or render nothing. List the choices and switch to one that fits, or use `nightly` for OptiScaler's own copy. An explicit unavailable `official` or `cyboman` choice fails rather than falling back. A `keep` DLL needs `--replace-kept` before xemfg will replace it. Do not use a GPU profile override as a general crash fix: it changes FSR4 selection only, not the frame-generation input. [Configuration](configuration.md) covers the override warning and the picker.

## Recover in order

These steps restore increasing amounts. Preview each with `--dry-run` before running it, and add `--all` to repair every install.

| Step | Command | What it restores |
| --- | --- | --- |
| Ordinary repair | `xemfg repair ff16` | Managed files, xemfg's INI keys, and launch options from the recorded install. It keeps the current component versions. |
| Reset INI | `xemfg repair ff16 --reset-ini` | Backs up `OptiScaler.ini`, rebuilds it from the paired nightly's template, and writes xemfg's keys again. Other INI edits are replaced by the template. |
| Clean reinstall | `xemfg repair ff16 --clean` | Removes the managed install, then installs again with the recorded options on the current set. Its dry run shows the removal plan only. |

Use ordinary repair for missing files or drifted INI keys. If the issue started with a component update, try the recorded previous version using rollback below. Ordinary repair keeps the recorded versions.

A reset is useful when the INI itself is suspect, because it starts from a known template and keeps a backup. It also resets the scoped spoof ownership records. A clean repair is the largest step, and it stops before removing anything if the recorded frame-generation input is no longer supported. In that case choose a supported input first with `xemfg fg-input set`, then repeat the clean repair.

## Roll back a component or combination

```bash
xemfg rollback ff16
xemfg rollback ff16 --dry-run
```

`rollback` moves components to a previous combination recorded in the game's install history. It is not an uninstall and does not restore the game's pre-xemfg files. Use uninstall for removal.

Roll back one component, a named version, or a recorded set:

```bash
xemfg rollback ff16 --component fsr4
xemfg rollback ff16 --component nightly --to '<version>'
xemfg rollback ff16 --to '<set-id>'
```

With `--component`, `--to` names that component's version. Without `--component`, `--to` names a recorded set. Without either, xemfg selects the previous recorded combination.

No-history errors are expected when the game has only one recorded install. `no previous combination recorded` means there is no earlier combination. `no earlier nightly version in this game's history`, or the equivalent message for another component, means that component has no earlier recorded version. A named set must exist in the manifest and must have been installed in this game. When there is no history to use, choose another FSR4 DLL with `xemfg fsr4 set` or restore the recorded install with `xemfg repair`. [Usage](usage.md) covers the update and pin commands that create history.

## Remove xemfg from a game

```bash
xemfg uninstall ff16 --dry-run
xemfg uninstall ff16
```

Uninstall removes what xemfg manages and reverses its launch changes:

- files xemfg added are deleted;
- files xemfg replaced are restored from the backups it made, when those backups are available;
- an `OptiScaler.ini` xemfg created is deleted. In an existing INI, recorded previous values are restored and scoped spoof changes are undone where the helper still owns them.
- the game's `.xemfg` state, backups, and journals are removed;
- the Wine DLL override and environment changes xemfg added are removed, while overrides that existed before xemfg are left alone;
- the registry entry is marked removed.

Close Steam before uninstalling so xemfg can write the launch-option changes. At this revision, uninstall can display a queue message while Steam is running, but its final cleanup clears that game's queued entry. If you already uninstalled with Steam open, use the replacement text from the uninstall plan to update the game's launch options manually. Remove any loader override you added yourself to a custom launcher or launch script.

The limits follow the recorded ownership. A managed file that another mod or a game update changed since installation is left as it is. If a backup is missing, the current file is left in place and the plan warns about it. An override that already existed before xemfg is preserved. If another mod now owns the proxy file, xemfg leaves that override because the other mod needs it. Uninstall touches only xemfg-managed files and launch changes, so it cannot undo changes made by other tools. [How it works](how-it-works.md) explains the ownership records and conflict checks.

`xemfg list --all` shows removed entries. `xemfg prune` can drop an entry after its folder is gone. If OptiScaler was installed without xemfg, `xemfg status` reports it as unmanaged and `xemfg adopt` can take it over.

## Related guides

- [Installation](installation.md)
- [Usage](usage.md)
- [Configuration](configuration.md)
- [Compatibility](compatibility.md)
- [How it works](how-it-works.md)
