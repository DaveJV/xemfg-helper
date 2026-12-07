"""The Games page (approved v2): filter rail, searchable list, and one page per selected game.

The page draws what `lifecycle.View` says and nothing else: badges, the one primary action, the
enabled state and reason of every other action. It owns no game logic. The window feeds it a
`GamesModel` after every state change and reacts to its signals.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QProgressBar, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from . import lifecycle as L
from .contracts import ChoiceOption, ConfigSelection, GameEntry, RenderGpu
from .theme import C, plain_tooltip
from .widgets import FilterButton, Row, badge, button, clear_layout, hline, label, retone, tile

NARROW = 1120


@dataclass
class GamesModel:
    games: list = field(default_factory=list)          # visible, sorted GameEntry rows
    views: dict = field(default_factory=dict)          # key -> lifecycle.View for every game
    counts: dict = field(default_factory=dict)
    filter: str = "all"
    hide_unsupported: bool = False
    query: str = ""
    total: int = 0
    selected: GameEntry | None = None
    view: L.View | None = None
    draft: ConfigSelection | None = None
    dirty: bool = False
    gpu: RenderGpu | None = None
    banner: tuple | None = None                        # (tone, text, retry action id or "")
    phase: str = "idle"                                # idle | scanning | ready | error
    scan_text: str = "Looking through your game libraries…"
    scan_error: str = ""
    busy: bool = False
    read_only: bool = False
    select_mode: bool = False
    picked: frozenset = frozenset()
    batch_note: str = ""
    batch_ok: bool = False


class _Selector(QComboBox):
    """A combo box over typed options; disabled options keep their reason as a tooltip."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(14)
        self.setMaximumWidth(440)
        self.currentIndexChanged.connect(self._sync_tooltip)

    def set_options(self, options, value: str | None) -> None:
        self.blockSignals(True)
        self.clear()
        model = self.model()
        for i, o in enumerate(options):
            self.addItem(o.label, o.value)
            self.setItemData(i, plain_tooltip(o.tooltip), Qt.ItemDataRole.ToolTipRole)
            if not o.enabled and isinstance(model, QStandardItemModel):
                model.item(i).setEnabled(False)
        idx = self.findData(value)
        self.setCurrentIndex(idx if idx >= 0 else 0 if options else -1)
        self._sync_tooltip()
        self.blockSignals(False)

    def value(self) -> str | None:
        return self.currentData()

    def _sync_tooltip(self, *_args) -> None:
        tip = self.itemData(self.currentIndex(), Qt.ItemDataRole.ToolTipRole) if self.currentIndex() >= 0 else ""
        self.setToolTip(tip or "")


def _caption(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("fieldLabel")
    lab.setMinimumWidth(170)
    return lab


def _flat_toggle_css() -> str:
    return (f"QToolButton {{ border: 1px solid transparent; background: transparent; color: {C['accent_text']}; "
            f"padding: 4px 6px; }} QToolButton:hover {{ background: {C['raised']}; }} "
            f"QToolButton:focus {{ border: 2px solid {C['focus']}; padding: 3px 5px; }}")


class GamesPage(QWidget):
    game_selected = Signal(object)
    filter_changed = Signal(str)
    query_changed = Signal(str)
    hide_toggled = Signal(bool)
    action_requested = Signal(str)
    edited = Signal(str, object)
    scan_requested = Signal()
    cancel_scan_requested = Signal()
    add_folder_requested = Signal()
    add_exe_requested = Signal()
    banner_retry = Signal(str)
    banner_dismissed = Signal()
    select_mode_toggled = Signal(bool)
    item_toggled = Signal(str)
    select_native_requested = Signal()
    batch_requested = Signal(bool)  # True: preview only

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gamesPage")
        self._model = GamesModel()
        self._shown_key: str | None = None
        self._scanning_cancel = False
        h = QHBoxLayout(self)
        h.setContentsMargins(20, 16, 20, 16)
        h.setSpacing(16)

        self.rail = QFrame()
        self.rail.setObjectName("rail")
        self.rail.setFixedWidth(184)
        rl = QVBoxLayout(self.rail)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(2)
        rl.addWidget(label("Show", "sectionLabel", wrap=False))
        self.filters: dict[str, FilterButton] = {}
        for key, name in L.FILTERS:
            b = FilterButton(key, name)
            b.clicked.connect(lambda _c=False, k=key: self.filter_changed.emit(k))
            rl.addWidget(b)
            self.filters[key] = b
        self.filters["all"].setChecked(True)
        rl.addStretch(1)
        h.addWidget(self.rail)

        self.left = QWidget()
        self.left.setFixedWidth(352)
        lv = QVBoxLayout(self.left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search games")
        self.search.setAccessibleName("Search games")
        self.search.setToolTip("Search by name, folder, executable or status (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.query_changed)
        top.addWidget(self.search, 1)
        self.view_btn = QToolButton()
        self.view_btn.setObjectName("viewMenu")
        self.view_btn.setText("View")
        self.view_btn.setProperty("hasMenuText", True)
        self.view_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        vm = QMenu(self.view_btn)
        self.act_select = vm.addAction("Select Several Games…")
        self.act_select.setObjectName("selectMode")
        self.act_select.setCheckable(True)
        self.act_select.toggled.connect(self.select_mode_toggled)
        self.act_hide = vm.addAction("Hide Unsupported Games")
        self.act_hide.setObjectName("hideUnsupported")
        self.act_hide.setCheckable(True)
        self.act_hide.toggled.connect(self.hide_toggled)
        self.view_btn.setMenu(vm)
        top.addWidget(self.view_btn)
        lv.addLayout(top)
        self.filter_combo = QComboBox()
        self.filter_combo.setObjectName("filterCombo")
        self.filter_combo.setAccessibleName("Show")
        for key, name in L.FILTERS:
            self.filter_combo.addItem(name, key)
        self.filter_combo.activated.connect(lambda _i: self.filter_changed.emit(self.filter_combo.currentData()))
        lv.addWidget(self.filter_combo)
        self.list_caption = label("", "caption", wrap=False)
        self.list_caption.setObjectName("listCaption")
        lv.addWidget(self.list_caption)
        self.scan_banner = QFrame()
        self.scan_banner.setObjectName("banner")
        retone(self.scan_banner, "warn")
        sb = QHBoxLayout(self.scan_banner)
        sb.setContentsMargins(12, 8, 12, 8)
        self.scan_banner_text = label("", "", wrap=True)
        sb.addWidget(self.scan_banner_text, 1)
        self.scan_retry = QPushButton("Retry Scan")
        self.scan_retry.setObjectName("scanRetry")
        self.scan_retry.clicked.connect(self.scan_requested)
        sb.addWidget(self.scan_retry)
        lv.addWidget(self.scan_banner)
        self.list = QListWidget()
        self.list.setObjectName("gameList")
        self.list.setAccessibleName("Games")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.currentItemChanged.connect(self._list_changed)
        self.list.itemClicked.connect(self._item_clicked)
        lv.addWidget(self.list, 1)
        self.batch_bar = QFrame()
        self.batch_bar.setObjectName("card")
        bb = QVBoxLayout(self.batch_bar)
        bb.setContentsMargins(12, 10, 12, 10)
        bb.setSpacing(8)
        self.batch_info = label("", "muted")
        self.batch_info.setObjectName("batchInfo")
        bb.addWidget(self.batch_info)
        self.sel_native = QPushButton("Select All Native FG")
        self.sel_native.setObjectName("selectNative")
        self.sel_native.clicked.connect(self.select_native_requested)
        bb.addWidget(self.sel_native)
        r2 = QHBoxLayout()
        self.batch_prev = QPushButton("Preview Selected")
        self.batch_prev.setObjectName("batchPreview")
        self.batch_prev.clicked.connect(lambda: self.batch_requested.emit(True))
        self.batch_go = QPushButton("Set Up Selected…")
        self.batch_go.setObjectName("batchSetup")
        self.batch_go.clicked.connect(lambda: self.batch_requested.emit(False))
        r2.addWidget(self.batch_prev)
        r2.addWidget(self.batch_go)
        bb.addLayout(r2)
        lv.addWidget(self.batch_bar)
        self.batch_bar.hide()
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.add_game = QToolButton()
        self.add_game.setObjectName("addGame")
        self.add_game.setText("Add Game Folder…")
        self.add_game.setToolTip("Add a folder that holds one game or a library of games (Ctrl+L)")
        self.add_game.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.add_game.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.add_game.clicked.connect(self.add_folder_requested)
        m = QMenu(self.add_game)
        a1 = m.addAction("Add Game Folder…")
        a1.setObjectName("addFolderAction")
        a1.triggered.connect(self.add_folder_requested)
        a2 = m.addAction("Add Game Executable…")
        a2.setObjectName("addExeAction")
        a2.triggered.connect(self.add_exe_requested)
        self.add_game.setMenu(m)
        self.scan_btn = QPushButton("Scan Again")
        self.scan_btn.setObjectName("scan")
        self.scan_btn.setToolTip("Look for games again (F5)")
        self.scan_btn.clicked.connect(self._scan_clicked)
        foot.addWidget(self.add_game, 1)
        foot.addWidget(self.scan_btn)
        lv.addLayout(foot)
        h.addWidget(self.left)

        self.right = QStackedWidget()
        h.addWidget(self.right, 1)
        self.scan_view = QFrame()
        self.scan_view.setObjectName("panel")
        sv = QVBoxLayout(self.scan_view)
        sv.setSpacing(10)
        sv.addStretch(1)
        t = label("Looking for your games", "bigTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sv.addWidget(t)
        self.scan_text = label("", "muted")
        self.scan_text.setObjectName("scanText")
        self.scan_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sv.addWidget(self.scan_text)
        self.prog = QProgressBar()
        self.prog.setRange(0, 0)
        self.prog.setTextVisible(False)
        self.prog.setFixedWidth(360)
        sv.addWidget(self.prog, 0, Qt.AlignmentFlag.AlignCenter)
        nl_ = label("Nothing is changed while looking.", "caption")
        nl_.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sv.addWidget(nl_)
        sv.addStretch(1)
        self.right.addWidget(self.scan_view)
        self.empty_view = QFrame()
        self.empty_view.setObjectName("panel")
        ev = QVBoxLayout(self.empty_view)
        ev.setSpacing(10)
        ev.addStretch(1)
        t = label("No games found yet", "bigTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ev.addWidget(t)
        self.empty_text = label("Steam and Faugus Launcher were checked. Add the folder where your games live.", "muted")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ev.addWidget(self.empty_text)
        self.empty_btn = QPushButton("Add Game Folder…")
        self.empty_btn.setObjectName("primary")
        self.empty_btn.setProperty("aid", "emptyAdd")
        self.empty_btn.clicked.connect(self.add_folder_requested)
        ev.addWidget(self.empty_btn, 0, Qt.AlignmentFlag.AlignCenter)
        ev.addStretch(1)
        self.right.addWidget(self.empty_view)
        self.page = self._game_page()
        self.right.addWidget(self.page)
        self._tile_game: GameEntry | None = None

    # ------------------------------------------------------------ game page
    def _game_page(self) -> QWidget:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setObjectName("gamePage")
        host = QFrame()
        host.setObjectName("panel")
        sc.setWidget(host)
        v = QVBoxLayout(host)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(16)
        head = QHBoxLayout()
        head.setSpacing(20)
        self.gp_tile = QLabel()
        self.gp_tile.setObjectName("gp_tile")
        head.addWidget(self.gp_tile, 0, Qt.AlignmentFlag.AlignTop)
        hc = QVBoxLayout()
        hc.setSpacing(6)
        self.gp_title = label("", "gp_title")
        self.gp_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hc.addWidget(self.gp_title)
        self.gp_source = label("", "caption", wrap=False)
        hc.addWidget(self.gp_source)
        hc.addSpacing(4)
        self.gp_badges = QHBoxLayout()
        self.gp_badges.setSpacing(6)
        hc.addLayout(self.gp_badges)
        self.gp_headline = label("", "body")
        self.gp_headline.setObjectName("gp_headline")
        hc.addWidget(self.gp_headline)
        self.gp_underlying = label("", "caption")
        self.gp_underlying.setObjectName("gp_underlying")
        hc.addWidget(self.gp_underlying)
        hc.addStretch(1)
        head.addLayout(hc, 1)
        v.addLayout(head)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 10, 10)
        self.banner_text = label("", "banner_text")
        self.banner_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(self.banner_text, 1)
        self.banner_btn = QPushButton("Retry")
        self.banner_btn.setObjectName("bannerAction")
        self.banner_btn.clicked.connect(self._banner_action)
        bl.addWidget(self.banner_btn)
        self.banner_close = QPushButton("Dismiss")
        self.banner_close.setObjectName("subtle")
        self.banner_close.setProperty("aid", "bannerDismiss")
        self.banner_close.clicked.connect(self.banner_dismissed)
        bl.addWidget(self.banner_close)
        v.addWidget(self.banner)
        v.addWidget(hline())
        row = QHBoxLayout()
        row.setSpacing(8)
        self.abtn: dict[str, QPushButton] = {}
        for aid, text, obj in ((L.SETUP, "Set Up XeMFG…", "primary"), (L.CHOOSE_EXE, "Choose Executable…", "primary"),
                               (L.MANAGE, "Manage Setup…", "primary"), (L.UPDATE_A, "Update…", "primary"),
                               (L.REPAIR_A, "Repair…", "primary"), (L.PREVIEW, "Preview Changes", ""),
                               (L.SAVE, "Save Changes", ""), (L.DISCARD, "Discard Changes", "subtle")):
            b = QPushButton(text)
            b.setObjectName(obj or "secondary")
            b.setProperty("aid", aid)
            b.clicked.connect(lambda _c=False, aid=aid: self.action_requested.emit(aid))
            row.addWidget(b)
            self.abtn[aid] = b
        row.addStretch(1)
        self.more = QToolButton()
        self.more.setObjectName("moreButton")
        self.more.setText("More Actions")
        self.more.setProperty("hasMenuText", True)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self.more)
        self.more.setMenu(self.more_menu)
        self.more_actions = {}
        for aid in L.MENU_ACTIONS:
            a = self.more_menu.addAction(aid)
            a.setObjectName("act_" + aid)
            a.triggered.connect(lambda _c=False, aid=aid: self.action_requested.emit(aid))
            self.more_actions[aid] = a
        row.addWidget(self.more)
        v.addLayout(row)
        self.settings_card = QFrame()
        self.settings_card.setObjectName("card")
        sl = QVBoxLayout(self.settings_card)
        sl.setContentsMargins(20, 16, 20, 16)
        sl.setSpacing(10)
        sl.addWidget(label("Settings for this game", "cardTitle"))
        self.edit_note = label("", "muted")
        self.edit_note.setObjectName("editNote")
        sl.addWidget(self.edit_note)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.cb_input = _Selector("Frame generation input")
        self.cb_input.setObjectName("cb_fg_input")
        self.cb_fps = _Selector("FPS target")
        self.cb_fps.setObjectName("cb_fps")
        form.addRow(_caption("Frame generation input"), self.cb_input)
        form.addRow(_caption("FPS target"), self.cb_fps)
        sl.addLayout(form)
        self.adv_toggle = QToolButton()
        self.adv_toggle.setObjectName("advToggle")
        self.adv_toggle.setText("Advanced")
        self.adv_toggle.setCheckable(True)
        self.adv_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.adv_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.adv_toggle.setStyleSheet(_flat_toggle_css())
        self.adv = QFrame()
        self.adv.setVisible(False)
        self.adv_toggle.toggled.connect(lambda on: (self.adv.setVisible(on), self.adv_toggle.setArrowType(
            Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)))
        sl.addWidget(self.adv_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        af = QFormLayout(self.adv)
        af.setContentsMargins(0, 0, 0, 0)
        af.setHorizontalSpacing(16)
        af.setVerticalSpacing(10)
        af.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.cb_fsr4 = _Selector("FSR4 DLL")
        self.cb_fsr4.setObjectName("cb_fsr4")
        self.lbl_fsr4 = _caption("FSR4 DLL")
        af.addRow(self.lbl_fsr4, self.cb_fsr4)
        self.fsr4_note = label("", "muted")
        self.fsr4_note.setObjectName("fsr4Note")
        af.addRow(self.fsr4_note)
        self.chk_spoof = QCheckBox("Report a different GPU to the game (on, off or automatic)")
        self.chk_spoof.setObjectName("chk_spoof")
        self.chk_spoof.setTristate(True)
        self.lbl_spoof = _caption("GPU spoof")
        af.addRow(self.lbl_spoof, self.chk_spoof)
        self.spin = QSpinBox()
        self.spin.setObjectName("spin_custom")
        self.spin.setRange(1, 1000)
        self.spin.setSuffix(" FPS")
        self.spin.setValue(171)
        af.addRow(_caption("Custom FPS target"), self.spin)
        self.lbl_loader = label("", "muted")
        self.lbl_loader.setObjectName("lbl_loader")
        af.addRow(_caption("Loader file name"), self.lbl_loader)
        self.lbl_gpu = label("", "muted")
        self.lbl_gpu.setObjectName("lbl_gpu")
        af.addRow(_caption("Render GPU"), self.lbl_gpu)
        sl.addWidget(self.adv)
        v.addWidget(self.settings_card)
        self.det_toggle = QToolButton()
        self.det_toggle.setObjectName("detToggle")
        self.det_toggle.setText("Game details")
        self.det_toggle.setCheckable(True)
        self.det_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.det_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.det_toggle.setStyleSheet(_flat_toggle_css())
        self.det = QFrame()
        self.det.setObjectName("card")
        self.det.setVisible(False)
        self.det_toggle.toggled.connect(lambda on: (self.det.setVisible(on), self.det_toggle.setArrowType(
            Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)))
        df = QFormLayout(self.det)
        df.setContentsMargins(20, 14, 20, 14)
        df.setHorizontalSpacing(16)
        df.setVerticalSpacing(8)
        self.d_compat, self.d_api, self.d_exe, self.d_dir, self.d_state = (label("", "", wrap=True) for _ in range(5))
        for lab_, w_ in (("Compatibility", self.d_compat), ("Graphics API", self.d_api), ("Executable", self.d_exe),
                         ("Game folder", self.d_dir), ("XeMFG", self.d_state)):
            w_.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            df.addRow(_caption(lab_), w_)
        v.addWidget(self.det_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(self.det)
        v.addStretch(1)
        self.remove_row = QFrame()
        self.remove_row.setObjectName("card")
        rm = QHBoxLayout(self.remove_row)
        rm.setContentsMargins(20, 14, 20, 14)
        rc = QVBoxLayout()
        rc.setSpacing(2)
        rc.addWidget(label("Remove XeMFG", "cardTitle"))
        rc.addWidget(label("Puts your original files back and deletes what XeMFG added. You review the changes first.",
                           "muted"))
        rm.addLayout(rc, 1)
        self.abtn[L.REMOVE] = QPushButton("Remove XeMFG…")
        self.abtn[L.REMOVE].setObjectName("dangerOutline")
        self.abtn[L.REMOVE].setProperty("aid", L.REMOVE)
        self.abtn[L.REMOVE].clicked.connect(lambda: self.action_requested.emit(L.REMOVE))
        rm.addWidget(self.abtn[L.REMOVE])
        v.addWidget(self.remove_row)
        for cb, fld in ((self.cb_input, "fg_input"), (self.cb_fps, "frame_generation"), (self.cb_fsr4, "fsr4")):
            cb.activated.connect(lambda _i, cb=cb, fld=fld: self.edited.emit(fld, cb.value()))
        self.chk_spoof.checkStateChanged.connect(
            lambda state: None if self._rendering else self.edited.emit(
                "gpu_spoof", "true" if state == Qt.CheckState.Checked else
                "false" if state == Qt.CheckState.Unchecked else None))
        self.spin.editingFinished.connect(
            lambda: None if self._rendering else self.edited.emit("frame_generation", f"dmfg:{self.spin.value()}"))
        return sc

    _rendering = False

    # ------------------------------------------------------------ rendering
    def resizeEvent(self, e):
        super().resizeEvent(e)
        narrow = self.width() < NARROW
        policy = QFormLayout.RowWrapPolicy.WrapAllRows if narrow else QFormLayout.RowWrapPolicy.DontWrapRows
        for f in self.findChildren(QFormLayout):
            f.setRowWrapPolicy(policy)
        self.left.setFixedWidth(320 if self.width() < 1000 else 352)
        self.rail.setVisible(not narrow)
        self.filter_combo.setVisible(narrow)
        self._place_tile()

    def _place_tile(self) -> None:
        g = self._tile_game
        if g is None:
            return
        w, h = (84, 112) if self.width() < NARROW else (104, 140)
        self.gp_tile.setPixmap(tile(g, w, h, self.devicePixelRatioF()))

    def _scan_clicked(self) -> None:
        if self._model.phase == "scanning":
            self.cancel_scan_requested.emit()
        else:
            self.scan_requested.emit()

    def _item_clicked(self, item) -> None:
        if self._model.select_mode:
            self.item_toggled.emit(item.data(Qt.ItemDataRole.UserRole))

    def _list_changed(self, cur, _prev) -> None:
        if self._rendering or self._model.select_mode:
            return
        self.game_selected.emit(cur.data(Qt.ItemDataRole.UserRole) if cur else None)

    def _banner_action(self) -> None:
        b = self._model.banner
        if b and b[2]:
            self.banner_retry.emit(b[2])

    def render(self, m: GamesModel) -> None:
        self._model = m
        self._rendering = True
        try:
            self._render_list(m)
            self._render_page(m)
        finally:
            self._rendering = False

    def _render_list(self, m: GamesModel) -> None:
        bar = self.list.verticalScrollBar()
        scroll = bar.value()
        self.list.blockSignals(True)
        self.list.clear()
        dpr = self.devicePixelRatioF()
        selected = m.selected.key if m.selected else None
        for g in m.games:
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, g.key)
            it.setSizeHint(QSize(0, 62))
            self.list.addItem(it)
            check = ("on" if g.key in m.picked else "off") if m.select_mode else ""
            self.list.setItemWidget(it, Row(g, m.views[g.key], dpr, check))
            if g.key == selected and not m.select_mode:
                self.list.setCurrentItem(it)
        if selected is not None and self.list.currentItem() is None:
            pass
        bar.setValue(scroll)
        if selected is not None and self.list.currentItem() is not None and selected != self._shown_key:
            self.list.scrollToItem(self.list.currentItem())
        self._shown_key = selected
        self.list.blockSignals(False)
        for key, b in self.filters.items():
            b.set_count(m.counts.get(key, 0))
            b.setChecked(key == m.filter)
            b.setVisible(not (key == "unsupported" and m.hide_unsupported))
        for i, (key, name) in enumerate(L.FILTERS):
            self.filter_combo.setItemText(i, f"{name} ({m.counts.get(key, 0)})")
            self.filter_combo.model().item(i).setEnabled(not (key == "unsupported" and m.hide_unsupported))
        self.filter_combo.setCurrentIndex(self.filter_combo.findData(m.filter))
        if self.act_hide.isChecked() != m.hide_unsupported:
            self.act_hide.blockSignals(True)
            self.act_hide.setChecked(m.hide_unsupported)
            self.act_hide.blockSignals(False)
        shown = len(m.games)
        q = m.query.strip()
        parts = [f"{shown} {'game' if shown == 1 else 'games'}" + (f" matching “{q}”" if q else "")]
        if m.hide_unsupported:
            parts.append("unsupported games hidden")
        if m.phase == "scanning" and m.total:
            parts.append("scanning…")
        if m.read_only:
            parts.append("read only")
        self.list_caption.setText("  ·  ".join(parts))
        self.batch_bar.setVisible(m.select_mode)
        if self.act_select.isChecked() != m.select_mode:
            self.act_select.blockSignals(True)
            self.act_select.setChecked(m.select_mode)
            self.act_select.blockSignals(False)
        n = len(m.picked)
        self.batch_info.setText(f"{n} selected. Games that cannot be set up are skipped and listed afterwards." if n
                                else "Click games to select them, or choose Select All Native FG.")
        self.batch_go.setEnabled(n > 0 and m.batch_ok and not m.busy)
        self.batch_go.setToolTip(m.batch_note if not m.batch_ok else "")
        self.batch_prev.setEnabled(n > 0 and m.batch_ok and not m.busy)
        self.batch_prev.setToolTip(m.batch_note if not m.batch_ok else "")
        self.scan_banner.setVisible(bool(m.scan_error))
        self.scan_banner_text.setText(m.scan_error)
        scanning = m.phase == "scanning"
        self.scan_btn.setText("Cancel Scan" if scanning else "Scan Again")
        self.scan_btn.setToolTip("Stop looking for games" if scanning else "Look for games again (F5)")
        self.scan_btn.setEnabled(not m.busy or scanning)
        self.add_game.setEnabled(not m.busy and not scanning)
        if self.search.text() != m.query:
            self.search.blockSignals(True)
            self.search.setText(m.query)
            self.search.blockSignals(False)

    def _render_page(self, m: GamesModel) -> None:
        if m.phase == "scanning" and not m.total:
            self.scan_text.setText(m.scan_text)
            self.right.setCurrentWidget(self.scan_view)
            return
        g, v = m.selected, m.view
        if g is None or v is None:
            self.gp_title.setText("Select a game")
            if not m.total:
                self.right.setCurrentWidget(self.empty_view)
                self.empty_text.setText(
                    "Steam and Faugus Launcher were checked. Add the folder where your games live."
                    if m.phase != "error" else "The scan did not finish. Add a folder or scan again.")
            else:
                self.right.setCurrentWidget(self.page)
                self.gp_headline.setText("Pick a game on the left to see what XeMFG can do for it."
                                         if m.games else "No game matches the current filter or search.")
                self._tile_game = None
                self.gp_tile.clear()
                clear_layout(self.gp_badges)
                self.gp_source.clear()
                self.gp_underlying.hide()
                self.banner.hide()
                for b in self.abtn.values():
                    b.hide()
                self.more.hide()
                self.settings_card.hide()
                self.remove_row.hide()
                self.det_toggle.hide()
                self.det.hide()
            return
        self.right.setCurrentWidget(self.page)
        self.more.show()
        self.det_toggle.show()
        self.det.setVisible(self.det_toggle.isChecked())
        self._tile_game = g
        self._place_tile()
        self.gp_title.setText(g.title)
        clear_layout(self.gp_badges)
        for t_, tone in v.badges:
            self.gp_badges.addWidget(badge(t_, tone))
        self.gp_badges.addStretch(1)
        self.gp_badge_text = " + ".join(t for t, _ in v.badges)
        self.gp_source.setText(g.source)
        head = v.headline
        if v.base in (L.ON, L.UPDATE) and m.draft is not None and not m.dirty:
            opt = {o.value: o.label for o in g.input_options}
            fps = {o.value: o.label for o in g.frame_generation_options}
            parts = []
            if opt.get(m.draft.fg_input):
                parts.append(f"Input: {opt[m.draft.fg_input].replace(' (recommended)', '')}.")
            if fps.get(m.draft.frame_generation):
                parts.append(f"Target: {fps[m.draft.frame_generation].replace(' (default)', '')}.")
            head = " ".join([head] + parts)
        self.gp_headline.setText(head)
        self.gp_underlying.setVisible(bool(v.underlying))
        if v.underlying:
            self.gp_underlying.setText("Without the read-only restriction this game would be: "
                                       f"{L.resolve(L.facts_of(g, m.gpu), L.Ctx()).badge}.")
        banner = m.banner
        self.banner.setVisible(bool(banner))
        if banner:
            tone, text, retry = banner
            retone(self.banner, tone)
            self.banner_text.setText(text)
            self.banner_btn.setVisible(bool(retry))
            self.banner_close.setVisible(tone != "warn")
        for a in v.actions:
            if a.kind == "menu":
                qa = self.more_actions[a.id]
                qa.setText(a.label)
                qa.setVisible(a.visible)
                qa.setEnabled(a.enabled)
                qa.setToolTip(a.why)
            else:
                b = self.abtn[a.id]
                b.setVisible(a.visible)
                b.setEnabled(a.enabled)
                b.setToolTip(a.why)
        self.remove_row.setVisible(v.act(L.REMOVE).visible)
        self.abtn[L.SAVE].setToolTip(self.abtn[L.SAVE].toolTip() or "Writes only the changed settings, after a preview.")
        self._fill_controls(g, v, m)
        self.d_compat.setText(g.compatibility.label)
        self.d_api.setText(g.api_text)
        self.d_exe.setText(g.executable or "Not found")
        self.d_dir.setText(g.install_dir)
        self.d_state.setText(g.optiscaler.summary)

    def _fill_controls(self, g: GameEntry, v: L.View, m: GamesModel) -> None:
        d = m.draft
        configurable = d is not None and v.editable and not m.busy
        self.edit_note.setText(v.edit_note)
        for w in (self.cb_input, self.cb_fps, self.cb_fsr4, self.chk_spoof, self.spin):
            w.blockSignals(True)
        from .production import with_live_target
        self.cb_input.set_options(g.input_options, d.fg_input if d else None)
        fps_options = with_live_target(g.frame_generation_options, d.frame_generation if d else None)
        self.cb_fps.set_options(fps_options, d.frame_generation if d else None)
        gpu = m.gpu
        show_fsr4 = bool(gpu is not None and v.base not in (L.UNSUPPORTED, L.CONFLICT, L.MANUAL)
                         and g.fsr4_options and gpu.vendor == "AMD" and gpu.fsr4_eligible)
        fsr4_value = d.fsr4 if d else None
        if not show_fsr4 and d is None:
            fsr4_value = None
        self.cb_fsr4.set_options(g.fsr4_options if show_fsr4 else (), fsr4_value)
        self.cb_fsr4.setVisible(show_fsr4)
        self.lbl_fsr4.setVisible(show_fsr4)
        if show_fsr4:
            self.fsr4_note.setText(f"Choices for {gpu.label}.")
        elif gpu is not None and gpu.needs_selection:
            self.fsr4_note.setText("Choose your render GPU in Settings to see FSR4 choices.")
        elif gpu is not None and (gpu.vendor != "AMD" or not gpu.fsr4_eligible):
            self.fsr4_note.setText("FSR4 choices need a supported AMD render GPU.")
        else:
            self.fsr4_note.setText("")
        spoof = d.gpu_spoof if d else None
        self.chk_spoof.setCheckState(Qt.CheckState.Checked if str(spoof).lower() == "true" else
                                     Qt.CheckState.Unchecked if str(spoof).lower() == "false" else
                                     Qt.CheckState.PartiallyChecked)
        amd = gpu is not None and gpu.vendor == "AMD"
        self.chk_spoof.setVisible(amd)
        self.lbl_spoof.setVisible(amd)
        try:
            self.spin.setValue(int(d.frame_generation.split(":")[1]))
        except (AttributeError, ValueError, IndexError):
            self.spin.setValue(171)
        for w in (self.cb_input, self.cb_fps, self.cb_fsr4, self.chk_spoof, self.spin):
            w.setEnabled(configurable and bool(getattr(w, "count", lambda: 1)()))
            w.blockSignals(False)
        self.chk_spoof.setEnabled(configurable)
        self.spin.setEnabled(configurable)
        self.lbl_loader.setText("Chosen in Settings. If another mod uses it, you are asked for a free name while "
                                "setting up.")
        self.lbl_gpu.setText((gpu.label if gpu is not None else "") + ". Change it in Settings.")
        hidden = v.base in (L.UNSUPPORTED, L.CONFLICT, L.MANUAL, L.NEEDS_EXE) and not (
            v.base == L.CONFLICT and False)
        self.settings_card.setVisible(not hidden and d is not None)

    def focus_initial(self) -> None:
        (self.list if self.list.count() else self.search).setFocus(Qt.FocusReason.OtherFocusReason)
