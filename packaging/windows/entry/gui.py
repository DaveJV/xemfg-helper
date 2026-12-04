"""PyInstaller entry point for the windowed application.

PyInstaller executes an entry script as ``__main__`` without package context, so
a package module with relative imports cannot be used directly. This wrapper
imports the package absolutely, which keeps ``src/xemfg/gui/app.py`` free to use
relative imports.

Production builds fail in xemfg.spec when ``src/xemfg/gui/app.py`` is absent, so
this file cannot silently resolve to the fixture.
"""

import sys


def main() -> int:
    from xemfg.gui.app import main as gui_main

    return gui_main() or 0


if __name__ == "__main__":
    sys.exit(main())
