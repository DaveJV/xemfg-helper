"""PyInstaller entry point for xemfg-cli.exe.

Same reason as ``gui.py``: the frozen entry script has no package context, so it
imports ``xemfg.cli`` absolutely. Argument handling stays in the package.
"""

import sys


def main() -> int:
    from xemfg.cli import main as cli_main

    cli_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
