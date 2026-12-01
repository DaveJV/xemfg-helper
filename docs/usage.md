# Manage your games

[Back to README](../README.md)

Started from a terminal, the AppImage opens XeMFG Helper's terminal interface. Use the Library, Installed, Updates, and Cleanup tabs to find games, plan changes, and maintain installs. The [advanced CLI guide](cli.md) covers options that have no tab or button, including targeted updates, pins, rollback, and repair variants. [Installation](installation.md) covers the first setup, [Compatibility](compatibility.md) owns the game and GPU rules, and [Configuration](configuration.md) owns GPU, FSR4, and OptiScaler settings.

## Use the four tabs

| Tab | Controls | What it is for |
| --- | --- | --- |
| Library | Filter, **Custom Directories**, **Install selected**, **Select all Native FG**, **Dry run** | Find games, register folders, and preview or install |
| Installed | **Repair**, **Diagnose**, **Status**, **FG input**, **FSR4 DLL** (AMD render GPU only), **Uninstall** | Inspect and maintain one managed game |
| Updates | **Check again**, **Update all** | Compare components with upstream and update unpinned components |
| Cleanup | **Doctor**, **Prune**, **GC** | Read health, clean the registry, and reclaim cache space |

In the Library, `Space` selects the highlighted game, `i` runs the same action as **Install selected**, `h` hides incompatible rows, `r` rescans, and `q` quits. The details pane follows the highlighted row. Install and maintenance plans open for review before you apply them. **Status**, **Diagnose**, and **Doctor** report what they find.

## Library: find games and install

### Choose a game

The Library merges games from Steam, Faugus Launcher, and registered custom directories. Type in the filter box to match a name, tier, source, or install status. Each row shows its source, tier or incompatibility reason, detected frame-generation input, and install status. A game added since the previous scan is marked NEW.

Highlight a row to read its details: the tier and its first reason, the detected input, install state, FSR4 DLL, launcher, and any warnings or flags. If there is no launcher entry to edit, the details say to set the launch option yourself.

`Space` marks **Native FG** and **Upscaler only** rows. Attempts to mark other tiers are reported in the log. `h` hides those other tiers except rows already marked as having an install. `r` rescans the Library. `q` quits.

**Install selected** and **Dry run** use the highlighted game when no row is selected. The advanced CLI also accepts a fuzzy title or short name, a Steam appid, or an executable path when a command needs a game. Those selector forms are in the [advanced CLI guide](cli.md).

### Add and manage custom directories

Open **Custom Directories**. Enter a folder that contains one game or a library of games, then choose **Add**. Highlight a registered folder and choose **Remove selected** to stop scanning it. **Close** returns to the Library. The Library rescans after either change.

A root must be a directory the helper can open. Removing a root stops future scans but keeps the game's files and its install record. A game still covered by another custom root, Steam, or Faugus stays in the Library. Steam and Faugus results take precedence over a custom result for the same game. A missing or inaccessible root is skipped during a scan and stays registered until you remove it.

Custom roots are stored with the machine settings. Managing them from a script is an advanced task; see the [advanced CLI guide](cli.md) and [Configuration](configuration.md).

### Preview and install one game

Select one game and choose **Install selected**, or press `i`. In a single install, the helper offers an executable picker when discovery finds tied candidates. It then offers the frame-generation input when the evidence calls for a choice, followed by the FSR4 DLL picker when the resolved render GPU is AMD and choices fit. NVIDIA, Intel, unknown, stale, and unresolved selections skip that picker and use the automatic DLL default or fallback. For a fresh install with a taken proxy name, it asks for a free one when available. The input picker marks the current and recommended choices and labels a manual route with a short reason. The FSR4 picker marks the default and installed choices. Cancelling the input, GPU, or FSR4 picker stops the install.

Missing components may download and verify while the plan is prepared. Review the plan. It lists files to add or replace, the proxy name, INI changes, launch-option changes, backups, and warnings such as a proxy already used by another mod or an unverified component mix. Choose **Install** to apply it or **Cancel** to stop.

**Dry run** skips component downloads and previews the applicable saved choices and defaults without opening the input, FSR4, or proxy pickers. It leaves game and launcher files alone. The helper can still ask which GPU or executable to use and saves a choice made to resolve an executable tie.

For a game found only in a custom directory, the plan may have no launcher entry to write. It prints the launch line to add in your launcher or script. [Installation](installation.md) covers Steam, Faugus Launcher, and manual launchers.

### Install every eligible game

Choose **Select all Native FG** to add eligible Native FG rows, including rows outside the current filter. It skips rows marked as installed by xemfg or as already having OptiScaler. The button also keeps any games you selected by hand. Then choose **Install selected** or **Dry run**.

A multi-game install skips the input and FSR4 pickers. For a new install with a taken proxy name, it uses the first free name when one is available. It shows one combined plan and asks once. It reports each game separately, and a failure in one game does not stop the others. Games that cannot be planned are listed as not installable in the review.

You can also mark multiple games with `Space`, including **Upscaler only** games. The [scripted batch](cli.md#install-every-eligible-game) selects only Native FG games and handles existing OptiScaler setups differently. The anti-cheat override applies only to a single CLI install for offline play. Keep these mods out of games with online anti-cheat.

## Installed: check and maintain

The Installed tab lists registered installs with health, set, FSR4 DLL, proxy, and launcher. Highlight a game to see its health, issues, and fixes in the details pane. The buttons act on the highlighted game. **FSR4 DLL** is hidden unless the selected render GPU is an AMD card with FSR4 DLL choices. If a Steam or Faugus entry is gone, the row can still appear in Installed, but its buttons require the launcher entry. For a moved game, see **Cleanup** > **Prune**.

### Check status and health

**Status** opens a read-only report of the recorded set, the managed file count, the options, and every finding, with a suggested fix where there is one. **Diagnose** checks the launcher settings and INI. When an `RTXMFG-*.log` exists, it also reports available facts about the builds that ran, plugin API acceptance, session end, and log errors or fault stacks. It lists recent crash dump filenames when found.

Use **Cleanup** > **Doctor** to see findings for all active installs and any legacy queued Steam entries. Use **Repair** for the ordinary fix. [Troubleshooting](troubleshooting.md) covers the recovery sequence and the repair variants that are CLI-only.

### Repair an install

Choose **Repair** to restore managed files, xemfg's INI keys, and recorded launch options. Review the plan and confirm. Ordinary repair keeps the current component versions. It is the first repair to try for a missing file, a changed INI key, or launch-option drift. The interface has no reset-INI or clean-repair buttons; [Troubleshooting](troubleshooting.md#recover-in-order) and the [advanced CLI guide](cli.md) cover them.

### Switch the frame-generation input

Choose **FG input** on a managed install. The picker puts the default choice first, marks the current and recommended choices, and labels a manual DLSSG route. It then shows the plan. Confirm to write it.

The switch needs the managed INI, proxy, and MFG Unlocker plugin. It changes `[FrameGen] FGInput`, the scoped spoof keys it owns, and the recorded state. It does not copy files or change launch options. If the proxy is missing or owned by another mod, resolve that conflict first; an explicit proxy repair is in the [advanced CLI guide](cli.md).

Choices are `FSRFG`, `FSRFG30`, `DLSSG`, and `Upscaler`. A DLSSG choice needs local DLSS frame-generation evidence. The switch refuses DLSSG when compatibility is unsupported, anti-cheat is detected, the executable is 32-bit, the API is known and is neither DirectX 12 nor Vulkan, another mod or a second OptiScaler copy owns the proxy, or the managed files are incomplete. Missing API evidence keeps DLSSG manual with a warning instead of refusing it. There is no anti-cheat override for this switch.

Other inputs can be chosen even when the evidence points elsewhere. XeMFG Helper proposes DLSSG spoof keys only for a verified component pairing, DirectX 12 or Vulkan evidence, and a resolved AMD or NVIDIA physical GPU. The FSR4 profile override does not change that vendor decision.

A switch is a static choice. Confirm the active input, XeFG output, generated frames, and HUD in the game; [Troubleshooting](troubleshooting.md) covers that check. The full read-only input report, with the live value, recorded value, source, recommendation, and pairing, is in the [advanced CLI guide](cli.md).

### Change the FSR4 DLL

On an AMD render GPU, choose **FSR4 DLL** on a managed game. The picker lists the choices that fit the current GPU, marks the default and installed choices, and shows each trade-off and warning. Review the plan and confirm. The swap does not reinstall the game.

The action is hidden when the selected render adapter is physically NVIDIA or Intel, is unresolved or stale, or has no compatible FSR4 choices. A GPU profile override does not expose it on a non-AMD card. The advanced CLI still accepts explicit FSR4 choices, including on those machines.

FSR4 is the upscaling DLL, not XeMFG frame generation. An explicit choice that does not fit fails instead of falling back. A DLL recorded as `keep` is protected; the interface cannot replace it, and the advanced CLI is required for that. [Configuration](configuration.md) explains the choices and fallback, and the [advanced CLI guide](cli.md) has the read-only comparison listing.

### Uninstall

Choose **Uninstall** on the highlighted game, review the plan, and confirm. Uninstall removes the files xemfg added, restores files it replaced from its backups when available, removes an `OptiScaler.ini` it created or restores recorded values in an existing one, removes xemfg state and backups, removes the Wine override and environment changes it added, and marks the registry entry removed. If Steam or Faugus Launcher is running, uninstall asks before closing it and reopens it once afterwards. [Troubleshooting](troubleshooting.md#remove-xemfg-from-a-game) covers the ownership limits and legacy queue entries.

## Updates: check and update components

The helper checks for updates at startup. **Check again** repeats the comparison and updates the tab count. The report lists each component's installed and newest version, its status, and any unverified combination. It also notes a newer AMD FSR SDK that the official DLL list does not know yet.

**Update all** refreshes the manifest, falling back to the local copy if the refresh fails. It plans updates for eligible unpinned components and asks once before applying the combined plan, including any warnings about unverified combinations. It rebuilds each plan before writing, and a launcher named by the preview is closed and reopened at most once for the whole batch. If a rebuilt launch change no longer matches the preview, nothing in the batch is written. It skips installs it cannot find in the current Library, which can include a custom game installed by executable path. Add its folder under **Custom Directories** or use the [advanced CLI guide](cli.md) to update that install directly.

The tab has no per-game update, component-only update, pin, unpin, or rollback control. Pinning is metadata only and changes no game file. **Check again** reports a pinned component as pinned instead of suggesting a newer version. The pinnable components are nightly, optiscaler, mfgu, and fsr4. Use the [advanced CLI guide](cli.md) for targeted updates and pins, and [Troubleshooting](troubleshooting.md#roll-back-a-component-or-combination) for rollback. Updates create the install history that rollback uses; pinning does not.

## Cleanup: doctor, prune, GC

**Doctor** lists active installs with their health and findings. It also reports legacy queued Steam launch changes; normal repair reconstructs them, and the [advanced CLI guide](cli.md#legacy-queued-entries) has the direct recovery command. The interface has no apply-queue button.

**Prune** looks for installed games whose folder is gone or has moved. Review the list: moved games are re-pointed, and entries whose folders are gone are dropped. Confirm to apply the plan.

**GC** removes cache sets, stale downloads, and backups that no install, history entry, pin, or current set needs. Review the plan and confirm. It does not remove the FSR4 DLL store.

These actions leave mod files alone. Re-pointing a moved game can also update the game key in its `.xemfg/state.json`.

## Advanced CLI for the rest

Use the [advanced CLI guide](cli.md) for these tasks:

- targeted update of one game or one component, update to a named version, and unattended acceptance of an unverified component mix;
- pin, unpin, and rollback;
- reset INI and clean repair;
- repair with an explicit proxy name;
- install with the anti-cheat override;
- adopt an existing OptiScaler setup;
- recover legacy queued Steam launch options;
- reprint launch options on demand for a custom launcher;
- install by direct executable path;
- read-only frame-generation input and FSR4 reports;
- machine settings, explicit adapter selection, and GPU profile override;
- manifest inspection and scripted, non-interactive operation.

## Related guides

- [Installation](installation.md): install XeMFG Helper and set up your first game.
- [Advanced CLI guide](cli.md): command-line workflows, selectors, scripting, pins, rollback, and repair variants.
- [Compatibility](compatibility.md): game tiers, GPU profiles, anti-cheat, and DLSSG admission.
- [Configuration](configuration.md): GPU selection, FSR4 DLL choices, and OptiScaler settings.
- [Troubleshooting](troubleshooting.md): diagnosis, rollback, and removal.
- [How it works](how-it-works.md): detection, downloads, state, and restoration.
