"""Read-only report dialog (Status Report, Diagnostics, Doctor, previews): titled sections of plain lines."""
from __future__ import annotations

import html

from PySide6.QtWidgets import QDialog, QPushButton, QTextBrowser, QVBoxLayout

from .contracts import Report
from .theme import C
from .widgets import hline, label

DOC_CSS = (f"body {{ color:{C['text']}; font-size:14px; }} h3 {{ font-size:15px; font-weight:600; margin:14px 0 4px 0; }} "
           f"p {{ margin:2px 0 2px 12px; }} .m {{ color:{C['muted']}; }}")


class ReportDialog(QDialog):
    def __init__(self, report: Report, parent=None, note: str = "Read-only. Nothing is changed.") -> None:
        super().__init__(parent)
        self.setObjectName("reportDialog")
        self.setWindowTitle(report.title)
        self.resize(620, 540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(12)
        lay.addWidget(label(report.title, "dlgTitle"))
        if note:
            lay.addWidget(label(note, "muted"))
        body = QTextBrowser()
        body.setObjectName("reportBody")
        body.document().setDefaultStyleSheet(DOC_CSS)
        parts = []
        if not report.ok:
            parts.append(f"<p>{html.escape(report.message)}</p>")
        for title, lines in report.sections:
            parts.append(f"<h3>{html.escape(title)}</h3>")
            parts += [f"<p>{html.escape(line)}</p>" for line in lines]
        body.setHtml("".join(parts))
        lay.addWidget(body, 1)
        lay.addWidget(hline())
        close = QPushButton("Close")
        close.setObjectName("reportClose")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        lay.addWidget(close)
        self.body = body
