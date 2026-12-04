"""Packaging fixture for xemfg-cli.exe.

This console executable exists only to validate the shared onedir layout: two
PE executables in one folder with one ``_internal`` directory. It is never part
of a production build.
"""

from __future__ import annotations

import sys


def main() -> int:
    if "--self-test" in sys.argv:
        return 0
    if "--version" in sys.argv:
        print("XeMFG packaging fixture")
        return 0
    print("XeMFG packaging fixture: validates the installer layout only.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
