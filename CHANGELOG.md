# Changelog

## 0.4.0-beta.9 - unreleased

- New Games, Updates, Maintenance and Settings layout (approved v2 design). One lifecycle state per game (Ready, Action Needed, Conflict Detected, Unsupported, Existing Setup Detected, Installed with Update Available or Repair Needed, Read Only) computed once from the scan evidence, with one primary action and the reason for every disabled action.
- Actions use plain verbs: Set Up XeMFG, Preview Changes, Save Changes, Discard Changes, Manage Setup, Update, Repair, Remove XeMFG. Every write still shows its exact plan first; Cancel is the default.
- Added Repair, Status Report, Diagnostics, Doctor, Select Several Games, and read-only Prune and Clean-Up previews. Switching the frame generation input or FSR4 DLL runs the same previewed Save Changes plan.
- Update availability moved from Settings to its own page. Update applies every newer component of a game in one plan; single-component updates are command line only.
- Fixed confirmation dialogs opening with their buttons below the screen edge, and focus moving into a setting after an action.

## 0.4.0-beta.8 - unreleased

- Disable the SteamGridDB API key reveal control while the field is empty.

## 0.4.0-beta.7 - unreleased

- Keep keyboard focus on the active Settings control when Refresh or Save defaults becomes temporarily unavailable, and paint a subdued inactive selection after a blank click.
- Keep focus in the Settings updates list when update rows rebuild instead of jumping to navigation.

## 0.4.0-beta.6 - unreleased

- Keep the selected top-navigation tab's fill and underline distinct from keyboard focus.

## 0.4.0-beta.5 - unreleased

- Report a current managed install as installed in the readiness banner and keep failed or stale operations out of its success wording.
- Treat duplicate Streamline copies as detail for a live DLSS input, and keep the warning on the selected route in the CLI and TUI.
- Exclude OpenFG-conflicted games from health results and component update offers.
- Check component updates on launch without blocking the serial worker, and badge the Settings tab when one is available.

## 0.4.0-beta.4 - unreleased

- Label the automatic VRR choice Auto in settings.
- Do not treat OpenNR and OptiScaler helper executables as games during discovery.
- Show an OpenFG setup for an already managed game, keep Restore available, and stop offering it component updates while OpenFG is present.

## 0.4.0-beta.3 - unreleased

- Add live upstream component discovery to the Updates page: Refresh compares each managed game's installed and available releases, and offers explicit per-component updates that preserve its recorded settings.
- Name MFG Unlocker as a XeMFG component, separate from the XeMFG Helper application version; v1.7.3 is the MFG Unlocker release, not an app version.
- Detect OpenFG.asi in the official plugins folder beside the game executable and in a custom `[Plugins] Path`, so install, adoption and automatic import refuse it and late arrival is caught before any write.
- Keep static loader-import evidence out of installation eligibility and user-facing warnings; a loader the executable does not import directly remains optional diagnostic detail. Definite conflicts (KnownDLL, bitness, payload, OpenFG or ownership) still refuse.

## 0.4.0-beta.2 - unreleased

- Warn during the scan when the game's .exe does not reference the chosen loader, and still install it; a definite conflict (KnownDLL, bitness, payload or ownership) still refuses.
- Detect an existing OpenFG setup and refuse to replace, adopt or auto-import it (restore stays available); an OpenFG conflict is distinct from missing static loader evidence.

## 0.4.0-beta.1 - unreleased

- Show when a game may not load the chosen loader file during the scan, and refuse it before downloading anything.
- Disable Apply configuration while the last scan reports a setup blocker, explain why, and recheck after settings changes.
- Keep the exact reason for a refused or failed change in Details, and report it in a dialog.
- Write a rotating diagnostic log with credentials and the account folder name removed.
- Add `--version` to the command line tool.
- Fix the pre-release Windows installer build and order pre-releases correctly when refusing downgrades.
- Fix extraction error reports, console window flashes and misleading update and FSR4 status.

## 0.3.2 - 2026-11-30

- Automatically close and reopen Steam or Faugus Launcher with confirmation when launch options need to change.
- Improve launcher configuration safety, batch installs and updates, and repair and uninstall rollback.
- Exclude FFmpeg and FFprobe from automatic game discovery.

## 0.3.1 - 2026-11-30

- Show FSR4 DLL selection only for compatible AMD render GPUs, including hybrid systems.
- Fix FSR4 selector availability and error handling for installed games.
- Simplify installation instructions and reorganize the guides around the TUI.

## 0.3.0 - 2026-11-30

- Add recursive custom game directory discovery.
- Improve GPU-aware frame generation recommendations and allow switching inputs after installation.
- Preserve Dynamic MFG settings and FSR upscaler selection during repair.
- Improve the TUI layout, game details and status reports.
- Improve Faugus launch option handling.
- Add an x86_64 AppImage release with checksums and update Arch packaging.
