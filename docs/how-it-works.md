# How it works

[Back to README](../README.md)

xemfg finds a game, checks it without running it, chooses a component set, verifies the downloads,
then plans every file, INI and launcher change before applying it. It does not launch games. For
the commands themselves, see [Quick start](../README.md#quick-start) and
[Command line](usage.md).

## Discovery and executable selection

xemfg merges three sources:

1. Steam libraries and their app manifests.
2. Faugus Launcher entries, including games found inside its prefixes.
3. Custom directories registered with `xemfg config add-root`.

Steam and Faugus entries take precedence over custom results for the same game, and both launcher
entries are kept when they point at a shared install. An unregistered custom result is dropped
when a launcher already covers its directory or executable. Missing or inaccessible custom
directories are reported and stay registered until you remove them.

A custom root scan checks the registered folder and up to five levels below it for installs. Each
install then gets its own executable search of up to six levels. The search recognises layouts
such as `bin/x64`, Unreal's `Binaries/Win64` and Unity's `UnityPlayer.dll`, and skips redist,
engine, tool and backup folders. See [Custom directories](usage.md#custom-directories) for the
user-facing behaviour.

Executable ranking prefers an Unreal `*-Shipping.exe` outside the `Engine` folder, then a Unity
executable next to `UnityPlayer.dll`, then the largest remaining executable. If similarly sized
executables in different folders make the choice a tie, xemfg leaves candidates unresolved and
asks for the full executable path. A launcher entry that points at a launcher or a small stub is
resolved to the real game executable where the layout allows it.

## Static evidence, not runtime proof

Compatibility is static. xemfg reads the executable's imports and strings, the DLL names in the
game folder, PE versions, proxy contents and anti-cheat names. It does not prove that a chosen
input works in the game. The evidence scan is bounded to a maximum depth and file count, and the
hard gates are described in [Compatibility](compatibility.md).

DLSSG admission is also static. A route can pass every file and API check and still need a runtime
test. After you run the game, `xemfg diagnose` reads the latest `RTXMFG-*.log` in the game folder
and reports what actually loaded: the OptiScaler route and version, the MFG Unlocker build,
whether the plugin API was accepted, launch-option faults and any recorded crash stack. Those log
facts are observed runtime evidence; they are separate from the static report.

## Component selection

The manifest records complete sets: MFG Unlocker, the dashdogy OptiScaler DLL it pairs with, the
OptiScaler nightly, and the cyboman release. A refresh reads MFG Unlocker's own pairing document,
so the three main components follow the pairing upstream documents. FSR4 choices come from AMD's
signed FSR SDK DLLs, the nightly's bundled DLL or the cyboman family for the selected GPU.

A fresh install takes the newest known set. Update moves components to the newest versions while
pinned ones stay. Rollback uses the game's recorded history to restore a previous version or
combination, not the original game files. A mix that upstream does not document is flagged as an
unverified combination before it is installed.

## Downloads and SHA-256 provenance

Downloads are cached under `~/.cache/xemfg/`, by component, tag and hash prefix. A file is used
only after its hash matches. A mismatch deletes the download and stops the operation, and an
archive containing a symlink is refused.

| Component | Where the digest comes from |
| --- | --- |
| MFG Unlocker | The release's `SHA256SUMS.txt`, including the `MFGUnlocker.dll` inside the zip. |
| cyboman | The release's `SHA256SUMS`, with archive hashes and per-variant DLL hashes. |
| dashdogy OptiScaler.dll | The published GitHub asset digest when there is one. |
| OptiScaler nightly | The published GitHub asset digest when there is one. |
| Official AMD FSR4 DLLs | Downloaded from the FidelityFX SDK tag, checked against the git blob hash GitHub lists, then recorded by SHA-256. |

The dashdogy DLL and the nightly are the first-download trust cases. When a release publishes no
digest, xemfg downloads the asset and hashes it once, records that hash in the manifest, and
requires later downloads to match it. The manifest shipped with xemfg is also the trust anchor for
DLSSG pairing checks, where component identities and every digest, including `MFGUnlocker.dll`,
must match.

Files already verified in an older xemfg or xemfg-linux.sh cache, or kept in the FSR4 DLL store,
are reused only when their hash matches. This lets rollback and a repeated install work without a
new download.

## Placement and proxy conflicts

Files go next to the game executable:

```text
<game exe folder>/
  dxgi.dll                                  loader, or another proxy name
  OptiScaler.ini
  OptiScaler/
    ...                                     files from the paired nightly
    plugins/MFGUnlocker.asi
    amd_fidelityfx_upscaler_dx12.dll        FSR4 slot, or the Vulkan slot
```

For a cyboman DLL, the stock AMD file is also placed beside it as
`amd_fidelityfx_upscaler_dx12.dll.orig`, as cyboman's README describes. The INI is created from the
paired nightly's template when it is missing or reset, and edited in place otherwise.

OptiScaler is loaded under one of the names its setup scripts use: `dxgi.dll` by default, then
`winmm.dll`, `version.dll`, `dbghelp.dll`, `d3d12.dll`, `wininet.dll` or `winhttp.dll`. xemfg
identifies the current holder by content, not by filename alone. If another mod such as ReShade,
Special K, an ASI loader or DXVK holds the name, xemfg never overwrites it. A new install asks for
a free name, or takes the first free one in a non-interactive run; an existing install needs
`xemfg repair <game> --proxy <name>`. Finding a second OptiScaler under another name is also a
conflict, so only one copy remains active.

The launch option is a `WINEDLLOVERRIDES` entry for that loader name, for example
`WINEDLLOVERRIDES="dxgi=n,b" %command%` on Steam. xemfg keeps the other launch entries, removes
`PROTON_USE_OPTISCALER` because it would replace xemfg's files with Proton's built-in OptiScaler,
and writes the result to Steam or Faugus. A game with no launcher entry gets the line printed so
you can add it yourself.

## Launcher writes and queueing

For Faugus, xemfg writes the entry's launch arguments and backs up `games.json`. If Faugus is
running, it warns that the launcher may overwrite the file and should be closed before launching
the game.

For Steam, xemfg writes `localconfig.vdf` with a backup. Steam rewrites that file when it exits,
so if Steam is running the change is queued in xemfg's registry instead. `xemfg doctor` shows the
queue, and after closing Steam you apply it with:

```bash
xemfg launch-opts --apply-queued
```

Uninstall queues a Steam launch-option change the same way. `xemfg launch-opts <game>` prints the
Faugus form and the Steam `%command%` form without writing anything.

## State, ownership and backups

Each game gets `.xemfg/state.json` next to its executable. It records the selected set, options,
component versions, the GPU the FSR4 choice was made for, launch state and history. Every managed
file is recorded as `added`, `replaced` or `kept`, with the installed SHA-256, the component and,
for a replacement, the backup path. The first schema 2 write also keeps the old file as
`state.v1.json`.

Replaced files are copied to `.xemfg/backups/<timestamp>/` before the new file is written. The INI
and launcher files get their own backups. The global registry at
`~/.local/share/xemfg/registry.json` by default tracks installed games, previous sets and the
Steam queue.

This recorded ownership is what repair and removal use:

- `xemfg repair` restores managed files, xemfg-owned INI keys and launch options to the recorded
  set. `--reset-ini` backs up the INI and starts again from the paired nightly. `--clean` performs
  a full removal, then a fresh install with the recorded options.
- `xemfg rollback` restores a previous component version or combination from the game's history.
  It cannot restore a combination that was never recorded.
- `xemfg uninstall` removes files xemfg added, restores files it replaced from their backups,
  leaves `kept` files alone, restores its INI keys or removes an INI it created, removes its launch
  option, and deletes `.xemfg`.
- A file changed by another mod or a game update is detected by hash and left in place with a
  warning. A missing backup leaves the current file rather than guessing.
- `xemfg gc` removes cache sets, downloads and backups that no install, history entry, pin or
  current set needs.

See [Configuration](configuration.md) for GPU, FSR4 and frame-generation settings, and
[Compatibility](compatibility.md) for the tiers and DLSSG rules.
