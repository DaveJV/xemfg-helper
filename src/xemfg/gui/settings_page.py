"""Settings: machine-wide defaults, saved library folders, and optional SteamGridDB artwork.

SteamGridDB is off by default. Entering a key validates it once (on editing finished) and stores
it only if SteamGridDB accepts it; Clear removes it and Retry repeats a failed check. Search, match
and artwork buttons are explicit requests. No game file is changed and Apply/Restore live elsewhere
and stay disabled.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from . import focus
from .contracts import (GameEntry, SgdbArtChoice, SgdbArtRequest, SgdbArtwork, SgdbGame, SgdbMatchChoice,
                        SgdbStatus, SettingsSnapshot)
from .steamgriddb import KEY_PAGE, TERMS_PAGE
from .theme import C, plain_tooltip
from .updates_page import UpdatesSection

CONTENT_WIDTH = 1440  # cards stop growing here and the page centres them
TWO_COLUMNS = 1060  # page width from which the cards sit side by side
FIELD_WIDTH = 460
LABEL_WIDTH = 124


class SettingsPage(QWidget):
    save_requested = Signal(object)  # dmfg_target, default_proxy, fsr4, gpu
    add_root_requested = Signal()
    remove_root_requested = Signal(str)

    # Optional SteamGridDB actions. Every network action needs an explicit user action.
    sgdb_accept_key_requested = Signal(str)
    sgdb_clear_key_requested = Signal()
    sgdb_opt_in_requested = Signal(bool)
    sgdb_search_requested = Signal(str)
    sgdb_match_requested = Signal(object)
    sgdb_candidates_requested = Signal(object)
    sgdb_choose_art_requested = Signal(object)
    sgdb_fetch_missing_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._loaded: SettingsSnapshot | None = None
        self._seen = object()
        self._demo = False
        self._busy = False
        self._sgdb_games: tuple[GameEntry, ...] = ()
        self._sgdb_status: SgdbStatus | None = None
        self._sgdb_attempted: str | None = None
        self._sgdb_valid = False
        self._columns = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("plain")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll = scroll
        body = QWidget()
        body.setObjectName("scrollBody")
        centre = QHBoxLayout(body)
        centre.setContentsMargins(24, 16, 24, 16)
        centre.setSpacing(0)
        inner = QWidget()
        inner.setMaximumWidth(CONTENT_WIDTH)
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)
        centre.addStretch(1)
        centre.addWidget(inner, 100)
        centre.addStretch(1)

        heading = QLabel("Settings")
        heading.setObjectName("pageTitle")
        intro = self._muted("Saving settings never changes game files.")
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(heading)
        titles.addWidget(intro)
        col.addLayout(titles)

        self.defaults = self._panel()
        dcol = self.defaults.layout()
        dcol.addLayout(self._card_title("Defaults for new setups"))
        form = self._form()
        self.dmfg = QSpinBox()
        self.dmfg.setRange(1, 1000)
        self.dmfg.setSuffix(" FPS")
        self.dmfg.setFixedWidth(128)
        self.dmfg.setMinimumHeight(32)
        field = self.dmfg.palette()  # left to Fusion so the step arrows stay; only its colours change
        field.setColor(QPalette.ColorRole.Base, QColor(C["raised"]))
        field.setColor(QPalette.ColorRole.Window, QColor(C["border_strong"]))
        self.dmfg.setPalette(field)
        self.dmfg.setAccessibleName("Dynamic MFG target FPS")
        self.dmfg.setToolTip("The frame rate Dynamic MFG aims for")
        self.dmfg_mode = QComboBox()
        self.dmfg_mode.addItem("Automatic (selected display)", "auto")
        self.dmfg_mode.addItem("Manual target", "manual")
        self.dmfg_mode.setAccessibleName("Default DMFG target mode")
        self.target_display = QComboBox()
        self.target_display.setAccessibleName("Display for automatic DMFG target")
        self.target_vrr = QComboBox()
        for label, value in (("Auto", "auto"), ("VRR On (override)", "on"), ("VRR Off (override)", "off")):
            self.target_vrr.addItem(label, value)
        self.target_vrr.setAccessibleName("VRR state override")
        self.target_info = self._muted()
        for combo in (self.dmfg_mode, self.target_display, self.target_vrr):
            arrow = QToolButton(combo)
            arrow.setArrowType(Qt.ArrowType.DownArrow)
            arrow.setFixedSize(16, 16)
            arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            arrow.setStyleSheet("background: transparent; border: none;")
            box = QHBoxLayout(combo)
            box.setContentsMargins(0, 0, 7, 0)
            box.addStretch()
            box.addWidget(arrow)
        self.proxy = QComboBox()
        self.proxy.setAccessibleName("Default loader name")
        self.proxy.setToolTip("The DLL file name OptiScaler is loaded under")
        self.gpu = QComboBox()
        self.gpu.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.gpu.setMinimumContentsLength(24)
        self.gpu.setAccessibleName("Render GPU")
        self.gpu.setToolTip("The graphics card your games run on")
        self.fsr4 = QComboBox()
        self.fsr4.setEditable(False)
        self.fsr4.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.fsr4.setAccessibleName("Default FSR4 DLL for new installs")
        self.fsr4.setToolTip("Choose an FSR4 DLL for new setups")
        arrow = QToolButton(self.fsr4)
        arrow.setArrowType(Qt.ArrowType.DownArrow)
        arrow.setFixedSize(16, 16)
        arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        arrow.setStyleSheet("background: transparent; border: none;")
        arrow_layout = QHBoxLayout(self.fsr4)
        arrow_layout.setContentsMargins(0, 0, 7, 0)
        arrow_layout.addStretch()
        arrow_layout.addWidget(arrow)
        for widget in (self.proxy, self.fsr4):
            widget.setMaximumWidth(FIELD_WIDTH)
        self.gpu.setMaximumWidth(FIELD_WIDTH)
        self.save = QPushButton("&Save defaults")
        self.save.setObjectName("primary")
        for label, widget in (("Dynamic MFG &target", self._inline_row(self.dmfg_mode, self.dmfg)),
                              ("Auto display", self.target_display), ("VRR state", self.target_vrr), ("&Loader file name", self.proxy),
                              ("Render &GPU", self.gpu), ("FSR&4 upscaler", self.fsr4)):
            form.addRow(self._caption(label, widget), widget)
        dcol.addLayout(form)
        dcol.addWidget(self.target_info)
        self.defaults_status = self._muted(selectable=True)
        row = QHBoxLayout()
        row.addWidget(self.defaults_status, 1)
        row.addWidget(self.save)
        dcol.addLayout(row)

        self.libraries = self._panel()
        lcol = self.libraries.layout()
        lcol.addLayout(self._card_title("Library folders",
                                        "Scanned at every start. Removing a folder here deletes no files."))
        self.roots = QListWidget()
        self.roots.setAccessibleName("Saved library folders")
        self.roots.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.roots.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lcol.addWidget(self.roots)
        self.roots_empty = self._muted("No folders added yet.")
        lcol.addWidget(self.roots_empty)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.add_root = QPushButton("Add &folder…")
        self.add_root.setToolTip("Add a game folder or a folder containing several games")
        self.remove_root = QPushButton("&Remove selected")
        buttons.addWidget(self.add_root)
        buttons.addWidget(self.remove_root)
        buttons.addStretch(1)
        lcol.addLayout(buttons)

        self._sgdb_panel()
        self._updates_panel()

        self.locations = self._panel()
        loc = self.locations.layout()
        loc.addLayout(self._card_title("File locations"))
        loc_form = self._form()
        loc_form.setVerticalSpacing(4)
        self.config_path = self._value("Configuration file")
        self.data_path = self._value("Data folder")
        self.cache_path = self._value("Cache folder")
        for label, widget in (("Settings file", self.config_path), ("App data", self.data_path),
                              ("Download cache", self.cache_path)):
            loc_form.addRow(self._caption(label, widget), widget)
        loc.addLayout(loc_form)

        grid = QHBoxLayout()
        grid.setSpacing(16)
        self._left = QVBoxLayout()
        self._right = QVBoxLayout()
        for column in (self._left, self._right):
            column.setSpacing(16)
            column.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.addLayout(self._left, 1)
        grid.addLayout(self._right, 1)
        self._grid = grid
        col.addLayout(grid)
        col.addStretch(1)
        self._arrange(2)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.save.clicked.connect(self._save)
        self.add_root.clicked.connect(self.add_root_requested)
        self.remove_root.clicked.connect(self._remove)
        self.roots.itemSelectionChanged.connect(self._refresh_buttons)
        self.dmfg.valueChanged.connect(self._refresh_buttons)
        for combo in (self.dmfg_mode, self.target_display, self.target_vrr):
            combo.currentIndexChanged.connect(self._target_changed)
        self.proxy.currentIndexChanged.connect(self._refresh_buttons)
        self.gpu.currentIndexChanged.connect(self._refresh_buttons)
        self.fsr4.currentTextChanged.connect(self._refresh_buttons)
        QWidget.setTabOrder(self.dmfg, self.proxy)
        QWidget.setTabOrder(self.proxy, self.gpu)
        QWidget.setTabOrder(self.gpu, self.fsr4)
        QWidget.setTabOrder(self.fsr4, self.save)
        QWidget.setTabOrder(self.save, self.roots)
        QWidget.setTabOrder(self.roots, self.add_root)
        QWidget.setTabOrder(self.add_root, self.remove_root)
        QWidget.setTabOrder(self.remove_root, self.sgdb_key)
        self._tab_order_sgdb()
        focus.guard_actions(self.save, self.add_root, self.remove_root,
                            self.sgdb_retry, self.sgdb_clear, self.sgdb_search_button,
                            self.sgdb_match, self.sgdb_find, self.sgdb_use, self.sgdb_fetch,
                            self.updates_section.refresh)
        focus.item_views(self.roots, self.sgdb_results, self.sgdb_artwork)
        focus.page_focus(self)
        QWidget.setTabOrder(self.sgdb_use, self.updates_section.refresh)
        QWidget.setTabOrder(self.updates_section.refresh, self.config_path)
        QWidget.setTabOrder(self.config_path, self.data_path)
        QWidget.setTabOrder(self.data_path, self.cache_path)
        self.show_settings(None)
        self.show_sgdb(None, ())

    # ---------------------------------------------------------------- layout

    def _arrange(self, columns: int) -> None:
        """Two balanced columns on wide windows, one column otherwise."""
        if columns == self._columns:
            return
        self._columns = columns
        for card in (self.defaults, self.libraries, self.sgdb, self.updates, self.locations):
            self._left.removeWidget(card)
            self._right.removeWidget(card)
        if columns == 2:
            placement = ((self._left, (self.defaults, self.libraries)),
                         (self._right, (self.sgdb, self.updates, self.locations)))
        else:
            placement = ((self._left,
                          (self.defaults, self.libraries, self.sgdb, self.updates, self.locations)),)
        for column, cards in placement:
            for card in cards:
                column.addWidget(card)
        self._grid.setStretch(0, 1)
        self._grid.setStretch(1, 1 if columns == 2 else 0)
        self._grid.setSpacing(16 if columns == 2 else 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange(2 if self.width() >= TWO_COLUMNS else 1)

    # ---------------------------------------------------------------- construction helpers

    @staticmethod
    def _panel() -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)  # as tall as its content
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        return panel

    @staticmethod
    def _muted(text: str = "", *, selectable: bool = False) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        if selectable:
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _card_title(self, title: str, note: str = "") -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(2)
        label = QLabel(title)
        label.setObjectName("panelTitle")
        box.addWidget(label)
        if note:
            box.addWidget(self._muted(note))
        return box

    @staticmethod
    def _form() -> QFormLayout:
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return form

    @staticmethod
    def _caption(text: str, buddy: QWidget) -> QLabel:
        caption = QLabel(text)
        caption.setObjectName("fieldLabel")
        caption.setBuddy(buddy)
        caption.setMinimumWidth(LABEL_WIDTH)
        return caption

    @staticmethod
    def _value(name: str) -> QLineEdit:
        field = QLineEdit()
        field.setObjectName("valueField")
        field.setReadOnly(True)
        field.setFrame(False)
        field.setAccessibleName(name)
        return field

    @staticmethod
    def _inline_row(*widgets) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for i, widget in enumerate(widgets):
            layout.addWidget(widget, 1 if i == 0 else 0)
        return host

    def _sgdb_panel(self) -> QFrame:
        self.sgdb = self._panel()
        col = self.sgdb.layout()
        col.addLayout(self._card_title(
            "Artwork from SteamGridDB",
            "Optional. Adds artwork for games that have none locally. Scanning never downloads anything."))
        self.sgdb_links = QLabel(
            f'<a href="{KEY_PAGE}">Get an API key</a> &nbsp;·&nbsp; <a href="{TERMS_PAGE}">Terms of use</a>')
        self.sgdb_links.setObjectName("muted")
        self.sgdb_links.setOpenExternalLinks(True)
        self.sgdb_links.setTextFormat(Qt.TextFormat.RichText)
        self.sgdb_links.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.sgdb_links.setAccessibleName("SteamGridDB key page and terms links")

        key_form = self._form()
        self.sgdb_key = QLineEdit()
        self.sgdb_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.sgdb_key.setPlaceholderText("Paste your SteamGridDB API key")
        self.sgdb_key.setAccessibleName("SteamGridDB API key")
        self.sgdb_key.setToolTip("Sent only to www.steamgriddb.com")
        self.sgdb_show = QToolButton()
        self.sgdb_show.setObjectName("inline")
        self.sgdb_show.setText("&Show")
        self.sgdb_show.setCheckable(True)
        self.sgdb_show.setAccessibleName("Show the SteamGridDB API key")
        self.sgdb_show.setEnabled(False)
        key_form.addRow(self._caption("API &key", self.sgdb_key), self._inline_row(self.sgdb_key, self.sgdb_show))
        col.addLayout(key_form)

        key_buttons = QHBoxLayout()
        key_buttons.setSpacing(8)
        self.sgdb_retry = QPushButton("&Retry check")
        self.sgdb_retry.setToolTip("Checks the key with one request to SteamGridDB")
        self.sgdb_clear = QPushButton("&Clear key")
        self.sgdb_clear.setToolTip("Removes the saved key. Downloaded images are kept.")
        key_buttons.addWidget(self.sgdb_retry)
        key_buttons.addWidget(self.sgdb_clear)
        key_buttons.addStretch(1)
        key_buttons.addWidget(self.sgdb_links)
        col.addLayout(key_buttons)
        self.sgdb_storage = self._muted()
        col.addWidget(self.sgdb_storage)
        self.sgdb_key_status = self._muted()
        self.sgdb_key_status.setAccessibleName("SteamGridDB key status")
        col.addWidget(self.sgdb_key_status)

        self.sgdb_opt_in = QCheckBox("Allow downloading missing artwork")
        self.sgdb_opt_in.setToolTip("Downloads start only when you select Fetch missing artwork")
        self.sgdb_opt_in.setAccessibleName("Allow SteamGridDB missing-artwork fetching")
        outline = self.sgdb_opt_in.palette()  # Fusion derives the box outline from these two roles
        outline.setColor(QPalette.ColorRole.Window, QColor(C["text"]))
        outline.setColor(QPalette.ColorRole.Base, QColor(C["raised_hover"]))
        self.sgdb_opt_in.setPalette(outline)
        self.sgdb_fetch = QPushButton("Fetch &missing artwork")
        self.sgdb_fetch.setToolTip("Downloads artwork for games that have no local Steam art")
        fetch_row = QHBoxLayout()
        fetch_row.setSpacing(8)
        fetch_row.addWidget(self.sgdb_opt_in)
        fetch_row.addStretch(1)
        fetch_row.addWidget(self.sgdb_fetch)
        col.addLayout(fetch_row)
        self.sgdb_fetch_info = self._muted()
        self.sgdb_fetch_info.setAccessibleName("SteamGridDB fetch availability")
        col.addWidget(self.sgdb_fetch_info)

        self.sgdb_toggle = QToolButton()
        self.sgdb_toggle.setObjectName("disclosure")
        self.sgdb_toggle.setText("Choose artwork for one game")
        self.sgdb_toggle.setCheckable(True)
        self.sgdb_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sgdb_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.sgdb_toggle.setAccessibleName("Choose artwork for one game")
        col.addWidget(self.sgdb_toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.sgdb_manual = QWidget()
        manual = QVBoxLayout(self.sgdb_manual)
        manual.setContentsMargins(0, 0, 0, 0)
        manual.setSpacing(8)
        match_form = self._form()
        self.sgdb_games = QComboBox()
        self.sgdb_games.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sgdb_games.setMinimumContentsLength(20)
        self.sgdb_games.setAccessibleName("Game to match on SteamGridDB")
        self.sgdb_search = QLineEdit()
        self.sgdb_search.setPlaceholderText("Name to search for")
        self.sgdb_search.setAccessibleName("SteamGridDB search text")
        self.sgdb_search_button = QPushButton("S&earch")
        match_form.addRow(self._caption("G&ame", self.sgdb_games), self.sgdb_games)
        match_form.addRow(self._caption("Search &name", self.sgdb_search),
                          self._inline_row(self.sgdb_search, self.sgdb_search_button))
        manual.addLayout(match_form)
        self.sgdb_results = QListWidget()
        self.sgdb_results.setAccessibleName("SteamGridDB game results")
        manual.addWidget(self.sgdb_results)
        self.sgdb_match = QPushButton("Use selected matc&h")
        self.sgdb_match.setToolTip("Remembers which SteamGridDB entry belongs to this game")
        match_row = QHBoxLayout()
        match_row.addStretch(1)
        match_row.addWidget(self.sgdb_match)
        manual.addLayout(match_row)

        art_form = self._form()
        self.sgdb_kind = QComboBox()
        self.sgdb_kind.addItem("Portrait (600×900)", "portrait")
        self.sgdb_kind.addItem("Header (460×215)", "header")
        self.sgdb_kind.setAccessibleName("Artwork kind")
        self.sgdb_find = QPushButton("F&ind artwork")
        self.sgdb_find.setToolTip("Lists images for the matched game")
        art_form.addRow(self._caption("Artwork t&ype", self.sgdb_kind),
                        self._inline_row(self.sgdb_kind, self.sgdb_find))
        manual.addLayout(art_form)
        self.sgdb_artwork = QListWidget()
        self.sgdb_artwork.setAccessibleName("SteamGridDB artwork results")
        manual.addWidget(self.sgdb_artwork)
        self.sgdb_use = QPushButton("&Use selected artwork")
        self.sgdb_use.setToolTip("Downloads this image and uses it instead of the local one")
        art_row = QHBoxLayout()
        art_row.addStretch(1)
        art_row.addWidget(self.sgdb_use)
        manual.addLayout(art_row)
        self.sgdb_manual.setVisible(False)
        self.sgdb_results.setVisible(False)
        self.sgdb_artwork.setVisible(False)
        col.addWidget(self.sgdb_manual)

        self.sgdb_status = self._muted(selectable=True)
        self.sgdb_status.setAccessibleName("SteamGridDB status")
        col.addWidget(self.sgdb_status)

        self.sgdb_toggle.toggled.connect(self._toggle_manual)
        self.sgdb_show.toggled.connect(self._toggle_key)
        self.sgdb_key.textChanged.connect(self._key_text_changed)
        self.sgdb_key.editingFinished.connect(self._key_edited)
        self.sgdb_retry.clicked.connect(self._retry_key)
        self.sgdb_clear.clicked.connect(self._clear_key)
        self.sgdb_opt_in.toggled.connect(self._opt_in)
        self.sgdb_games.currentIndexChanged.connect(self._game_changed)
        self.sgdb_search_button.clicked.connect(self._search)
        self.sgdb_search.returnPressed.connect(self._search)
        self.sgdb_match.clicked.connect(self._match)
        self.sgdb_find.clicked.connect(self._find_art)
        self.sgdb_use.clicked.connect(self._use_art)
        self.sgdb_fetch.clicked.connect(self.sgdb_fetch_missing_requested)
        self.sgdb_results.itemSelectionChanged.connect(self._refresh_buttons)
        self.sgdb_artwork.itemSelectionChanged.connect(self._refresh_buttons)
        return self.sgdb

    def _updates_panel(self) -> QFrame:
        self.updates = self._panel()
        col = self.updates.layout()
        col.addLayout(self._card_title(
            "Updates", "Checks component releases upstream. Nothing changes until you confirm an update."))
        self.updates_section = UpdatesSection()
        col.addWidget(self.updates_section)
        return self.updates

    def show_updates(self, status, *, demo: bool = False, busy: bool = False) -> None:
        self.updates_section.show_status(status, demo=demo, busy=busy)

    def show_updates_error(self, message: str) -> None:
        self.updates_section.show_refresh_error(message)

    def _tab_order_sgdb(self) -> None:
        order = (self.sgdb_key, self.sgdb_show, self.sgdb_retry, self.sgdb_clear,
                 self.sgdb_links, self.sgdb_opt_in, self.sgdb_fetch, self.sgdb_toggle, self.sgdb_games,
                 self.sgdb_search, self.sgdb_search_button, self.sgdb_results, self.sgdb_match, self.sgdb_kind,
                 self.sgdb_find, self.sgdb_artwork, self.sgdb_use)
        for first, second in zip(order, order[1:]):
            QWidget.setTabOrder(first, second)

    def _toggle_manual(self, shown: bool) -> None:
        self.sgdb_toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.sgdb_manual.setVisible(shown)

    @staticmethod
    def _fit_list(widget: QListWidget, minimum: int = 1, maximum: int = 6) -> None:
        """A list is as tall as its entries (within limits) and hidden when it has none."""
        count = widget.count()
        widget.setVisible(count > 0)
        if count:
            row = max(widget.sizeHintForRow(0), 24)
            widget.setFixedHeight(row * min(max(count, minimum), maximum) + 12)

    # ---------------------------------------------------------------- data in

    def show_settings(self, settings: SettingsSnapshot | None, *, demo: bool = False) -> None:
        """Fill the page; the same snapshot does not reset edits made since it arrived."""
        if settings == self._seen and demo == self._demo:
            return
        self._seen = settings
        self._demo = demo
        self._loaded = settings
        editable = settings is not None and not demo
        for widget in (self.defaults, self.libraries):
            widget.setEnabled(editable)
        if settings is not None and not demo:
            self.dmfg.setValue(settings.dmfg_target)
            for combo in (self.dmfg_mode, self.target_display, self.target_vrr):
                combo.blockSignals(True)
            self.dmfg_mode.setCurrentIndex(self.dmfg_mode.findData(settings.dmfg_mode))
            self.target_vrr.setCurrentIndex(self.target_vrr.findData(settings.target_vrr))
            self.target_display.clear()
            self.target_display.addItem("Primary display", "")
            for screen in settings.displays:
                self.target_display.addItem(f"{screen.name} ({screen.hz:g} Hz)", screen.name)
            if settings.target_display and self.target_display.findData(settings.target_display) < 0:
                self.target_display.addItem("Saved display (unavailable)", settings.target_display)
            self.target_display.setCurrentIndex(max(0, self.target_display.findData(settings.target_display)))
            for combo in (self.dmfg_mode, self.target_display, self.target_vrr):
                combo.blockSignals(False)
            self._target_changed()
            self._set_combo(self.proxy, settings.proxy_options or (settings.default_proxy,),
                            settings.default_proxy)
            self.gpu.blockSignals(True)
            self.gpu.clear()
            self.gpu.addItem("Automatic (no saved choice)", "")
            for label, slot in settings.gpu_options:
                self.gpu.addItem(label, slot)
            index = self.gpu.findData(settings.gpu)
            if index < 0 and settings.gpu:
                self.gpu.addItem(settings.gpu, settings.gpu)
                index = self.gpu.count() - 1
            self.gpu.setCurrentIndex(index if index >= 0 else 0)
            self.gpu.blockSignals(False)
            self.fsr4.blockSignals(True)
            self.fsr4.clear()
            for option in settings.fsr4_options:
                self.fsr4.addItem(option.label, option.value)
                self.fsr4.setItemData(self.fsr4.count() - 1, option.tooltip, Qt.ItemDataRole.ToolTipRole)
            value = settings.fsr4
            if self.fsr4.findData(value) < 0:
                aliases = {"exact-l": "4.1.2l-exact", "lossy-l": "4.1.2l-lossy",
                           "exact": "exact", "lossy": "lossy"}
                mapped = "cyboman:" + aliases[value] if value in aliases else value
                index = self.fsr4.findData(mapped)
                if index >= 0:
                    self.fsr4.setItemData(index, value)
                else:
                    self.fsr4.addItem("Saved choice (currently unavailable)", value)
            self.fsr4.setCurrentIndex(self.fsr4.findData(value))
            self.fsr4.blockSignals(False)
        else:
            self.dmfg.setValue(self.dmfg.minimum())
            for combo in (self.proxy, self.gpu, self.fsr4):
                combo.blockSignals(True)
                combo.clear()
                combo.blockSignals(False)
        self.roots.clear()
        for root in (settings.roots if settings is not None and not demo else ()):
            item = QListWidgetItem(root)
            item.setData(Qt.ItemDataRole.UserRole, root)
            item.setToolTip(plain_tooltip(root))
            self.roots.addItem(item)
        self._fit_list(self.roots, minimum=2, maximum=7)
        self.roots_empty.setVisible(not self.roots.count())
        for field, value in ((self.config_path, getattr(settings, "config_path", "")),
                             (self.data_path, getattr(settings, "data_path", "")),
                             (self.cache_path, getattr(settings, "cache_path", ""))):
            field.setText(value or "")
            field.setCursorPosition(0)
            field.setToolTip(plain_tooltip(value or ""))
        if demo:
            self.defaults_status.setText("Demo mode: settings are not read or saved.")
        elif settings is None:
            self.defaults_status.setText("Settings are unavailable in this build.")
        else:
            self.defaults_status.setText("")
        self._refresh_buttons()

    def show_sgdb(self, status: SgdbStatus | None, games=(), *, demo: bool = False,
                  error: str = "") -> None:
        """Local status only: no network call is made here."""
        self._sgdb_status = status
        self._sgdb_games = tuple(games)
        self._demo = self._demo or demo
        if demo:
            self.sgdb.setEnabled(False)
            self.sgdb_status.setText("Demo mode: no key is read and no network request is made.")
            self.sgdb_storage.setText("")
            self.sgdb_key_status.setStyleSheet("")
            self.sgdb_key_status.setText("")
            self.sgdb_key_status.setVisible(False)
            self._sgdb_valid = False
            return
        self.sgdb.setEnabled(True)
        self.sgdb_games.blockSignals(True)
        current = self.sgdb_games.currentData()
        self.sgdb_games.clear()
        for game in self._sgdb_games:
            self.sgdb_games.addItem(game.title, game.key)
        index = self.sgdb_games.findData(current)
        if index >= 0:
            self.sgdb_games.setCurrentIndex(index)
        self.sgdb_games.blockSignals(False)
        if status is None:
            self.sgdb_storage.setText("SteamGridDB local status is unavailable in this build.")
            self.sgdb_opt_in.blockSignals(True)
            self.sgdb_opt_in.setChecked(False)
            self.sgdb_opt_in.blockSignals(False)
        else:
            self._apply_sgdb_status(status)
        if error:
            self.sgdb_key_status.setStyleSheet(f"color: {C['warn']};")
            self.sgdb_key_status.setText(error)
            self.sgdb_key_status.setVisible(True)
        elif self._sgdb_valid:
            self.sgdb_key_status.setStyleSheet(f"color: {C['ok']};")
            self.sgdb_key_status.setText("Valid")
            self.sgdb_key_status.setVisible(True)
        else:
            self._sgdb_valid = False
            self.sgdb_key_status.setStyleSheet("")
            self.sgdb_key_status.setText("")
            self.sgdb_key_status.setVisible(False)
        self.sgdb_status.setText("")
        self._refresh_buttons()

    def update_sgdb_status(self, status: SgdbStatus | None) -> None:
        """Apply the status an explicit key/permission action returned, without waiting for a scan."""
        if status is None or self._demo:
            return
        self._sgdb_status = status
        self._apply_sgdb_status(status)
        self._refresh_buttons()

    def _apply_sgdb_status(self, status: SgdbStatus) -> None:
        self.sgdb_storage.setText(
            ("Key saved" if status.key_present else "No saved key")
            + f"  ·  Storage: {status.storage}  ·  Cached images: {status.cached}")
        self.sgdb_opt_in.blockSignals(True)
        self.sgdb_opt_in.setChecked(bool(status.opt_in))
        self.sgdb_opt_in.blockSignals(False)

    def _missing_artwork_games(self) -> bool:
        return any(not game.art_portrait or not game.art_header for game in self._sgdb_games)

    def show_sgdb_search(self, games, message: str = "", ok: bool = True) -> None:
        self.sgdb_results.clear()
        for game in games or ():
            item = QListWidgetItem(f"{game.name}" + (" · verified" if game.verified else ""))
            item.setData(Qt.ItemDataRole.UserRole, game)
            item.setToolTip(f"SteamGridDB game ID {game.id}")
            self.sgdb_results.addItem(item)
        self._fit_list(self.sgdb_results, minimum=2)
        self._set_sgdb_message(message, ok)

    def show_sgdb_artwork(self, artwork, message: str = "", ok: bool = True) -> None:
        self.sgdb_artwork.clear()
        for art in artwork or ():
            item = QListWidgetItem(art.label)
            item.setData(Qt.ItemDataRole.UserRole, art)
            item.setToolTip(plain_tooltip(art.url))
            self.sgdb_artwork.addItem(item)
        self._fit_list(self.sgdb_artwork, minimum=2)
        self._set_sgdb_message(message, ok)

    def _set_sgdb_message(self, message: str, ok: bool = True) -> None:
        self.sgdb_status.setText(message or "")
        self._refresh_buttons()

    def set_sgdb_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_buttons()

    @staticmethod
    def _set_combo(combo: QComboBox, options, value: str, *, editable: bool = False) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItems([str(o) for o in options])
        combo.setEditable(editable)
        index = combo.findText(str(value))
        if index < 0 and value:
            combo.addItem(str(value))
            index = combo.count() - 1
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_buttons()

    def show_result(self, message: str, ok: bool = True) -> None:
        """Report the last save without implying a game change."""
        self.defaults_status.setText(message or ("Saved" if ok else "Not saved"))

    # ---------------------------------------------------------------- actions

    def _target_changed(self, *_args) -> None:
        from types import SimpleNamespace
        from .production import display_target
        self.dmfg.setEnabled(self.dmfg_mode.currentData() == "manual")
        self.dmfg.setVisible(self.dmfg_mode.currentData() == "manual")
        if self._loaded is not None:
            _, detail = display_target(SimpleNamespace(target_display=self.target_display.currentData(),
                                               target_vrr=self.target_vrr.currentData()), self._loaded.displays)
            self.target_info.setText(detail)
        self._refresh_buttons()

    def values(self) -> dict:
        gpu = self.gpu.currentData()
        return {"dmfg_mode": self.dmfg_mode.currentData(), "target_display": self.target_display.currentData(),
                "target_vrr": self.target_vrr.currentData(), "dmfg_target": self.dmfg.value(), "default_proxy": self.proxy.currentText().strip(),
                "fsr4": self.fsr4.currentData(), "gpu": "" if gpu is None else str(gpu)}

    def _dirty(self) -> bool:
        if self._loaded is None or self._demo:
            return False
        values = self.values()
        return (values["dmfg_mode"] != self._loaded.dmfg_mode
                or values["target_display"] != self._loaded.target_display
                or values["target_vrr"] != self._loaded.target_vrr
                or values["dmfg_target"] != self._loaded.dmfg_target
                or values["default_proxy"] != self._loaded.default_proxy
                or values["fsr4"] != self._loaded.fsr4
                or values["gpu"] != self._loaded.gpu)

    def _save(self) -> None:
        if self._loaded is None or self._busy:
            return
        self.defaults_status.setText("Saving…")
        self.save_requested.emit(self.values())

    def _remove(self) -> None:
        item = self.roots.currentItem()
        if item is not None and not self._busy:
            self.remove_root_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))

    # ---------------------------------------------------------------- SteamGridDB actions

    def _toggle_key(self, shown: bool) -> None:
        reveal = bool(shown) and bool(self.sgdb_key.text())
        if shown and not reveal:
            self.sgdb_show.blockSignals(True)
            self.sgdb_show.setChecked(False)
            self.sgdb_show.blockSignals(False)
        self.sgdb_key.setEchoMode(QLineEdit.EchoMode.Normal if reveal else QLineEdit.EchoMode.Password)
        self.sgdb_show.setText("&Hide" if reveal else "&Show")
        self.sgdb_show.setAccessibleName(
            "Hide the SteamGridDB API key" if reveal else "Show the SteamGridDB API key")

    def _key_text_changed(self) -> None:
        """The reveal control only exists while there is text to reveal."""
        can_reveal = bool(self.sgdb_key.text())
        self.sgdb_show.setEnabled(can_reveal)
        if not can_reveal and self.sgdb_show.isChecked():
            self.sgdb_show.blockSignals(True)
            self.sgdb_show.setChecked(False)
            self.sgdb_show.blockSignals(False)
            self._toggle_key(False)

    def _key_edited(self) -> None:
        """One check when editing finishes (focus loss or Enter), never per keystroke."""
        text = self.sgdb_key.text().strip()
        if self._busy or not text or text == self._sgdb_attempted:
            return
        self._start_key_check(text)

    def _retry_key(self) -> None:
        text = self.sgdb_key.text().strip()
        if self._busy:
            return
        if not text:
            self._set_sgdb_message("Enter a SteamGridDB API key first.", ok=False)
            return
        self._start_key_check(text)

    def _start_key_check(self, text: str) -> None:
        self._sgdb_attempted = text
        self._sgdb_valid = False
        self.sgdb_key_status.setStyleSheet(f"color: {C['text_muted']};")
        self.sgdb_key_status.setText("Checking the key…")
        self.sgdb_key_status.setVisible(True)
        self.sgdb_accept_key_requested.emit(text)

    def show_sgdb_key_result(self, message: str, ok: bool, transient: bool = False) -> None:
        """Green 'Valid' once the key was checked and saved; failures are never shown as valid."""
        if ok:
            self._sgdb_valid = True
            self.sgdb_key_status.setStyleSheet(f"color: {C['ok']};")
            self.sgdb_key_status.setText("Valid")
        else:
            self._sgdb_valid = False
            # Keep the attempted text so focus changes do not repeat a failed network request;
            # Retry or editing the text starts a new check.
            prefix = "Not saved, could not verify: " if transient else "Not saved: "
            self.sgdb_key_status.setStyleSheet(f"color: {C['warn'] if not transient else C['text_muted']};")
            self.sgdb_key_status.setText(prefix + message)
        self.sgdb_key_status.setVisible(True)
        self._refresh_buttons()

    def _clear_key(self) -> None:
        if not self._busy:
            self.sgdb_key.clear()
            self.sgdb_key_status.setStyleSheet("")
            self.sgdb_key_status.setText("")
            self.sgdb_key_status.setVisible(False)
            self._sgdb_attempted = None
            self._sgdb_valid = False
            self.sgdb_clear_key_requested.emit()

    def _opt_in(self, enabled: bool) -> None:
        if not self._busy:
            self.sgdb_opt_in_requested.emit(bool(enabled))

    def _game_changed(self, *_args) -> None:
        for results in (self.sgdb_results, self.sgdb_artwork):
            results.clear()
            self._fit_list(results)
        game = self._selected_game()
        if game is not None:
            self.sgdb_search.setText(game.title)

    def _selected_game(self) -> GameEntry | None:
        key = self.sgdb_games.currentData()
        return next((g for g in self._sgdb_games if g.key == key), None)

    def _search(self) -> None:
        if self._busy:
            return
        game = self._selected_game()
        term = self.sgdb_search.text().strip() or (game.title if game else "")
        if not term:
            self._set_sgdb_message("Choose a game or type a name to search.", ok=False)
            return
        self.sgdb_search_requested.emit(term)

    def _match(self) -> None:
        game = self._selected_game()
        item = self.sgdb_results.currentItem()
        if game is None or item is None or self._busy:
            self._set_sgdb_message("Choose a library game and a SteamGridDB result first.", ok=False)
            return
        found = item.data(Qt.ItemDataRole.UserRole)
        self.sgdb_match_requested.emit(SgdbMatchChoice(game.key, int(found.id), str(found.name)))

    def _find_art(self) -> None:
        game = self._selected_game()
        if game is None or self._busy:
            self._set_sgdb_message("Choose a library game first.", ok=False)
            return
        self.sgdb_candidates_requested.emit(SgdbArtRequest(game.key, str(self.sgdb_kind.currentData())))

    def _use_art(self) -> None:
        game = self._selected_game()
        item = self.sgdb_artwork.currentItem()
        if game is None or item is None or self._busy:
            self._set_sgdb_message("Choose a library game and an artwork result first.", ok=False)
            return
        art: SgdbArtwork = item.data(Qt.ItemDataRole.UserRole)
        self.sgdb_choose_art_requested.emit(SgdbArtChoice(game.key, art.kind, art.url, art.id))

    def _refresh_buttons(self, *_args) -> None:
        editable = self._loaded is not None and not self._demo and not self._busy
        self.save.setEnabled(editable and self._dirty())
        self.add_root.setEnabled(editable)
        self.remove_root.setEnabled(editable and self.roots.currentItem() is not None)
        key_actions = not self._demo and not self._busy
        library_actions = key_actions and self._sgdb_status is not None and bool(self._sgdb_games)
        has_key = self._sgdb_status is not None and self._sgdb_status.key_present
        opt_in = self._sgdb_status is not None and self._sgdb_status.opt_in
        eligible = bool(self._sgdb_games) and self._missing_artwork_games()
        for button in (self.sgdb_retry, self.sgdb_clear):
            button.setEnabled(key_actions)
        for button in (self.sgdb_search_button, self.sgdb_match, self.sgdb_find, self.sgdb_use):
            button.setEnabled(library_actions)
        self.sgdb_opt_in.setEnabled(key_actions and self._sgdb_status is not None)
        self.sgdb_games.setEnabled(library_actions)
        self.sgdb_search.setEnabled(library_actions)
        self.sgdb_kind.setEnabled(library_actions)
        self.sgdb_fetch.setEnabled(key_actions and has_key and opt_in and eligible)
        if self._sgdb_status is None:
            self.sgdb_fetch_info.setText("")
        elif not self._sgdb_games:
            self.sgdb_fetch_info.setText("Add a game to the library first.")
        elif not has_key:
            self.sgdb_fetch_info.setText("Enter and save a valid API key to fetch missing artwork.")
        elif not opt_in:
            self.sgdb_fetch_info.setText("Allow downloading missing artwork to enable this button.")
        elif not self._missing_artwork_games():
            self.sgdb_fetch_info.setText("No library game is missing portrait or header artwork.")
        else:
            self.sgdb_fetch_info.setText("")
