# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the x64 onedir Windows build.

Output: one onedir tree containing the windowed XeMFG.exe, the console
xemfg-cli.exe and a single shared ``_internal`` directory. Onedir is required
for the Qt LGPL relinking route: the Qt DLLs stay as separate, replaceable
files, and nothing is unpacked to %TEMP% at launch.

The spec does not read any machine-specific path. Inputs come from the build
script through the environment:

    XEMFG_APP_VERSION       PEP 440 version from pyproject.toml
    XEMFG_NUMERIC_VERSION   four-number version for the PE resource
    XEMFG_BUILD_INFO        path to write collected-module metadata (JSON)
    XEMFG_PACKAGING_FIXTURE "1" builds the packaging fixture entry points

A production build refuses to run when ``src/xemfg/gui/app.py`` is absent. That
package is a separate work package; until it lands, only
``build.ps1 -Fixture`` can produce an executable, and that artifact is clearly
named as a fixture and is never a release candidate. The spec deliberately does
not fall back to the synthetic GUI prototype.
"""

import json
import os
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

SPEC_DIR = Path(SPECPATH)
REPO_ROOT = SPEC_DIR.parent.parent
SRC_DIR = REPO_ROOT / "src"
FIXTURE = os.environ.get("XEMFG_PACKAGING_FIXTURE") == "1"

sys.path.insert(0, str(SPEC_DIR))
from version_utils import numeric_version  # noqa: E402


def read_project_version() -> str:
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


APP_VERSION = os.environ.get("XEMFG_APP_VERSION") or read_project_version()
NUMERIC_VERSION = os.environ.get("XEMFG_NUMERIC_VERSION") or numeric_version(APP_VERSION)

if FIXTURE:
    GUI_ENTRY = SPEC_DIR / "fixture" / "fixture_gui.py"
    CLI_ENTRY = SPEC_DIR / "fixture" / "fixture_cli.py"
else:
    # The frozen entry script has no package context, so these wrappers import
    # the package absolutely; src/xemfg/gui/app.py may keep relative imports.
    GUI_ENTRY = SPEC_DIR / "entry" / "gui.py"
    CLI_ENTRY = SPEC_DIR / "entry" / "cli.py"

if not FIXTURE:
    real_gui = SRC_DIR / "xemfg" / "gui" / "app.py"
    if not real_gui.is_file():
        raise SystemExit(
            "production packaging needs src/xemfg/gui/app.py, which is not in this "
            "checkout: the Windows GUI is a separate work package. Use -Fixture for "
            "packaging tests; do not ship a fixture build."
        )
    if "def main(" not in real_gui.read_text(encoding="utf-8"):
        raise SystemExit(f"{real_gui} does not define a main() entry point")
if not CLI_ENTRY.is_file():
    raise SystemExit(f"missing entry point: {CLI_ENTRY}")

sys.path.insert(0, str(SRC_DIR))

# Package data the runtime reads through importlib.resources.
datas = collect_data_files("xemfg", includes=["data/*"])

excludes = [
    "tkinter",
    "_tkinter",
    "pytest",
    "_pytest",
    "doctest",
    "unittest",
    "pydoc",
    "test",
    "idlelib",
    "lib2to3",
    # Build-only or development helpers that the runtime does not import.
    "PIL",
    "setuptools",
    "pkg_resources",
    "packaging",
    "trove_classifiers",
]
if FIXTURE:
    # The fixture validates packaging structure, not Qt bundling.
    excludes += ["PySide6", "shiboken6"]


def version_resource(description: str, original_filename: str):
    return VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=tuple(int(p) for p in NUMERIC_VERSION.split(".")),
            prodvers=tuple(int(p) for p in NUMERIC_VERSION.split(".")),
            mask=0x3F,
            flags=0x0,
            OS=0x40004,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "DaveJV"),
                            StringStruct("FileDescription", description),
                            StringStruct("FileVersion", APP_VERSION),
                            StringStruct("InternalName", Path(original_filename).stem),
                            StringStruct("LegalCopyright", "Copyright (C) DaveJV"),
                            StringStruct("OriginalFilename", original_filename),
                            StringStruct("ProductName", "XeMFG Helper"),
                            StringStruct("ProductVersion", APP_VERSION),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


a_gui = Analysis(
    [str(GUI_ENTRY)],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
a_cli = Analysis(
    [str(CLI_ENTRY)],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz_gui = PYZ(a_gui.pure)
pyz_cli = PYZ(a_cli.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="XeMFG",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(SPEC_DIR / "xemfg.ico"),
    version=version_resource("XeMFG Helper", "XeMFG.exe"),
    manifest=str(SPEC_DIR / "app.manifest"),
)

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name="xemfg-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(SPEC_DIR / "xemfg.ico"),
    version=version_resource("XeMFG Helper command line", "xemfg-cli.exe"),
    manifest=str(SPEC_DIR / "app.manifest"),
)


def merge_unique(*tocs):
    """Merge TOCs, rejecting a destination that maps to different sources."""
    merged = {}
    for toc in tocs:
        for entry in toc:
            destination, source = entry[0], entry[1]
            previous = merged.get(destination)
            if previous is not None and previous[1] != source:
                raise SystemExit(
                    f"conflicting bundle entries for {destination}: "
                    f"{previous[1]} and {source}"
                )
            merged[destination] = entry
    return list(merged.values())


coll = COLLECT(
    exe_gui,
    exe_cli,
    merge_unique(a_gui.binaries, a_cli.binaries),
    merge_unique(a_gui.datas, a_cli.datas),
    strip=False,
    upx=False,
    name="XeMFG",
)

build_info_path = os.environ.get("XEMFG_BUILD_INFO")
if build_info_path:
    modules = sorted({entry[0].split(".")[0] for entry in a_gui.pure + a_cli.pure})
    binaries = sorted(
        {
            entry[0].replace("\\", "/").split("/")[0]
            for entry in a_gui.binaries + a_cli.binaries
        }
    )
    payload = {
        "version": APP_VERSION,
        "numeric_version": NUMERIC_VERSION,
        "fixture": FIXTURE,
        "python": sys.version.split()[0],
        "modules": modules,
        "binaries": binaries,
        "datas": sorted({entry[0].replace("\\", "/") for entry in a_gui.datas + a_cli.datas}),
    }
    Path(build_info_path).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
