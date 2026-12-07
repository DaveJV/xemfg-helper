"""Worker-owned scans, explicit profile changes and confirmed core game operations.

The historical ReadOnlyContext name remains for inspection callers. Only the named
game action methods enter the action adapter; scans never change game files.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zlib import crc32

from . import production, steamgriddb
from .contracts import READY_TIERS, ChangeResult, GameEntry, LocalStatus, Snapshot
from .state import project_version


@dataclass(frozen=True)
class ScanReport:
    snapshot: Snapshot
    errors: tuple[str, ...] = ()


class WritesBlocked(RuntimeError):
    pass


class ReadOnlyContext:
    """Create only on the worker. The factory receives its synchronous UI adapter.

    Reads use library(refresh=True, snapshot=False), compat(game) and read-only GPU/manifest
    metadata. The injected factory and Context must themselves honor the read-only contract for
    game files; configuration writes happen only inside the explicit methods below, and optional
    SteamGridDB actions write only the local artwork state/cache and OS credential store.
    """

    def __init__(self, factory, ui, steamgriddb_service=None):
        self._context = factory(ui)
        self._ui = ui
        self._sgdb = steamgriddb_service

    # ---------------------------------------------------------------- optional SteamGridDB

    def _steamgriddb(self):
        """The context may own a service (tests and future front ends); otherwise build one lazily."""
        if self._sgdb is None:
            self._sgdb = getattr(self._context, "steamgriddb", None)
        if self._sgdb is None:
            paths = getattr(self._context, "paths", None)
            cache = getattr(paths, "cache_dir", None)
            data = getattr(paths, "data_dir", None)
            if cache is None or data is None:
                raise RuntimeError("this context has no local cache or data folder")
            self._sgdb = steamgriddb.SteamGridDBService(
                Path(data) / "steamgriddb.json", Path(cache) / "steamgriddb")
        return self._sgdb

    def _sgdb_local(self):
        """A service for local-only reads; construction failures must never hide the games."""
        try:
            return self._steamgriddb()
        except Exception:
            return None

    def sgdb_status(self, checkpoint, request=None):
        checkpoint()
        try:
            return self._steamgriddb().status()
        except Exception as exc:
            from .contracts import SgdbStatus
            return SgdbStatus(summary=f"SteamGridDB is unavailable: {type(exc).__name__}")

    def sgdb_save_key(self, checkpoint, key=None):
        checkpoint()
        return self._steamgriddb().save_key(key)

    def sgdb_accept_key(self, checkpoint, key=None):
        checkpoint()
        return self._steamgriddb().accept_key(key)

    def sgdb_validate_key(self, checkpoint, key=None):
        checkpoint()
        return self._steamgriddb().validate_key(key)

    def sgdb_clear_key(self, checkpoint, request=None):
        checkpoint()
        return self._steamgriddb().clear_key()

    def sgdb_set_opt_in(self, checkpoint, enabled=None):
        checkpoint()
        return self._steamgriddb().set_opt_in(bool(enabled))

    def sgdb_search(self, checkpoint, term=None):
        checkpoint()
        return self._steamgriddb().search(term)

    def sgdb_match(self, checkpoint, choice=None):
        checkpoint()
        return self._steamgriddb().match(
            getattr(choice, "game_key", ""), getattr(choice, "game_id", 0),
            getattr(choice, "name", ""))

    def sgdb_candidates(self, checkpoint, choice=None):
        checkpoint()
        return self._steamgriddb().candidates(
            getattr(choice, "game_key", ""), getattr(choice, "kind", ""))

    def sgdb_choose_art(self, checkpoint, choice=None):
        checkpoint()
        return self._steamgriddb().choose_art(
            getattr(choice, "game_key", ""), getattr(choice, "kind", ""),
            getattr(choice, "url", ""), getattr(choice, "art_id", None))

    def sgdb_fetch_missing(self, checkpoint, request=None):
        checkpoint()
        library = self._context.library(refresh=False, snapshot=False)
        steam_root = getattr(getattr(library, "steam", None), "root", None)
        refs = []
        for game in library.games:
            portrait, header = production.local_artwork(game, steam_root)
            refs.append(steamgriddb.SgdbGameRef(
                key=str(game.key), title=str(game.title),
                steam_appid=str(getattr(game, "appid", "") or ""),
                has_portrait=bool(portrait), has_header=bool(header)))
        checkpoint()
        return self._steamgriddb().fetch_missing(refs)

    # ---------------------------------------------------------------- reads

    def scan(self, checkpoint, request=None) -> ScanReport:
        checkpoint()
        library = self._context.library(refresh=True, snapshot=False)
        errors = [str(e) for e in library.errors]
        games = list(library.games)
        steam_root = getattr(getattr(library, "steam", None), "root", None)
        checkpoint()
        gpu, gpu_error = production.probe_gpu(self._context)
        fsr4, fsr4_error = production.fsr4_options(self._context, gpu)
        errors.extend(e for e in (gpu_error, fsr4_error) if e)
        dmfg = production.frame_generation_options(production.default_target(self._context))
        try:
            settings = production.settings_snapshot(self._context)
        except Exception:  # a broken configuration must not hide the games
            settings = None
        try:
            updates = production.local_status(self._context, project_version())
        except Exception as exc:
            updates = LocalStatus(False, "Local update metadata is unavailable in this build.",
                                  (f"{type(exc).__name__}: {exc}",))
        sgdb = self._sgdb_local()
        try:
            sgdb_status = sgdb.status() if sgdb is not None else None
        except Exception:  # optional integration must not affect the library scan
            sgdb_status = None
        try:
            probe = production.readiness_probe(self._context)
        except Exception as exc:  # reported per game below; never shown as clear
            def probe(_game, failure=exc):
                raise failure
        entries = []
        imported: list[str] = []
        deferred: list[str] = []
        for game in games:
            checkpoint()
            # Automatic import of a verified existing setup: metadata only, through the native
            # gate; anything blocked or unverified stays unmanaged and is retried next scan.
            auto = production.auto_import(self._context, game)
            if auto is not None and auto.status == "imported":
                imported.append(str(game.title))
            elif auto is not None and auto.status == "deferred" and auto.recognized:
                deferred.append(str(game.title))
            report = self._context.compat(game)
            checkpoint()
            ready = report.tier.value in READY_TIERS
            portrait, header = production.local_artwork(game, steam_root)
            if sgdb is not None:
                try:  # local files only; no request is made while scanning
                    portrait, header = sgdb.resolve_art(str(game.key), portrait, header)
                except Exception:
                    pass
            # Copy observed evidence to immutable plain values. Never infer a managed install; `current` stays
            # None, so nothing here is "configured", and options are reference only.
            game_fsr4 = production.game_fsr4_options(self._context, game, fsr4) if ready else ()
            current, managed, enabled = production.game_configuration(
                self._context, game, report, dmfg if ready else (),
                production.input_options(report, ready), game_fsr4, auto)
            compatibility = production.game_compatibility(
                self._context, game, report, manual_xemfg=managed.manual_xemfg,
                selected_input=current.fg_input if current else None)
            game_dmfg = production.with_live_target(dmfg, current.frame_generation if current else None)
            entries.append(GameEntry(
                key=str(game.key), title=str(game.title), apis=production.assessment.api_names(report.graphics_api),
                executable=production.exe_label(game), install_dir=str(game.install_dir),
                compatibility=compatibility, optiscaler=managed, current=current, write_enabled=enabled,
                readiness=production.setup_status(game, compatibility, enabled, probe),
                frame_generation_options=game_dmfg if ready else (),
                input_options=production.input_options(report, ready),
                fsr4_options=game_fsr4,
                target_summary=production.display_target(self._context.config)[1],
                art_seed=crc32(str(game.key).encode('utf-8', 'replace')) & 0xFFFF,
                art_portrait=portrait, art_header=header,
                executable_candidates=tuple(str(p) for p in getattr(game, "exe_candidates", ()) or ()),
                anticheat=tuple(str(a) for a in report.anti_cheat),
                bits32=str(next(iter(report.reasons), "")).startswith("32-bit"),
                source=production.source_label(game)))
        checkpoint()
        writes_ok, write_reason = production.write_state(self._context)
        return ScanReport(Snapshot(tuple(entries), gpu, settings=settings, updates=updates, sgdb=sgdb_status,
                                   writes_ok=writes_ok, write_reason=write_reason,
                                   imported=tuple(imported), deferred=tuple(deferred)),
                          tuple(errors))

    def report(self, checkpoint, request=None) -> ScanReport:
        """A fresh scan/report; no retained mutable game or report objects escape."""
        return self.scan(checkpoint, request)

    def check_updates(self, checkpoint, request=None):
        """Explicit Updates Refresh: read live upstream releases and compare them read-only.

        The context's HTTP fetcher honors the worker checkpoint so closing the window can stop a
        launch check between retries instead of waiting out its backoff.
        """
        checkpoint()
        fetcher = getattr(self._context, "fetcher", None)
        set_stop = getattr(fetcher, "set_stop", None)
        if set_stop is not None:
            set_stop(checkpoint)
        try:
            return production.live_status(self._context, project_version())
        finally:
            if set_stop is not None:
                set_stop(None)

    # ---------------------------------------------------------------- explicit configuration changes

    def _config(self):
        config = getattr(self._context, "config", None)
        if config is None:
            raise RuntimeError("this context has no configuration")
        return config

    def _save(self) -> None:
        save = getattr(self._context, "save_config", None)
        if save is None:
            raise RuntimeError("this context cannot save its configuration")
        save()

    def _add_root(self, directory) -> bool:
        add = getattr(self._context, "add_root", None)
        if add is None:
            raise RuntimeError("this context cannot register folders")
        return bool(add(str(directory)))

    def add_root(self, checkpoint, path=None) -> ChangeResult:
        """Persist one library or single-game folder through Context.add_root (Config.roots)."""
        checkpoint()
        text = str(path or "").strip()
        if not text:
            return ChangeResult(False, "No folder was chosen.")
        try:
            added = self._add_root(text)
        except Exception as exc:
            return ChangeResult(False, f"Could not add the folder: {exc}")
        if added:
            return ChangeResult(True, f"Saved the folder for future scans: {text}")
        return ChangeResult(True, f"Already saved: {text}")

    def remove_root(self, checkpoint, path=None) -> ChangeResult:
        """Stop scanning one saved folder. Game files and install records are untouched."""
        checkpoint()
        text = str(path or "").strip()
        if not text:
            return ChangeResult(False, "No folder was chosen.")
        remove = getattr(self._context, "remove_root", None)
        if remove is None:
            return ChangeResult(False, "This context cannot remove saved folders.")
        try:
            removed = bool(remove(text))
        except Exception as exc:
            return ChangeResult(False, f"Could not remove the folder: {exc}")
        if removed:
            return ChangeResult(True, f"Removed from future scans: {text}")
        return ChangeResult(False, f"Not a saved folder: {text}")

    def add_game(self, checkpoint, path=None) -> ChangeResult:
        """Persist a single game folder or executable, using Config.roots and Config.exe_overrides."""
        checkpoint()
        text = str(path or "").strip()
        if not text:
            return ChangeResult(False, "No game was chosen.")
        try:
            game = production.game_from_path(text)
        except OSError as exc:
            return ChangeResult(False, f"Cannot read {text}: {exc}")
        if game is None:
            return ChangeResult(False, f"Not a game folder or .exe file: {text}")
        install = str(game.install_dir)
        try:
            added = self._add_root(install)
        except Exception as exc:
            return ChangeResult(False, f"Could not add the game folder: {exc}")
        saved_exe = False
        exe = getattr(game, "exe", None)
        if exe is not None:
            try:
                config = self._config()
                if config.exe_overrides.get(game.key) != str(exe):
                    config.exe_overrides[game.key] = str(exe)
                    self._save()
                    saved_exe = True
            except Exception as exc:
                return ChangeResult(False, "The folder was added, but the executable choice "
                                           f"could not be saved: {exc}")
        if added and saved_exe:
            return ChangeResult(True, f"Saved the game and its executable: {install}")
        if added:
            return ChangeResult(True, f"Saved the game folder: {install}")
        if saved_exe:
            return ChangeResult(True, f"Saved the executable choice for {game.title}.")
        return ChangeResult(True, f"Already saved: {install}")

    def set_executable(self, checkpoint, choice=None) -> ChangeResult:
        """Remember which .exe is the game when detection was a tie (Config.exe_overrides)."""
        checkpoint()
        key = str(getattr(choice, "key", "") or "")
        raw = str(getattr(choice, "path", "") or "").strip()
        if not key or not raw:
            return ChangeResult(False, "No executable was chosen.")
        try:
            path = Path(raw).expanduser().resolve()
        except (OSError, ValueError, RuntimeError) as exc:
            return ChangeResult(False, f"Cannot use that executable: {exc}")
        if not path.is_file() or path.suffix.lower() != ".exe":
            return ChangeResult(False, "Choose an .exe file.")
        try:
            game = self._context.library(refresh=False, snapshot=False).by_key(key)
        except Exception as exc:
            return ChangeResult(False, f"Cannot check the game: {exc}")
        if game is None:
            return ChangeResult(False, "That game is not in the current library.")
        install = Path(str(game.install_dir)).resolve()
        if path != install and not path.is_relative_to(install):
            return ChangeResult(False, "Choose an executable inside that game's folder.")
        try:
            config = self._config()
            if config.exe_overrides.get(key) == str(path):
                return ChangeResult(True, f"Already selected: {path.name}")
            config.exe_overrides[key] = str(path)
            self._save()
        except Exception as exc:
            return ChangeResult(False, f"Could not save the executable choice: {exc}")
        return ChangeResult(True, f"Saved the executable for {game.title}: {path.name}")

    def save_settings(self, checkpoint, change=None) -> ChangeResult:
        """Save only the supported defaults: dmfg_target, default_proxy, fsr4 and render GPU slot."""
        checkpoint()
        try:
            values = production.validate_settings(change, self._context)
        except ValueError as exc:
            return ChangeResult(False, str(exc))
        try:
            config = self._config()
            old = {key: getattr(config, key, None) for key in values}
            changed = [key for key, value in values.items() if old[key] != value]
            if not changed:
                return ChangeResult(True, "No changes")
            for key, value in values.items():
                setattr(config, key, value)
            try:
                self._save()
            except Exception:
                for key, value in old.items():
                    setattr(config, key, value)
                raise
        except Exception as exc:
            return ChangeResult(False, f"Could not save the settings: {exc}")
        names = {"dmfg_target": "Dynamic MFG target", "default_proxy": "loader file name",
                 "fsr4": "FSR4 upscaler", "gpu": "render GPU",
                 "dmfg_mode": "target mode", "target_display": "target display", "target_vrr": "VRR override"}
        return ChangeResult(True, f"Saved: {', '.join(names.get(key, key) for key in changed)}")


    def apply_game(self, checkpoint, request=None):
        from .operations import execute
        return execute(self._context, self._ui, checkpoint, request)

    def restore_game(self, checkpoint, request=None):
        from .operations import execute
        return execute(self._context, self._ui, checkpoint, request, restore=True)

    def adopt_game(self, checkpoint, request=None):
        """Record a recognized manual XeMFG setup; only its metadata is written."""
        from .operations import execute
        return execute(self._context, self._ui, checkpoint, request, adopt=True)

    def update_component(self, checkpoint, request=None):
        """One explicitly chosen component update, previewed and confirmed like Apply."""
        from .operations import execute_update
        return execute_update(self._context, self._ui, checkpoint, request)

    def preview_game(self, checkpoint, request=None):
        """The same plan and review as Set Up or Save Changes, shown read-only; nothing is written."""
        from .operations import execute
        return execute(self._context, self._ui, checkpoint, request, preview=True)

    def repair_game(self, checkpoint, request=None):
        from .operations import execute
        return execute(self._context, self._ui, checkpoint, request, repair=True)

    def update_game(self, checkpoint, request=None):
        """All newer local components of one managed game in a single previewed, confirmed plan."""
        from .operations import execute_update
        return execute_update(self._context, self._ui, checkpoint, request)

    # ---------------------------------------------------------------- read-only reports

    def game_report(self, checkpoint, request=None):
        """Status Report or Diagnostics for one set-up game. Reads only; never writes."""
        from .contracts import Report
        from .reports import diagnose_report, status_report

        checkpoint()
        game = self._context.library(refresh=False, snapshot=False).by_key(str(getattr(request, "key", "")))
        if game is None:
            return Report("Report", ok=False, message="That game is no longer in the library; scan again.")
        build = diagnose_report if getattr(request, "kind", "") == "diagnose" else status_report
        return build(self._context, game)

    def doctor(self, checkpoint, request=None):
        from .reports import doctor_report

        checkpoint()
        return doctor_report(self._context)

    def maintenance_report(self, checkpoint, request=None):
        """Read-only previews of Prune and Clean-Up. Applying them is not enabled in this window."""
        from .reports import gc_report, prune_report

        checkpoint()
        return gc_report(self._context) if request == "gc" else prune_report(self._context)
