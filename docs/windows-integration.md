# Windows integration boundary

Windows discovery is read-only. `Context.library()` passes its host to
`discovery.library.discover_all`; the Linux branch retains its original Steam,
Faugus, prefix and custom-root behavior. Windows uses `locate_steam(extra=...)`
and `steam.discover(native=True)`, then `discover_nonsteam(roots=Config.roots)`.
Steam is optional. Native Steam games have no Proton runner, prefix or launch
options. Non-Steam source values extend `Source` without changing GameState's
schema. Candidate keys are retained; Windows path identity folds case and
separators. Steam installation records win over duplicate non-Steam installs.
Non-Steam providers retain their own key/executable deduplication policy.

Executable selections use `Config.exe_overrides` and the existing Context picker;
there is no second root or choice store. Library errors include provider errors,
registry/manifest caps and root traversal bounds. Bounded executable scans retain
truncation warnings in `exe_reason`. Discovery is not compatibility approval.

`WindowsHost` reads launcher locations, process snapshots and proxy-load evidence.
Incomplete or ambiguous game process evidence raises `HostUnsupported`; it cannot
be converted to a safe-to-write answer. Native GPU detection is wired through the host, including incomplete diagnostics; driver FSR inspection remains unavailable.
`writes_launch_options` is false. `write_preflight` always returns disabled blocks,
even for an empty target list. `NATIVE_WINDOWS_GAME_WRITES` remains false. State
serialization, registry publication and INI-only FG changes retain the independent
native-platform interlock. Safety modules are evidence readers, not deployment
permission. No Windows launcher close/reopen or launch-option writes are enabled.

## Required next-step contracts

Before deployment can be enabled, every install/update/repair/uninstall, FG switch
and INI-only plan must provide the complete target set to a shared preflight and
repeat checks immediately before mutation. This includes new files, deletions,
backups, state and registry publication. Bind the process snapshot and game roots
through `assess_running`/`game_running`; only NOT_RUNNING is sufficient. Bind Steam
app state via `read_app_state`, including unknown flags and incomplete counters;
non-Steam and standalone games must not require a Steam instance.

Adapt `WriteGuard.preflight` reports to `WriteBlock` without dropping unverifiable,
read-only, reparse, hard-link, protected-directory, in-use or access failures.
Bind each proxy target to `assess_proxy_load` and KnownDLLs evidence; a static or
delay import is evidence of a name reference, never proof of runtime loading.
A definite conflict (invalid or API-set name, KnownDLL, bitness or payload mismatch,
foreign ownership, or an existing OpenFG runtime or plugin) must refuse deployment;
static loader-import evidence never decides eligibility. A direct import and its absence
are optional diagnostic detail, not a conflict and not a user-facing warning: a dynamic
`LoadLibrary`, a dependency of another module or another process can load the name either
way. The same applies to a statically referenced name with redirection, or a name reference
whose KnownDLLs list cannot be read: both are advisory, not proved collisions. Unknown
architecture and unreadable executable or proxy evidence must refuse deployment.
Define the transaction/revalidation boundary and race handling before changing the
native interlock. Do not infer permission from a successful read-only scan.

Legacy Linux tests select `LinuxHost` through the native-platform seam. Native
interlock, host and Windows adapter tests are excluded from that fixture and use
explicit OS modeling or retain the actual OS. Symlink privilege skips remain
visible. Linux runtime execution still needs Linux CI; Windows fixture execution
is not a substitute for it.

## Validation

Used the existing shared development venv Python, `PYTHONPATH=src`, and the
installed 7-Zip directory on PATH. All profiles and temporary fixture games stayed
inside this integration worktree. No dependencies, commits or external writes.

Final focused run: 249 passed, 1 skipped. Final full run with unique short
`--basetemp=.tf2`: 794 passed, 24 skipped in 224.22 seconds. The skips comprise
11 symlink-privilege cases and 13 POSIX sysfs/PCI-address cases. A separate TUI
run passed all 39 tests. `git diff --check` passed.

The first full run had eight failures: six obsolete placeholder-host assertions
and two modal click timing failures. Tests now model the read-only adapters and
activate the confirmation button directly after composition. A subsequent deeper
basetemp produced one DLL-store retention failure because of Windows path length;
the same test and the full suite pass with a shorter worktree-local basetemp.
Production long-path behavior remains a known limitation; this integration does
not change the DLL store or enable native deployment.
