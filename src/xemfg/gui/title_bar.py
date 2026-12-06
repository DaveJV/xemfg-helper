"""The single title row: logo and name, the Games / Settings tabs, and the window buttons."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from .theme import C

HEIGHT = 40
PAGES = ("Games", "Settings")

# Segoe Fluent Icons (Windows 11) and Segoe MDL2 Assets (Windows 10) share these code points
GLYPHS = {"min": "", "max": "", "restore": "", "close": ""}
FALLBACK = {"min": "–", "max": "□", "restore": "❐", "close": "✕"}


def logo_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor(C["accent_hover"]))
    grad.setColorAt(1, QColor("#1d4ed8"))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(int(size * 0.62))
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "X")
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 256):
        icon.addPixmap(logo_pixmap(s))
    return icon


class TitleBar(QWidget):
    page_requested = Signal(int)
    minimize_requested = Signal()
    maximize_toggled = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, window_buttons: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 0, 0)
        row.setSpacing(0)

        self.logo = QLabel()
        self.logo.setPixmap(logo_pixmap(20, self.devicePixelRatioF()))
        self.logo.setAccessibleName("XeMFG logo")
        self.name = QLabel("XeMFG")
        self.name.setObjectName("appName")
        self.name.setContentsMargins(8, 0, 18, 0)
        row.addWidget(self.logo)
        row.addWidget(self.name)

        self.tabs = QButtonGroup(self)
        self.tabs.setExclusive(True)
        for i, text in enumerate(PAGES):
            b = QToolButton()
            b.setObjectName("navTab")
            b.setText(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
            b.setToolTip(f"{text} (Ctrl+{i + 1})")
            b.setAccessibleName(f"{text} page")
            self.tabs.addButton(b, i)
            row.addWidget(b)
        self.tabs.button(0).setChecked(True)
        self.tabs.idClicked.connect(self.page_requested)

        # A small count overlay on the Settings tab. It is transparent to the mouse, so a click
        # anywhere on the tab (badge included) navigates as usual.
        self.settings_tab = self.tabs.button(1)
        self.update_badge = QLabel(self.settings_tab)
        self.update_badge.setObjectName("navBadge")
        self.update_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.update_badge.setFixedHeight(16)
        self.update_badge.hide()
        self.settings_tab.installEventFilter(self)

        row.addStretch(1)  # the empty stretch is the drag area

        self._glyphs = GLYPHS if self._has_icon_font() else FALLBACK
        self.min_button = self._caption_button("min", "Minimize", "captionButton", self.minimize_requested)
        self.max_button = self._caption_button("max", "Maximize", "captionButton", self.maximize_toggled)
        self.close_button = self._caption_button("close", "Close", "closeButton", self.close_requested)
        for b in (self.min_button, self.max_button, self.close_button):
            b.setVisible(window_buttons)
            row.addWidget(b)

    @staticmethod
    def _has_icon_font() -> bool:
        families = set(QFontDatabase.families())
        return bool({"Segoe Fluent Icons", "Segoe MDL2 Assets"} & families)

    def _caption_button(self, glyph: str, name: str, object_name: str, signal) -> QToolButton:
        b = QToolButton()
        b.setObjectName(object_name)
        b.setText(self._glyphs[glyph])
        font = QFont(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
        font.setPixelSize(10)
        b.setFont(font)
        b.setFixedSize(46, HEIGHT)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # like native caption buttons; Alt+Space reaches them
        b.setToolTip(name)
        b.setAccessibleName(name)
        b.clicked.connect(signal)
        return b

    def set_page(self, index: int) -> None:
        self.tabs.button(index).setChecked(True)

    def set_update_badge(self, count: int) -> None:
        """Show a count of available component updates, or hide the badge when there are none."""
        count = max(0, int(count))
        self.update_badge.setText("99+" if count > 99 else str(count))
        self.update_badge.setVisible(count > 0)
        if count:
            label = f"{count} component update{'s' if count != 1 else ''} available"
            self.update_badge.setAccessibleName(label)
            self.update_badge.setToolTip(label)
            self.settings_tab.setToolTip(f"Settings (Ctrl+2) · {label}")
            width = max(16, self.update_badge.sizeHint().width())
            self.settings_tab.setMinimumWidth(self.settings_tab.sizeHint().width() + width + 8)
            self._place_update_badge()
            self.update_badge.raise_()
        else:
            self.update_badge.setAccessibleName("")
            self.update_badge.setToolTip("")
            self.settings_tab.setToolTip("Settings (Ctrl+2)")
            self.settings_tab.setMinimumWidth(0)

    def _place_update_badge(self) -> None:
        if self.update_badge.isHidden():
            return
        width = max(16, self.update_badge.sizeHint().width())
        self.update_badge.resize(width, 16)
        self.update_badge.move(max(4, self.settings_tab.width() - width - 6),
                               max(1, (self.settings_tab.height() - 16) // 2))

    def eventFilter(self, watched, event) -> bool:
        if watched is self.settings_tab and event.type() == QEvent.Type.Resize:
            self._place_update_badge()
        return super().eventFilter(watched, event)

    def set_maximized(self, maximized: bool) -> None:
        self.max_button.setText(self._glyphs["restore" if maximized else "max"])
        name = "Restore" if maximized else "Maximize"
        self.max_button.setToolTip(name)
        self.max_button.setAccessibleName(name)

    def is_caption(self, pos: QPoint) -> bool:
        """True where a press should move the window: the row outside its tabs and buttons."""
        if not self.rect().contains(pos):
            return False
        child = self.childAt(pos)
        return child is None or child in (self.logo, self.name)
