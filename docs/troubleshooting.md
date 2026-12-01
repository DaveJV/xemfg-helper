# Diagnose and recover a setup

[Back to README](../README.md)

When a game misbehaves, collect evidence before changing files. Status, Diagnose, and Doctor are read-only, and the recovery steps are ordered from the least invasive change to the most. Change one thing per launch so the result tells you something. These changes are for offline play; do not use them with online anti-cheat. [Usage](usage.md) covers routine management, [How it works](how-it-works.md) explains the ownership and backup rules behind repair and removal, and the [advanced CLI guide](cli.md) covers commands that have no interface control.

## Gather evidence first

Use the Installed tab:

- **Status** opens the recorded set, the managed file count, the options, and every finding with a suggested fix where there is one.
- **Diagnose** checks the launch environment and INI. When an `RTXMFG-*.log` exists, it reads the latest one and checks `OptiScaler.log` for errors. It reports recorded builds, plugin API acceptance, session end, any logged fault stack, and the filenames of recent crash dumps. It maps findings to fixes.
- The details pane for the highlighted install shows health, set, FSR4 DLL, proxy, launcher, and the issues with their fixes.

Use **Cleanup** > **Doctor** for all active installs. It lists each install's health and findings and reports any legacy queued Steam launch changes kept for recovery.

Doctor and Status can print a suggested fix as command text. For an ordinary repair, use **Installed** > **Repair**. The matching command forms, including the AppImage invocation, are in the [advanced CLI guide](cli.md).

Diagnosis needs a log from a real run. If there is no `RTXMFG` log after a launch, first check the launch option and `[Plugins] LoadAsiPlugins=true`.

Include the Status and Diagnose output when you ask for help. The advanced CLI adds the hash-match count and individual results for key or mismatched files.

## A game is missing from the library

Start with the registered custom directories. Open **Library** > **Custom Directories** and check the list. Add the game folder or a library root, then return to the Library. The root must be a directory the helper can open. Adding or removing a root rescans the Library.

A scan checks several levels below a root for installs and then searches each install for its executable. A missing or inaccessible root is reported and stays registered until you remove it. Removing a root stops future scans but keeps the game's files and its install record. Steam and Faugus entries take precedence over a custom result for the same game.

Press `r` in the Library to rescan. A rescan does not change game files or launcher entries, but it updates the library snapshot so later scans can report new and missing games. New games are marked NEW, and discovery errors appear in the log. The Library details shows the tier and its reasons; the advanced scan table has the fuller notes column.

If a game appears without an executable, an install offers a picker when discovery found candidate executables. The interface has no field for a direct executable path. For a layout outside those candidates, use the advanced CLI path form; it is the direct way to settle an unusual layout.

If an installed game has moved, open **Cleanup** > **Prune**. It looks for the game, lists moved games as re-point entries and missing folders as drop entries, and asks once before changing the registry. Re-pointing can also update the game key in its `.xemfg/state.json`. The [advanced CLI guide](cli.md) has a preview-only form.

## The game starts but OptiScaler does not load

Start with **Installed** > **Diagnose**. It checks the launch environment and reports a missing `WINEDLLOVERRIDES` entry, a forbidden `PROTON_USE_OPTISCALER`, no Proton compatibility tool in Steam, or a plugin that did not register.

If Steam or Faugus Launcher is running when launch options must change, the preview names it and asks separately before closing it. The helper closes it gracefully, writes the change, and reopens it once. No game is started. If a game is running, close it first and retry. If a launcher keeps a verification prompt open, the helper stops after a bounded wait and asks you to check it and retry. A Flatpak launcher without a verified graceful close is left running; exit it yourself and retry.

If a legacy entry from 0.3.0 or 0.3.1 remains, normal repair reconstructs it. To clear one directly, close Steam and use `xemfg launch-opts --apply-queued` from the [advanced CLI guide](cli.md#legacy-queued-entries). It asks before writing, rebuilds the change from the installed state, and keeps ambiguous, orphaned, removed, or unreadable entries for review.

If no override is recorded and the launch option is missing, use the replacement line from the install plan if available. Otherwise, look up the required override with `xemfg launch-opts` (see the [advanced CLI guide](cli.md#launch-options-and-the-steam-queue)) and merge it into your existing launch options. For a custom script, use the environment assignments with your usual game command.

Choose **Installed** > **Repair** to restore managed files, xemfg's INI keys, and recorded launch options. Review the plan. If another mod took over the proxy name, ordinary repair cannot rename it; explicit proxy repair is in the advanced guide. A changed proxy also needs the launch option updated, which repair handles.

Also check that the game has a Proton compatibility tool selected in Steam, and that no other DirectX 12 overlay or hook loads first. A game found only in a custom folder may have no launcher entry for xemfg to edit, so apply the printed line in your launcher or script. [Installation](installation.md) covers the launcher side of first-time setup.

If Steam or Faugus Launcher is already running when a launch option must change, the preview names it and asks before closing it. The helper closes it gracefully and reopens it once. If a game is running, close it first and retry.

## No frame generation in game

Start with **Diagnose** and **Status**. Diagnose reports a missing `[FrameGen] FGOutput = XeFG` as drift, a missing plugin load, and other launch or INI faults. **Repair** restores xemfg's keys.

Choose **FG input** to inspect and change the route. The picker marks the current and recommended choices and labels a manual DLSSG route. The full read-only report, with the live value, recorded value, source, recommendation, DLSSG support, and whether the pairing is verified, is in the advanced CLI.

Then check the output path in OptiScaler's in-game menu:

- the selected frame-generation input matches the intended input;
- the output is XeFG, with generated frames active;
- the HUD renders correctly and does not ghost.

Frame generation from an upscaler input can ghost the HUD because there is no HUD-less image. That is a known trade-off of the route, not necessarily a broken install.

For DLSSG, an explicit switch does not guarantee spoof keys. XeMFG Helper proposes them only for a verified pairing, DirectX 12 or Vulkan evidence, and a resolved AMD or NVIDIA physical GPU. The FSR4 profile override does not change the vendor decision. If the game still does not generate frames, re-read the input report; the advanced CLI has the full listing. [Configuration](configuration.md) gives the exact conditions.

If an FSR4 DLL looks wrong, or the game reports an unsupported GPU path or shows a black picture, open **Installed** > **FSR4 DLL** on an AMD render GPU and compare the installed choice with the picker's trade-offs. The action is hidden on NVIDIA, Intel, unresolved or stale adapters, and AMD profiles without compatible choices; the advanced CLI still lists and sets FSR4 choices there. A DLL meant for another GPU can crash the game or render nothing. The [advanced CLI guide](cli.md) covers the read-only FSR4 comparison, including choices that do not fit. The **Updates** tab also compares installed FSR4 versions with upstream. [Configuration](configuration.md) explains the fit and fallback rules.

## The game crashes or hangs

Run **Diagnose** and read the fault stack and suggested fixes. The suggestions are deliberately ordered, and you should try one per launch:

1. Turn Dynamic MFG off with `[XeFG] DynamicMFG=false`.
2. Remove other DirectX 12 hooks and overlays, including Special K, RTSS, and MangoHud's DirectX 12 layer.
3. Disable ReShade if it is installed.
4. Move `OptiScaler/plugins/MFGUnlocker.asi` to `MFGUnlocker.asi.off` to test OptiScaler alone.

If a crash or black picture started after an FSR4 change, treat the DLL as the suspect. Switch to a choice that fits, or use `nightly` for OptiScaler's own copy. An explicit unavailable `official` or `cyboman` choice fails rather than falling back. A `keep` DLL needs the advanced replace-kept option before xemfg will replace it, and the existing file is backed up first. Do not use a GPU profile override as a general crash fix: it changes FSR4 selection only, not the frame-generation input. The interface has no override control; [Configuration](configuration.md) and the advanced guide cover it.

If the problem started after a component update, roll back to the recorded combination instead of resetting files. The rollback section below covers it.

## Recover in order

These steps restore increasing amounts. Ordinary repair is in the interface; reset INI and clean repair are advanced.

| Step | Where | What it restores |
| --- | --- | --- |
| Ordinary repair | **Installed** > **Repair** | Managed files, xemfg's INI keys, and launch options from the recorded install. It keeps the current component versions. |
| Reset INI | Advanced CLI | Backs up `OptiScaler.ini`, rebuilds it from the paired nightly's template, and writes xemfg's keys again. Other INI edits are replaced by the template. |
| Clean reinstall | Advanced CLI | Removes the managed install, then installs again with the recorded options using the latest versions in the local manifest. Its dry run shows the removal plan, plus the net launch-option change when one is needed. |

Preview each repair before applying it. The TUI plan is the preview; the advanced commands have a dry-run form.

Use ordinary repair for missing files or drifted INI keys. If the issue started with a component update, try rollback instead. Ordinary repair keeps the recorded versions.

A reset starts from a known template, keeps a backup, and resets the scoped spoof ownership records. Both reset and clean repair require a supported frame-generation input. If the live INI value is unsupported, choose a supported input first with **Installed** > **FG input**, then retry. Clean repair checks the input before removing the install.

## Roll back a component or combination

Rollback is CLI-only; the [advanced CLI guide](cli.md) has the syntax. Rollback moves components to a previous combination recorded in the game's install history. It is not an uninstall and does not restore the game's pre-xemfg files. Use **Uninstall** for removal.

Roll back one component, a named version, or a recorded set:

- with a component, the target names that component's version;
- without a component, the target names a recorded set;
- with neither, xemfg selects the previous recorded combination.

No-history errors are expected when the game has only one recorded install. `no previous combination recorded` means there is no earlier combination. `no earlier nightly version in this game's history`, or the equivalent message for another component, means that component has no earlier recorded version. A named set must exist in the manifest and must have been installed in this game. When there is no history to use, choose another FSR4 DLL with **Installed** > **FSR4 DLL** or restore the recorded install with **Repair**.

Updates create the history that rollback uses. Pinning is metadata only and does not create a rollback target.

## Remove xemfg from a game

Choose **Installed** > **Uninstall**, review the plan, and confirm. Uninstall removes what xemfg manages and reverses its launch changes:

- files xemfg added are deleted;
- files xemfg replaced are restored from the backups it made, when those backups are available;
- an `OptiScaler.ini` recorded as created by xemfg is deleted. In an existing INI, recorded previous values are restored and scoped spoof changes are undone where the helper still owns them. Ordinary keys that had no previous value can remain;
- the game's `.xemfg` state, backups, and journals are removed;
- the Wine DLL override and environment changes xemfg added are removed, while overrides that existed before xemfg are left alone;
- the registry entry is marked removed.

Uninstall asks before closing Steam or Faugus Launcher and reopens it once afterwards. If the game has no managed launch change, a legacy queued entry is kept for review instead of being dropped. Remove any loader override you added yourself to a custom launcher or launch script.

The limits follow the recorded ownership. A managed file that another mod or a game update changed since installation is left as it is. If a backup is missing, the current file is left in place and the plan warns about it. An override that already existed before xemfg is preserved. If another mod now owns the proxy file, xemfg leaves that override because the other mod needs it. Uninstall touches only xemfg-managed files and launch changes, so it cannot undo changes made by other tools. [How it works](how-it-works.md) explains the ownership records and conflict checks.

The Installed tab does not show removed entries. The advanced CLI can list them. **Cleanup** > **Prune** can drop an entry after its folder is gone. The Library marks an OptiScaler setup that xemfg did not install as `OptiScaler (not xemfg)`; adopting it is an advanced CLI action.

## Related guides

- [Usage](usage.md)
- [Installation](installation.md)
- [Advanced CLI guide](cli.md)
- [Configuration](configuration.md)
- [Compatibility](compatibility.md)
- [How it works](how-it-works.md)
