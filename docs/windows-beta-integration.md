# Windows beta integration

> Historical integration record. Production Apply/Restore is now scoped to one confirmed Plan
> in the GUI; see [windows-beta-candidate.md](windows-beta-candidate.md).

Baseline: completed final assembly `windows-final-assembly-a971dcd58b261182`.
All work remains uncommitted in this assembly worktree.

## Sources and resolution

- Backend: only safety-corrections deltas relative to native-deployment: plan/state, adopt/apply/fginput/uninstall, deploy gate, safety acceptance tests and safety corrections documentation.
- Evidence: only readiness.py and test_windows_readiness.py. Added host readiness aggregation and production gate diagnostics; exceptions remain refusals. Real process checks use the conservative readiness adapter. Fixture evidence and authorization remain separate.
- GUI: finishing delta relative to gui-production. Resolved local artwork overlap with finishing fields/renderers; retained assembly GPU diagnostics, shared presenters, entrypoint and packaging. Kept local_art compatibility helper. No SteamGridDB worker work copied.
- Validation: two validation documents, Windows/Linux validation scripts and release-validation contract tests. Existing packaging files are unchanged.
- TUI test synchronization: wait for both composed buttons rather than only their parent container; invoke Apply directly in the launcher rebuild orchestration test and assert an actionable plan. All safety and launcher outcome assertions retained.
- No native atomic-replacement or transaction-primitives worktree changes integrated. Existing fixture-only path transactions do not establish runtime deployment safety. Production writes remain OFF.

## Assembly validation (before functional GUI follow-up)

Final focused integration: 112 passed in 47.18s (including 3 host/readiness interlock tests). GUI bridge/prototype: 34 passed in 0.62s. Earlier focused run: 109 passed; initial setup attempt failed because temporary parent was missing, then corrected. An intermediate full run was interrupted after GUI merge encoding correction; its failures are superseded by final focused and complete runs.
Production entrypoint `python -m xemfg.gui --scan-smoke`: exit 0, read-only scan of 0 games, diagnostics (). Isolated profile, offscreen Qt, shared venv, PYTHONPATH=src and 7-Zip on PATH.
Complete runs before the TUI synchronization correction each recorded 1 failed, 1044 passed, 26 skipped (324.55s and 284.23s). The failures were in TUI mounting/Apply delivery; the targeted launcher rebuild test passed after correction. The next complete run recorded 3 failed, 1042 passed, 26 skipped (285.58s), caused by an integration edit encoding the Unicode expectations incorrectly; restored UTF-8 text. Both TUI modules then passed: 39 passed in 81.52s. **Final complete regression: 1045 passed, 26 skipped in 291.68s.** No installer, dependency installation, feature enabling, reboot, release, commit or push performed. Linux behavior is covered through the existing Linux-host fixtures; no real Linux runtime was available. Runtime deployment is NOT validated.
Internal logs and disposable profiles are outside the checkout and remain untracked.

## Functional GUI follow-up

Apply/Restore now run through the existing single GUI worker and corrected core operations.
See [windows-functional-beta.md](windows-functional-beta.md) for usage, final verification,
residual concurrency risks and the exact production adapter blockers. Real Windows game writes
remain locked. The manifest below reflects the current combined assembly plus functional beta.

## Exact delta from final assembly

SHA-256 below describes integrated file content before this record (which is also new).

| File | Delta | SHA-256 |
| --- | --- | --- |
| `docs/linux-cachyos-validation.md` | added | `116fd325136e7a3e03ff555b7baaabc02b14dc199cefa895bfbaad3422e4857c` |
| `docs/windows-functional-beta.md` | added | `de1edcec62beb08df4d9bb875e3fb2831091cb0674283b179495580e50cef026` |
| `docs/windows-native-safety-corrections.md` | added | `580f697004089f10e41744324b9d066a618b0d5c30fba3e32c3c70c6b9f49e61` |
| `docs/windows-release-validation.md` | added | `c6e03af1acf42b0497b58d9a59df663c217890cb2ea2a7a8d68ef5aeaf39b493` |
| `packaging/linux/validation/run-cachyos-regression.sh` | added | `4e526b2f4cf91b833e18ea45e2a3795d4030dcef0946cd40ccf58432a27cc03d` |
| `packaging/windows/validation/Invoke-ValidationLifecycle.ps1` | added | `e1a5157ca1242b478638764113161186aa2907b8d3f3ee6e803f25aaa0132342` |
| `packaging/windows/validation/New-DisposableSandbox.ps1` | added | `6ee96de22b746abf4705c3551c519e00ef3ecc006fff4e5147f10928f4ceb6f6` |
| `packaging/windows/validation/Test-WindowsValidationReadiness.ps1` | added | `ed8bbb820067c42dd58b0bec6a08401d330aea3223d23798987271595aa6e39a` |
| `src/xemfg/core/host.py` | changed | `fa8904c4c12d1e3e72c4176beb9e41faff02291cc54d600e5f84d2519427dd95` |
| `src/xemfg/core/ops/adopt.py` | changed | `b96e077b6c756f2ef5a7953f3f3b1cdc53f671d22f271304575da55acea8b2e1` |
| `src/xemfg/core/ops/apply.py` | changed | `b6057e63277dd92611b054579af7ba5bd61cb7df57396358a36818888a39d6f4` |
| `src/xemfg/core/ops/fginput.py` | changed | `19a6e1fed95ac816adde17d09108a9470f918fa5b8f791b444a6d99c8a160cea` |
| `src/xemfg/core/ops/uninstall.py` | changed | `a8514c9caf848959fee5eaafec97baa4a6f6f0b26ec093f5768e6e2d2023e107` |
| `src/xemfg/core/plan.py` | changed | `fc3639fc6737d17eef89449d3d00ace38dc7b915a7ec61c21c8659442f8aea1a` |
| `src/xemfg/core/state.py` | changed | `8e14aeb8a36e199eb013370567c8a2644f6793a209a273a9f551c04189b32591` |
| `src/xemfg/core/windows/beta.py` | added | `ec517cbec62075fb572387c28e05c48f20cb8fcb14e7a0204b53079ab479870e` |
| `src/xemfg/core/windows/deploy.py` | changed | `1679bafb61de1d47d183c9f9499f6cafc1bcfeb22ca7a00760e5ba4c5d50b28d` |
| `src/xemfg/core/windows/readiness.py` | added | `854d5871c3b4a920fda83de72d90cd80e9425ee64f76016f00d79c191db904dc` |
| `src/xemfg/gui/BRIDGE_CONTRACTS.txt` | added | `2a1f0108e1ccd3f69eff6e4c08037908d20572e269a9cc37c35c1124abb8f696` |
| `src/xemfg/gui/__init__.py` | changed | `6492e31adeae1998c4ab6c9c4f054f154289d4940c329435d5d99a7295615bcd` |
| `src/xemfg/gui/art.py` | changed | `f319bb0bcb12ad4287c7b2c24d83703f36400920ad9a6a152b9fd82d87161e10` |
| `src/xemfg/gui/bridge.py` | changed | `c1a01d65e594d7d418757193dfcca105ad2fbc63122b87d2b87ce8be51b455b9` |
| `src/xemfg/gui/contracts.py` | changed | `1fefa67258868d02c8443e451be630b0b118e7677cb9ae2ca4efce0bd7006bdb` |
| `src/xemfg/gui/core_worker.py` | changed | `834661ba64ebcac1b0bc53368670ceb38f3eea7101655ec929a22a794b3b186b` |
| `src/xemfg/gui/details.py` | changed | `ae4daec3ad5fd345dea41338c7d187c68b944349d9d7b3cb9a3223d95e6a5040` |
| `src/xemfg/gui/games_table.py` | changed | `3d82e30046c6ad6b5b973b01ed525b2a4d1a7740877267ff40bc61bd988aa248` |
| `src/xemfg/gui/main_window.py` | changed | `94ba2f8023b50fb6ad777b9a7b853f8a58aba731b43d966d19b92be6fe2d7057` |
| `src/xemfg/gui/operations.py` | added | `ba068755572a7e59c764e67f78f6f46c4cadf8ea145fc3928011c302e097326d` |
| `src/xemfg/gui/production.py` | changed | `e8e81e76be8c70d44214ee0d0c3eab4a42adf36b01b5a5954af78b5fc00ca238` |
| `src/xemfg/gui/settings_page.py` | added | `f8c3ce634d2c068e80ba8920d5722e4726a77c8dffa16b7fe08d56f92bc39bf1` |
| `src/xemfg/gui/updates_page.py` | added | `247be9a1df44fafcad9423a90ef5a2813e3633a31bc4070596df23d4e2453bf2` |
| `tests/test_gui_production.py` | changed | `e28d51845ed99905cc6f14a579f85b42c8aa9ba0989a5fac0a1a5a3763fe3d3e` |
| `tests/test_launcher_integration.py` | changed | `a2e83ba16116be6e1f78da6f58e9fa5a6ef300bbb8652d41efece8632668e4de` |
| `tests/test_release_validation_contracts.py` | added | `10a75d57eb126623623459d451b65cd8b47fd0c55fa3369cf0445e5e544a4a2b` |
| `tests/test_tui.py` | changed | `33d8be792ff6d80caf853b252b755af3ec32a2d838f29865c0eabe127e5236b1` |
| `tests/test_tui_fsr4_visibility.py` | changed | `037de97bf125425db27637c7c4d0b18bd7099c7eca69ec8c5ec24ca9c5b76576` |
| `tests/test_windows_gui_actions.py` | added | `d17b2b672f0ab0d65d22ec52d9a8bd4241e67cd3b1063d3684638cf0f3a38df6` |
| `tests/test_windows_host_readiness.py` | added | `f623b72c7f2d84d84c9ca9c1ee5b3c8cf350265e51bc824d0a71623d074a850e` |
| `tests/test_windows_readiness.py` | added | `a135a8458cba32a52509734899108a04c08ca1d43b51bb5e6d5b2e4247c952d7` |
| `tests/test_windows_safety_acceptance.py` | added | `eeff38dbd01e03a38720bc416c9bdd872c30b346b7017ebf3055ea1949f844b2` |
