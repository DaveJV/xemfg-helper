# Unsigned Windows beta candidate

## Artifact

- Installer: `dist/release/windows/XeMFG-0.3.2-x64-Setup.exe`
- Size: 39,045,053 bytes
- SHA-256: `2045deebd6566086771cd5d078e6d46ae36a6791af704270f67321120d48b685`
- Adjacent checksum: `dist/release/windows/SHA256SUMS`
- Uninstalled payload: `dist/windows/build-production/dist/XeMFG/`
- Unsigned, local candidate only. Nothing was installed, published, committed or pushed.

## Completed changes

Frozen previews no longer consult GitHub CLI credentials. `HttpFetcher` defers
`gh auth token` until a real GitHub API request needs it, so a dry-run invokes no `gh`
and writes no GitHub CLI profile; real API requests still authenticate and tokens are
never logged.

The beta-feedback pass keeps the existing layout but puts the footer content in a real row
with 16 px horizontal and 8 px vertical insets, stops status labels forcing the window wider,
and stacks the details/configuration panes below 1340 px so a long configuration row is never
clipped at the right edge. Settings cards are capped at 980 px, top-aligned, grouped, and use
short field widths with fixed-height lists instead of stretched empty boards. Windows
custom-root discovery excludes repack helper folders (`_Redist`) and checksum tools
(QuickSFV/QuickPar), and folds a FitGirl-style nested Unreal project into its outer game
folder while using the real `Binaries/Win64/*-Shipping.exe`. Manually added games, genuinely
separate games and Steam discovery keep their existing paths.

Windows now auto-selects the unique discrete GPU over integrated graphics, prefers the boot
primary (or stable card order) among several discrete cards, and visibly recovers a stale
saved slot. Settings still lists every detected adapter separately and saves an explicit
override; the previous GUI save payload omitted `gpu` and was fixed. With the RX 7600 XT
selected, compatible games immediately show official 4.1.2 INT8 plus the existing choices.
Linux keeps its existing ask-on-ambiguity behavior. The RDNA 3 desktop catalog therefore
matches OptiScaler's documented INT8 support without hiding the integrated/discrete
distinction. GUI Apply carries only the explicit Settings slot into an operation; an
automatic or stale-recovery pick stays operation-local and is never saved as a new pin.

Reapply refuses to replace a managed plugin, proxy or FSR4 DLL whose current bytes differ
from the last recorded install, even when they already equal the new source. It raises an
actionable conflict before planning any replacement, creates no backup and leaves state and
foreign bytes untouched. A deliberately kept FSR4 slot, original restoration, absent-file
repair, ordinary updates, rollback and Linux behavior are unchanged.

SteamGridDB was merged by comparing the completed artwork sibling against GUI finishing,
then reconciling its bridge and worker allow-list with this worktree. The optional settings,
local-first artwork resolution, credential abstraction, explicit network/cache actions and
recording-client tests are present. Apply/Restore, settings, GPU diagnostics and the single
serial worker remain. No artwork core replacement or old read-only GUI rollback was copied.
The startup self-test injects session-only empty credentials; it never consults a real key.

Native state staging is pure serialization. Registry snapshots use the explicit read-only
capture path while building any plan, including a real install; mutation callers retain their
authorization checks. A preview plan carries `preview_only` and is refused even if activated.
A real plan is executed only inside the GUI's short production activation after the exact-plan
confirmation. Direct game state saves remain refused.

WindowsProductionAdapter binds live process, launcher, KnownDLL and static proxy evidence
to the existing NativePlanGate. It rechecks readiness before mutation, per operation and
before staged metadata writes. Existing path guards, expected source/destination hashes,
original backups, INI ownership, rollback and conflict refusal remain in use. The real GUI
worker performs preview, cancel, apply and restore with this adapter on a disposable
standalone; no fixture scope is involved. No process is terminated by the adapter.

Supported assessment cases are standalone folders and Steam apps with affirmative stable
app state and closed Steam processes. Epic/GOG/other store targets whose per-game updater
state cannot be established remain UNKNOWN and refused. That refusal does not block a
standalone game merely because an unrelated store client is open. Unknown executable,
proxy-loading, process or path evidence also refuses that target. Static proxy references
are labelled compatibility estimates, never runtime-loading proof.

## Verification

- Production GUI workflow on a disposable standalone through the real `CoreWorker`,
  `MainWindow` and `WindowsProductionAdapter` (no fixture scope): cancel left every byte
  unchanged; apply wrote state, used real readiness and wrote no launch options; restore
  removed the managed files, restored the original FSR4 DLL bytes, and preserved a custom
  `[Mine]` INI key. The selected explicit FSR4 variant carried into `state.json`.
- Read-only actual Cyberpunk 2077 preview with an isolated profile: 10 real games found,
  automatic RX 7600 XT selection, FSR4 eligible with 7 choices, no readiness blockers,
  `preview_only` plan with 1 file op and 2 staged metadata writes, no game file changes and
  no `.xemfg` directory created.
- Windows GPU selection: unique discrete RX 7600 XT is chosen over the Radeon 610M, both
  remain listed distinctly in Settings, an explicit override persists, and a stale slot
  recovers visibly. Linux keeps its ask-on-ambiguity behavior; TUI FSR4 tests: 39 passed.
- Custom-root scan now rejects `_Redist`, QuickSFV/QuickPar, Playnite, OpenMW-Setup, MOMW
  tools and SMAPI, keeps OpenMW and Stardew Valley as real games, and chooses
  `Stardew Valley.exe`. Nested Unreal repacks still collapse to one game.
- Focused affected regression: 230 passed, 13 skipped (production adapter, real GUI actions,
  native deployment, GUI prototype/production, GPU, host, install/CLI, roots, discovery,
  library integration, safety acceptance, TUI visibility). One CLI path-format assertion
  needed a wider `COLUMNS` because Rich wrapped a long temporary path; its targeted rerun
  passed.
- Frozen `XeMFG.exe --self-test`: exit 0. Frozen `--scan-smoke` on the isolated
  `C:\Games` profile: exit 0, 10 games, with depth-limit warnings from nested mod/tool
  folders. Frozen CLI Cyberpunk dry-run printed the literal plan and did not touch the game.
- Rebuilt with the existing shared venv and Inno compiler. Artifact smoke passed; installer
  lifecycle was skipped. No dependency was installed.
- Review correction: five new tests cover an altered plugin, managed proxy and FSR4 slot
  (including bytes equal to the new source), cancellation, preserved foreign bytes/state/
  backups and normal update/repair. A Windows GUI test proves automatic and stale-recovery
  GPU picks are not persisted. Affected GUI/adapter/GPU set: 120 passed, 13 skipped.
  Install/maintenance/assembly/safety set: 82 passed with two unrelated Windows environment
  failures (symlink readlink prefix; WSL bash path translation).
- Current unsigned candidate: 39,045,053 bytes,
  SHA-256 `2045deebd6566086771cd5d078e6d46ae36a6791af704270f67321120d48b685`.
  Adjacent `SHA256SUMS` matches; frozen `--self-test` and `--scan-smoke` exited 0.

Only disposable profiles and this worktree's ignored dist output were written. Internal
logs remain outside the checkout. No actual install, real game modification, system feature
change, reboot, new worker, agent, dependency install or other-worktree edit occurred.

## Remaining steps

1. Review this local unsigned artifact and the live adapter/gate binding. Production
   activation is now scoped to one exact confirmed plan; the global direct-write interlock
   and fixture isolation remain closed.
2. Run installer install/upgrade/uninstall validation in an already available disposable
   VM or Sandbox, using the existing Windows validation scripts. This was NOT run here.
3. Real Cyberpunk 2077 and other real games were not written. Before real-game execution,
   obtain owner approval and test one closed standalone first, then a stable Steam app:
   preview, cancel, apply, runtime observation, restore, backup hashes, user INI keys and
   conflict refusal. Keep unsupported updater-unknown stores refused.
4. Do not call runtime deployment validated until real-game execution passes. Signing and
   release publication remain separate decisions.

Artifact-only verification (never installs):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/smoke-test.ps1 `
  -Setup dist/release/windows/XeMFG-0.3.2-x64-Setup.exe `
  -AppDir dist/windows/build-production/dist/XeMFG -Python <existing-shared-venv-python>
```

Use isolated APPDATA/LOCALAPPDATA/USERPROFILE, offscreen Qt, 7-Zip on PATH and a disposable
working directory when executing startup checks. Resolve script/artifact paths before
changing directories. No real SteamGridDB key or network access is needed for verification.

## Ordinary concurrency limits

Readiness, closed-client checks, paths and hashes are snapshots. Another program can start
or edit a file after a check; antivirus or filesystem activity can also cause write errors.
Existing repeated checks and rollback detect/refuse observed changes and preserve conflicts,
but do not promise hostile-peer exclusion or power-loss recovery. No new transaction framework
was introduced to claim those guarantees.
