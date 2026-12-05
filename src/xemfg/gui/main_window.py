"""Main window over the single serial GUI worker, with explicit plan confirmation.

Demo data stays synthetic; real game actions use the corrected core backend.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QBoxLayout, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                               QStackedWidget, QStatusBar, QVBoxLayout, QWidget)

from ..core.review import decision_review
from . import frame
from .assessment import failure_message
from .contracts import (GameChange, ExecutableChoice, GuiBackend, LocalStatus, RenderGpu, SettingsChange,
                        Snapshot)
from .details import ConfigPanel, GameDetails
from .diagnostics import log, log_path
from .evidence_dialog import EvidenceDialog
from .games_table import GamesTable
from .review_dialog import ChoiceDialog, ReviewDialog, failure_dialog
from .settings_page import SettingsPage
from .state import (GamesState, eligible_update_count, fsr4_visible, project_version,
                    reconcile_updates, without_applied_update)
from .theme import C, plain_tooltip
from .title_bar import PAGES, TitleBar, app_icon

DEFAULT_SIZE = (1534, 960)
MIN_SIZE = (960, 620)
NARROW_WIDTH = 1120  # below this the details and configuration panes stack instead of clipping side by side
LOWER_HEIGHT = 320  # preferred height of the selected-game pane; the table takes the rest
NO_WRITES = "Game writes are locked here. Choices are for reference only."
DEMO_BANNER = "Demo data: these games are made up. Nothing on this computer is read or changed."
EMPTY_SNAPSHOT = Snapshot((), RenderGpu("GPU not scanned", "unknown", False))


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
        self._pending_review = None  # typed summary of the confirmation being asked right now
        self._splitter_moved = False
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
        self.state = GamesState(backend.scan() if self.demo else EMPTY_SNAPSHOT)
        # Seams: tests (or another front end) replace these; the defaults open native dialogs.
        self.pick_directory = self._default_pick_directory
        self.pick_executable = self._default_pick_executable
        self.pick_executable_from = self._default_pick_executable_from
        self.confirm_prompt = self._default_confirm
        self.pick_prompt = self._default_pick
        self.show_evidence = self._default_show_evidence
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
            self.banner.setStyleSheet(f"#demoBanner {{ background: {C['warn']}; color: #000; padding: 3px; }}")
            col.addWidget(self.banner)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._games_page())
        self.settings_page = SettingsPage()
        self.pages.addWidget(self.settings_page)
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
        marker = ("Synthetic preview data (demo mode)  ·  " if self.demo
                  else "Preview and confirm every game change  ·  ")
        self.status_right = QLabel(f"{marker}XeMFG Helper {project_version()}")
        self.status_right.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        footer_row.addWidget(self.status_left, 1)
        footer_row.addWidget(self.status_right)
        self.status.addWidget(footer, 1)
        self.setStatusBar(self.status)

        self.title_bar.page_requested.connect(self.pages.setCurrentIndex)
        self.title_bar.minimize_requested.connect(self.showMinimized)
        self.title_bar.maximize_toggled.connect(self._toggle_maximized)
        self.title_bar.close_requested.connect(self.close)
        self.settings_page.updates_section.refresh_requested.connect(self.refresh_updates)
        self.settings_page.updates_section.update_requested.connect(self._update_component)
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

    # ---------------------------------------------------------------- layout

    def _games_page(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(16, 12, 16, 12)
        col.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name, folder, executable or status")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search games")
        self.search.setToolTip("Search games (Ctrl+F)")
        self.scan_button = QPushButton("&Scan")
        self.scan_button.setToolTip("Scan for games (F5)")
        self.add_library = QPushButton("Add &library…")
        self.add_library.setToolTip("Add a folder that contains several games (Ctrl+L)")
        self.add_game = QPushButton("Add &game…")
        self.add_game.setToolTip("Add one game by its folder or .exe (Ctrl+G)")
        self.add_game.setObjectName("withMenu")
        menu = QMenu(self.add_game)
        self.add_game_folder_action = menu.addAction("Game &folder…")
        self.add_game_exe_action = menu.addAction("Game &executable…")
        self.add_game.setMenu(menu)
        self.manage_libraries = QPushButton("&Manage folders…")
        self.manage_libraries.setToolTip("Review or remove saved folders in Settings")
        top.addWidget(self.search, 1)
        for button in (self.add_library, self.add_game, self.manage_libraries, self.scan_button):
            top.addWidget(button)
        if self.demo:  # the synthetic backend has no folders to add
            self.add_library.hide()
            self.add_game.hide()
            self.manage_libraries.hide()
        col.addLayout(top)

        self.table = GamesTable()
        self.details = GameDetails()
        self.config = ConfigPanel()
        lower = QWidget()
        self.lower_row = QBoxLayout(QBoxLayout.Direction.LeftToRight, lower)
        self.lower_row.setContentsMargins(0, 0, 0, 0)
        self.lower_row.setSpacing(12)
        self.lower_row.addWidget(self.details, 1)
        self.lower_row.addWidget(self.config, 1)
        self.lower_scroll = QScrollArea()  # a small window or large text scrolls instead of clipping
        self.lower_scroll.setWidgetResizable(True)
        self.lower_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.lower_scroll.setObjectName("plain")
        lower.setObjectName("scrollBody")
        self.lower_scroll.setMinimumHeight(200)
        self.lower_scroll.setWidget(lower)
        self.empty = QLabel()
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setAccessibleName("Games list status")
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table)
        self.table_stack.addWidget(self.empty)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(self.table_stack)
        self.splitter.addWidget(self.lower_scroll)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([520, LOWER_HEIGHT])
        self.splitter.setHandleWidth(8)
        self.splitter.splitterMoved.connect(self._remember_splitter)
        col.addWidget(self.splitter, 1)

        self.search.textChanged.connect(self._search_changed)
        self.scan_button.clicked.connect(self._scan_clicked)
        self.add_library.clicked.connect(self.add_library_folder)
        self.add_game_folder_action.triggered.connect(self.add_game_folder)
        self.add_game_exe_action.triggered.connect(self.add_game_executable)
        self.manage_libraries.clicked.connect(self.show_libraries)
        self.details.evidence_requested.connect(self._evidence)
        self.details.executable_requested.connect(self._choose_executable)
        self.table.sort_requested.connect(self._sort)
        self.table.game_selected.connect(self._select)
        self.config.changed.connect(self._config_changed)
        self.config.apply_requested.connect(self._apply)
        self.config.restore_requested.connect(self._restore)
        self.config.adopt_requested.connect(self._adopt)
        QWidget.setTabOrder(self.search, self.add_library)
        QWidget.setTabOrder(self.add_library, self.add_game)
        QWidget.setTabOrder(self.add_game, self.manage_libraries)
        QWidget.setTabOrder(self.manage_libraries, self.scan_button)
        QWidget.setTabOrder(self.scan_button, self.table)
        return page

    def _shortcuts(self) -> None:
        def add(keys: QKeySequence, slot, parent: QWidget = self,
                context: Qt.ShortcutContext = Qt.ShortcutContext.WindowShortcut) -> None:
            shortcut = QShortcut(keys, parent)
            shortcut.setContext(context)
            shortcut.activated.connect(slot)

        add(QKeySequence(QKeySequence.StandardKey.Find), self._focus_search)
        add(QKeySequence(Qt.Key.Key_F5), self._scan_shortcut)
        add(QKeySequence("Ctrl+L"), self.add_library_folder)
        add(QKeySequence("Ctrl+G"), self.add_game_folder)
        for i in range(len(PAGES)):
            add(QKeySequence(f"Ctrl+{i + 1}"), lambda i=i: self._show_page(i))
        add(QKeySequence(Qt.Key.Key_Escape), self.search.clear, self.search, Qt.ShortcutContext.WidgetShortcut)

    def _focus_search(self) -> None:
        self._show_page(0)
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.title_bar.set_page(index)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_lower()
        QTimer.singleShot(0, self._size_panes)

    def _remember_splitter(self, *_args) -> None:
        self._splitter_moved = True

    def _size_panes(self) -> None:
        """Until the user drags the divider: the lower pane gets what it needs, the table the rest."""
        total = sum(self.splitter.sizes())
        if self._splitter_moved or total <= 0:
            return
        lower = min(LOWER_HEIGHT, int(total * 0.58))
        self.splitter.setSizes([total - lower, lower])

    def _layout_lower(self) -> None:
        """Side by side when wide; stacked (and scrollable) when narrow."""
        narrow = self.width() < NARROW_WIDTH
        if hasattr(self, "status_right"):
            self.status_right.setVisible(not narrow)  # the left status needs the room
        wanted = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self.lower_row.direction() != wanted:
            self.lower_row.setDirection(wanted)

    # ---------------------------------------------------------------- state -> widgets

    def refresh(self, message: str = "") -> None:
        s = self.state
        self.table.set_games(s.visible(), s.selected_key, s.sort_column, s.sort_descending)
        self._refresh_selected()
        self._refresh_empty()
        self._refresh_controls()
        self._refresh_pages()
        self._refresh_status(message)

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

    def _refresh_pages(self) -> None:
        if not hasattr(self, "settings_page"):
            return
        snapshot = self.state.snapshot
        self.settings_page.show_settings(snapshot.settings, demo=self.demo)
        self.settings_page.show_sgdb(snapshot.sgdb, snapshot.games, demo=self.demo)
        self.settings_page.set_busy(self._is_busy())
        self._show_known_updates()

    def _show_known_updates(self) -> None:
        """One source for the badge and the Updates rows, so they can never disagree."""
        snapshot = self.state.snapshot
        status = self._known_updates or snapshot.updates
        self.settings_page.show_updates(status, demo=self.demo,
                                        busy=self._is_busy() or self._updates_running())
        if self._updates_error and self._known_updates is not None:
            self.settings_page.show_updates_error(self._updates_error)
        self.title_bar.set_update_badge(eligible_update_count(self._known_updates))

    def _refresh_selected(self) -> None:
        s = self.state
        game = s.selected
        key = game.key if game else None
        self.details.show_game(game, self._failure_for(key), pending=s.is_dirty(key),
                               stale=self._stale_snapshot)
        self.config.show_game(game, s.draft(key) if key else None, s.gpu, fsr4_visible(s.gpu, game),
                              s.is_dirty(key), "" if self.demo or (game and game.write_enabled) else NO_WRITES)
        adoptable = bool(not self.demo and game and game.write_enabled and game.optiscaler.adoptable)
        self.config.adopt.setVisible(adoptable)
        self.config.adopt.setEnabled(adoptable and not self._is_busy())
        if adoptable:
            self.config.adopt.setToolTip(
                "Take over this manual XeMFG setup. Only .xemfg/state.json and the registry are "
                "written; you review the exact plan first. Existing files and OptiScaler.ini stay yours.")
        if not self.demo and game and game.write_enabled:
            self.config.apply.setEnabled(not self._is_busy() and not game.setup_blocked
                                         and (s.is_dirty(key) or not game.optiscaler.installed))
            self.config.restore.setEnabled(not self._is_busy() and game.optiscaler.installed)
            self.config.apply.setToolTip("Shows every change for you to confirm before anything is written")
            self.config.restore.setToolTip("Put the original files back and remove the setup. You confirm first.")

    def _empty_message(self) -> str:
        s = self.state
        if self.phase == "loading" and not s.snapshot.games:
            return "Scanning for games…"
        if self.phase == "error" and not s.snapshot.games:
            return f"The scan failed.\n{self.error}\nPress Scan to try again."
        if self.phase == "idle":
            return "Press Scan to look for games."
        if not s.snapshot.games:
            return ("No games were found.\nAdd a library folder or a single game, then scan again."
                    + (f"\n{len(self.scan_errors)} scan warning(s). Point at the status bar to read them."
                       if self.scan_errors else ""))
        if not s.visible():
            return f"No games match “{s.query}”."
        return ""

    def _refresh_empty(self) -> None:
        text = self._empty_message()
        self.empty.setText(text)
        self.table_stack.setCurrentWidget(self.empty if text else self.table)

    def _refresh_controls(self) -> None:
        if self.demo:
            return
        loading = self.phase == "loading"
        busy = self._is_busy()
        self.scan_button.setText("&Cancel" if loading else "&Scan")
        self.scan_button.setToolTip("Cancel the scan" if loading else "Scan for games (F5)")
        self.scan_button.setEnabled(not self._closing and not self._cancelling and (not busy or loading))
        self.config.setEnabled(not busy)
        for button in (self.add_library, self.add_game, self.manage_libraries):
            button.setEnabled(not busy)

    def _refresh_status(self, message: str = "") -> None:
        text = self.state.status_text()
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
        self.refresh()

    def _sort(self, column: int) -> None:
        self.state.sort_by(column)
        self.refresh()

    def _select(self, key: str | None) -> None:
        self.state.select(key)
        self._refresh_selected()

    def _config_changed(self, field: str, value: str | None) -> None:
        key = self.state.selected_key
        if key is None or self._is_busy() or (not self.demo and not self.state.selected.write_enabled):
            return
        self.state.set_draft(key, field, value)
        self._refresh_selected()

    def _apply(self) -> None:
        game = self.state.selected
        if game is not None and game.setup_blocked and not self._is_busy():
            # The scan snapshot still reports a setup blocker: never start a change from it.
            self._refresh_status("Blocked at the last scan; nothing was changed. "
                                 "Fix the blocker and select Scan to recheck.")
            return
        if not self.demo:
            if game is not None and game.write_enabled and not self._is_busy():
                self._game_job("apply_game", GameChange(game.key, self.state.draft(game.key)))
            elif not self._is_busy():
                self._refresh_status("Game writes are locked; nothing was changed")
            return
        draft = self.state.draft(game.key) if game else None
        if game is None or draft is None or not self.state.is_dirty(game.key):
            return
        result = self.backend.apply(game, draft)
        if result.ok:
            self.state.mark_applied(game.key)
        self.config.set_dirty(self.state.is_dirty(game.key))
        self._refresh_status(result.message)

    def _adopt(self) -> None:
        """Take over recognized manual XeMFG files: explicit, previewed and metadata-only."""
        key = self.state.selected_key
        if key is None:
            return
        if not self.demo:
            game = self.state.selected
            if game and game.write_enabled and game.optiscaler.adoptable and not self._is_busy():
                self._game_job("adopt_game", GameChange(key))
            return

    def _restore(self) -> None:
        key = self.state.selected_key
        if key is None:
            return
        if not self.demo:
            game = self.state.selected
            if game and game.write_enabled and game.optiscaler.installed and not self._is_busy():
                self._game_job("restore_game", GameChange(key))
            return
        self.state.restore(key)
        self._refresh_selected()
        self._refresh_status("Unapplied changes discarded")

    def _update_component(self, request) -> None:
        """One explicit component update from the Updates page; never automatic."""
        key = str(getattr(request, "key", "") or "")
        game = self.state.game(key)
        if self.demo or self._closing or self._is_busy():
            return
        if game is None or not game.write_enabled:
            self._refresh_status("Component updates are locked here; nothing was changed")
            return
        if self._game_job("update_component", request):
            self._update_request = request

    def _failure_for(self, key: str | None) -> str:
        return self._failures.get(key, ("", ""))[0]

    def _failure_report(self, key: str | None) -> str:
        summary, exact = self._failures.get(key, ("", ""))
        return f"{summary}\nExact reason: {exact}" if exact else summary

    def _game_job(self, operation, payload):
        self._failures.pop(payload.key, None)
        try:
            request = self.worker.submit(operation, payload)
        except RuntimeError as exc:
            log.exception("Could not submit %s", operation)
            reason = f"Could not start the change: {exc}"
            self._failures[payload.key] = (reason, str(exc))
            self._refresh_selected()
            self._refresh_status(reason)
            self._show_game_error(reason, str(exc))
            return False
        self._jobs[request] = operation
        self._active = request
        self._game_key = payload.key
        self._refresh_selected()
        self._refresh_controls()
        self._refresh_pages()
        self._refresh_status("Preparing preview…")
        return True

    def _evidence(self) -> None:
        game = self.state.selected
        if game is not None:
            self.show_evidence(game)

    def _default_show_evidence(self, game) -> None:
        dialog = EvidenceDialog(game, self, failure=self._failure_report(game.key),
                                stale=self._stale_snapshot)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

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
            self.state.load(self.backend.scan())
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
        if self.demo:
            self.settings_page.show_updates(self.state.snapshot.updates, demo=True, busy=False)
            return
        if self._closing or self._updates_running() or self._is_busy():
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
        self._refresh_controls()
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
            report = outcome.report if outcome.status == "ok" else None
            # live_status also returns a normal-looking result when upstream could not be read
            # (live=False, with the failure in error/details). That is a failed check, not a
            # current comparison, so it must never replace or clear the known update state.
            if report is not None and getattr(report, "live", False):
                self._known_updates = self._known_update_status(report)
                self._updates_error = ""
                self.state.snapshot = replace(self.state.snapshot, updates=self._known_updates)
                self._refresh_pages()
                self._refresh_status(self._known_updates.summary)
            else:
                reason = (str(getattr(report, "error", "") or outcome.error or outcome.status)
                          if report is not None else (outcome.error or outcome.status))
                self._updates_error = reason
                if self._known_updates is not None:
                    self._refresh_pages()
                    self._refresh_status("Upstream check failed; showing the last known component state")
                else:
                    status = report if report is not None else LocalStatus(
                        False, "Upstream component releases could not be read. Nothing was changed.",
                        (f"Upstream check failed: {reason}",))
                    self.settings_page.show_updates(status, demo=False, busy=False)
                    self._refresh_status("Upstream check failed; nothing was changed")
            self._refresh_controls()
            self.settings_page.set_busy(self._is_busy())
            return
        if operation in ("apply_game", "restore_game", "adopt_game", "update_component"):
            self._active = None
            request = self._update_request if operation == "update_component" else None
            self._update_request = None
            result = outcome.report
            reason = str(getattr(result, "message", "") or outcome.error or outcome.status)
            if outcome.status == "ok" and getattr(result, "ok", False):
                if request is not None:
                    self._known_updates = without_applied_update(self._known_updates, request)
                    if self._known_updates is not None:
                        self.state.snapshot = replace(self.state.snapshot, updates=self._known_updates)
                self.state.restore(self._game_key)
                self._stale_snapshot = True  # only the follow-up scan can confirm the new state
            elif outcome.status in ("blocked", "error"):
                reason = failure_message(outcome.error or reason, outcome.status == "blocked")
                self._failures[self._game_key] = (reason, outcome.error or "")
                self._show_game_error(reason, outcome.error, blocked=outcome.status == "blocked")
            elif outcome.status == "cancelled" and self._failure_for(self._game_key):
                reason = self._failure_for(self._game_key)
            self._change_note = reason
            self.scan()  # Always observe actual state after success, cancellation or rollback.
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
            self._known_updates = self._known_update_status(self._known_updates)
            self.scan_errors = tuple(outcome.report.errors)
            self.phase, self.error = "ready", ""
            self._stale_snapshot = False
            message = f"{note}  ·  Scan finished" if note else "Scan finished"
        elif outcome.status == "cancelled":
            self.phase = "ready" if self.state.snapshot.games else "idle"
            message = "Scan cancelled; showing the previous results" if self.state.snapshot.games else "Scan cancelled"
        else:  # error | blocked: keep the previous results, never invent new ones
            self.phase, self.error = "error", outcome.error or outcome.status
            message = f"Scan failed: {self.error}"
        self.refresh(message=message)
        self._after_scan()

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
        self._refresh_controls()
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
            if self._jobs.get(prompt.request_id) in ("apply_game", "restore_game", "adopt_game",
                                                      "update_component"):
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
        title = "Close launcher" if review.action == "launcher" else (
            "XeMFG Helper" if review.action == "confirm" else "Review game changes")
        dialog = ReviewDialog(review, self, title=title, expanded=expanded)
        try:
            return dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def _default_pick(self, message: str, options) -> int | None:
        dialog = ChoiceDialog("Make a choice", message, options, self)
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
        dialog = ChoiceDialog("Choose the game executable", f"Which file starts {game.title}?", labels, self,
                              title="Choose executable", confirm_label="Use this executable",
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
        self._refresh_controls()
        if operation.startswith("sgdb_"):
            # Keep the current SteamGridDB status and games; a stale snapshot refresh would
            # disable Fetch and undo a just-toggled permission until the next scan finishes.
            self.settings_page.set_sgdb_busy(self._is_busy())
        else:
            self._refresh_pages()
        self._refresh_status(message)
        return True

    def add_library_folder(self) -> bool:
        if self.demo or self._is_busy():
            return False
        path = self.pick_directory("Add a library folder to search")
        if not path:
            return False
        return self._change("add_root", path, "Saving the library folder…")

    def add_game_folder(self) -> bool:
        if self.demo or self._is_busy():
            return False
        path = self.pick_directory("Select a game folder")
        if not path:
            return False
        return self._change("add_game", path, "Saving the game folder…")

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
            self._refresh_controls()
            self._refresh_status("Closing…")
            self.worker.close()
            super().closeEvent(event)
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self._refresh_controls()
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
