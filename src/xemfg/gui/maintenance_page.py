"""Maintenance page (approved v2): health checks and previews for XeMFG's own records and cache."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from . import focus
from .updates_page import card, scroll_page
from .widgets import label


class MaintenancePage(QWidget):
    doctor_requested = Signal()
    prune_requested = Signal()
    cleanup_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("maintenancePage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll, v = scroll_page(
            "Maintenance", "Health checks and clean-up for XeMFG's own records and cache. "
            "Mod files in your games are left alone.")
        outer.addWidget(self.scroll)
        self.buttons: dict[str, QPushButton] = {}
        for name, title, text, bname, signal, kind in (
                ("doctor", "Doctor", "Lists every installed game with its health and findings, plus any legacy "
                 "queued Steam entries.", "Run Doctor", self.doctor_requested, "Read-only check"),
                ("prune", "Prune stale records", "Finds records for games whose folder moved or is gone.",
                 "Find Stale Records…", self.prune_requested, "Shows what would change. Nothing is changed here."),
                ("gc", "Clean up cache", "Shows cache sets, stale downloads and backups that nothing needs. "
                 "The FSR4 DLL store is kept.", "Review Clean-Up…", self.cleanup_requested,
                 "Shows what would be freed. Nothing is changed here.")):
            b = QPushButton(bname)
            b.setObjectName("maint_" + name)
            b.clicked.connect(signal)
            b.setMinimumWidth(170)
            c, cv = card(title, text, b)
            cv.addWidget(label(kind, "caption"))
            v.addWidget(c)
            self.buttons[name] = b
        v.addStretch(1)
        focus.guard_actions(*self.buttons.values())
        focus.page_focus(self.scroll)

    def set_busy(self, busy: bool) -> None:
        for b in self.buttons.values():
            b.setEnabled(not busy)
