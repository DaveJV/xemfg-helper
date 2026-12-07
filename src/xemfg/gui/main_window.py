"""Main window over the single serial GUI worker, with explicit plan confirmation (approved v2 shell).

Demo data stays synthetic and read-only; real game actions use the corrected core backend. Every
state the pages show comes from one `lifecycle.View` per game; every write is a worker job that
shows its exact plan first.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QSizePolicy,
                               QStackedWidget, QStatusBar, QVBoxLayout, QWidget)

from ..core.review import decision_review
from . import frame, lifecycle
from .assessment import failure_message
from .contracts import (ExecutableChoice, GameChange, GuiBackend, LocalStatus, RenderGpu, ReportRequest,
                        SettingsChange, Snapshot, UpdateGame)
from .diagnostics import log, log_path
from .evidence_dialog import EvidenceDialog
from .games_page import GamesModel, GamesPage
from .maintenance_page import MaintenancePage
from .report_dialog import ReportDialog
from .review_dialog import ChoiceDialog, ReviewDialog, failure_dialog
from .settings_page import SettingsPage
from .state import (GamesState, offers_updates, project_version, reconcile_updates, without_applied_update,
                    without_game_updates)
from .theme import plain_tooltip
from .title_bar import PAGES, TitleBar, app_icon
from .updates_page import UpdatesPage

DEFAULT_SIZE = (1534, 960)
MIN_SIZE = (760, 520)
DEMO_BANNER = "Demo data: these games are made up. Nothing on this computer is read or changed."
DEMO_WRITES = "Demo data. Nothing here is real"
EMPTY_SNAPSHOT = Snapshot((), RenderGpu("GPU not scanned", "unknown", False))
GAME_OPERATIONS = ("apply_game", "restore_game", "adopt_game", "update_component", "preview_game", "repair_game",
                   "update_game")
REPORT_OPERATIONS = ("game_report", "doctor", "maintenance_report")
WORKING = {L: t for L, t in ((lifecycle.SETUP, "Setting up XeMFG…"), (lifecycle.SAVE, "Saving changes…"),
                             (lifecycle.REMOVE, "Removing XeMFG…"), (lifecycle.MANAGE, "Checking the setup…"),
                             (lifecycle.UPDATE_A, "Preparing the update…"), (lifecycle.REPAIR_A, "Preparing the repair…"),
                             (lifecycle.PREVIEW, "Preparing the preview…"))}
JOB_OF = {lifecycle.SETUP: "apply_game", lifecycle.SAVE: "apply_game", lifecycle.REMOVE: "restore_game",
          lifecycle.MANAGE: "adopt_game", lifecycle.REPAIR_A: "repair_game", lifecycle.UPDATE_A: "update_game",
          lifecycle.PREVIEW: "preview_game"}


class MainWindow(QMainWindow):
    def __init__(self, backend: GuiBackend | None = None, *, worker=None, native_frame: bool = True,
                 auto_scan: bool = True) -> None:
        super().__init__()
        if (backend is None) == (worker is None):
            raise ValueError("pass exactly one of a demo backend or a production worker")
        self._native: frame.NativeFrame | None = None
        self.backend = backend
        self.worker = worker
        self.demo = backend is not None
        self.phase = "demo" if self.demo else "idle"  # idle | loading | ready | error | demo
        self.error = ""
        self.scan_errors: tuple[str, ...] = ()
        self._active: int | None = None
        self._jobs: dict[int, str] = {}  # request id -> operation, for routing queued outcomes
        self._cancelling = False
        self._closing = False
        self._stopped = worker is None
        self._change_note = ""
        # A successful change is only confirmed by the rescan that follows it. Until that scan
        # finishes, the retained snapshot no longer describes the game and must not claim success.
        self._stale_snapshot = False
        # game key -> (plain summary, exact backend text) of its last unfinished change; kept across
        # scans until that game's next attempt
        self._failures: dict[str, tuple[str, str]] = {}
        # game key -> (tone, text, retry action id): the visible result of the last action on that game
        self.banners: dict[str, tuple] = {}
        self._pending_banner: tuple | None = None  # (key, tone, text, retry): shown once the rescan confirms
        self._pending_review = None  # typed summary of the confirmation being asked right now
        self._game_key = ""
        self._last_action = ""
        self._switching = False  # the running Save came from a Switch menu action, not from a draft the person made
        self._queue: list[str] = []  # games still waiting for "Update All"
        self.select_mode = False
        self.picked: set[str] = set()
        self._batch: list[str] = []  # games still waiting in a Set Up Selected run
        self._batch_preview = False
        self._batch_done: list[tuple[str, str]] = []  # (title, outcome) reported per game
        self._scan_text = "Looking through your game libraries…"
        self._auto_scan_pending = bool(auto_scan) and not self.demo
        # One automatic upstream check per launch, after the initial scan. A failed check keeps the
        # last successful comparison so the badge and rows do not vanish on a transient network error.
        self._auto_updates_pending = bool(auto_scan) and not self.demo
        self._known_updates: LocalStatus | None = None
        # A comparison may only be filtered against a library that was actually read. A failed or
        # cancelled initial scan leaves the snapshot empty, which must not look like "no games".
        self._scan_confirmed = self.demo
        self._updates_error = ""
        self._update_request = None
        self._first_focus_done = False
        self.state = GamesState(self._demo_snapshot() if self.demo else EMPTY_SNAPSHOT)
        self.state.resolver = self._view_of
        # Seams: tests (or another front end) replace these; the defaults open native dialogs.
        self.pick_directory = self._default_pick_directory
        self.pick_executable = self._default_pick_executable
        self.pick_executable_from = self._default_pick_executable_from
        self.confirm_prompt = self._default_confirm
        self.confirm_review = self._default_confirm_review
        self.pick_prompt = self._default_pick
        self.show_evidence = self._default_show_evidence
        self.show_report = self._default_show_report
        frameless = native_frame and frame.AVAILABLE
        if frameless:
            self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setWindowTitle("XeMFG Helper")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(*MIN_SIZE)

        root = QWidget()
        root.setObjectName("page")
        col = QVBoxLayout(root)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.title_bar = TitleBar(window_buttons=frameless)
        col.addWidget(self.title_bar)
        if self.demo:
            self.banner = QLabel(DEMO_BANNER)
            self.banner.setObjectName("demoBanner")
            self.banner.setAccessibleName("Demo data notice")
            self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.banner.setStyleSheet("#demoBanner { background: #f5c166; color: #000; padding: 3px; }")
            col.addWidget(self.banner)
        self.pages = QStackedWidget()
        self.games = GamesPage()
        self.updates_page = UpdatesPage()
        self.maintenance_page = MaintenancePage()
        self.settings_page = SettingsPage()
        for page in (self.games, self.updates_page, self.maintenance_page, self.settings_page):
            self.pages.addWidget(page)
        col.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self._native = frame.NativeFrame(self, self._is_caption) if frameless else None

        self.status = QStatusBar()
        self.status.setSizeGripEnabled(not frameless)
        self.status.setContentsMargins(0, 0, 0, 0)
        self.status.layout().setContentsMargins(0, 0, 0, 0)  # exact insets come from the row below
        footer = QWidget()
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(14, 8, 14, 8)  # 2 px status-bar frame -> real 16 px side insets
        footer_row.setSpacing(12)
        self.status_left = QLabel()
        self.status_left.setAccessibleName("Status")
        self.status_left.setTextFormat(Qt.TextFormat.PlainText)
        self.status_left.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        marker = "Synthetic preview data (demo mode)  ·  " if self.demo else ""
        self.status_right = QLabel(f"{marker}XeMFG Helper {project_version()}")
        self.status_right.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        footer_row.addWidget(self.status_left, 1)
        footer_row.addWidget(self.status_right)
        self.status.addWidget(footer, 1)
        self.setStatusBar(self.status)

        g = self.games
        g.game_selected.connect(self._select)
        g.filter_changed.connect(self._set_filter)
        g.query_changed.connect(self._search_changed)
        g.hide_toggled.connect(self._hide_toggled)
        g.action_requested.connect(self._dispatch)
        g.edited.connect(self._config_changed)
        g.scan_requested.connect(self.scan)
        g.cancel_scan_requested.connect(self.cancel_scan)
        g.add_folder_requested.connect(self.add_library_folder)
        g.add_exe_requested.connect(self.add_game_executable)
        g.banner_retry.connect(self._retry)
        g.banner_dismissed.connect(self._dismiss_banner)
        g.select_mode_toggled.connect(self._toggle_select)
        g.item_toggled.connect(self._toggle_pick)
        g.select_native_requested.connect(self._pick_native)
        g.batch_requested.connect(self._start_batch)
        self.updates_page.check_requested.connect(self.refresh_updates)
        self.updates_page.update_requested.connect(self._update_from_page)
        self.updates_page.update_all_requested.connect(self._update_all)
        self.maintenance_page.doctor_requested.connect(lambda: self._report_job("doctor", None, "Running Doctor…"))
        self.maintenance_page.prune_requested.connect(
            lambda: self._report_job("maintenance_report", "prune", "Looking for stale records…"))
        self.maintenance_page.cleanup_requested.connect(
            lambda: self._report_job("maintenance_report", "gc", "Working out what a clean-up would free…"))
        self.title_bar.page_requested.connect(self._show_page)
        self.title_bar.minimize_requested.connect(self.showMinimized)
        self.title_bar.maximize_toggled.connect(self._toggle_maximized)
        self.title_bar.close_requested.connect(self.close)
        self.settings_page.save_requested.connect(self._save_settings)
        self.settings_page.add_root_requested.connect(self.add_library_folder)
        self.settings_page.remove_root_requested.connect(self._remove_root)
        self.settings_page.sgdb_accept_key_requested.connect(self._sgdb_accept_key)
        self.settings_page.sgdb_clear_key_requested.connect(self._sgdb_clear_key)
        self.settings_page.sgdb_opt_in_requested.connect(self._sgdb_opt_in)
        self.settings_page.sgdb_search_requested.connect(self._sgdb_search)
        self.settings_page.sgdb_match_requested.connect(self._sgdb_match)
        self.settings_page.sgdb_candidates_requested.connect(self._sgdb_candidates)
        self.settings_page.sgdb_choose_art_requested.connect(self._sgdb_choose_art)
        self.settings_page.sgdb_fetch_missing_requested.connect(self._sgdb_fetch_missing)
        self._shortcuts()
        if self.demo:
            self.refresh(message="Demo data: nothing on disk is read or changed")
        else:
            queued = Qt.ConnectionType.QueuedConnection
            worker.completed.connect(self._completed, queued)
            worker.prompt.connect(self._prompt, queued)
            worker.notice.connect(self._notice, queued)
            worker.stopped.connect(self._worker_stopped, queued)
            self.refresh()
            if auto_scan:
                QTimer.singleShot(0, self._initial_scan)

    def _demo_snapshot(self) -> Snapshot:
        snapshot = self.backend.scan()
        return replace(snapshot, writes_ok=False, write_reason=DEMO_WRITES)

    # ---------------------------------------------------------------- layout

    def _shortcuts(self) -> None:
        def add(keys: QKeySequence, slot, parent: QWidget = self,
                context: Qt.ShortcutContext = Qt.ShortcutContext.WindowShortcut) -> None:
            shortcut = QShortcut(keys, parent)
            shortcut.setContext(context)
            shortcut.activated.connect(slot)

        add(QKeySequence(QKeySequence.StandardKey.Find), self._focus_search)
        add(QKeySequence(Qt.Key.Key_F5), self._scan_shortcut)
        add(QKeySequence("Ctrl+L"), self.add_library_folder)
        add(QKeySequence("Ctrl+G"), self.add_library_folder)
        for i in range(len(PAGES)):
            add(QKeySequence(f"Ctrl+{i + 1}"), lambda i=i: self._show_page(i))
        add(QKeySequence(Qt.Key.Key_Escape), self.games.search.clear, self.games.search,
            Qt.ShortcutContext.WidgetShortcut)

    def _focus_search(self) -> None:
        self._show_page(0)
        self.games.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.games.search.selectAll()

    def _show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.title_bar.set_page(index)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "status_right"):
            self.status_right.setVisible(self.width() >= 900)  # the left status needs the room
        if hasattr(self, "title_bar"):
            self.title_bar.counts.setVisible(self.width() >= 900)

    # ---------------------------------------------------------------- lifecycle views

    def _ctx(self, game) -> lifecycle.Ctx:
        snap = self.state.snapshot
        scanning = self.phase == "loading" and not self.demo
        return lifecycle.Ctx(
            writes_ok=snap.writes_ok and not self.demo, write_reason=snap.write_reason if not self.demo else DEMO_WRITES,
            write_fix="Nothing is changed. You can still look at every game." if not self.demo else
            "Nothing on this computer is read or changed.",
            busy=self._is_busy() and not scanning, dirty=self.state.is_dirty(game.key),
            stale=self._stale_snapshot or scanning)

    def _view_of(self, game) -> lifecycle.View:
        return lifecycle.view_of(game, self.state.snapshot.gpu, self._ctx(game))

    # ---------------------------------------------------------------- state -> widgets

    def refresh(self, message: str = "") -> None:
        self._render_games()
        self._refresh_controls()
        self._refresh_pages()
        self._refresh_status(message)

    def _model(self) -> GamesModel:
        s = self.state
        game = s.selected
        views = {g.key: self._view_of(g) for g in s.snapshot.games}
        visible = s.visible()
        banner = self.banners.get(game.key) if game else None
        phase = {"loading": "scanning", "idle": "idle", "error": "error"}.get(self.phase, "ready")
        return GamesModel(
            games=visible, views=views, counts=s.counts(), filter=s.filter, hide_unsupported=s.hide_unsupported,
            query=s.query, total=len(s.snapshot.games), selected=game, view=views.get(game.key) if game else None,
            draft=s.draft(game.key) if game else None, dirty=bool(game and s.is_dirty(game.key)), gpu=s.gpu,
            banner=banner, phase=phase, scan_text=self._scan_text,
            scan_error=(f"The scan could not finish: {self.error}. Showing the previous results."
                        if self.phase == "error" and s.snapshot.games else
                        (f"{len(self.scan_errors)} warning(s) during the scan. Point at the status bar to read them."
                         if self.scan_errors else "")),
            busy=self._is_busy() and self.phase != "loading",
            read_only=not s.snapshot.writes_ok or self.demo, select_mode=self.select_mode,
            picked=frozenset(self.picked), batch_ok=s.snapshot.writes_ok and not self.demo,
            batch_note=s.snapshot.write_reason or DEMO_WRITES)

    def _render_games(self) -> None:
        self.games.render(self._model())

    def _updates_running(self) -> bool:
        return "check_updates" in self._jobs.values()

    def _is_busy(self) -> bool:
        # The read-only launch check runs off the serial worker; it must never lock the controls
        # or the close path. Only operations that change or rescan state are busy.
        return (self._closing or any(operation != "check_updates"
                                     for operation in self._jobs.values()))

    def _known_update_status(self, status: LocalStatus | None) -> LocalStatus | None:
        """Reconcile only against a library that was actually scanned."""
        if status is None or not self._scan_confirmed:
            return status
        return reconcile_updates(status, self.state.snapshot.games)

    def _merge_live_updates(self) -> None:
        """A live upstream check can find releases the local list did not know: mark those games, so the
        badge, the filter counts, the tab count and the Updates page all describe the same games."""
        status = self._known_updates
        if status is None or not status.live:
            return
        rows: dict[str, list] = {}
        for item in status.games:
            if item.game_key and item.status == "update" and item.version:
                rows.setdefault(item.game_key, []).append((item.label.replace(" (component)", "")
                                                           .replace(" (XeMFG component)", ""),
                                                           item.installed, item.available))
        games = []
        for g in self.state.snapshot.games:
            found = rows.get(g.key)
            if found and g.optiscaler.installed and not g.optiscaler.openfg and g.optiscaler.update != "available":
                g = replace(g, optiscaler=replace(g.optiscaler, update="available", update_rows=tuple(found)))
            games.append(g)
        if tuple(games) != self.state.snapshot.games:
            self.state.snapshot = replace(self.state.snapshot, games=tuple(games))
            self.state._by_key = {g.key: g for g in games}

    def _refresh_pages(self) -> None:
        if not hasattr(self, "settings_page"):
            return
        snapshot = self.state.snapshot
        self.settings_page.show_settings(snapshot.settings, demo=self.demo)
        self.settings_page.show_sgdb(snapshot.sgdb, snapshot.games, demo=self.demo)
        self.settings_page.set_busy(self._is_busy())
        self.maintenance_page.set_busy(self._is_busy() or self.demo)
        self._show_known_updates()

    def _show_known_updates(self) -> None:
        """One source for the tab count and the Updates rows, so they can never disagree."""
        snapshot = self.state.snapshot
        status = self._known_updates or snapshot.updates
        live = {}
        if self._known_updates is not None and self._known_updates.live:
            for item in self._known_updates.games:
                if item.status == "update" and item.game_key and item.version:
                    live.setdefault(item.game_key, []).append(
                        (item.label.replace(" (component)", "").replace(" (XeMFG component)", ""),
                         item.installed, item.available))
        games = sorted((g for g in snapshot.games if self.state.base_of(g) == lifecycle.UPDATE
                        or (g.key in live and offers_updates(g))), key=lambda g: g.title.casefold())
        installed = sum(1 for g in snapshot.games if g.optiscaler.installed)
        self.updates_page.render(
            games, installed, status, writes_ok=snapshot.writes_ok and not self.demo,
            write_reason=snapshot.write_reason or DEMO_WRITES, busy=self._is_busy(),
            checking=self._updates_running(), error=self._updates_error if self._known_updates is not None else "",
            dpr=self.devicePixelRatioF(), live_rows=live)
        self.title_bar.set_update_count(len(games))
        self.title_bar.set_counts(self.state.summary_text())

    def _refresh_controls(self) -> None:
        pass  # every control state comes from the lifecycle views and the models rendered above

    def _refresh_status(self, message: str = "") -> None:
        text = self.state.summary_text()
        if self.phase == "loading":
            text = "Scanning…" if self.state.snapshot.games == () else f"Scanning…  ·  {text}"
        imported = len(getattr(self.state.snapshot, "imported", ()) or ())
        deferred = len(getattr(self.state.snapshot, "deferred", ()) or ())
        if imported:
            text += f"  ·  Imported existing setup: {imported}"
        if deferred:
            text += f"  ·  Import waiting: {deferred}"
        if self.scan_errors:
            text += f"  ·  {len(self.scan_errors)} warning(s)"
        self.status_left.setText(f"{text}  ·  {message}" if message else text)
        self.status_left.setToolTip(plain_tooltip("\n".join(self.scan_errors)))

    # ---------------------------------------------------------------- user actions

    def _search_changed(self, text: str) -> None:
        self.state.set_query(text)
        self._after_view_change()

    def _set_filter(self, key: str) -> None:
        self.state.filter = key
        self._after_view_change()

    def _hide_toggled(self, on: bool) -> None:
        self.state.hide_unsupported = bool(on)
        if on and self.state.filter == "unsupported":
            self.state.filter = "all"
        self._after_view_change()

    def _after_view_change(self) -> None:
        """Keep the selection when it is still listed; otherwise take the first listed game."""
        visible = self.state.visible()
        if self.state.selected_key not in {g.key for g in visible}:
            self.state.select(visible[0].key if visible else None)
        self.refresh()

    def _select(self, key) -> None:
        self.state.select(key)
        self._render_games()

    def _config_changed(self, field: str, value) -> None:
        key = self.state.selected_key
        game = self.state.selected
        if key is None or game is None or self._is_busy() or not self._view_of(game).editable:
            return
        self.state.set_draft(key, field, value)
        self._render_games()
        self.title_bar.set_counts(self.state.summary_text())

    # ---------------------------------------------------------------- select several (batch)

    def _toggle_select(self, on: bool) -> None:
        self.select_mode = bool(on)
        self.picked.clear()
        self.refresh()

    def _toggle_pick(self, key: str) -> None:
        self.picked ^= {key}
        self._render_games()

    def _pick_native(self) -> None:
        self.picked |= {g.key for g in self.state.snapshot.games
                        if g.compatibility.tier == "native-fg" and self.state.base_of(g) in (
                            lifecycle.READY, lifecycle.READY_WARN)}
        self._render_games()

    def _start_batch(self, preview: bool) -> None:
        """Each selected game that can be set up gets its own plan and its own confirmation, one after the
        other. A game that cannot be set up is skipped and named; one failure or cancel never stops the rest."""
        if self.demo or self._is_busy() or not self.picked:
            return
        games = [g for g in sorted(self.state.snapshot.games, key=lambda g: g.title.casefold()) if g.key in self.picked]
        ok = [g for g in games if self.state.base_of(g) in (lifecycle.READY, lifecycle.READY_WARN)
              and self._view_of(g).act(lifecycle.SETUP).enabled]
        skipped = [f"{g.title} ({self._view_of(g).reason or self._view_of(g).short_badge})" for g in games
                   if g not in ok]
        self._batch_done = [(t, "skipped") for t in skipped]
        if not ok:
            self._batch_done = []
            self.refresh("Nothing in the selection can be set up: " + "; ".join(skipped))
            return
        self._batch = [g.key for g in ok]
        self._batch_preview = preview
        self._batch_total = len(ok)
        self._next_batch()

    def _next_batch(self) -> None:
        while self._batch:
            key = self._batch.pop(0)
            game = self.state.game(key)
            if game is None:
                continue
            self.state.select(key)
            self._last_action = lifecycle.PREVIEW if self._batch_preview else lifecycle.SETUP
            op = "preview_game" if self._batch_preview else "apply_game"
            if self._game_job(op, GameChange(key, self.state.draft(key)), self._last_action):
                return
        self._finish_batch()

    def _finish_batch(self) -> None:
        done = [r for r in self._batch_done if r[1] == "done"]
        failed = [r for r in self._batch_done if r[1] == "failed"]
        skipped = [r for r in self._batch_done if r[1] == "skipped"]
        word = "previewed" if self._batch_preview else "set up"
        self.picked.clear()
        self.select_mode = False
        self.refresh(f"Batch finished: {len(done)} {word}, {len(failed)} failed, {len(skipped)} skipped. "
                     "Each game is reported on its own page.")

    def _dispatch(self, aid: str) -> None:
        game = self.state.selected
        if game is None:
            return
        view = self._view_of(game)
        action = next((a for a in view.actions if a.id == aid), None)
        if action is None or not action.visible:
            return
        if not action.enabled:
            self._refresh_status(action.why or "That action is not available now.")
            return
        key = game.key
        L = lifecycle
        if aid == L.DISCARD:
            self.state.restore(key)
            self.banners.pop(key, None)
            self.refresh("Edits discarded. Nothing was written.")
        elif aid in (L.CHOOSE_EXE, L.CHANGE_EXE):
            self._choose_executable()
        elif aid == L.DETAILS:
            self._evidence()
        elif aid in (L.STATUS, L.DIAGNOSE):
            self._report_job("game_report", ReportRequest(key, "status" if aid == L.STATUS else "diagnose"),
                             "Reading the status…" if aid == L.STATUS else "Running diagnostics…")
        elif aid in (L.FG_INPUT, L.FSR4):
            self._switch(aid, game)
        elif aid in JOB_OF:
            self._start_action(aid, game)

    def _switch(self, aid: str, game) -> None:
        """Pick another input or FSR4 DLL, then run the ordinary Save Changes plan for that one field."""
        field_name, options, heading = (
            ("fg_input", game.input_options, "Switch Frame Generation Input") if aid == lifecycle.FG_INPUT else
            ("fsr4", game.fsr4_options, "Change FSR4 DLL"))
        draft = self.state.draft(game.key)
        if draft is None:
            return
        if self.state.is_dirty(game.key):
            self._refresh_status("Save or discard your other changes first.")
            return
        current = getattr(draft, field_name)
        choices = [o for o in options if o.enabled and o.value != current]
        if not choices:
            return
        row = self.pick_prompt(f"{heading} for {game.title}", [o.label for o in choices])
        if row is None:
            return
        self.state.set_draft(game.key, field_name, choices[row].value)
        if self._start_action(lifecycle.SAVE, game):
            self._switching = True
        else:
            self.state.restore(game.key)
            self.refresh()

    def _start_action(self, aid: str, game) -> bool:
        key = game.key
        operation = JOB_OF[aid]
        if self.demo or self._is_busy():
            return False
        if aid in (lifecycle.SETUP, lifecycle.SAVE, lifecycle.PREVIEW):
            payload = GameChange(key, self.state.draft(key))
        elif aid == lifecycle.UPDATE_A:
            known = self._known_updates
            items = tuple((i.component, i.version) for i in (known.games if known and known.live else ())
                          if i.game_key == key and i.status == "update" and i.version)
            payload = UpdateGame(key, items)
        else:
            payload = GameChange(key)
        self._last_action = aid
        return self._game_job(operation, payload, aid)

    def _retry(self, aid: str) -> None:
        game = self.state.selected
        if game is not None and aid:
            self.banners.pop(game.key, None)
            self._dispatch(aid)

    def _dismiss_banner(self) -> None:
        game = self.state.selected
        if game is not None:
            self.banners.pop(game.key, None)
            self._render_games()

    def _failure_for(self, key: str | None) -> str:
        return self._failures.get(key, ("", ""))[0]

    def _failure_report(self, key: str | None) -> str:
        summary, exact = self._failures.get(key, ("", ""))
        return f"{summary}\nExact reason: {exact}" if exact else summary

    def _game_job(self, operation, payload, aid: str = ""):
        self._failures.pop(payload.key, None)
        # The clicked action is about to disable or disappear. Park focus on the game list first, or Qt
        # hands it to the next control (a setting, where an arrow key would change the value).
        self.games.list.setFocus(Qt.FocusReason.OtherFocusReason)
        try:
            request = self.worker.submit(operation, payload)
        except RuntimeError as exc:
            log.exception("Could not submit %s", operation)
            reason = f"Could not start the change: {exc}"
            self._failures[payload.key] = (reason, str(exc))
            self.banners[payload.key] = ("bad", f"Not completed. {reason}", aid)
            self.refresh(reason)
            self._show_game_error(reason, str(exc))
            return False
        self._jobs[request] = operation
        self._active = request
        self._game_key = payload.key
        self.banners[payload.key] = ("warn", (WORKING.get(aid) or "Working…") + " Please wait.", "")
        self.refresh("Preparing preview…")
        return True

    def _report_job(self, operation: str, payload, message: str) -> None:
        if self.demo or self._is_busy():
            return
        try:
            request = self.worker.submit(operation, payload)
        except RuntimeError as exc:
            self._refresh_status(f"Could not start: {exc}")
            return
        self._jobs[request] = operation
        self.refresh(message)

    def _evidence(self) -> None:
        game = self.state.selected
        if game is not None:
            self.show_evidence(game)

    def _default_show_evidence(self, game) -> None:
        dialog = EvidenceDialog(game, self, failure=self._failure_report(game.key),
                                stale=self._stale_snapshot)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _default_show_report(self, report) -> None:
        dialog = ReportDialog(report, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        self._report_dialog = dialog

    # ---------------------------------------------------------------- updates

    def _update_from_page(self, key: str) -> None:
        """Update… on the Updates page: open that game, then run the same previewed update."""
        if self.state.game(key) is None:
            return
        self.state.filter = "all"
        self.state.select(key)
        self._show_page(0)
        self.refresh()
        self._dispatch(lifecycle.UPDATE_A)

    def _update_all(self) -> None:
        keys = [g.key for g in sorted(self.state.snapshot.games, key=lambda g: g.title.casefold())
                if self.state.base_of(g) == lifecycle.UPDATE]
        if not keys or self._is_busy():
            return
        self._queue = keys[1:]
        self._start_update(keys[0])

    def _start_update(self, key: str) -> None:
        game = self.state.game(key)
        if game is None:
            self._advance_queue()
            return
        self.state.select(key)
        self._start_action(lifecycle.UPDATE_A, game)

    def _advance_queue(self) -> None:
        while self._queue:
            key = self._queue.pop(0)
            game = self.state.game(key)
            if game is not None and self.state.base_of(game) == lifecycle.UPDATE:
                self._start_update(key)
                return

    def _update_component(self, request) -> None:
        """One explicit component update by name (kept for callers that name the component)."""
        key = str(getattr(request, "key", "") or "")
        game = self.state.game(key)
        if self.demo or self._closing or self._is_busy():
            return
        if game is None or not game.write_enabled:
            self._refresh_status("Component updates are locked here; nothing was changed")
            return
        if self._game_job("update_component", request, lifecycle.UPDATE_A):
            self._update_request = request

    # ---------------------------------------------------------------- scanning

    def _scan_clicked(self) -> None:
        if not self.demo and self.phase == "loading":
            self.cancel_scan()
        else:
            self.scan()

    def _scan_shortcut(self) -> None:
        if self.phase != "loading":
            self.scan()

    def scan(self) -> None:
        if self.demo:
            self.state.load(self._demo_snapshot())
            self.refresh(message="Scan finished: demo data, no folders were read")
            return
        if self.phase == "loading" or self._is_busy():
            return
        try:
            request = self.worker.submit("scan")
        except RuntimeError as exc:
            self.phase, self.error = "error", str(exc)
        else:
            self._active = request
            self._jobs[request] = "scan"
            self.phase, self.error, self._cancelling = "loading", "", False
        self.refresh()

    def _initial_scan(self) -> None:
        self._auto_scan_pending = False
        self.scan()

    def refresh_updates(self, automatic: bool = False) -> None:
        """Read upstream releases once; no manifest or game write, and no duplicate when busy."""
        if self.demo or self._closing or self._updates_running() or self._is_busy():
            return  # one refresh at a time; unrelated work still does not block the check
        self._auto_updates_pending = False
        try:
            # Read-only checks get their own lane so Scan, library edits and closing keep working
            # while the network is slow or unreachable. Older/fake workers keep the serial path.
            submit = getattr(self.worker, "submit_background", None) or self.worker.submit
            request = submit("check_updates")
        except RuntimeError as exc:
            self._refresh_status(f"Could not check upstream: {exc}")
            return
        self._jobs[request] = "check_updates"
        self._refresh_pages()
        self._refresh_status("Checking component releases in the background…" if automatic
                             else "Checking upstream component releases…")

    def _after_scan(self) -> None:
        """Start the one launch-time upstream check only after the initial scan has settled."""
        if self._auto_updates_pending:
            self._auto_updates_pending = False
            self.refresh_updates(automatic=True)

    def cancel_scan(self) -> None:
        if self._active is not None and not self._cancelling:
            self._cancelling = True
            self.worker.cancel(self._active)
            self.refresh(message="Cancelling…")

    def _completed(self, outcome) -> None:
        operation = self._jobs.pop(outcome.request_id, None)
        if operation == "check_updates":
            self._check_completed(outcome)
            return
        if operation in GAME_OPERATIONS:
            self._game_completed(operation, outcome)
            return
        if operation in REPORT_OPERATIONS:
            self._report_completed(operation, outcome)
            return
        if operation in ("add_root", "remove_root", "add_game", "set_executable", "save_settings"):
            self._change_completed(outcome)
            return
        if operation and operation.startswith("sgdb_"):
            try:
                self._sgdb_completed(operation, outcome)
            finally:
                # A SteamGridDB action disables global controls when it starts. Its completion
                # (ok, rejected, network error, save failure or exception) must restore them.
                self._refresh_controls()
                self.settings_page.set_busy(self._is_busy())
                self._show_known_updates()  # keep the known comparison, not a stale rescan snapshot
            return
        if outcome.request_id != self._active:
            return  # a stale or superseded request
        self._active, self._cancelling = None, False
        note, self._change_note = self._change_note, ""
        message = ""
        if outcome.status == "ok":
            self.state.load(outcome.report.snapshot)
            self._scan_confirmed = True
            self._merge_live_updates()
            self._known_updates = self._known_update_status(self._known_updates)
            self.scan_errors = tuple(outcome.report.errors)
            self.phase, self.error = "ready", ""
            self._stale_snapshot = False
            if self.state.selected_key is None and not self.demo:
                visible = self.state.visible()
                if visible:  # first look at the library, or the selected game left it
                    self.state.select(visible[0].key)
            if self._pending_banner is not None:
                key, tone, text, retry = self._pending_banner
                self._pending_banner = None
                if self.state.game(key) is not None:
                    self.banners[key] = (tone, text + " Confirmed by a fresh scan.", retry)
            message = f"{note}  ·  Scan finished" if note else "Scan finished"
        elif outcome.status == "cancelled":
            self.phase = "ready" if self.state.snapshot.games else "idle"
            message = "Scan cancelled; showing the previous results" if self.state.snapshot.games else "Scan cancelled"
        else:  # error | blocked: keep the previous results, never invent new ones
            self.phase, self.error = "error", outcome.error or outcome.status
            message = f"Scan failed: {self.error}"
        self.refresh(message=message)
        if not self._first_focus_done and self.state.snapshot.games:
            self._first_focus_done = True
            QTimer.singleShot(0, self._initial_focus)
        self._after_scan()
        if self._queue and not self._is_busy():
            self._advance_queue()
        elif (self._batch or self._batch_done) and not self._is_busy():
            if self._batch:
                self._next_batch()
            else:
                self._finish_batch()
                self._batch_done = []

    def _initial_focus(self) -> None:
        focused = QApplication.focusWidget()
        if focused is None or focused is self or focused in self.title_bar.tab_buttons.values():
            self.games.focus_initial()

    def _check_completed(self, outcome) -> None:
        report = outcome.report if outcome.status == "ok" else None
        # live_status also returns a normal-looking result when upstream could not be read
        # (live=False, with the failure in error/details). That is a failed check, not a
        # current comparison, so it must never replace or clear the known update state.
        if report is not None and getattr(report, "live", False):
            self._known_updates = self._known_update_status(report)
            self._updates_error = ""
            self.state.snapshot = replace(self.state.snapshot, updates=self._known_updates)
            self._merge_live_updates()
            self.refresh(message=self._known_updates.summary)
        else:
            reason = (str(getattr(report, "error", "") or outcome.error or outcome.status)
                      if report is not None else (outcome.error or outcome.status))
            self._updates_error = reason
            if self._known_updates is not None:
                self.refresh(message="Upstream check failed; showing the last known component state")
            else:
                status = report if report is not None else LocalStatus(
                    False, "Upstream component releases could not be read. Nothing was changed.",
                    (f"Upstream check failed: {reason}",))
                self.state.snapshot = replace(self.state.snapshot, updates=status)
                self.refresh(message="Upstream check failed; nothing was changed")

    def _game_completed(self, operation: str, outcome) -> None:
        self._active = None
        request = self._update_request if operation == "update_component" else None
        self._update_request = None
        key, aid = self._game_key, self._last_action
        result = outcome.report
        reason = str(getattr(result, "message", "") or outcome.error or outcome.status)
        ok = outcome.status == "ok" and bool(getattr(result, "ok", False))
        written = bool(getattr(result, "written", False))
        self.banners.pop(key, None)
        queue_continues = bool(self._queue)
        switching, self._switching = self._switching, False
        if switching and not (ok and written):
            self.state.restore(key)  # an unconfirmed switch must not linger as an unsaved edit
            aid = ""  # nothing left for Retry to save
        if ok and written:
            if request is not None:
                self._known_updates = without_applied_update(self._known_updates, request)
            if operation == "update_game":
                self._known_updates = without_game_updates(self._known_updates, key)
            if self._known_updates is not None:
                self.state.snapshot = replace(self.state.snapshot, updates=self._known_updates)
            self.state.restore(key)
            self._stale_snapshot = True  # only the follow-up scan can confirm the new state
            self._pending_banner = (key, "ok", reason + ".", "")
        elif ok:
            # nothing was written: a closed preview or an empty plan
            self.banners[key] = ("info", reason, "")
        elif outcome.status in ("blocked", "error"):
            reason = failure_message(outcome.error or reason, outcome.status == "blocked")
            self._failures[key] = (reason, outcome.error or "")
            self.banners[key] = ("bad", reason, aid)
            self._show_game_error(reason, outcome.error, blocked=outcome.status == "blocked")
            self._queue = []
            queue_continues = False
        elif outcome.status == "cancelled":
            reason = self._failure_for(key) or reason
            self.banners[key] = ("info", self._failure_for(key) or "Cancelled. Nothing was changed.", "")
            self._queue = []
            queue_continues = False
        else:
            self.banners[key] = ("info", reason, "")
            self._queue = []
            queue_continues = False
        self._change_note = reason
        if self._batch or self._batch_done:
            title = (self.state.game(key).title if self.state.game(key) else key)
            self._batch_done.append((title, "done" if ok else "failed" if outcome.status in ("blocked", "error")
                                     else "skipped"))
        self.scan()  # Always observe actual state after success, cancellation or rollback.
        if not queue_continues:
            self._queue = []

    def _report_completed(self, operation: str, outcome) -> None:
        report = outcome.report
        if outcome.status == "ok" and report is not None:
            self.refresh(message=report.title if getattr(report, "ok", True) else report.message)
            self.show_report(report)
        else:
            self.refresh(message=f"Could not read the report: {outcome.error or outcome.status}")

    def _change_completed(self, outcome) -> None:
        """A saved folder, executable or default: report it, then rescans to show the real result."""
        result = outcome.report
        ok = outcome.status == "ok" and bool(getattr(result, "ok", False))
        reason = str(getattr(result, "message", "") or outcome.error or "the change was not saved")
        self.settings_page.show_result(reason, ok)
        if not ok:
            self.refresh(message=f"Not saved: {reason}")
            return
        self._change_note = reason or "Saved"
        self._refresh_pages()
        self.scan()

    def _sgdb_completed(self, operation: str, outcome) -> None:
        """Report one explicit SteamGridDB action; only a local cache change triggers a rescan."""
        result = outcome.report
        ok = outcome.status == "ok" and bool(getattr(result, "ok", False))
        reason = str(getattr(result, "message", "") or outcome.error or "the action did not complete")
        page = self.settings_page
        if operation == "sgdb_accept_key":
            page.show_sgdb_key_result(reason, ok, bool(getattr(result, "transient", False)))
            page.update_sgdb_status(getattr(result, "status", None))
        elif operation == "sgdb_search":
            page.show_sgdb_search(getattr(result, "games", ()), reason, ok)
        elif operation == "sgdb_candidates":
            page.show_sgdb_artwork(getattr(result, "artwork", ()), reason, ok)
        else:
            page._set_sgdb_message(reason, ok)
            if operation in ("sgdb_clear_key", "sgdb_set_opt_in", "sgdb_save_key"):
                page.update_sgdb_status(getattr(result, "status", None))
        page.set_sgdb_busy(self._is_busy())
        self._refresh_status(f"SteamGridDB: {reason}")
        if not ok and not getattr(result, "changed", False):
            return
        if operation in ("sgdb_choose_art", "sgdb_fetch_missing"):
            self._change_note = reason or "SteamGridDB artwork updated"
            self.scan()

    def _show_game_error(self, summary: str, details: str, *, blocked: bool = False) -> None:
        if self._closing:
            return
        text = f"{details}\n\nDiagnostic log\n{log_path()}"
        if blocked:
            dialog = failure_dialog(summary, text, self, heading="Game changes were refused",
                                    sentence="The change was refused. The exact reason is listed below.",
                                    state_label="Refused", reason=details)
        else:
            dialog = failure_dialog(summary, text, self, heading="Could not complete game changes")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _notice(self, notice) -> None:
        if notice.request_id == self._active and notice.kind in ("log", "warning", "progress"):
            suffix = f" ({notice.done}/{notice.total})" if notice.kind == "progress" and notice.total else ""
            first = next(iter(notice.message.splitlines()), "")  # the status bar is one line
            self._refresh_status(first + suffix)
            if self.phase == "loading" and notice.kind in ("log", "progress") and first:
                self._scan_text = first
                self.games.scan_text.setText(first)

    def _prompt(self, prompt) -> None:
        if prompt.request_id != self._active:
            self.worker.respond(prompt, False if prompt.kind == "confirm" else None)
            return
        try:
            if prompt.kind == "confirm":
                self._pending_review = prompt.review
                answer = self.confirm_prompt(prompt.message) is True
            else:
                answer = self.pick_prompt(prompt.message, prompt.options)
        except Exception as exc:
            self.worker.cancel(prompt.request_id)
            log.exception("Could not show the decision for request %s", prompt.request_id)
            reason = f"Could not show the decision: {exc}"
            if self._jobs.get(prompt.request_id) in GAME_OPERATIONS:
                self._failures[self._game_key] = (reason, str(exc))
            self._show_game_error(reason, str(exc))
        else:
            self.worker.respond(prompt, answer)
        finally:
            self._pending_review = None

    def _default_confirm(self, message: str) -> bool:
        review = self._pending_review
        expanded = False
        if review is None:  # a plain core question without a plan: keep all of its wording reachable
            first, _, rest = message.strip().partition("\n")
            expanded = bool(rest)
            review = decision_review(action="confirm", heading="Please confirm", sentence=first,
                                     technical=message if rest else "")
        return self.confirm_review(review, expanded)

    def _default_confirm_review(self, review, expanded: bool = False) -> bool:
        title = ("Close Launcher" if review.action == "launcher" else
                 "XeMFG Helper" if review.action == "confirm" else review.heading or "Review Game Changes")
        dialog = ReviewDialog(review, self, title=title, expanded=expanded)
        try:
            return dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def _default_pick(self, message: str, options) -> int | None:
        dialog = ChoiceDialog("Make a Choice", message, options, self)
        try:
            return dialog.ask()
        finally:
            dialog.deleteLater()

    # ---------------------------------------------------------------- custom library and single game

    def _default_pick_directory(self, title: str) -> str | None:
        return QFileDialog.getExistingDirectory(self, title) or None

    def _default_pick_executable(self, title: str) -> str | None:
        return QFileDialog.getOpenFileName(self, title, "", "Programs (*.exe)")[0] or None

    def _default_pick_executable_from(self, game) -> str | None:
        labels, paths = [], []
        for path in game.executable_candidates:
            try:
                labels.append(str(Path(path).relative_to(game.install_dir)))
            except ValueError:
                labels.append(path)
            paths.append(path)
        dialog = ChoiceDialog("Choose Executable", f"Which file starts {game.title}? The choice is saved in "
                              "the app's settings. Game files are not changed.", labels, self,
                              title="Choose Executable", confirm_label="Use This Executable",
                              technical="\n".join(str(p) for p in paths))
        try:
            row = dialog.ask()
        finally:
            dialog.deleteLater()
        return None if row is None else paths[row]

    def _change(self, operation: str, payload, message: str) -> bool:
        """Submit one explicit configuration change; it never applies, installs or launches a game."""
        if self.demo or self._closing:
            return False
        if self.worker is None:
            return False
        try:
            request = self.worker.submit(operation, payload)
        except RuntimeError as exc:
            self._refresh_status(f"Not saved: {exc}")
            return False
        self._jobs[request] = operation
        if operation.startswith("sgdb_"):
            # Keep the current SteamGridDB status and games; a stale snapshot refresh would
            # disable Fetch and undo a just-toggled permission until the next scan finishes.
            self.settings_page.set_sgdb_busy(self._is_busy())
        else:
            self._refresh_pages()
            self._render_games()
        self._refresh_status(message)
        return True

    def add_library_folder(self) -> bool:
        """The one Add Game Folder entry: a folder that holds one game or a library of games."""
        if self.demo or self._is_busy():
            return False
        path = self.pick_directory("Add a game folder or a library folder")
        if not path:
            return False
        return self._change("add_root", path, "Saving the folder…")

    def add_game_folder(self) -> bool:
        return self.add_library_folder()

    def add_game_executable(self) -> bool:
        if self.demo or self._is_busy():
            return False
        path = self.pick_executable("Select a game executable")
        if not path:
            return False
        return self._change("add_game", path, "Saving the game executable…")

    def show_libraries(self) -> None:
        self._show_page(PAGES.index("Settings"))

    def _choose_executable(self) -> None:
        game = self.state.selected
        if game is None or not game.executable_candidates or self._is_busy():
            return
        path = self.pick_executable_from(game)
        if path:
            self._change("set_executable", ExecutableChoice(game.key, str(path)),
                         "Saving the executable choice…")

    def _save_settings(self, values: dict) -> None:
        change = SettingsChange(dmfg_target=values.get("dmfg_target"),
                                default_proxy=values.get("default_proxy"), fsr4=values.get("fsr4"),
                                gpu=values.get("gpu"), dmfg_mode=values.get("dmfg_mode"),
                                target_display=values.get("target_display"), target_vrr=values.get("target_vrr"))
        self._change("save_settings", change, "Saving the defaults…")

    def _remove_root(self, path: str) -> None:
        """Stopping a scan is reversible and touches no game file, but it still asks first."""
        norm = path.replace("\\", "/").rstrip("/") + "/"
        owned = sum(1 for g in self.state.snapshot.games if g.install_dir.replace("\\", "/").startswith(norm))
        review = decision_review(
            action="confirm", heading="Stop Scanning This Folder",
            sentence=(f"XeMFG will stop scanning {path}. {owned} game{'' if owned == 1 else 's'} may leave the list. "
                      "Game files and install records stay as they are. Add the folder again to see them."),
            confirm_label="Stop Scanning Folder", technical=path)
        if self.confirm_review(review):
            self._change("remove_root", path, "Removing the folder…")

    # ---------------------------------------------------------------- explicit SteamGridDB actions

    def _sgdb_accept_key(self, key: str) -> None:
        self._change("sgdb_accept_key", key, "Checking the SteamGridDB key…")

    def _sgdb_clear_key(self) -> None:
        self._change("sgdb_clear_key", None, "Removing the saved SteamGridDB key…")

    def _sgdb_opt_in(self, enabled: bool) -> None:
        self._change("sgdb_set_opt_in", bool(enabled),
                     "Saving the SteamGridDB artwork preference…")

    def _sgdb_search(self, term: str) -> None:
        self._change("sgdb_search", term, "Searching SteamGridDB…")

    def _sgdb_match(self, choice) -> None:
        self._change("sgdb_match", choice, "Saving the SteamGridDB game match…")

    def _sgdb_candidates(self, request) -> None:
        self._change("sgdb_candidates", request, "Reading SteamGridDB artwork…")

    def _sgdb_choose_art(self, choice) -> None:
        self._change("sgdb_choose_art", choice, "Downloading one SteamGridDB image…")

    def _sgdb_fetch_missing(self) -> None:
        self._change("sgdb_fetch_missing", None, "Fetching missing artwork from SteamGridDB…")

    # ---------------------------------------------------------------- closing

    def _worker_stopped(self) -> None:
        self._stopped = True
        if self._closing:
            self.close()

    def closeEvent(self, event) -> None:
        """Wait for the worker to stop, except for a background read-only update check."""
        if self._stopped:
            super().closeEvent(event)
            return
        background_only = bool(self._jobs) and all(
            operation == "check_updates" for operation in self._jobs.values())
        if background_only and not self._closing:
            # The launch check downloads nothing and changes nothing; closing must not wait on it.
            self._closing = True
            self._refresh_status("Closing…")
            self.worker.close()
            super().closeEvent(event)
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self._refresh_status("Closing: waiting for the scan to stop…")
            self.worker.close()

    # ---------------------------------------------------------------- native window frame

    def _toggle_maximized(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def _is_caption(self, pos) -> bool:
        return self.title_bar.is_caption(self.title_bar.mapFrom(self, pos))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._native is not None:
            self._native.install()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            self.title_bar.set_maximized(self.isMaximized())
        super().changeEvent(event)

    def nativeEvent(self, event_type, message):
        if self._native is not None:
            handled = self._native.handle(event_type, message)
            if handled is not None:
                return handled
        return super().nativeEvent(event_type, message)
