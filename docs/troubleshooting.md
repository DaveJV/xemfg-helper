# Troubleshooting

[Back to README](../README.md)

Start with the read-only checks, then change one thing at a time. Installation steps are in [Installation](installation.md), command reference in [Usage](usage.md), and GPU or pairing conditions in [Configuration](configuration.md).

## Start with doctor

```sh
xemfg doctor
xemfg status ff16
```

`doctor` checks every registered install and prints findings with a suggested fix where it has one. It also reports queued Steam launch options. It changes nothing.

`status` adds detail for one game: detected executable, runner, compatibility tier, live launch options, per-file hash results and health. Share that output if you need to ask for help.

For a game that starts but misbehaves, read its logs and crash dumps:

```sh
xemfg diagnose ff16
```

`diagnose` maps what it finds to fixes. Common findings point to a missing DLL override, a missing or disabled MFG Unlocker plugin, a mismatched component set, or another proxy or overlay loading first.

## Game is missing from the Library

Check the custom roots and rescan:

```sh
xemfg config list-roots
xemfg scan
```

If the game lives outside Steam and Faugus, add its folder or library root:

```sh
xemfg config add-root ~/Games
```

For an unusual layout, pass the executable path directly:

```sh
xemfg install "/path/to/game.exe"
```

If an installed game moved, `xemfg prune` looks for it, offers to re-point the registry entry, and only then offers to drop entries whose folders are gone. Preview with `--dry-run`.

## Game launches but OptiScaler does not load

Show the launch options xemfg expects for the game:

```sh
xemfg launch-opts ff16
```

The output shows the Faugus lines and the Steam `%command%` form. `xemfg status ff16` shows the current launcher text for the game, and `xemfg doctor` compares it with the managed override. A missing override is reported as drifted.

If Steam was running during install, the change was queued. Close Steam first, then apply it:

```sh
xemfg launch-opts --apply-queued
```

Steam rewrites its user configuration on exit, so applying the queue while Steam is open is not safe. If the queue is empty, set the printed launch option in the game's Steam properties.

Restore recorded launch options and managed files with repair:

```sh
xemfg repair ff16 --dry-run
xemfg repair ff16
```

Use `--all` for every install. `repair` restores the recorded set, xemfg's ini keys and its launch changes.

If another mod took over the proxy name, move OptiScaler to a free name:

```sh
xemfg repair ff16 --proxy winmm.dll
```

Also check that the game has a Proton compatibility tool selected in Steam, and that no other D3D12 overlay or hook loads first. A game found only in a custom folder may have no entry for xemfg to edit; apply the printed launch option in your launcher or script.

## No frame generation in game

Confirm what OptiScaler is actually using:

```sh
xemfg fg-input list ff16
```

The listing shows the live input, the recorded choice, the recommendation, DLSSG support and whether the installed pairing is verified. A live value that does not match your intended choice explains the result.

Then check the output path. XeMFG needs `[FrameGen] FGOutput` set to XeFG. `xemfg diagnose ff16` reports a different value as drifted, and `xemfg repair ff16` restores xemfg's keys.

Open OptiScaler's in-game menu and check that:

- the selected frame-generation input matches the intended input;
- the output is XeFG, with generated frames active;
- the HUD renders correctly and does not ghost.

Frame generation from upscaler inputs can ghost the HUD because there is no HUD-less image. That is a known trade-off, not necessarily a broken install.

For DLSSG, remember that an explicit switch does not assure spoof keys. Spoof keys are proposed only for a verified pairing on a known AMD or NVIDIA physical GPU. If the game still does not generate frames, return to `xemfg fg-input list` and check the pairing and vendor notes. [Configuration](configuration.md) explains the conditions.

If an FSR4 DLL looks wrong or the game reports an unsupported GPU path, list the choices and compare the installed one:

```sh
xemfg fsr4 list ff16
```

## Game crashes or hangs

Run `xemfg diagnose ff16` and read the fault stack and suggested fixes. The generated suggestions are deliberately ordered: change one thing per launch so the result is meaningful. They can include disabling Dynamic MFG, removing another D3D12 hook or overlay, disabling ReShade, or moving the MFG Unlocker plugin out to test OptiScaler alone.

After a failed change or a bad update, restore the recorded install:

```sh
xemfg repair ff16
```

If the ini itself is suspect, rebuild it from the paired nightly while keeping a backup:

```sh
xemfg repair ff16 --reset-ini
```

If repair is not enough, do a full rollback to the originals and a fresh install with the recorded options:

```sh
xemfg repair ff16 --clean
```

## Roll back a change

```sh
xemfg rollback ff16
xemfg rollback ff16 --dry-run
```

`rollback` moves components back to a previous combination recorded in the game's install history. It is not an uninstall and does not promise the game's pre-xemfg files. Use [uninstall](#remove-xemfg-from-a-game) for removal.

Roll back one component, or name a recorded version or set:

```sh
xemfg rollback ff16 --component fsr4
xemfg rollback ff16 --component nightly --to '<version>'
xemfg rollback ff16 --to '<set-id>'
```

With `--component`, `--to` names that component's version. Without `--component`, `--to` names a recorded set. Without a recorded earlier version or combination, rollback fails with a message such as no previous combination recorded or no earlier version in this game's history. That usually means the game has only one recorded install. In that case use `xemfg fsr4 set` to choose another DLL, or `xemfg repair` to restore the recorded set.

## Remove xemfg from a game

```sh
xemfg uninstall ff16 --dry-run
xemfg uninstall ff16
```

`uninstall` removes what xemfg manages and reverses its launch changes:

- files xemfg added are deleted;
- files xemfg replaced are restored from the backups it made, when those backups are available;
- an `OptiScaler.ini` xemfg created is deleted, otherwise only the keys xemfg changed are restored;
- the game's `.xemfg` state, backups and journals are removed;
- the Wine DLL override and environment changes xemfg added are removed, while overrides that existed before xemfg are left alone;
- the registry entry is marked removed.

Close Steam before uninstalling if you want its launch options changed immediately. If Steam is running, xemfg queues the change and tells you to run `xemfg launch-opts --apply-queued` after closing it.

Caveats:

- A managed file that another mod or a game update changed since installation is left as it is.
- If a backup is missing, the current file is left in place and the plan warns about it. Restore the original from your own copy if needed.
- An override that already existed before xemfg is preserved.
- If another mod now owns the proxy file, xemfg leaves that override because the other mod needs it.
- Uninstall touches only xemfg-managed files and launch changes. It cannot undo changes made by other tools.

`xemfg list --all` shows removed entries. `xemfg prune` can drop an entry after its folder is gone.

## Related guides

- [Installation](installation.md)
- [Usage](usage.md)
- [Configuration](configuration.md)
- [Compatibility](compatibility.md)
- [Internals](how-it-works.md)
