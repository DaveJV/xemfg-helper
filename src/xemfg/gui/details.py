"""The lower pane: the selected game (left) and its configuration (right)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette, QStandardItemModel
from PySide6.QtWidgets import (QCheckBox, QSpinBox, QComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from . import art
from .contracts import (BLOCKED, CAUTION, REVIEW, UNCHECKED, ChoiceOption, ConfigSelection, GameEntry,
                        RenderGpu)
from .theme import C, plain_tooltip

DIRTY_NOTE = "Changes not applied yet."
BLOCKED_NOTE = ("Blocked at the last scan. Apply is unavailable until the blocker clears; "
                "change Settings or select Scan to recheck.")
FIELD_WIDTH = 560  # selectors stop growing here on very wide windows


class _ValueField(QLineEdit):
    """Read-only text that keeps long paths whole: scroll with the cursor keys, copy exactly."""

    def __init__(self, accessible_name: str) -> None:
        super().__init__()
        self.setObjectName("valueField")
        self.setReadOnly(True)
        self.setFrame(False)
        self.setAccessibleName(accessible_name)

    def set_value(self, text: str) -> None:
        self.setText(text)
        self.setCursorPosition(0)
        self.setToolTip(plain_tooltip(text))


def _plain_label(name: str = "") -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


class GameDetails(QFrame):
    evidence_requested = Signal()
    executable_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 16, 16, 16)
        row.setSpacing(16)
        self.portrait = QLabel()
        self.portrait.setFixedSize(*art.PORTRAIT)
        self.portrait.setAccessibleName("Game artwork")
        row.addWidget(self.portrait, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.name = _plain_label("gameName")
        self.name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.evidence_button = QPushButton("Deta&ils…")
        self.evidence_button.setAccessibleName("Show game details and evidence")
        self.evidence_button.setToolTip("Setup status, compatibility evidence and technical details")
        self.evidence_button.clicked.connect(self.evidence_requested)
        head.addWidget(self.name, 1)
        head.addWidget(self.evidence_button, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        self.status_box = QFrame()
        self.status_box.setObjectName("statusBox")
        box = QVBoxLayout(self.status_box)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(2)
        self.status_title = _plain_label("statusTitle")
        self.status_title.setAccessibleName("Setup status")
        self.status_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status_body = _plain_label("muted")
        self.status_body.setAccessibleName("Setup next steps")
        self.status_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.status_title)
        box.addWidget(self.status_body)
        col.addWidget(self.status_box)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.compat = _plain_label()
        self.api = _plain_label()
        self.path = _ValueField("Install folder")
        self.exe = _ValueField("Executable")
        self.executable_button = QToolButton()
        self.executable_button.setObjectName("inline")
        self.executable_button.setProperty("compact", True)
        self.executable_button.setText("C&hoose…")
        self.executable_button.setAccessibleName("Choose the game executable")
        self.executable_button.setToolTip("Pick the file that starts this game. The choice is saved.")
        self.executable_button.clicked.connect(self.executable_requested)
        exe_row = QWidget()
        exe_lay = QHBoxLayout(exe_row)
        exe_lay.setContentsMargins(0, 0, 0, 0)
        exe_lay.setSpacing(8)
        exe_lay.addWidget(self.exe, 1)
        exe_lay.addWidget(self.executable_button)
        self.optiscaler = _plain_label()
        for r, (label, widget) in enumerate((("Compatibility", self.compat), ("Graphics API", self.api),
                                             ("Executable", exe_row), ("Install folder", self.path),
                                             ("OptiScaler", self.optiscaler))):
            caption = QLabel(label)
            caption.setObjectName("fieldLabel")
            caption.setBuddy(widget)
            caption.setMinimumHeight(22)
            widget.setMinimumHeight(22)
            grid.addWidget(caption, r, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(widget, r, 1, Qt.AlignmentFlag.AlignTop)
        col.addLayout(grid)
        col.addStretch(1)
        row.addLayout(col, 1)
        self.show_game(None)

    def show_game(self, game: GameEntry | None, failure: str = "", *, pending: bool = False,
                  stale: bool = False) -> None:
        if game is None:
            self.portrait.clear()
            self.name.setText("No game selected")
            self.name.setToolTip("")
            for w in (self.api, self.optiscaler, self.compat):
                w.setText("")
            self.optiscaler.setToolTip("")
            self.status_box.setVisible(False)
            self.evidence_button.setEnabled(False)
            self.executable_button.setVisible(False)
            for f in (self.path, self.exe):
                f.set_value("")
            return
        self.portrait.setPixmap(art.picture(game.art_portrait, game.title, game.art_seed,
                                            *art.PORTRAIT, self.devicePixelRatioF()))
        self.executable_button.setVisible(bool(game.executable_candidates))
        self.name.setText(game.title)
        self.name.setToolTip(plain_tooltip(game.title))
        self.api.setText(game.api_text)
        self.compat.setText(f"{game.compatibility.label}: {game.compatibility.summary}")
        self.evidence_button.setEnabled(True)
        self.path.set_value(game.install_dir)
        self.exe.set_value(game.executable or "Not found")
        self.optiscaler.setText(game.optiscaler.summary)
        detail = game.optiscaler.detail
        self.optiscaler.setToolTip("" if "\n" in detail else plain_tooltip(detail))  # long output: see Details
        self._show_status(game, failure, pending, stale)

    def _show_status(self, game: GameEntry, failure: str, pending: bool, stale: bool) -> None:
        setup = game.setup
        title, tone = f"{game.readiness_label(pending=pending, stale=stale)}: {setup.headline}", setup.state
        if failure and setup.state in (REVIEW, UNCHECKED):  # a clean scan must not outrank a refused change
            title, tone = "Last attempt did not complete", CAUTION
        self.status_title.setText(title)
        lines = []
        for issue in setup.issues[:2]:
            if issue.text == setup.headline:
                if issue.next_step:
                    lines.append(issue.next_step)
            else:
                lines.append(f"Also: {issue.text} {issue.next_step}".rstrip())
        if len(setup.issues) > 2:
            lines.append(f"{len(setup.issues) - 2} more in Details.")
        if failure:
            lines.append(f"Last attempt: {failure}")
        self.status_body.setText("\n".join(lines))
        self.status_body.setVisible(bool(lines))
        if self.status_box.property("tone") != tone:
            self.status_box.setProperty("tone", tone)
            self.status_box.style().unpolish(self.status_box)
            self.status_box.style().polish(self.status_box)
        self.status_box.setVisible(game.show_setup_status or bool(failure))


class _Selector(QComboBox):
    """A combo box over ChoiceOptions: labels shown, values kept as item data, tooltips per item."""

    def __init__(self, accessible_name: str) -> None:
        super().__init__()
        self.setAccessibleName(accessible_name)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(24)
        self.setMaximumWidth(FIELD_WIDTH)
        self.setPlaceholderText("Not available")
        self.currentIndexChanged.connect(self._sync_tooltip)

    def set_options(self, options: tuple[ChoiceOption, ...], value: str | None) -> None:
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
        self.setEnabled(bool(options))
        self._sync_tooltip()
        self.blockSignals(False)

    def value(self) -> str | None:
        return self.currentData()

    def _sync_tooltip(self, *_args) -> None:
        tip = self.itemData(self.currentIndex(), Qt.ItemDataRole.ToolTipRole) if self.currentIndex() >= 0 else ""
        self.setToolTip(tip or "")


class ConfigPanel(QFrame):
    changed = Signal(str, object)  # configuration field, value
    apply_requested = Signal()
    restore_requested = Signal()
    adopt_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.preview = False
        self._base_note = ""
        self._blocked = False
        self.setObjectName("panel")
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 16, 16, 16)
        col.setSpacing(10)
        title = QLabel("Configuration")
        title.setObjectName("panelTitle")
        col.addWidget(title)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.frame_generation = _Selector("Frame generation")
        self.fg_input = _Selector("Frame generation input")
        form.addRow(self._label("&Frame generation", self.frame_generation), self.frame_generation)
        form.addRow(self._label("Input sour&ce", self.fg_input), self.fg_input)
        col.addLayout(form)

        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setObjectName("disclosure")
        self.advanced_toggle.setText("Advanced")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setChecked(False)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_toggle.setAccessibleName("Advanced settings")
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        col.addWidget(self.advanced_toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.advanced = QWidget()
        adv = QFormLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setHorizontalSpacing(12)
        adv.setVerticalSpacing(6)
        adv.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.fsr4 = _Selector("FSR4 upscaler DLL")
        self.fsr4_label = self._label("FSR&4 upscaler", self.fsr4)
        adv.addRow(self.fsr4_label, self.fsr4)
        self.fsr4_note = _plain_label("muted")
        adv.addRow(self.fsr4_note)
        self.gpu_spoof = QCheckBox("Enable NVIDIA GPU spoofing for this game")
        self.gpu_spoof.setAccessibleName("NVIDIA per-game GPU spoofing")
        self.gpu_spoof.setTristate(True)
        outline = self.gpu_spoof.palette()
        outline.setColor(QPalette.ColorRole.Window, QColor(C["text"]))
        outline.setColor(QPalette.ColorRole.Base, QColor(C["raised_hover"]))
        self.gpu_spoof.setPalette(outline)
        self.gpu_spoof.setToolTip("Report an NVIDIA GPU to the game; available on AMD GPUs")
        self.gpu_spoof.checkStateChanged.connect(
            lambda state: None if self.preview else self.changed.emit(
                "gpu_spoof", "true" if state == Qt.CheckState.Checked else
                "false" if state == Qt.CheckState.Unchecked else None))
        adv.addRow(self.gpu_spoof)
        self.custom_target = QSpinBox()
        self.custom_target.setRange(1, 1000)
        self.custom_target.setSuffix(" FPS")
        self.custom_target.setAccessibleName("Manual custom DMFG target")
        self.custom_target.valueChanged.connect(
            lambda fps: None if self.preview else self.changed.emit("frame_generation", f"dmfg:{fps}"))
        adv.addRow(self._label("Manual target", self.custom_target), self.custom_target)
        self.target_info = _plain_label("muted")
        self.target_info.setWordWrap(True)
        adv.addRow(self.target_info)
        self.advanced.setVisible(False)
        col.addWidget(self.advanced)
        col.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.note = _plain_label("muted")
        buttons.addWidget(self.note, 1)
        self.adopt = QPushButton("Ad&opt existing setup")
        self.adopt.setToolTip("Record this recognized manual XeMFG setup without changing game files. "
                              "You review the exact metadata plan first.")
        self.adopt.setVisible(False)
        self.restore = QPushButton("&Restore")
        self.restore.setToolTip("Discard changes that were not applied")
        self.apply = QPushButton("&Apply configuration")
        self.apply.setObjectName("primary")
        self.apply.setDefault(False)
        buttons.addWidget(self.adopt, 0, Qt.AlignmentFlag.AlignBottom)
        buttons.addWidget(self.restore, 0, Qt.AlignmentFlag.AlignBottom)
        buttons.addWidget(self.apply, 0, Qt.AlignmentFlag.AlignBottom)
        col.addLayout(buttons)

        for sel, field in ((self.frame_generation, "frame_generation"), (self.fg_input, "fg_input"),
                           (self.fsr4, "fsr4")):
            sel.currentIndexChanged.connect(
                lambda _i, s=sel, f=field: None if self.preview else self.changed.emit(f, s.value()))
        self.apply.clicked.connect(self.apply_requested)
        self.restore.clicked.connect(self.restore_requested)
        self.adopt.clicked.connect(self.adopt_requested)

    @staticmethod
    def _label(text: str, buddy: QWidget) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        label.setBuddy(buddy)
        label.setMinimumWidth(112)
        return label

    def _toggle_advanced(self, expanded: bool) -> None:
        self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.advanced.setVisible(expanded)

    def show_game(self, game: GameEntry | None, draft: ConfigSelection | None, gpu: RenderGpu, fsr4_visible: bool,
                  dirty: bool, preview_note: str = "") -> None:
        """A non-empty `preview_note` means changes cannot be applied: choices are shown for reference only,
        no draft is tracked, and Apply and Restore stay disabled."""
        self.preview = bool(preview_note)
        configurable = game is not None and game.configurable and draft is not None
        self._blocked = bool(configurable and game.setup_blocked)
        previewable = (self.preview and game is not None and game.compatibility.ready and not configurable
                       and bool(game.input_options or game.frame_generation_options))
        if previewable:
            def default(options):
                return next((o.value for o in options if o.default and o.enabled), None)

            self.frame_generation.set_options(game.frame_generation_options, default(game.frame_generation_options))
            self.fg_input.set_options(game.input_options, default(game.input_options))
        elif configurable:
            from .production import with_live_target
            self.frame_generation.set_options(with_live_target(game.frame_generation_options, draft.frame_generation), draft.frame_generation)
            self.fg_input.set_options(game.input_options, draft.fg_input)
        else:
            self.frame_generation.set_options((), None)
            self.fg_input.set_options((), None)
        self.gpu_spoof.blockSignals(True)
        spoof = draft.gpu_spoof if draft is not None else None
        self.gpu_spoof.setCheckState(Qt.CheckState.Checked if str(spoof).lower() == "true" else
                                    Qt.CheckState.Unchecked if str(spoof).lower() == "false" else
                                    Qt.CheckState.PartiallyChecked)
        self.gpu_spoof.blockSignals(False)
        self.gpu_spoof.setVisible(gpu.vendor == "AMD")
        self.gpu_spoof.setEnabled(configurable and not self.preview)
        self.custom_target.blockSignals(True)
        try:
            self.custom_target.setValue(int(draft.frame_generation.split(":")[1]))
        except (AttributeError, ValueError, IndexError):
            self.custom_target.setValue(171)
        self.custom_target.blockSignals(False)
        self.custom_target.setEnabled(configurable and not self.preview)
        self.target_info.setText("Automatic target: " + game.target_summary if game and game.target_summary else "")
        show_fsr4 = (configurable or previewable) and fsr4_visible
        if show_fsr4 and configurable:
            fsr4_value = draft.fsr4
        else:
            fsr4_value = next((o.value for o in (game.fsr4_options if show_fsr4 else ()) if o.default), None)
        self.fsr4.set_options(game.fsr4_options if show_fsr4 else (), fsr4_value)
        self.fsr4.setVisible(show_fsr4)
        self.fsr4_label.setVisible(show_fsr4)
        if show_fsr4:
            self.fsr4_note.setText(f"Choices for {gpu.label}.")
        elif gpu.needs_selection:
            self.fsr4_note.setText("Choose your render GPU in Settings to see FSR4 choices.")
        elif gpu.vendor != "AMD" or not gpu.fsr4_eligible:
            self.fsr4_note.setText("FSR4 choices need a supported AMD render GPU.")
        elif configurable or previewable:
            self.fsr4_note.setText("No FSR4 choice for this game.")
        else:
            self.fsr4_note.setText("")
        if game is None:
            self._base_note = "Select a game to configure it."
        elif self.preview and game.compatibility.ready:
            self._base_note = preview_note
        elif not configurable:
            self._base_note = ("Not configurable until an executable is chosen."
                               if game.executable_candidates and not game.compatibility.ready
                               else "Not configurable for this game.")
        elif game.readiness is None:
            self._base_note = ""
        elif game.setup_blocked:
            self._base_note = BLOCKED_NOTE
        else:
            self._base_note = "Apply checks again and asks you to confirm."
        self.set_dirty(configurable and dirty)

    def set_dirty(self, dirty: bool) -> None:
        dirty = dirty and not self.preview
        self.apply.setEnabled(dirty and not self._blocked)
        self.restore.setEnabled(dirty)
        # A blocked game keeps the explanatory footer even when a pending draft exists.
        self.note.setText(self._base_note if self._blocked or not dirty else DIRTY_NOTE)
