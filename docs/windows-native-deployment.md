# Native Windows deployment gate

> Historical design record. Production activation is now scoped to one confirmed plan in the
> GUI; see [windows-beta-candidate.md](windows-beta-candidate.md). The global direct-write
> interlock and fixture isolation described below are still closed.

Builds on `docs/windows-integration.md`. Native production writes stay **disabled**:
`NATIVE_WINDOWS_GAME_WRITES` is `False`, a production `WindowsHost()` has no deployment
capability, and every game plan executed natively is refused before its first mutation.

## Shared plan gate

Every game mutation is a `Plan` executed through `Plan.execute`. Natively on Windows (or for any
Windows host model) a plan must carry a `native_gate`; a plan without one is refused before the
journal exists. Builders bind the gate once the plan is complete:

| Path | Builder | Gate kind |
| --- | --- | --- |
| install, update, repair, rollback, FSR4 swap | `ops.apply.build` | request mode |
| uninstall/restore, clean repair (uninstall phase) | `ops.uninstall.build_uninstall` | `uninstall` |
| FG input (INI-only) | `ops.fginput._prepare` | `fg-input` |
| adoption | `ops.adopt.build_adopt` (declares `after_targets`) | `adopt` |
| gc | `ops.gc.build_gc` | profile-only: never a game folder natively |

Direct metadata writers (`GameState.save` from pin and prune, registry publication) pass
`ensure_native_game_writes`, which refuses natively unless the test capability is active, and
then runs scope, path and `.xemfg` process checks.

`NativePlanGate.before_mutation` runs after the plan's expectations and before the journal or
any launcher session, on the complete target set (file ops, staged writes, migration backups,
declared `after` targets, the journal folder):

- fixture scope (lexical and resolved containment) and path length below `MAX_PATH`;
- launch-option changes or launcher sessions: always refused (no Proton environment, no
  `WINEDLLOVERRIDES`, no launcher close/reopen, no privilege escalation);
- cross-host state: a `state.json` with any recorded launch state came from Proton/Wine and is
  never changed natively (uninstall refuses with a message as well);
- anti-cheat: refused for every kind except a restore-only uninstall, with no override;
- game processes for the install and exe folders: only a definite `NOT_RUNNING` passes;
- launcher state: Steam games need a trusted, stable app manifest (unknown flag bits,
  incomplete or inconsistent counters, pending updates and `AppRunning` refuse); store games
  refuse while their client runs or the process list is incomplete; standalone folders need no
  launcher and no Steam;
- each proxy deployment: `assess_proxy_load` with KnownDLLs evidence and the proxy file's
  bitness; a definite conflict (`blocked`, unreadable payload or unknown architecture) refuses,
  while static loader-import evidence is optional diagnostic detail and proceeds; a foreign proxy
  is never overwritten, and an existing OpenFG runtime or plugin refuses every change except
  restore (including adoption and automatic import), rechecked before each write;
- `WriteGuard` per target, with every reason kept (reparse points on all ancestors, aliases via
  final path, hard links, read-only, SYSTEM, in-use, access, protected locations);
- a bind-time fingerprint of every replaced, deleted or copied-from file, so INI ownership and
  user or foreign edits made after the preview make the plan stale instead of being overwritten.

Each op re-checks its target immediately before mutation, every copy/write is verified against
its bind-time source hash, process and launcher evidence is repeated before metadata writes, and
every rollback restore is verified against an unaltered journal copy (otherwise
`RollbackError` keeps the journal).

## Test-only capability

`NativeTestDeployment(fixture_roots, process_source=..., known_dlls=..., steam_installs=...)`
accepts only folders carrying `.xemfg-native-fixture` with the exact token. It must be injected
(`WindowsHost(deployment=dep)`) and activated (`with dep.activated():`) as the same object.
Process, Steam and KnownDLLs evidence come from the test. `tests/test_windows_native_deployment.py`
exercises it on `tmp_path` fixtures only.

## Production enablement blockers

- **Independent audit and approval** of this gate before `NATIVE_WINDOWS_GAME_WRITES` or a
  production deployment object exists.
- **TOCTOU**: all checks are snapshots. Re-checks narrow the window but path-based Win32 calls
  (`shutil.copy2`, `os.replace`) can still race a game start, a launcher update, a new link or
  a reparse point. Closing it needs handle-based writes (open by handle without following
  reparse points, verify identity, write through that handle) or a lock/sharing strategy.
- **Path length**: targets and the journal allowance are refused at or above `MAX_PATH`.
  Long-path (`\\?\`) support for copies, journals and the DLL store is not implemented.
- **Runtime proxy loading**: a static or delay import is evidence of a name reference only,
  and static loader-import evidence (present or absent) is optional diagnostic detail that
  never decides eligibility or appears as a user-facing warning. A dynamic `LoadLibrary`, a
  dependency of another module or another process can still load the name. Implicit
  KnownDLLs, `SetDefaultDllDirectories` and redirection remain unmodelled.
- **Production evidence sources**: real `Win32ProcessSource` snapshots usually contain
  unreadable processes; the strict suspect policy may refuse often. A production Steam/KnownDLLs
  binding (`locate_steam`, `read_known_dlls`) and registry view handling need their own review.
- **Store launchers**: only client-process presence is checked for Epic/GOG/Ubisoft/Battle.net/EA;
  no per-game update state is read.
- **Crash recovery**: the undo journal does not survive a process crash.
- **Linux CI**: Linux runtime behavior was verified here only through the existing seam tests on
  Windows; it still needs a Linux run.

## Provenance and validation

Inputs are the changed and new source, tests and docs of the `windows-integration` worktree
(base `afca4c1`), copied unchanged before these edits. No GUI, GPU or installer module was
edited, no dependency changed, and no real game, launcher or registry value was written. Run
with the shared development venv, `PYTHONPATH=src`, 7-Zip on `PATH` and a short worktree-local
`--basetemp`.
