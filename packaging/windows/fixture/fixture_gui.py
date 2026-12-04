"""Packaging fixture for XeMFG.exe.

This module exists only so ``build.ps1 -Fixture`` can validate the PyInstaller
spec, PE resources, manifest embedding, notice collection and Inno Setup
compilation before the real Windows GUI entry point exists. It is not the
application, it is never included in a production build, and its installer is
written under ``dist/fixture`` with a NOT-RELEASE marker.

``--self-test`` imports the bundled package data and exits 0. Any other
invocation exits 0 without opening a window; ``--fixture-messagebox`` shows a
message box so a person can confirm the windowed subsystem manually.
"""

from __future__ import annotations

import sys
from importlib import resources


def main() -> int:
    if "--self-test" in sys.argv:
        try:
            resource = resources.files("xemfg").joinpath("data/manifest.toml")
            if not resource.is_file():
                return 3
            data = resource.read_text(encoding="utf-8")
        except Exception:
            return 4
        return 0 if "schema = " in data else 5

    if "--fixture-messagebox" in sys.argv:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            "This is the XeMFG packaging fixture, not the XeMFG application.\n"
            "It validates the installer build only.",
            "XeMFG packaging fixture",
            0x40,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
