"""Updates page (approved v2): which games have newer components, and a compact component table.

Reads the same lifecycle states and local/live update evidence as the Games page, so the tab
count, the row badge and this page can never disagree. It writes nothing: Update… opens the
game, where the previewed, confirmed plan runs.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from . import focus
from .contracts import GameEntry, LocalStatus
from .widgets import badge, clear_layout, hline, label, plural, tile

COLUMN = 820


def scroll_page(title: str, sub: str = ""):
    """Shared scaffold for the secondary pages: a centred 820 px column with a title."""
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    host = QWidget()
    host.setObjectName("page")
    sc.setWidget(host)
    outer = QHBoxLayout(host)
    outer.setContentsMargins(24, 20, 24, 24)
    outer.addStretch(1)
    col = QWidget()
    col.setMaximumWidth(COLUMN)
    col.setMinimumWidth(0)
    v = QVBoxLayout(col)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(16)
    outer.addWidget(col, 100)
    outer.addStretch(1)
    v.addWidget(label(title, "pageTitle", wrap=False))
    if sub:
        v.addWidget(label(sub, "muted"))
    return sc, v


def card(title: str, sub: str = "", right: QWidget | None = None):
    c = QFrame()
    c.setObjectName("card")
    v = QVBoxLayout(c)
    v.setContentsMargins(20, 16, 20, 16)
    v.setSpacing(10)
    head = QHBoxLayout()
    col = QVBoxLayout()
    col.setSpacing(2)
    col.addWidget(label(title, "cardTitle"))
    if sub:
        col.addWidget(label(sub, "muted"))
    head.addLayout(col, 1)
    if right is not None:
        head.addWidget(right, 0, Qt.AlignmentFlag.AlignTop)
    v.addLayout(head)
    return c, v


class UpdatesPage(QWidget):
    check_requested = Signal()
    update_requested = Signal(str)  # game key
    update_all_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("updatesPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll, v = scroll_page("Updates")
        outer.addWidget(self.scroll)
        head = QHBoxLayout()
        head.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.summary = label("", "upSummary")
        self.summary.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.caption = label("", "muted")
        self.caption.setObjectName("upCaption")
        col.addWidget(self.summary)
        col.addWidget(self.caption)
        head.addLayout(col, 1)
        self.check = QPushButton("Check Again")
        self.check.setObjectName("upCheck")
        self.check.setToolTip("Read the newest component releases from GitHub. Nothing is downloaded or changed.")
        self.check.clicked.connect(self.check_requested)
        self.all_button = QPushButton("Update All…")
        self.all_button.setObjectName("upAll")
        self.all_button.setProperty("aid", "upAll")
        self.all_button.clicked.connect(self.update_all_requested)
        head.addWidget(self.check, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.all_button, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)
        self.games_title = label("Games", "sectionLabel", wrap=False)
        v.addWidget(self.games_title)
        self.games = QFrame()
        self.games.setObjectName("card")
        self.games_l = QVBoxLayout(self.games)
        self.games_l.setContentsMargins(20, 4, 16, 4)
        self.games_l.setSpacing(0)
        v.addWidget(self.games)
        v.addWidget(label("Components", "sectionLabel", wrap=False))
        self.table = QFrame()
        self.table.setObjectName("card")
        self.table_l = QGridLayout(self.table)
        self.table_l.setContentsMargins(20, 8, 20, 8)
        self.table_l.setHorizontalSpacing(20)
        self.table_l.setVerticalSpacing(0)
        v.addWidget(self.table)
        v.addWidget(label("Pin, unpin, rollback and targeted updates are available on the command line only. "
                          "A pinned component is skipped here.", "caption"))
        v.addStretch(1)
        self.rows: dict[str, tuple[QWidget, QPushButton]] = {}
        self.cells: list = []
        focus.guard_actions(self.check, self.all_button)
        focus.page_focus(self.scroll)

    def render(self, games: list[GameEntry], installed: int, status: LocalStatus | None, *, writes_ok: bool,
               write_reason: str, busy: bool, checking: bool, error: str, dpr: float, live_rows: dict | None = None) -> None:
        """`games` are those whose lifecycle base state is Update Available, sorted by title."""
        focus.park_before_rebuild(self.scroll.widget())
        n = len(games)
        if n:
            self.summary.setText(f"{plural(n, 'game')} {'has an update' if n == 1 else 'have updates'} available")
        elif installed:
            self.summary.setText("Everything is up to date")
        else:
            self.summary.setText("No games are installed yet")
        live = bool(status and status.live)
        if error:
            note = f"The last check could not read upstream ({error}). Showing what is known."
        elif checking:
            note = "Checking the newest component releases…"
        elif live:
            note = status.summary
        else:
            note = "Component versions are compared with this app's list at startup. Nothing changes until you confirm a preview."
        self.caption.setText(note)
        self.check.setEnabled(not checking and not busy)
        self.check.setText("Checking…" if checking else "Check Again")
        # one primary: a single update makes that row's button primary, several make Update All primary
        self.all_button.setVisible(n >= 2)
        self.all_button.setEnabled(n >= 2 and writes_ok and not busy)
        self.all_button.setToolTip("" if writes_ok else write_reason)
        self.all_button.setObjectName("primary")
        self.all_button.style().unpolish(self.all_button)
        self.all_button.style().polish(self.all_button)
        self.games_title.setText(f"Games with updates ({n})" if n else "Games")
        clear_layout(self.games_l)
        self.rows = {}
        if not n:
            msg = ("Every installed game already has the newest components." if installed else
                   "Set up a game on the Games tab and its component updates will show here.")
            r = QHBoxLayout()
            r.setContentsMargins(0, 14, 0, 14)
            r.setSpacing(10)
            if installed:
                r.addWidget(badge("Up To Date", "muted"))
            r.addWidget(label(msg, "muted"), 1)
            w_ = QWidget()
            w_.setLayout(r)
            w_.setObjectName("upEmpty")
            self.games_l.addWidget(w_)
        for i, g in enumerate(games):
            if i:
                self.games_l.addWidget(hline())
            r = QWidget()
            r.setObjectName("upRow_" + g.key)
            h = QHBoxLayout(r)
            h.setContentsMargins(0, 10, 0, 10)
            h.setSpacing(12)
            t = label("", "", wrap=False)
            t.setPixmap(tile(g, 30, 40, dpr))
            h.addWidget(t, 0, Qt.AlignmentFlag.AlignTop)
            c = QVBoxLayout()
            c.setSpacing(4)
            tl = QHBoxLayout()
            tl.setSpacing(8)
            tl.addWidget(label(g.title, "", wrap=False))
            tl.addWidget(badge("Update Available", "info"))
            tl.addStretch(1)
            c.addLayout(tl)
            parts = g.optiscaler.update_rows or tuple((live_rows or {}).get(g.key, ()))
            c.addWidget(label("   ·   ".join(f"{a} {b} → {c_}" for a, b, c_ in parts) if parts else
                              "Newer components are available.", "caption"))
            h.addLayout(c, 1)
            b = QPushButton("Update…")
            b.setObjectName("primary" if n == 1 else "upGame_" + g.key)
            b.setProperty("aid", "upGame_" + g.key)
            b.setEnabled(writes_ok and not busy)
            b.setToolTip("" if writes_ok else write_reason)
            b.clicked.connect(lambda _c=False, key=g.key: self.update_requested.emit(key))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
            focus.guard_actions(b)
            self.games_l.addWidget(r)
            self.rows[g.key] = (r, b)
        self._render_table(status)

    def _render_table(self, status: LocalStatus | None) -> None:
        clear_layout(self.table_l)
        T = self.table_l
        for c_, name in enumerate(("Component", "In Your Games", "Newest", "Status")):
            hl = label(name, "sectionLabel", wrap=False)
            hl.setContentsMargins(0, 6, 0, 8)
            T.addWidget(hl, 0, c_)
        rows = []
        for item in (status.upstream if status and status.live else ()):
            tone = ("Update Available", "info") if item.status == "update" else (
                ("Up To Date", "muted") if item.status == "current" else ("Pinned", "neutral"))
            rows.append((item.label.replace(" (component)", "").replace(" (XeMFG component)", ""),
                         item.installed, item.available, tone))
        self.cells = []
        r_ = 1
        if not rows:
            d = hline()
            T.addWidget(d, r_, 0, 1, 4)
            note = label("Choose Check Again to compare with the newest releases on GitHub.", "muted", wrap=True)
            note.setContentsMargins(0, 9, 0, 9)
            note.setObjectName("upTableEmpty")
            T.addWidget(note, r_ + 1, 0, 1, 4)
            self.cells.append([note])
        for a, b_, c_, st in rows:
            d = hline()
            T.addWidget(d, r_, 0, 1, 4)
            r_ += 1
            cells = [label(a, "", wrap=True), label(b_, "muted", wrap=True), label(c_, "muted", wrap=True)]
            for c2, cw in enumerate(cells):
                cw.setContentsMargins(0, 9, 0, 9)
                T.addWidget(cw, r_, c2)
            bd = badge(*st)
            T.addWidget(bd, r_, 3, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.cells.append(cells + [bd])
            r_ += 1
        T.setColumnStretch(0, 4)
        T.setColumnStretch(1, 3)
        T.setColumnStretch(2, 2)
        T.setColumnMinimumWidth(3, 130)
