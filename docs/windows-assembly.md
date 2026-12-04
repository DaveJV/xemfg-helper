# Windows read-only production candidate verification

2026-12-01. This isolated assembly combines the integrated native backend,
Windows GPU adapter, production GUI and Windows packaging source and tests.
Tracked changes and legitimate source/test/documentation/assets were copied;
caches, dist, private local.build.psd1, temporary profiles, Git metadata and
internal work reports are excluded. Generated test/build evidence stays in dist.

## Integrated behavior

Linux TUI/AppImage and the CLI retain their existing entry points. The optional
Windows gui extra pins installed PySide6-Essentials 6.12.1; uv.lock resolves its
matching shiboken6. No dependencies were installed. Package exports retain
non-Steam discovery and add native GPU detection/snapshot aliases. WindowsHost
stores the full native GPU snapshot and the GUI reports incomplete enumeration.
GUI presentation, FSR4 choices and local Steam artwork use shared core helpers.
No Proton overrides are applied on Windows. Production controls never report
successful mutation; native production game writes remain disabled. Frozen
applications explicitly ignore the test-only native deployment capability.

## Exact validation

Interpreter for every Python test command:
`%LOCALAPPDATA%\XeMFG-Dev\venv\Scripts\python.exe`.
Environment: `PYTHONPATH=src`, `QT_QPA_PLATFORM=offscreen`, PATH prefixed with
`C:\Program Files\7-Zip`. Short unique pytest basetemps are inside this worktree.

* Full combined suite: `python -m pytest -q --basetemp=ta0`: 956 passed, 26 skipped, 1 failed in 281.09s (dist/tests-verified.log). The sole failure was a TUI test synchronization race, corrected and rechecked below; a full suite was not rerun after that test-helper-only correction.
* Corrected TUI recheck: `python -m pytest -q tests/test_launcher_integration.py::test_tui_update_all_rebuilds_and_shares_one_launcher_session --basetemp=ta2`: 1 passed. The helper now waits for the screen to be mounted and its confirmation button to exist, rather than clicking an incompletely composed screen.
* GUI recheck: `python -m pytest -q tests/test_gui_bridge.py tests/test_gui_production.py tests/test_gui_prototype.py --basetemp=t94`: 55 passed.
* Host/assembly recheck: `python -m pytest -q tests/test_host.py tests/test_assembly_integration.py --basetemp=t99`: 32 passed.
* Native/assembly recheck: `python -m pytest -q tests/test_assembly_integration.py tests/test_windows_native_deployment.py --basetemp=t97`: 41 passed.
* `python -m xemfg.gui --self-test`: exit 0; real production window, offscreen, no library scan.
* `python -m xemfg.gui --scan-smoke`: exit 0; real read-only library scan found 0 games, diagnostics empty.
* `python -m uv lock`: resolved existing dependencies and installed Qt versions; no installation.
* `powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build.ps1 -Python <interpreter> -ValidateOnly`: passed.
* Same build command without ValidateOnly, with Force for rebuild: production candidate built, 27 distribution notices plus 6 fixed components collected; payload and installer resource checks passed.
* `powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/smoke-test.ps1 -Setup dist/release/windows/XeMFG-0.3.2-x64-Setup.exe -AppDir dist/windows/build-production/dist/XeMFG -Python <interpreter>`: artifact checks and enforced production self-test passed; installer lifecycle skipped.
* Frozen `XeMFG.exe --scan-smoke`: exit 0. Frozen `xemfg-cli.exe --help`: exit 0.
* `git diff --check`: passed.

Earlier test attempts are retained for transparency: the first had a missing
basetemp parent; the next exposed a test-created profile conflicting with a
no-write assertion and stale host tests assuming Windows GPU detection was
empty. The fixture now leaves tmp_path untouched; host safety tests inject
GPU data while dedicated adapter/integration tests exercise native behavior.
An intermediate targeted native run omitted 7-Zip PATH; its corrected run passes.
No tests were removed to obtain these results.

## Artifact and limits

> Historical assembly record. The current rebuilt artifact, size and hash are in
> [windows-beta-candidate.md](windows-beta-candidate.md).

Unsigned candidate: `dist/release/windows/XeMFG-0.3.2-x64-Setup.exe`.
SHA256: `f550155fbcde71e9111b25718b41bb9901a0a76f0c8aa829c0d88604083a45ec`.
The matching SHA256SUMS is beside it. Build log: dist/candidate-build.log;
artifact smoke: dist/artifact-smoke.log. No installation, release, upload,
commit or push was performed. Actual game folders/configuration were not changed.

This is an inspection candidate, not a release approval. The independent safety
audit remains separate and must not be weakened or inferred from these tests.
Native runtime game deployment is not proven and remains disabled. Installer
install/upgrade/uninstall, shortcuts, mutex behavior, registry lifecycle,
SmartScreen and antivirus behavior remain unproven. Linux behavior has regression
test coverage here but no live Linux/AppImage build was performed on this Windows
host. Read-only scan smoke found no games, so it does not establish real-game
compatibility or mutation correctness. Mandatory notices are preserved; human
review of matching Qt third-party notices, LGPL/source/relinking obligations and
installer licensing remains a publication blocker. No signing or publisher
identity has been supplied.
