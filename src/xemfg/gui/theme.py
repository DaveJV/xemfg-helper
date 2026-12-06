"""Dark slate/blue theme: colour tokens, a Fusion palette and one style sheet.

Rhythm: 8 px steps, 16 px card padding, 32 px controls, 6 px control and 8 px card corners.
"""
from __future__ import annotations

from html import escape

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

C = {
    "window": "#0f1623",  # page background
    "titlebar": "#0b111c",
    "surface": "#141c2b",  # table, panels
    "surface_alt": "#172031",  # alternate rows
    "raised": "#1b2538",  # inputs, buttons
    "raised_hover": "#22304a",
    "border": "#26324a",
    "border_strong": "#33415c",
    "text": "#e3e8f1",
    "text_muted": "#97a3ba",
    "text_faint": "#6b778f",
    "accent": "#2f6fd8",
    "accent_hover": "#3b82f6",
    "accent_pressed": "#285fbb",
    "selection": "#1f4f9e",
    "selection_inactive": "#2b3d59",  # a selection that lost focus stays visible but subdued
    "selection_text": "#ffffff",
    "focus": "#7ab8ff",
    "close_hover": "#c42b1c",
    "ok": "#34c38f",
    "info": "#6fb0ff",
    "warn": "#f2b84b",
    "bad": "#f27370",
    "unknown": "#97a3ba",
}

TIER_COLORS = {"native-fg": C["ok"], "upscaler": C["info"], "dlssg-only": C["warn"], "unknown": C["unknown"],
               "incompatible": C["bad"]}
# Setup status. "Ready to install" is deliberately not green: it is not a promise that frame generation works.
SETUP_COLORS = {"review": C["info"], "caution": C["warn"], "unchecked": C["text_muted"], "choose": C["warn"],
                "blocked": C["bad"], "unsupported": C["unknown"], "locked": C["unknown"]}
KIND_COLORS = {"found": C["ok"], "info": C["text_muted"], "missing": C["text_muted"], "warning": C["warn"],
               "blocker": C["bad"]}


def plain_tooltip(text: str) -> str:
    """Literal text as a tooltip: names and paths from disk are never interpreted as markup."""
    if not text:
        return ""
    return f"<qt>{escape(text).replace(chr(10), '<br>')}</qt>"


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: C["window"], QPalette.ColorRole.WindowText: C["text"],
        QPalette.ColorRole.Base: C["surface"], QPalette.ColorRole.AlternateBase: C["surface_alt"],
        QPalette.ColorRole.ToolTipBase: C["raised"], QPalette.ColorRole.ToolTipText: C["text"],
        QPalette.ColorRole.Text: C["text"], QPalette.ColorRole.Button: C["raised"],
        QPalette.ColorRole.ButtonText: C["text"], QPalette.ColorRole.Highlight: C["selection"],
        QPalette.ColorRole.HighlightedText: C["selection_text"], QPalette.ColorRole.PlaceholderText: C["text_faint"],
        QPalette.ColorRole.Link: C["info"], QPalette.ColorRole.Mid: C["border"],
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(C["text_faint"]))
    app.setPalette(p)
    app.setStyleSheet(STYLE.format(**C))


STYLE = """
QWidget {{ color: {text}; font-size: 10pt; }}
QMainWindow, QDialog, #page {{ background: {window}; }}

#titleBar {{ background: {titlebar}; border-bottom: 1px solid {border}; }}
#appName {{ font-size: 10.5pt; font-weight: 600; }}
QToolButton#navTab {{
    background: transparent; border: 1px solid transparent; border-bottom: 2px solid transparent;
    color: {text_muted}; padding: 0 16px; font-size: 10pt;
}}
QToolButton#navTab:hover {{ color: {text}; }}
QToolButton#navTab:checked {{
    color: {text}; background: {raised_hover}; border-color: transparent;
    border-bottom: 2px solid {accent_hover}; font-weight: 600;
}}
QToolButton#navTab:focus {{ color: {text}; border-color: {focus}; border-bottom-color: transparent; }}
QToolButton#navTab:checked:focus {{ border-color: {focus}; border-bottom: 2px solid {accent_hover}; }}
QLabel#navBadge {{
    background: {accent}; color: white; border-radius: 8px; font-size: 8pt; font-weight: 600;
    padding: 0 4px;
}}
QToolButton#captionButton {{ background: transparent; border: none; color: {text}; }}
QToolButton#captionButton:hover {{ background: {raised_hover}; }}
QToolButton#captionButton:pressed {{ background: {border_strong}; }}
QToolButton#closeButton {{ background: transparent; border: none; color: {text}; }}
QToolButton#closeButton:hover {{ background: {close_hover}; color: white; }}
QToolButton#closeButton:pressed {{ background: #a12417; color: white; }}

QLineEdit, QComboBox {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: 6px; padding: 4px 8px;
    min-height: 22px; selection-background-color: {selection};
}}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {focus}; }}
QLineEdit:disabled, QComboBox:disabled {{
    color: {text_faint}; background: {surface}; border-color: {border};
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {raised}; border: 1px solid {border_strong}; selection-background-color: {selection};
    outline: none;
}}
QComboBox QLineEdit, QAbstractSpinBox QLineEdit {{
    border: none; padding: 0; min-height: 0; background: transparent;
}}
QLineEdit#valueField {{
    background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 0; margin-left: -3px;
    min-height: 20px;
}}
QLineEdit#valueField:focus {{ border: 1px solid {focus}; }}

QPushButton, QToolButton#inline {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: 6px; padding: 4px 14px;
    min-height: 22px;
}}
QPushButton:hover, QToolButton#inline:hover {{ background: {raised_hover}; }}
QPushButton:focus, QToolButton#inline:focus {{ border: 1px solid {focus}; background: {raised_hover}; }}
QPushButton:disabled, QToolButton#inline:disabled {{
    color: {text_faint}; border-color: {border}; background: transparent;
}}
QToolButton#inline[compact="true"] {{ padding: 0 10px; min-height: 20px; }}
QPushButton#primary {{ background: {accent}; border-color: {accent}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {accent_hover}; }}
QPushButton#primary:pressed {{ background: {accent_pressed}; }}
QPushButton#primary:focus {{ border: 2px solid white; padding: 3px 13px; }}
QPushButton#primary:disabled {{ background: transparent; border-color: {border}; color: {text_faint}; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; subcontrol-origin: padding; right: 4px; }}
QPushButton#withMenu {{ padding-right: 22px; }}
QMenu {{ background: {raised}; border: 1px solid {border_strong}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {selection}; }}

QTableView {{
    background: {surface}; alternate-background-color: {surface_alt}; border: 1px solid {border};
    border-radius: 8px; gridline-color: transparent; outline: none;
    selection-background-color: {selection}; selection-color: {selection_text};
}}
QTableView:focus {{ border: 1px solid {focus}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {surface}; color: {text_muted}; border: none; border-bottom: 1px solid {border};
    padding: 8px; font-size: 9pt; font-weight: 600;
}}
QHeaderView::section:hover {{ color: {text}; }}

QListWidget {{
    background: {surface_alt}; border: 1px solid {border}; border-radius: 6px; padding: 4px; outline: none;
}}
QListWidget:focus {{ border: 1px solid {focus}; }}
QListWidget::item {{ padding: 4px 6px; border-radius: 4px; }}
QListWidget::item:selected {{ background: {selection}; color: {selection_text}; }}
QListWidget[inactiveSelection="true"]::item:selected {{ background: {selection_inactive}; color: {text}; }}
QPlainTextEdit {{
    background: {surface}; border: 1px solid {border}; border-radius: 6px; padding: 8px;
    selection-background-color: {selection};
}}
QPlainTextEdit:focus {{ border: 1px solid {focus}; }}
QPlainTextEdit#technical {{ font-family: Consolas, monospace; font-size: 9pt; }}

QSplitter::handle:vertical {{ background: {window}; height: 8px; }}
QSplitter::handle:vertical:hover {{ background: {border}; }}
QScrollArea#plain {{ background: transparent; border: none; }}
QWidget#scrollBody {{ background: transparent; }}

#panel {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; }}
#pageTitle {{ font-size: 15pt; font-weight: 600; }}
#panelTitle {{ font-size: 11pt; font-weight: 600; }}
#gameName {{ font-size: 14pt; font-weight: 600; }}
#fieldLabel {{ color: {text_muted}; }}
#muted {{ color: {text_muted}; }}
#statusBox {{
    background: {surface_alt}; border: 1px solid {border}; border-left: 3px solid {unknown}; border-radius: 6px;
}}
#statusBox[tone="review"] {{ border-left-color: {info}; }}
#statusBox[tone="caution"], #statusBox[tone="choose"] {{ border-left-color: {warn}; }}
#statusBox[tone="blocked"] {{ border-left-color: {bad}; }}
#statusTitle {{ font-weight: 600; }}
QToolButton#disclosure {{
    background: transparent; border: 1px solid transparent; border-radius: 4px; color: {text}; padding: 3px 4px;
}}
QToolButton#disclosure:hover {{ background: {raised}; }}
QToolButton#disclosure:focus {{ border: 1px solid {focus}; }}
QCheckBox {{ spacing: 8px; padding: 3px; border: 1px solid transparent; border-radius: 4px; }}
QCheckBox:focus {{ border: 1px solid {focus}; }}

QStatusBar {{ background: {titlebar}; border-top: 1px solid {border}; color: {text_muted}; }}
QStatusBar QLabel {{ color: {text_muted}; font-size: 9pt; }}
QStatusBar::item {{ border: none; }}

QToolTip {{
    background: {raised}; color: {text}; border: 1px solid {border_strong}; padding: 8px;
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {border_strong}; border-radius: 4px; min-height: 24px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {border_strong}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""
