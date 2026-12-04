# Functional GUI beta

Follow-up: [current unsigned candidate and remaining steps](windows-beta-candidate.md).
The staging and gate-binding blockers recorded below were resolved by that follow-up.

This continues the assembled Windows beta. No commits, pushes, releases, dependencies,
system feature changes or other-worktree edits were made; the finish pass ran in an
isolated worktree copied from the assembly.

## Using it

Run the existing GUI entrypoint (`python -m xemfg.gui`). Scan or add a game, choose a
supported configuration and select Apply configuration. Review the scrollable exact
file/INI/launcher plan; Cancel is the default. Approve only the intended changes.
Core launcher shutdown, if needed on Linux, asks separately. Progress and errors appear
in the status line, and every action rescans actual state. No success is invented.
Restore on a managed real backend previews restoration/uninstall of the managed files;
it no longer means discarding an unapplied draft. Synthetic demo behavior is unchanged.

Linux uses the existing corrected builders and launcher-aware runner. Windows production
Apply/Restore now uses the same Plan and serial GUI worker: the preview is read-only, the
exact plan is rebuilt and shown, and only an explicit confirmation enters the short
`WindowsProductionAdapter.activated()` scope around execution. Fixture E2E still uses an
explicitly injected NativeTestDeployment on marked disposable folders. There is no
production CLI switch, fixture autogeneration, extra worker or alternate transaction system.

## Implementation delta

- `gui/operations.py`: validates offered choices, refreshes the game, calls corrected
  apply.build/build_uninstall and ops.run.execute_plans, asks for exact-plan confirmation,
  uses existing Plan expectations for destination and source hashes, and reports progress.
- `gui/core_worker.py`: adds apply_game/restore_game to the serial queue. Pending prompts
  cancel promptly. Once confirmed execution begins, core execution/rollback completes
  before shutdown; a committed success is not relabelled as cancellation.
- `gui/bridge.py`, `production.py`, `contracts.py`: observed managed status, supported
  initial/current selections and explicit availability, frozen action request/result data.
  Scans remain read-only. Fake contexts do not acquire action permissions.
- `gui/main_window.py`, `details.py`: Apply/Restore, supported drafts, a scrollable literal
  preview with explicit confirmation, busy controls, progress/errors and post-action rescans.
  Locked Windows displays live readiness blockers, including non-Steam updater uncertainty.
- `core/windows/beta.py`: production adapter over live readiness and corrected builders.
  It requires an explicit activation for execution, insists the game and relevant launcher
  are closed, blocks anti-cheat and unknown store updater state, labels static proxy evidence
  as an estimate and checks original backup hashes for GUI restoration. Standalone folders
  are not blocked merely because an unrelated store client is open. GUI Restore refuses
  conflicting managed files or missing/altered original DLL backups and retains the install
  record/backups for recovery. INI restoration uses core ownership semantics and preserves
  unrelated user keys.
- GUI contract documentation and focused tests updated for these explicit actions.
  Packaging, entrypoint, GPU and shared presentation remain in place. Existing core CLI/TUI
  operations are unchanged.

## Production workflow

Plan building is read-only: the registry snapshot is captured without a write preflight,
`GameState.staged_save` is pure serialization, and a dry-run plan carries `preview_only` so
it can never be executed. When the user confirms the literal plan, `gui.operations` binds a
`WindowsProductionAdapter` to that game and enters its activation scope just for
`execute_plans`. `NativePlanGate` then checks the complete target set immediately before the
journal, again before each operation and staged metadata write, and verifies post-copy and
rollback hashes. The existing Plan expectations, WriteGuard path checks, original backups,
INI ownership and core restore path are reused; no new transaction framework was added.

A custom standalone folder is treated as launcher-neutral and is not blocked merely because
an unrelated store client is open. Steam requires affirmatively stable app state and closed
Steam processes; Epic/GOG/Ubisoft/Battle.net/EA targets with no per-game updater evidence stay
UNKNOWN and blocked. Anti-cheat installs are refused. Static proxy name references remain a
compatibility estimate, not runtime-loading proof, and no Proton launch options are written.

Remaining limit: a production install was exercised end to end on a disposable standalone
through the real GUI worker and real Windows readers; a real Cyberpunk 2077 plan was previewed
read-only but not executed. Runtime behavior in the real game is therefore still unverified.

## Practical limits

Process/launcher/path probes and expected hashes are snapshots. Ordinary external edits,
launcher starts or antivirus activity can race a check; existing expectations, per-operation
gates and rollback handle detected changes/errors, but do not promise exclusion of every
concurrent edit or resilience to power loss. Conflicts are reported, not blindly overwritten.
This beta does not claim real-game runtime deployment or real Linux runtime validation.

## Beta-feedback fixes

Three live-GUI issues were fixed without redesigning the layout.

- The footer now places its content in a real row with 16 px horizontal and 8 px vertical
  insets, and its labels no longer force the window wider than the selected size. The details
  and configuration panes stack below 1340 px instead of clipping the configuration fields.
  Settings cards are capped at 980 px, top-aligned and grouped, with short field widths and
  fixed-height lists instead of stretched empty boards.
- Native custom-root discovery excludes `_Redist` helper folders and QuickSFV/QuickPar
  checksum tools. A FitGirl-style nested Unreal project is folded into its outer game folder
  and the real `Binaries/Win64/*-Shipping.exe` is chosen. Only that exact shape is merged;
  manually added games, genuinely separate games and Steam discovery are unchanged.
- Windows now auto-selects the unique discrete GPU over integrated graphics, uses the boot
  primary (or stable card order) when several discrete cards exist, and recovers a stale saved
  slot visibly. Settings still lists every adapter separately and saves an explicit override;
  the missing `gpu` value in the GUI save payload was fixed. With the RX 7600 XT selected,
  compatible games immediately list official 4.1.2 INT8 plus the existing alternatives,
  matching OptiScaler's documented RDNA 3 desktop INT8 support. Linux keeps its existing
  ask-on-ambiguity behavior.

Read-only actual scan of `C:\Games` in an isolated profile: 10 real games, with only
depth-limit warnings from nested mod/tool folders. `FINAL FANTASY RESONANCE`, `Queen's
Domain` and OpenMW remained single game entries; `_Redist`, QuickSFV, Playnite, OpenMW-Setup,
MOMW tools and SMAPI were excluded, and Stardew Valley selected its real executable.
Read-only Cyberpunk 2077 preview selected the RX 7600 XT automatically, exposed 7 FSR4
choices, built a `preview_only` plan and changed no game bytes or `.xemfg`. The production
GUI install/cancel/restore test on a disposable standalone used the real worker and adapter
without a fixture scope and preserved the custom INI key and original DLL bytes. Focused
regression: 230 passed, 13 skipped across the affected suites. One CLI path-format assertion
needed a wider `COLUMNS` because Rich wrapped a long temporary path; its targeted rerun
passed. Frozen `--self-test`, `--scan-smoke` (10 games) and the Cyberpunk dry-run all exited
successfully; artifact smoke passed.

## Validation

Shared existing venv; PYTHONPATH=src; offscreen Qt; 7-Zip on PATH; short unique basetemps
and disposable profiles. No tests wrote a real game or developer profile. Internal logs
and profiles remain outside the checkout and untracked.

Focused: 33 production GUI tests passed in 27.69s; 44 native action/bridge/prototype tests
passed in 5.44s before the final evidence-label/availability guard tightening.
Final assembled regression (one complete run): 1053 passed, 26 skipped, 2 failures
in 369.93s. All ten new end-to-end/action/adapter cases passed in this full run.
The two failures were legacy harness issues: Rich wrapped the CLI consent refusal across
lines, and a Textual pointer click did not dispatch Apply. Normalized only the asserted
whitespace and invoked the same Apply button action directly; all launcher-safety outcome
assertions remain. Targeted reruns: 2 passed in 2.14s. No second complete run was performed.
The complete run itself was therefore not all-green; its two failures have passing targeted
verification after these test-only corrections.

## Quota-interrupted finish pass

The completed assembly was copied into an isolated finish worktree with all tracked
modifications and legitimate source/tests/docs/packaging/assets; caches, `dist`, local
build configuration, temporary profiles and logs were excluded. The inherited last
complete regression is 1085 passed, 26 skipped. It was not rerun because the only
production change is the narrow lazy-auth seam below and focused affected tests plus
frozen smoke cover it.

Frozen CLI dry-runs previously constructed the HTTP fetcher, which eagerly ran
`gh auth token` and could create a GitHub CLI device identity in an isolated profile.
`HttpFetcher` now defers `gh` until the first real GitHub API request that needs it;
an explicitly supplied Authorization header is never overridden and tokens are not
logged. Authenticated API behavior is unchanged. Focused lazy-auth regression: 3 passed.
Affected CLI/upstream/install tests: 25 passed, 1 skipped.

Frozen CLI `install --dry-run` was run against a disposable synthetic game root and an
isolated profile with a `gh` PATH shim: exit 0, literal plan printed, shim never invoked,
no GitHub CLI profile written, and game-file hashes unchanged. Frozen `XeMFG.exe
--self-test` exited 0; `--scan-smoke` on the same profile exited 0 with
`Read-only scan: 1 games; diagnostics: ()`. The unsigned installer was rebuilt with the
existing shared venv and Inno compiler; artifact smoke was rerun with that explicit venv
so `pefile` is present and passed, with installer lifecycle skipped.

Final real read-only production entrypoint check: `python -m xemfg.gui --scan-smoke`,
exit 0; 0 games; diagnostics (). Isolated disposable profile and working directory.
Existing packaging, entrypoint, dependency files, GPU adapter and shared artwork core
were verified byte-for-byte against the final assembly baseline. `git diff --check` passed.

Earlier focused attempts exposed expected API/wording mismatches during implementation;
two interrupted focused processes were stopped before final verification. No agents or
additional worktrees were used.
