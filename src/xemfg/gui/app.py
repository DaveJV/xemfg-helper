"""Start the XeMFG Helper GUI: read-only against the real library, or `--demo` on synthetic fixture data.

Entry points, all windowed (none needs a console):

    run()        the callable for a `gui-scripts` entry point or a freezer (e.g. `xemfg.gui.app:run`)
    XeMFG.pyw    a script with absolute imports, for pythonw or as a freezer's entry script
    python -m xemfg.gui / pythonw -m xemfg.gui

A windowed Windows process (pythonw, or a frozen GUI executable) has no console: `sys.stdout` and
`sys.stderr` are None. Startup messages (missing PySide6, --help, bad arguments) and unhandled
errors therefore go to a message box when there is no stream to write to.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import sys
import traceback

from .diagnostics import log, session_log

APP_NAME = "XeMFG Helper"
APP_USER_MODEL_ID = "DaveJV.XeMFG.Helper"  # groups the taskbar button under the app, not under python.exe


def _has_console() -> bool:
    return sys.stdout is not None and sys.stderr is not None


def alert(text: str, *, error: bool = True) -> None:
    """Tell the user something before (or without) Qt: stderr when there is one, else a message box."""
    (log.error if error else log.info)("%s", text)
    if sys.stderr is not None:
        print(text, file=sys.stderr)
        return
    if sys.platform == "win32":
        import ctypes

        MB_ICONERROR, MB_ICONINFORMATION = 0x10, 0x40
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, MB_ICONERROR if error else MB_ICONINFORMATION)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="XeMFG", description="XeMFG Helper GUI (read-only: scans and shows compatibility, changes no game)")
    p.add_argument("--self-test", action="store_true", help="construct the production window offscreen and exit")
    p.add_argument("--scan-smoke", action="store_true", help="inspect an explicit disposable library and exit")
    p.add_argument("--scan-library", help="disposable marked library for isolated scan-smoke; never discovers installed launchers")
    p.add_argument("--demo", action="store_true",
                   help="show labelled synthetic demo data instead of scanning this computer")
    p.add_argument("--gpu", choices=("amd", "nvidia"), default="amd",
                   help="demo only: synthetic render GPU; nvidia shows the layout without FSR4 choices")
    p.add_argument("--system-frame", action="store_true",
                   help="use the standard Windows title bar instead of the single custom title row")
    return p


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """argparse writes --help and errors to stdout/stderr; without a console they go to a message box."""
    p = _parser()
    if _has_console():
        return p.parse_args(argv)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            return p.parse_args(argv)
        except SystemExit as e:
            failed = e.code not in (0, None)
    alert(buf.getvalue().strip(), error=failed)
    raise SystemExit(2 if failed else 0)


def _set_app_user_model_id() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        pass


def _install_excepthook() -> None:
    """Unhandled errors in Qt slots would vanish without a console; show them instead."""
    def hook(exc_type, exc, tb) -> None:
        log.error("Unhandled GUI exception", exc_info=(exc_type, exc, tb))
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        if sys.stderr is not None:
            sys.stderr.write(details)
        from PySide6.QtWidgets import QApplication, QMessageBox

        if QApplication.instance() is None:
            alert(details)
            return
        try:
            from .review_dialog import failure_dialog

            failure_dialog(f"{exc_type.__name__}: {exc}", details).exec()
        except Exception:  # the error screen itself must never hide the error
            box = QMessageBox(QMessageBox.Icon.Critical, APP_NAME, f"Unexpected error: {exc}")
            box.setDetailedText(details)
            box.exec()

    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    with contextlib.ExitStack() as stack:
        try:
            path = stack.enter_context(session_log())
        except OSError as exc:
            alert(f"Could not open the diagnostic log: {exc}")
        else:
            log.info("GUI started; diagnostic log at %s", path)
        previous_hook = sys.excepthook
        try:
            return _main(argv)
        except Exception:
            if sys.excepthook is previous_hook:
                alert(traceback.format_exc())
            else:
                sys.excepthook(*sys.exc_info())
            return 1
        finally:
            sys.excepthook = previous_hook


def _main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        if args.scan_library and not args.scan_smoke:
            alert('--scan-library requires --scan-smoke; normal library startup was refused.')
            return 2
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication
    except ImportError:
        alert("The XeMFG GUI needs PySide6, which is not installed in this Python environment.")
        return 2

    from . import theme
    from .fixtures import FixtureBackend
    from .main_window import DEFAULT_SIZE, MainWindow

    _set_app_user_model_id()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv[:1] or ["XeMFG"])
    app.setApplicationName(APP_NAME)
    _install_excepthook()
    theme.apply(app)
    if args.self_test or args.scan_smoke:
        from .smoke import check
        return check(app, scan=args.scan_smoke, library=args.scan_library)
    worker = None
    if args.demo:
        window = MainWindow(FixtureBackend(args.gpu), native_frame=not args.system_frame)
    else:
        from .core_worker import CoreWorker

        worker = CoreWorker(_context_factory)
        window = MainWindow(worker=worker, native_frame=not args.system_frame)
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(DEFAULT_SIZE[0], screen.width()), min(DEFAULT_SIZE[1], screen.height()))
    window.move(screen.center() - window.rect().center())
    window.show()
    code = app.exec()
    if worker is not None:  # the worker thread is never terminated: let it stop before the process exits
        worker.close()
        worker.wait(10000)
    return code


def _context_factory(ui):
    """Runs on the worker thread: a fresh core Context owned by that thread. Imported lazily."""
    from ..core.context import Context

    return Context.default(ui)


def run() -> int:
    """Entry point for a windowed launcher; arguments come from sys.argv."""
    return main(sys.argv[1:])
