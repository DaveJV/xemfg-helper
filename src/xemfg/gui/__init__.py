"""Windows desktop GUI (PySide6), read-only for games and filesystem art.

`MainWindow(worker=CoreWorker(...))` is production; `MainWindow(FixtureBackend())` is labelled
synthetic demo data. Neither applies, installs, uninstalls or launches a game. Explicit user actions
may save machine configuration (custom roots, an executable choice, the existing defaults) through
the existing core configuration semantics; see `BRIDGE_CONTRACTS.txt`.

Layout of the package:

    contracts.py   plain data the views consume, plus the `GuiBackend` protocol (no Qt)
    state.py       view state: search, sort, selection, configuration drafts, status line (no Qt)
    fixtures.py    SYNTHETIC data and a backend that only reads it (no Qt, no I/O)
    bridge.py      worker-owned read-only adapter plus the explicit configuration operations
    core_worker.py one serial Context owner with queued Qt delivery
    lifecycle.py   one state, badges and action set per game from the scan evidence (no Qt)
    art.py, theme.py, frame.py, title_bar.py, widgets.py, games_page.py, updates_page.py,
    maintenance_page.py, settings_page.py, report_dialog.py, main_window.py, app.py
                   the PySide6 widgets

It is a windowed application with no console dependency. Entry points (PySide6 must already be
installed): `xemfg.gui.app:run` for a gui-scripts launcher or a frozen XeMFG.exe, the `XeMFG.pyw`
script, or `pythonw -m xemfg.gui`. Importing this package does not import Qt.
"""
