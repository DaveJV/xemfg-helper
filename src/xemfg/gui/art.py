"""Artwork for the views: local Steam cache images when present, else a drawn placeholder.

The backend hands over *paths* found in Steam's local library cache (never a URL). `local_art`
decodes one of those files; a missing, unreadable or undecodable file returns None so the caller
falls back to `artwork` (a gradient and the game's initials). Nothing here reads the network or
writes a file. Pixmaps are drawn at the device pixel ratio so they stay sharp on high-DPI screens.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

CAPSULE = (92, 43)  # small horizontal art in the table (Steam capsule ratio)
PORTRAIT = (120, 180)  # 2:3 library art in the lower pane


def initials(title: str) -> str:
    words = [w for w in title.replace(":", " ").replace("&", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


@lru_cache(maxsize=256)
def artwork(title: str, seed: int, width: int, height: int, dpr: float) -> QPixmap:
    """The approved v2 placeholder: a soft gradient and the game's initials."""
    pm = QPixmap(round(width * dpr), round(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(QPointF(0, 0), QPointF(width, height))
    grad.setColorAt(0, QColor.fromHsv((seed * 47) % 360, 120, 150))
    grad.setColorAt(1, QColor.fromHsv((seed * 47 + 40) % 360, 160, 70))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0, 0, width, height), 6, 6)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(max(11, height // 4))
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, initials(title))
    p.end()
    return pm


@lru_cache(maxsize=256)
def local_art(path: str | None, width: int, height: int, dpr: float) -> QPixmap | None:
    """One local image file, centre-cropped to the requested box; None when it cannot be used."""
    if not path:
        return None
    source = QPixmap(path)
    if source.isNull():
        return None
    target_w, target_h = round(width * dpr), round(height * dpr)
    if target_w <= 0 or target_h <= 0:
        return None
    scaled = source.scaled(target_w, target_h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
    x = max(0, (scaled.width() - target_w) // 2)
    y = max(0, (scaled.height() - target_h) // 2)
    cropped = scaled.copy(x, y, target_w, target_h)
    out = QPixmap(target_w, target_h)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, width, height), 3, 3)
    p.setClipPath(clip)
    # Source rect is in device pixels; the destination is in logical pixels (the pixmap's DPR).
    p.drawPixmap(QRectF(0, 0, width, height), cropped, QRectF(0, 0, target_w, target_h))
    p.end()
    return out


def picture(path: str | None, title: str, seed: int, width: int, height: int, dpr: float) -> QPixmap:
    """The local image when it loads, else the drawn placeholder. Never an empty label."""
    return local_art(path, width, height, dpr) or artwork(title, seed, width, height, dpr)
