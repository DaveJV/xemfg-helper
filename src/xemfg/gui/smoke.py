"""Production startup and read-only inspection checks. Never applies game changes."""
from tempfile import TemporaryDirectory
from pathlib import Path
from .bridge import ReadOnlyContext

class InspectionUI:
    def confirm(self, message):
        raise RuntimeError("Unexpected consent request during read-only inspection")
    confirm_launcher_shutdown = confirm
    def pick(self, prompt, options):
        return None
    def log(self, message):
        pass
    warn = log
    def progress(self, *args):
        pass

def isolated_context(ui, root, profile):
    """Explicit disposable roots only. No launcher discovery or native write authorization."""
    from ..core.context import Context
    from ..core.config import Config
    from ..core.platform import Paths, LauncherLocations
    from ..core.discovery.library import Library
    from ..core.discovery import roots
    from ..core.host import WindowsHost
    root = Path(root).absolute()
    if root.is_symlink() or root.resolve() != root or not (root / ".xemfg-disposable-library").is_file():
        raise ValueError("scan-smoke needs a real directory marked .xemfg-disposable-library")
    # Reject junctions/symlinks anywhere in the explicitly bounded fixture tree.
    if any(p.is_symlink() or p.resolve() != p.absolute() for p in root.rglob("*")):
        raise ValueError("disposable library must not contain links")
    class IsolatedContext(Context):
        def library(self, refresh=False, snapshot=False):
            errors = []
            self._compat.clear()
            return Library(roots.discover([str(root)], {}, errors=errors), errors=errors)
    def no_network():
        raise RuntimeError("network disabled in isolated smoke")
    return IsolatedContext(Paths(profile, profile, profile), LauncherLocations(), ui,
                           no_network, config=Config(roots=[str(root)]), host=WindowsHost())


def check(app, *, scan=False, library=None):
    from ..core.context import Context
    from ..core.platform import Paths
    from .main_window import MainWindow
    from .core_worker import CoreWorker
    if scan and not library:
        raise ValueError("--scan-smoke requires --scan-library with an explicit disposable marked library")
    (Path.cwd() / "dist").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="xemfg-start-", dir=Path.cwd() / "dist") as temp:
        def factory(ui):
            ctx = (isolated_context(ui, library, Path(temp)) if scan else Context.default(ui))
            if not scan:
                root = Path(temp)
                ctx.paths = Paths(root, root, root)
            # Self-test must never read or write the user's real SteamGridDB credential.
            from .steamgriddb import MemoryCredentialStore, SteamGridDBService

            ctx.steamgriddb = SteamGridDBService(
                ctx.paths.data_dir / "steamgriddb.json", ctx.paths.cache_dir / "steamgriddb",
                credentials=MemoryCredentialStore())
            return ctx
        if scan:
            report = ReadOnlyContext(factory, InspectionUI()).scan(lambda: None)
            import json
            result = {"library": str(Path(library).resolve()), "games": len(report.snapshot.games),
                      "errors": list(report.errors), "isolated": True,
                      "imported": list(report.snapshot.imported), "deferred": list(report.snapshot.deferred),
                      "status": {g.title: [g.optiscaler.summary, g.optiscaler.import_status]
                                 for g in report.snapshot.games}}
            (Path.cwd() / "dist" / "scan-smoke.json").write_text(json.dumps(result, indent=2))
            if __import__("sys").stdout is not None:
                print(result)
        worker = CoreWorker(factory)
        window = MainWindow(worker=worker, auto_scan=False)
        window.show()
        app.processEvents()
        window.close()
        worker.close()
        if not worker.wait(10000):
            return 1
    return 0
