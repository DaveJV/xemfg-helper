"""V2 design tokens and the one application style sheet (approved prototype v2, ported unchanged).

Neutral dark gray surfaces, one blue accent (primary button, links, selected-row bar, focus ring),
4 px spacing grid, 8 px card radius, 4 px control radius. Status colours are pairs checked at
4.5:1 or better. Old key names stay defined so the dialogs that were not redesigned keep working.
"""
from __future__ import annotations

from html import escape

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

C = {"window": "#15171b", "surface": "#1c1f24", "raised": "#262a31", "hover": "#2f343d", "border": "#383e48",
     "divider": "#2a2e36", "text": "#eceef2", "muted": "#a6adba", "faint": "#6f7785", "accent": "#2b6cd6",
     "accent_h": "#3a7ce6", "accent_text": "#8dbaff", "focus": "#8dbaff", "sel": "#262d3a", "bar": "#4f8ff0",
     "danger": "#b83b36", "danger_h": "#cc4842",
     "ok": "#6fe0a3", "ok_bg": "#15392b", "info": "#8dbaff", "info_bg": "#182d4d", "warn": "#f5c166",
     "warn_bg": "#40311a", "bad": "#ff9d9d", "bad_bg": "#46222b", "muted_bg": "#2d323b", "neutral": "#d9dde5",
     "neutral_bd": "#4d5562"}
# Names used by the dialogs that were not redesigned (review, evidence, SteamGridDB, settings).
C.update({"titlebar": C["surface"], "surface_alt": C["surface"], "raised_hover": C["hover"],
          "border_strong": "#4d5562", "text_muted": C["muted"], "text_faint": C["faint"],
          "selection": C["sel"], "selection_inactive": "#20252e", "selection_text": C["text"],
          "accent_hover": C["accent_h"], "accent_pressed": "#245cb8", "unknown": C["muted"],
          "close_hover": "#c42b1c"})
# Tone -> (text, background) for status badges. Every pair is checked for >= 4.5:1 contrast.
BADGE = {t: (C[t], C[t + "_bg"]) for t in ("ok", "info", "warn", "bad")}
BADGE["muted"] = (C["muted"], C["muted_bg"])
BADGE["neutral"] = (C["neutral"], C["surface"])
FONT = '"Segoe UI Variable Text", "Segoe UI", sans-serif'

TIER_COLORS = {"native-fg": C["ok"], "upscaler": C["info"], "dlssg-only": C["warn"], "unknown": C["muted"],
               "incompatible": C["bad"]}
KIND_COLORS = {"found": C["ok"], "info": C["muted"], "missing": C["muted"], "warning": C["warn"],
               "blocker": C["bad"]}


def plain_tooltip(text: str) -> str:
    """Literal text as a tooltip: names and paths from disk are never interpreted as markup."""
    if not text:
        return ""
    return f"<qt>{escape(text).replace(chr(10), '<br>')}</qt>"


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    for role, col in ((QPalette.ColorRole.Window, C["window"]), (QPalette.ColorRole.WindowText, C["text"]),
                      (QPalette.ColorRole.Base, C["surface"]), (QPalette.ColorRole.AlternateBase, C["surface"]),
                      (QPalette.ColorRole.Text, C["text"]), (QPalette.ColorRole.Button, C["raised"]),
                      (QPalette.ColorRole.ButtonText, C["text"]), (QPalette.ColorRole.Highlight, C["sel"]),
                      (QPalette.ColorRole.HighlightedText, C["text"]), (QPalette.ColorRole.ToolTipBase, C["raised"]),
                      (QPalette.ColorRole.ToolTipText, C["text"]), (QPalette.ColorRole.PlaceholderText, C["faint"]),
                      (QPalette.ColorRole.Link, C["accent_text"]), (QPalette.ColorRole.Mid, C["border"])):
        p.setColor(role, QColor(col))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(C["faint"]))
    app.setPalette(p)
    app.setFont(QFont("Segoe UI Variable Text", 10))
    app.setStyleSheet(STYLE)


EXTRA = """
QPlainTextEdit {{ background: {surface}; border: 1px solid {divider}; border-radius: 6px; padding: 8px;
  selection-background-color: {accent}; }}
QPlainTextEdit:focus {{ border: 2px solid {focus}; padding: 7px; }}
QPlainTextEdit#technical {{ font-family: Consolas, monospace; font-size: 12px; }}
QScrollArea#plain {{ background: transparent; border: none; }}
QWidget#scrollBody {{ background: transparent; }}
#panelTitle {{ font-size: 16px; font-weight: 600; }}
#statusBox {{ background: {raised}; border: 1px solid {border}; border-left: 3px solid {faint}; border-radius: 6px; }}
#statusBox[tone="review"], #statusBox[tone="ready"], #statusBox[tone="info"] {{ border-left-color: {bar}; }}
#statusBox[tone="caution"], #statusBox[tone="choose"], #statusBox[tone="warn"] {{ border-left-color: {warn}; }}
#statusBox[tone="blocked"], #statusBox[tone="bad"] {{ border-left-color: {bad}; }}
#statusTitle {{ font-weight: 600; }}
QToolButton#disclosure {{ background: transparent; border: 1px solid transparent; border-radius: 4px;
  color: {accent_text}; padding: 4px 6px; }}
QToolButton#disclosure:hover {{ background: {raised}; }}
QToolButton#disclosure:focus {{ border: 2px solid {focus}; padding: 3px 5px; }}
QToolButton#inline {{ background: {raised}; border: 1px solid {border}; border-radius: 4px; padding: 5px 12px;
  min-height: 20px; font-weight: 600; }}
QToolButton#inline:hover:enabled {{ background: {hover}; }}
QToolButton#inline:disabled {{ color: {faint}; background: {surface}; border-color: {divider}; }}
QToolButton#inline:focus {{ border: 2px solid {focus}; padding: 4px 11px; }}
QPushButton#withMenu {{ padding-right: 22px; }}
QLabel#navBadge {{ background: {accent}; color: white; border-radius: 8px; font-size: 11px; font-weight: 600;
  padding: 0 4px; }}
QToolButton#captionButton {{ background: transparent; border: none; color: {text}; border-radius: 0; }}
QToolButton#captionButton:hover {{ background: {hover}; }}
QToolButton#closeButton {{ background: transparent; border: none; color: {text}; border-radius: 0; }}
QToolButton#closeButton:hover {{ background: {close_hover}; color: white; }}
QListWidget[inactiveSelection="true"]::item:selected {{ background: {selection_inactive}; }}
QSplitter::handle {{ background: {window}; }}
#valueField {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 0 2px; }}
#valueField:focus {{ border: 2px solid {focus}; }}
"""

STYLE = ("""
* {{ font-family: {font}; }}
QWidget {{ color: {text}; font-size: 14px; }}
QMainWindow, QDialog, #page {{ background: {window}; }}
QMenuBar {{ background: {window}; color: {muted}; font-size: 12px; }} QMenuBar::item:selected {{ background: {hover}; }}
QMenu {{ background: {raised}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {hover}; }} QMenu::item:disabled {{ color: {faint}; }}
QMenu::separator {{ height: 1px; background: {divider}; margin: 4px 8px; }}
QToolTip {{ background: {raised}; color: {text}; border: 1px solid {border}; padding: 4px 8px; font-size: 12px; }}
#nav {{ background: {surface}; border-bottom: 1px solid {divider}; }}
#appName {{ font-size: 16px; font-weight: 600; }}
#nav QPushButton {{ background: transparent; border: none; border-bottom: 2px solid transparent; padding: 11px 14px 9px 14px;
  color: {muted}; font-weight: 600; border-radius: 0; }}
#nav QPushButton:checked {{ color: {text}; border-bottom: 2px solid {bar}; }}
#nav QPushButton:hover {{ color: {text}; background: {raised}; }}
#nav QPushButton:focus {{ color: {text}; border: 2px solid {focus}; padding: 9px 12px 7px 12px; }}
#panel {{ background: {surface}; border: 1px solid {divider}; border-radius: 8px; }}
#card {{ background: {surface}; border: 1px solid {divider}; border-radius: 8px; }}
#cardTitle {{ font-size: 16px; font-weight: 600; }}
#pageTitle {{ font-size: 20px; font-weight: 600; }}
#gp_title {{ font-size: 24px; font-weight: 600; }}
#dlgTitle, #planTitle {{ font-size: 20px; font-weight: 600; }}
#bigTitle {{ font-size: 20px; font-weight: 600; }}
#sectionLabel {{ color: {muted}; font-size: 12px; font-weight: 600; }}
QLabel#muted, QLabel#fieldLabel {{ color: {muted}; }}
QLabel#caption {{ color: {muted}; font-size: 12px; }}
QLabel#body {{ color: {text}; }}
QPushButton, QToolButton {{ background: {raised}; border: 1px solid {border}; border-radius: 4px; padding: 5px 12px;
  min-height: 20px; font-weight: 600; }}
QPushButton:hover:enabled, QToolButton:hover:enabled {{ background: {hover}; }}
QPushButton:pressed:enabled, QToolButton:pressed:enabled {{ background: {surface}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {faint}; background: {surface}; border-color: {divider}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {focus}; padding: 4px 11px; }}
QPushButton#primary {{ background: {accent}; border-color: {accent}; color: white; }}
QPushButton#primary:hover:enabled {{ background: {accent_h}; border-color: {accent_h}; }}
QPushButton#primary:disabled {{ background: {surface}; color: {faint}; border-color: {divider}; }}
QPushButton#primary:focus {{ border: 2px solid {focus}; }}
QPushButton#danger {{ background: {danger}; border-color: {danger}; color: white; }}
QPushButton#danger:hover:enabled {{ background: {danger_h}; border-color: {danger_h}; }}
QPushButton#danger:disabled {{ background: {surface}; color: {faint}; border-color: {divider}; }}
QPushButton#dangerOutline {{ background: transparent; color: {bad}; border: 1px solid #6a3a41; }}
QPushButton#dangerOutline:hover:enabled {{ background: {bad_bg}; }}
QPushButton#dangerOutline:disabled {{ color: {faint}; border-color: {divider}; background: transparent; }}
QPushButton#subtle, QToolButton#subtle {{ background: transparent; border-color: transparent; color: {accent_text}; }}
QPushButton#subtle:hover:enabled, QToolButton#subtle:hover:enabled {{ background: {raised}; }}
QPushButton#subtle:disabled {{ background: transparent; border-color: transparent; color: {faint}; }}
QPushButton#subtle:focus, QToolButton#subtle:focus {{ border: 2px solid {focus}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton[hasMenuText="true"] {{ padding-right: 12px; }}
QComboBox, QLineEdit, QSpinBox {{ background: {raised}; border: 1px solid {border}; border-radius: 4px; padding: 4px 8px;
  min-height: 24px; selection-background-color: {accent}; }}
QComboBox:hover:enabled, QLineEdit:hover:enabled, QSpinBox:hover:enabled {{ border-color: #4d5562; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border: 2px solid {focus}; padding: 3px 7px; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {{ color: {faint}; background: {surface}; border-color: {divider}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {raised}; border: 1px solid {border}; selection-background-color: {hover};
  selection-color: {text}; outline: 0; padding: 4px; }}
QListWidget {{ background: {surface}; border: 1px solid {divider}; border-radius: 8px; outline: 0; padding: 4px; }}
QListWidget:focus {{ border: 2px solid {focus}; padding: 3px; }}
QListWidget::item {{ border-radius: 6px; margin: 1px 0; border-left: 3px solid transparent; }}
QListWidget::item:hover {{ background: {raised}; }}
QListWidget::item:selected {{ background: {sel}; border-left: 3px solid {bar}; }}
QListWidget#choiceList::item {{ padding: 8px 10px; }}
QTextBrowser {{ background: {surface}; border: 1px solid {divider}; border-radius: 6px; padding: 4px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3b4150; border-radius: 3px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: #4d5565; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QProgressBar {{ background: {raised}; border: none; border-radius: 3px; max-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {bar}; border-radius: 3px; }}
QLabel#badge {{ border-radius: 9px; padding: 1px 9px; font-size: 12px; font-weight: 600; }}
#banner {{ border-radius: 6px; border: 1px solid {border}; background: {raised}; }}
#banner[tone="ok"] {{ border-color: #24634a; background: {ok_bg}; }}
#banner[tone="bad"] {{ border-color: #7c3841; background: {bad_bg}; }}
#banner[tone="warn"] {{ border-color: #7a6021; background: {warn_bg}; }}
#consent {{ background: {raised}; border: 1px solid {border}; border-radius: 6px; }}
#divider {{ background: {divider}; max-height: 1px; min-height: 1px; border: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #5a6475; border-radius: 3px; background: {raised}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QCheckBox::indicator:indeterminate {{ background: #46506a; }}
QCheckBox::indicator:focus {{ border: 2px solid {focus}; }}
QStatusBar {{ background: {surface}; color: {muted}; font-size: 12px; border-top: 1px solid {divider}; }}
QFrame#compRow {{ border-bottom: 1px solid {divider}; }}
""" + EXTRA).format(font=FONT, **C)
