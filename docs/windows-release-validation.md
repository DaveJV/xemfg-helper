# Windows release validation (inspection only)

2026-12-01. This record prepares reproducible validation of the assembled
Windows candidate. It is **not a release approval**, and no installer was run on
this host. The completed assembly is described in
[windows-assembly.md](windows-assembly.md); its packaging is under
`packaging/windows/`. The files added here are validation-only and do not change
the runtime or the existing packaging scripts.

> Historical record. The current rebuilt artifact, size and hash are in
> [windows-beta-candidate.md](windows-beta-candidate.md).

## Inputs

Use an assembled candidate checkout that already contains
`packaging/windows/`. The observed candidate was:

| Item | Value |
| --- | --- |
| Candidate root | `windows-final-assembly-a971dcd58b261182` |
| Installer | `dist/release/windows/XeMFG-0.3.2-x64-Setup.exe` |
| Size | 38,881,228 bytes |
| SHA-256 | `f550155fbcde71e9111b25718b41bb9901a0a76f0c8aa829c0d88604083a45ec` |
| Adjacent checksum | `dist/release/windows/SHA256SUMS` (one entry) |
| Build interpreter used here | `%LOCALAPPDATA%\XeMFG-Dev\venv\Scripts\python.exe` |
| Python / pefile | 3.13.17 / 2024.8.26 |

The absolute interpreter path is machine-local; pass `-Python` or set
`XEMFG_BUILD_PYTHON`. No path was added to a tracked file.

## Host readiness: read-only probe

Run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
  -File packaging\windows\validation\Test-WindowsValidationReadiness.ps1 `
  -CandidateRoot <candidate-root> `
  -Python <build-interpreter>
```

The probe reads CIM/DISM feature states, virtualization evidence, Sandbox/WSL
availability and toolchain paths. It never enables a feature, starts a VM,
installs WSL or Sandbox, reboots or writes a machine setting.

Observed on this host, 2026-12-01:

| Check | Result |
| --- | --- |
| OS | Microsoft Windows 11 IoT Enterprise LTSC 10.0.26100 build 26100 |
| EditionID | `IoTEnterpriseS` (24H2) |
| Architecture | OS x64=True, process x64=True |
| Shell elevation | not administrator |
| `Containers-DisposableClientVM` | **Disabled**, CIM `InstallState=2` |
| `Microsoft-Windows-Subsystem-Linux` | **Disabled**, CIM `InstallState=2` |
| `VirtualMachinePlatform` | Disabled, `InstallState=2` |
| `HypervisorPlatform` | Disabled, `InstallState=2` |
| `Microsoft-Hyper-V-All` | Disabled, `InstallState=2` |
| `WindowsSandbox.exe` | not present |
| `wsl.exe --status` | exit 50, "Windows Subsystem for Linux is not installed" |
| Virtualization firmware | `VirtualizationFirmwareEnabled=True` |
| Hypervisor | `HypervisorPresent=True`; `systeminfo` reports a hypervisor |
| DISM online detail | exit 740, elevation required; no change attempted |
| Inno Setup 6 | found outside the repository (`ISCC.exe`) |
| 7-Zip | `C:\Program Files\7-Zip\7z.exe` |
| Installer checksum | matches the adjacent `SHA256SUMS` |

`Win32_OptionalFeature.InstallState` means: 1 Enabled, 2 Disabled, 3 Absent,
4 Unknown. DISM and `Get-WindowsOptionalFeature -Online` require elevation;
the probe records exit 740 instead of elevating. The CIM query is enough to
distinguish Disabled/Absent without admin rights.

**Consequence:** artifact-only validation can run here. Installer
install/upgrade/uninstall validation cannot run until the user enables Windows
Sandbox and reboots, or supplies a disposable VM.

## Artifact-only validation (safe on this host)

This uses the existing smoke test without entering install mode:

```powershell
$env:PATH = 'C:\Program Files\7-Zip;' + $env:PATH
powershell -NoProfile -ExecutionPolicy Bypass `
  -File <candidate>\packaging\windows\smoke-test.ps1 `
  -Setup <candidate>\dist\release\windows\XeMFG-0.3.2-x64-Setup.exe `
  -Python <build-interpreter>
```

Observed: `payload validation passed`, installer bootstrap machine `0x14c`,
Authenticode absent (expected), `artifact checks passed`. The script explicitly
reported that install/upgrade/uninstall assertions were not run. No installation
or machine change occurred.

Add `-AppDir <candidate>\dist\windows\build-production\dist\XeMFG` only when a
writable inspection directory is available; the payload check then also runs
`XeMFG.exe --self-test`. Run it with the working directory set to a disposable
directory because the GUI self-test creates `dist` below the current directory.

### Coverage split with the existing smoke test

`packaging/windows/smoke-test.ps1` already checks the adjacent SHA256SUMS, PE
metadata and payload, installer logs, installed files, Start menu shortcut,
desktop shortcut default, HKCU uninstall registration, its own config/game
sentinels and an optional in-place upgrade with a stale-file check.
`packaging/windows/sandbox/New-SmokeSandbox.ps1` maps the repository read-only
and runs that script in the guest.

The additive wrapper keeps those checks and adds only what was missing: a
uniquely named profile tree, a read-only game sentinel, Documents/AppData
canaries, explicit HKLM/WOW6432Node absence, post-uninstall payload-leftover
inspection, and a JSON/Markdown summary. It runs the existing script as a child
process rather than copying or editing it.

## Sandbox installer lifecycle (needs user-enabled virtualization)

### 1. User enables Windows Sandbox manually

Someone with administrator rights must enable the optional feature and reboot.
This work did **not** run either command. On Windows 11 IoT Enterprise LTSC the
equivalent command is:

```powershell
# Run by the machine owner in an elevated shell; reboot afterwards.
Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All
```

Alternatively use Settings > System > Optional features > More Windows features
> Windows Sandbox. Then verify, still read-only:

```powershell
Get-CimInstance Win32_OptionalFeature |
  Where-Object Name -eq Containers-DisposableClientVM |
  Select-Object Name, InstallState        # expect 1 (Enabled)
Test-Path "$env:SystemRoot\System32\WindowsSandbox.exe"   # expect True
```

WSL is not needed for the installer lifecycle. If Linux validation is also
wanted, enable `Microsoft-Windows-Subsystem-Linux` and `VirtualMachinePlatform`
separately and install a distro; see
[linux-cachyos-validation.md](linux-cachyos-validation.md). Do not enable
virtualization features merely to run the artifact checks.

### 2. Generate the disposable sandbox

Put both installers inside the candidate checkout, for example
`dist\release\windows\` and `dist\release\windows\previous\`. The same AppId is
required for an upgrade test; never mix a fixture installer with a production
installer.

`-Setup` is installed first and `-UpgradeSetup` second. The second build must be
the same version or newer: the installer refuses a silent downgrade unless
`/ALLOWDOWNGRADE` is passed, and this validation deliberately does not pass it.
Pre-release labels are ordered per PEP 440, so `0.4.0-beta.1` < `0.4.0-beta.2` <
`0.4.0` and installing a beta over the matching final release is a downgrade.
With only 0.3.2 available, run the install/uninstall case; to exercise upgrade,
build a newer candidate (for example 0.3.3), or install the previous 0.3.1 build
first and upgrade it to 0.3.2.

```powershell
# install + uninstall of the candidate
powershell -NoProfile -ExecutionPolicy Bypass `
  -File packaging\windows\validation\New-DisposableSandbox.ps1 `
  -CandidateRoot <candidate-root> `
  -Setup <candidate-root>\dist\release\windows\XeMFG-0.3.2-x64-Setup.exe

# optional upgrade: older first, newer second
powershell -NoProfile -ExecutionPolicy Bypass `
  -File packaging\windows\validation\New-DisposableSandbox.ps1 `
  -CandidateRoot <candidate-root> `
  -Setup <candidate-root>\dist\release\windows\previous\XeMFG-0.3.1-x64-Setup.exe `
  -UpgradeSetup <candidate-root>\dist\release\windows\XeMFG-0.3.2-x64-Setup.exe
```

The generator:

* maps the candidate **read-only** at `C:\Users\WDAGUtilityAccount\Desktop\candidate`;
* maps a unique temporary workspace read-write for logs;
* copies the validation lifecycle script into that workspace, so the candidate
  stays unmodified;
* disables networking, clipboard, printer, audio input and video input;
* enables the protected client and 4 GB memory;
* runs `Invoke-ValidationLifecycle.ps1` as `WDAGUtilityAccount`.

It writes `XeMFG-validation.wsb` under the workspace and does not launch it
unless `-Launch` is passed. `-Launch` checks that the executable exists and the
CIM state is Enabled; it never enables the feature itself.

Observed generation (not launched): the .wsb contained two mapped folders
(read-only candidate, read-write workspace), `Networking=Disable`, the logon
command, installer path and `-AllowHostInstall`. No sandbox was started.

### 3. Expected lifecycle assertions

The sandbox runs the existing `smoke-test.ps1` install/upgrade/uninstall flow,
then the wrapper adds canaries and post-uninstall checks:

| Area | Assertion |
| --- | --- |
| install | `XeMFG.exe`, `xemfg-cli.exe`, bundled manifest and notices exist |
| shortcuts | Start menu shortcut exists; desktop shortcut is absent by default |
| registration | per-user HKCU uninstall entry, correct DisplayName/Version/Publisher/Icon |
| upgrade | optional same-or-newer second installer replaces payload, removes a stale file, updates DisplayVersion |
| profile preservation | `%LOCALAPPDATA%\xemfg\release-validation\<run>` files keep their SHA-256 |
| game preservation | dummy `SentinelGame` including `.xemfg\state.json`, backups and a read-only sentinel keep their SHA-256 |
| unrelated file preservation | Documents and AppData canaries keep their SHA-256 |
| uninstall | payload executables and files are gone (Inno may leave only `unins*` bookkeeping), Start menu shortcut, desktop shortcut and HKCU registration are gone |
| machine scope | no HKLM or WOW6432Node uninstall entry appears |
| summary | `summary.json` and `summary.md` in the mapped log directory |

`SentinelGame.exe`, `UnmanagedGame.exe` and the dummy DLL are inert byte strings,
not executable programs. They are never launched.

### 4. Collect and clean up

The guest is disposable; close it to discard the profile. Copy the mapped
workspace logs to the evidence directory, then remove the workspace. The
candidate remains unchanged because it was mapped read-only.

## Plan-only check (safe on any host)

Before enabling Sandbox, verify canary seeding and argument construction without
installing:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
  -File packaging\windows\validation\Invoke-ValidationLifecycle.ps1 `
  -CandidateRoot <candidate-root> `
  -Setup <candidate-root>\dist\release\windows\XeMFG-0.3.2-x64-Setup.exe `
  -PlanOnly
```

Observed: 3 profile files, 6 game files, 1 Documents canary and 1 AppData canary
were hashed; the temporary trees were verified unchanged and removed; the
planned `smoke-test.ps1` command was printed. No installer ran and the real
profile was not touched.

Without `-PlanOnly`, the wrapper refuses to install unless the account is
`WDAGUtilityAccount` or both `-AllowHostInstall` and
`-IUnderstandThisInstallsOnThisMachine` are supplied. A host run must use a
disposable VM; sandbox is preferred.

## What this does not establish

* Installer, upgrade and uninstall behavior were **not executed** on this host;
  Sandbox and WSL are disabled and no disposable VM was used.
* SmartScreen, Authenticode publisher identity, antivirus reputation, shortcut
  behavior under Explorer, silent downgrade refusal, AppMutex races, DPI scaling
  and long paths remain unproven.
* The sandbox has no real GPU or Steam library, so GUI rendering and real-game
  compatibility are not exercised.
* Qt third-party attribution, LGPL/source/relinking obligations and installer
  licensing still need human review before publication.
* A read-only scan with zero games is not evidence of real-game mutation safety.
* No game folder, user configuration, registry key or machine feature was
  changed by this validation work.

## Additive integration changes

New files only:

* `packaging/windows/validation/Test-WindowsValidationReadiness.ps1`
* `packaging/windows/validation/New-DisposableSandbox.ps1`
* `packaging/windows/validation/Invoke-ValidationLifecycle.ps1`
* `docs/windows-release-validation.md`
* `tests/test_release_validation_contracts.py`

The existing `packaging/windows/smoke-test.ps1`,
`packaging/windows/sandbox/New-SmokeSandbox.ps1`, build scripts and runtime are
unchanged. The new sandbox generator composes the existing smoke test; it does
not replace or modify it.
