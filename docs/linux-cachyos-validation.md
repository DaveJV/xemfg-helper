# Linux validation on CachyOS (source checkout, Qt and WSL limits)

2026-12-01. This prepares reproducible Linux regression commands for a CachyOS
checkout. No Linux host was available for this work: the Windows host has the
WSL feature disabled and no distro, and no CachyOS machine was used. Only shell
syntax (`bash -n`) was checked here. The commands below were not executed.

The existing [AppImage smoke test](../packaging/appimage/smoke-test.sh) already
covers AppImage extraction, the bundled interpreter, the CLI/TUI and an isolated
HOME/XDG tree. The new Linux script deliberately does not repeat that. It covers
a source checkout and the Qt GUI regression path, where the AppImage (a terminal
UI/CLI build) has no coverage.

## Prerequisites (official repository packages)

CachyOS is Arch-based; use the official repositories, not Flatpak, pip-provided
Qt or a private Qt wheel. The observed Arch `Extra` versions at the time of
writing were `pyside6 6.12.1-1` (the same Qt version pinned for the Windows
candidate) and `python-pytest-qt 4.5.0-2`.

```sh
# User action; this validation work did not install anything.
sudo pacman -S --needed python pyside6 python-pytest python-pytest-qt libarchive
```

`libarchive` provides `bsdtar`, which the application may use for archive
extraction. `pyside6` is the official Python binding package; the Windows-only
`gui` extra in `pyproject.toml` is intentionally not used to obtain Qt on Linux.

### Isolated venv with repository Qt

Use `--system-site-packages` so the official `pyside6` package stays visible,
while the project and its Python dependencies live in a disposable venv:

```sh
python -m venv --system-site-packages .venv-cachyos-validation
. .venv-cachyos-validation/bin/activate
python -m pip install -e .          # user action; installs project dependencies
python -c 'import PySide6; print(PySide6.__file__)'   # must resolve under /usr
```

If dependency installation must be avoided, use the system Python with
`PYTHONPATH=src` and the repository `python-pytest`; the script works either
way. It never installs packages itself.

## Run the regression script

```sh
# Native CachyOS KDE Wayland session, including the read-only library scan:
bash packaging/linux/validation/run-cachyos-regression.sh --mode native --scan

# WSL (WSLg or headless); never treated as native GPU evidence:
bash packaging/linux/validation/run-cachyos-regression.sh --mode wsl

# Native interactive window; requires a real KDE Wayland session:
bash packaging/linux/validation/run-cachyos-regression.sh --mode native --interactive

# WSLg window only:
bash packaging/linux/validation/run-cachyos-regression.sh --mode wsl --interactive-wslg

# CLI-only when Qt is unavailable:
bash packaging/linux/validation/run-cachyos-regression.sh --skip-qt
```

Useful options: `--repo-root <path>`, `--python <interpreter>`, `--keep` to keep
the disposable scratch tree, and `--allow-other-distro` only for a documented
exception. `--mode auto` chooses WSL when `/proc/version` or `WSL_DISTRO_NAME`
says so, otherwise native.

The script refuses to run when:

* it is inside a Flatpak sandbox (`/.flatpak-info`, `FLATPAK_ID`) or `xemfg`
  resolves under `/var/lib/flatpak` or `/app`;
* the distribution is neither CachyOS nor Arch-like (unless explicitly allowed);
* `--mode native` is used from WSL, or `--mode wsl` from a non-WSL host;
* Qt is missing, resolves outside `/usr`, or (when pacman is available) is not
  provided by the official `pyside6`/`python-pyside6` package, unless
  `--skip-qt` is used.

## What it executes

All application state is confined to a fresh `mktemp` tree: `HOME`,
`XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`,
`XDG_RUNTIME_DIR` and `TMPDIR`. Commands run with `env -i`, `PYTHONPATH=<repo>/src`,
`PYTHONDONTWRITEBYTECODE=1` and `PYTHONNOUSERSITE=1`, so host Python settings and
credentials do not leak in.

1. `python -m xemfg --help`
2. `python -m xemfg manifest show`
3. `python -m xemfg config list-roots`
4. A before/after profile snapshot proving the three read-only commands wrote
   nothing into the isolated HOME/XDG tree.
5. `pytest -q -p no:cacheprovider --basetemp=<scratch>/pytest` on
   `tests/test_cli.py`, `tests/test_gui_prototype.py`, `tests/test_gui_bridge.py`
   and `tests/test_gui_production.py` with `QT_QPA_PLATFORM=offscreen`. Qt tests
   skip if `pytest-qt` is absent; the direct self-test below still runs.
6. `python -m xemfg.gui --self-test` in a scratch working directory (the GUI
   smoke creates `dist` below the current directory).
7. With `--scan` on native only: `python -m xemfg.gui --scan-smoke`, a read-only
   real-library scan. On WSL this step is skipped explicitly.
8. GPU detection through `xemfg.core.gpu.detect()`; the count is recorded, never
   treated as compatibility approval.
9. Optional interactive `python -m xemfg.gui --demo` in the classified session.

Exit status is 0 on success, 1 on a validation failure, and 2 on usage or
precondition errors. On failure the scratch tree is kept and its path printed;
use `--keep` to keep it on success too. No command writes inside the checkout
(`-p no:cacheprovider`, `PYTHONDONTWRITEBYTECODE=1`, scratch `--basetemp`).

## WSLg versus native KDE Wayland

The script classifies the session before doing anything graphical:

| Class | Meaning | What is valid |
| --- | --- | --- |
| `wslg` | WSL with `/mnt/wslg` | Headless Qt, WSLg window rendering, CLI/TUI |
| `wsl-x11` | WSL with X11 forwarding only | Headless Qt, X11 window rendering |
| `wsl-headless` | WSL without a display | Headless Qt only |
| `native-kde-wayland` | Real KDE Plasma Wayland session | Native KWin, Qt Wayland, GPU and `--scan` |
| `native-wayland-other` | Another Wayland compositor | Headless Qt; interactive check is KDE-specific |
| `native-x11` / `native-headless` | X11 or no display | Headless Qt; no KDE Wayland claim |

WSLg is a virtualized Wayland/X11 bridge, not KWin. A window can appear in WSLg
while none of the native compositor, DRM topology or frame-pacing behavior is
being tested. `--interactive` therefore refuses to run under WSL; use
`--interactive-wslg` and read its warning. `--scan` is skipped under WSL because
Steam and the game library are not native evidence there.

## GPU limits

* Native CachyOS with a real AMD GPU is the only path that can exercise the
  sysfs GPU detector, the render-GPU selection and FSR4 eligibility. The script
  reads the count but does not claim compatibility or performance.
* WSL exposes a virtualized GPU path (`/dev/dxg`) rather than the native
  `/sys/class/drm` topology. It is not evidence for FSR4, HDR, VRR, frame
  generation, frame pacing or native Vulkan/Proton behavior.
* Headless, remote, VM and hybrid systems may legitimately report zero or several
  GPUs. Zero is a warning, not a test failure.
* No game is launched and no game, Proton prefix, launch option or configuration
  is written. The scan is read-only.
* The Qt GUI is currently a Windows-candidate deliverable; Linux Qt checks here
  are regression/portability evidence for shared presentation code, not a claim
  that the Linux runtime ships a GUI.

## No Flatpak

Do not run the script from a Flatpak terminal or a Flatpak IDE: the child shell
sees `/.flatpak-info` and the script refuses. The application is validated from
the source checkout with repository Qt; a Flatpak package is out of scope. The
existing application behavior around Flatpak *Steam/Faugus launchers* is
unrelated and is covered by the regular test suite.

## What this cannot establish

* It cannot replace a run on a real CachyOS KDE Wayland desktop with a real AMD
  GPU, Steam library and game.
* It does not validate the AppImage; use `packaging/appimage/smoke-test.sh`.
* It does not prove Windows behavior, installer lifecycle, Qt attribution or
  licensing.
* WSLg rendering is not native KDE Wayland rendering, and WSL GPU results are
  not native GPU evidence.
* A read-only scan with no games does not establish real-game compatibility or
  mutation safety.

## Additive integration changes

New files only:

* `packaging/linux/validation/run-cachyos-regression.sh`
* `docs/linux-cachyos-validation.md`
* `tests/test_release_validation_contracts.py` (shared with the Windows checks)

Existing AppImage, Arch packaging and runtime files are unchanged.
