"""Windowed entry script for the XeMFG GUI: double-click (pythonw) or use as a freezer's entry script.

It uses absolute imports only, so a freezer can run it as `__main__` outside the package. Run as a
plain script, Python puts this folder first on sys.path; it is removed so that modules here (app,
state, theme, ...) cannot shadow top-level modules, and the source tree is used when xemfg is not
installed.
"""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if not p or Path(p).resolve() != _here]
    try:
        import xemfg  # noqa: F401
    except ImportError:
        sys.path.insert(0, str(_here.parents[1]))  # .../src

from xemfg.gui.app import run

raise SystemExit(run())
