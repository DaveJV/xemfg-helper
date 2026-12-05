# Integrated production candidate status (2026-12-01)

The real read-only Qt GUI and native discovery adapters are now integrated.
`build.ps1 -Python <existing-build-python>` builds the production entries;
`-Fixture` remains a separate packaging test and must never be used for a candidate.
The `gui` extra pins the installed PySide6-Essentials 6.12.1 on Windows and
uv.lock includes its matching shiboken6. No dependency installation is performed.

`XeMFG.exe --self-test` constructs the real production window without scanning
and exits. `--scan-smoke --scan-library <disposable-root>` inspects only the explicit
library, reports its game count and diagnostics, constructs the window and exits.
The root must contain `.xemfg-disposable-library`; links are refused. System launcher
discovery and networking are disabled, and the profile is temporary. Neither grants consent,
writes snapshots/configuration, nor invokes a game mutation. Run these from a
writable candidate inspection directory with `QT_QPA_PLATFORM=offscreen`.
Artifact smoke now fails on a nonzero production self-test exit.
Frozen applications ignore the native test deployment capability. Production Apply/Restore
uses the same Plan, readiness gate and explicit confirmation as the source build; native
launch-option changes remain disabled and no game is started or closed.

See [the assembly verification record](../../docs/windows-assembly.md) for exact
commands, results and limitations. The installer is unsigned and has not been
installed. Mandatory notices are collected; human Qt third-party attribution and
LGPL/source/relinking review remains a publication blocker.

The original packaging design and scaffolding record below is historical;
statements that the GUI is missing or its self-test is future work are superseded
by this integrated status. Installer lifecycle claims below describe intended
contracts, not observed installation/upgrade/uninstall results.

---

# XeMFG Helper Windows packaging

This directory builds the x64 Windows desktop artifact:

```text
dist\release\windows\
  XeMFG-<version>-x64-Setup.exe
  SHA256SUMS
```

`Setup.exe` installs `XeMFG.exe` (windowed), `xemfg-cli.exe` (console) and a shared
`_internal` directory under `%LOCALAPPDATA%\Programs\XeMFG`. It is a per-user,
non-admin install with an optional desktop shortcut, a Start menu entry and a
normal Apps & Features uninstall entry.

## Status: scaffolding, not a release

The Windows GUI is a separate work package. This checkout has no
`src/xemfg/gui/app.py`, so a production build refuses to run and says why. Only
`-Fixture` works today:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\build.ps1 -Fixture
```

The fixture builds `packaging\windows\fixture\fixture_gui.py` and
`fixture_cli.py` instead of the real app. It validates the spec, the PE
resources, the manifest, notice collection and Inno compilation, and writes to
`dist\fixture\windows` with `FIXTURE-NOT-RELEASE.txt` and an AppId of its own.
A fixture installer is never a release candidate and must not be published.

## Prerequisites

* Windows 10 1809 or newer, x64.
* 64-bit CPython 3.11+ with PyInstaller, Pillow and the project runtime
  dependencies. `requirements-build.txt` pins the build-only tools with hashes;
  the build fails if the installed PyInstaller or Pillow version differs.
* Inno Setup 6 (Inno Setup 7 is accepted by the compiler check).
* No admin rights are required to build or to install.

The build never downloads anything, installs no dependencies and performs no
network upload. It refuses to write outside `<repo>\dist`.

## Tool locations

No machine-specific path is stored in a tracked file. The build resolves, in
order:

1. `-Python` / `-Iscc` parameters;
2. `XEMFG_BUILD_PYTHON` / `XEMFG_ISCC`;
3. an untracked `packaging\windows\local.build.psd1`;
4. a repo-local `.venv`, then `python`/`ISCC` on `PATH`, then the standard
   per-user Inno Setup directory.

`local.build.psd1` is ignored by git and is the recommended place for a private
interpreter and compiler path:

```powershell
@{
    Python = 'C:\path\to\venv\Scripts\python.exe'
    Iscc   = 'C:\path\to\Inno Setup 6\ISCC.exe'
}
```

## Build

```powershell
# static checks only; no files are produced
powershell -File packaging\windows\build.ps1 -ValidateOnly

# packaging fixture, end to end
powershell -File packaging\windows\build.ps1 -Fixture

# after src/xemfg/gui/app.py exists
powershell -File packaging\windows\build.ps1
```

Useful switches: `-Force` replaces an existing work/output directory,
`-RequireTag` requires `GITHUB_REF_NAME=v<version>`, `-RunSmokeTest` runs the
artifact-only smoke test after the build. `-Version` is fixture-only.

The version comes from `[project].version` in `pyproject.toml`. The four-number
PE fields (`FileVersion` and the numeric `ProductVersion`) are derived from it
(`0.4.0rc1` → `0.4.0.0`), and the full PEP 440 label is kept as the textual
`ProductVersion` (`VersionInfoProductTextVersion`). On a tag build the tag must
be `v<version>`.

## What the installer does

| Contract | Implementation |
| --- | --- |
| x64 app | x64 PE for both executables; `ArchitecturesAllowed=x64os` |
| windowed | `XeMFG.exe` uses the GUI subsystem; `xemfg-cli.exe` is the console tool |
| per-user, no elevation | `PrivilegesRequired=lowest`; installs under `%LOCALAPPDATA%`; uninstall key in HKCU; manifest is `asInvoker` |
| Start menu | `{autoprograms}\XeMFG\XeMFG` with AppUserModelID `DaveJV.XeMFG.Helper` |
| desktop shortcut | optional task, unchecked by default |
| uninstall registration | Inno's per-user Apps & Features entry, fixed AppId, DisplayIcon, version |
| upgrade | same AppId in place; `_internal`, `licenses` and the two exes are replaced after `[InstallDelete]` |
| user data preserved | installer never reads or deletes `%LOCALAPPDATA%\xemfg` |
| managed game files preserved | installer never reads or deletes game folders or `.xemfg` state |
| downgrade | interactive confirmation; silent downgrade refused unless `/ALLOWDOWNGRADE`; pre-releases sort below the matching final release (PEP 440) |
| running app | `AppMutex=Local\XeMFG-Helper.SingleInstance`; `CloseApplications=no` so a transaction is never force-closed |
| notices | `licenses\` in the payload; `InfoBeforeFile` page, no click-through |
| long paths / DPI | `longPathAware`, `PerMonitorV2` in the embedded manifest |
| uninstall | removes only `{app}`, shortcuts and the HKCU entry; shows an informational message unless silent |

The uninstaller deliberately does **not** offer to purge game installs or user
settings. Those live outside `{app}`, and deleting them would orphan managed
games. A future `xemfg-cli self-check --managed-games` could add a warning, but
that command does not exist yet and is not called by this script.

The production `AppId` is `{7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63}` and must
never change after the first public build; changing it makes Windows treat the
next release as a separate product. Fixture builds use a different GUID.

## Entry points

PyInstaller runs an entry script as `__main__` without package context, so it
cannot freeze `src/xemfg/cli.py` directly: that module uses relative imports and
fails with `attempted relative import with no known parent package`. The
production spec therefore uses `entry/gui.py` and `entry/cli.py`, which import
`xemfg.gui.app` and `xemfg.cli` absolutely. The console wrapper was exercised
with a real `xemfg.cli` payload during this work; it printed the normal Typer
help. The windowed wrapper cannot run until `xemfg.gui.app:main` exists.

## Manifest and dependency notices

`collect-notices.py` runs after PyInstaller and reads the frozen module list
written by the spec, not the whole virtual environment. It copies licence files
from each bundled distribution's metadata and requires an explicit
`licenses/mappings.toml` entry for any distribution that ships none (Qt,
PySide6, shiboken, the PyInstaller bootloader). A new dependency without a
notice fails the build. It also records the SHA-256 of the bundled
`xemfg/data/manifest.toml`.

`verify-payload.py` then checks the PE machine/subsystem, version resource,
`asInvoker`/`longPathAware`/`PerMonitorV2`, required notice files, the bundled
manifest hash, forbidden test/archive/game-mod files, and that no absolute
user-profile path leaked into shipped text or bytecode. It reports Authenticode
state but makes no signing claim. It accepts a 32-bit Inno 6 bootstrap because
Inno Setup 6's Setup.exe is x86 while the installed payload is x64; the target
architecture is enforced by `ArchitecturesAllowed=x64os`.

## Licensing status, verified 2026-12-01

**Inno Setup.** The current license at
<https://jrsoftware.org/files/is/license.txt> (also shipped as
`licenses/Inno-Setup-LICENSE.txt`) grants permission "to use this software for
any purpose, including commercial applications, and to alter and redistribute
it", subject to retaining copyright notices and not misrepresenting origin.
The project site separately *requests* that commercial users purchase a license;
that sentence is on the website, not a condition in LICENSE.TXT. This project is
MIT-licensed and non-commercial, so the current terms permit its use, and the
build copies the `license.txt` that sits next to the ISCC it actually runs. The
generated Setup.exe also keeps Inno's own version-resource comment ("This
installation was built with Inno Setup."), satisfying the binary attribution
condition; no Inno branding is removed.

**Uncertainty to record, not hide.** This is not legal advice. "Commercial" is
not defined by the license text, jrsoftware may change terms for future
versions, and the installed Inno Setup 6 line and the Inno Setup 7 line could
diverge. If the project later takes paid distribution or sponsorship that a
reviewer considers commercial, re-check the site and buy a license. NSIS is the
documented fallback if Inno's terms become unsuitable. The build records the
compiler version and copies the compiler's own license text; it does not freeze
today's terms as a permanent permission.

**Other components.** `LGPL-3.0.txt`, `GPL-3.0.txt`, `GPL-2.0.txt`,
`PyInstaller-BOOTLOADER-EXCEPTION.txt`, `Qt-SOURCE-OFFER.txt` and
`VC-RUNTIME-NOTICE.txt` are in `licenses/`. Qt/PySide6 is used under the LGPL
option, and the onedir layout keeps the Qt DLLs replaceable. A person must
review `THIRD_PARTY_NOTICES.txt` and add Qt's matching third-party attribution
file before publishing; that review is not automated here.

**Signing.** Nothing is signed. There is no certificate, no publisher identity
and no SmartScreen reputation claim. Until the owner chooses a signing route,
Windows will show an unknown-publisher warning. `verify-payload.py` only reports
whether a signature is present.

## Tests

`tests/test_windows_packaging_contracts.py` checks the static contracts in this
directory on any platform, and exercises `collect-notices.py` against fabricated
site-packages. The end-to-end fixture build and the artifact smoke test are
Windows-only commands, not part of the default test suite:

```powershell
powershell -File packaging\windows\build.ps1 -Fixture
powershell -File packaging\windows\smoke-test.ps1 `
  -Setup dist\fixture\windows\XeMFG-fixture-<version>-x64-Setup.exe `
  -AppDir dist\windows\build-fixture\dist\XeMFG
```

`smoke-test.ps1` is artifact-only unless `-AllowHostInstall` is passed. Install
mode is intended for Windows Sandbox or a disposable VM and requires either the
`WDAGUtilityAccount` user or an explicit acknowledgement. It seeds user data and
a fake game folder, installs, upgrades, uninstalls, and checks that both
survive. Generate a sandbox configuration with:

```powershell
powershell -File packaging\windows\sandbox\New-SmokeSandbox.ps1
```

The `.wsb` is generated under `dist` with absolute host paths at that moment and
is not tracked.

### What the tests cannot establish

* No installer was run on a real system during this work. Install, upgrade,
  uninstall, shortcut, registry, AppMutex, SmartScreen, DPI, long-path and
  antivirus behaviour remain unverified until the sandbox/VM run.
* The fixture payload has no Qt, so Qt bundling, LGPL relinking and the Qt
  attribution review are not exercised.
* `xemfg --self-test` and `xemfg-cli --version` are future GUI/CLI contracts; the
  fixture only proves the packaging around them.
* Inno Setup 6's bootstrap is x86 by design; the test proves the payload is x64,
  not that every byte of Setup.exe is x64.
* No production build was possible without `src/xemfg/gui/app.py`.

## Future integration requirements (not done in this assignment)

These touch files owned by other work packages and are intentionally not applied
here:

1. `src/xemfg/gui/app.py` with `main()`: windowed Qt app, `--self-test` that
   builds an offscreen window in a temporary data directory and exits 0, the
   named mutex `Local\XeMFG-Helper.SingleInstance`, AppUserModelID
   `DaveJV.XeMFG.Helper`, and an elevation check that refuses game writes. The
   packaging entry wrapper `packaging/windows/entry/gui.py` already calls it.
2. `pyproject.toml`: a `gui` optional dependency (PySide6-Essentials, Windows
   marker), `[project.gui-scripts] xemfg-gui = "xemfg.gui.app:main"`, and a
   build/dev group for the pinned Windows tools. `uv.lock` must be regenerated.
3. `src/xemfg/__init__.py`: `__version__` from `importlib.metadata`, and
   `copy_metadata("xemfg-helper")` in the spec.
4. `cli.py`: `--version` and `self-check --managed-games` (exit code + count) for
   the uninstaller warning; only then may `XeMFG.iss` call it.
5. CI: a Windows workflow that builds with `-RequireTag`, runs the artifact smoke
   test, and uploads the installer and `SHA256SUMS` as workflow artifacts.
   Publication stays a separate, reviewed operation.
6. A final icon review: `xemfg.ico` is generated deterministically by
   `make-icon.py` from the shapes in `packaging/appimage/xemfg-helper.svg`; the
   owner should approve it before release.
7. Windows path/state semantics from the architecture thread: data under
   `%LOCALAPPDATA%\xemfg`, forward-compatible state loading, and no launch-option
   writes. The installer assumes those paths only for the data-preservation
   promises; it never creates or deletes them.
