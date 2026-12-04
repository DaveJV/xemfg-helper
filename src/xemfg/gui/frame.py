"""A frameless main window that keeps native Windows behaviour.

The window draws its own single title row, but Windows still owns moving, resizing, Aero Snap
(drag to an edge, Win+arrow keys), double-click maximise, the system menu (Alt+Space or right-click
on the title row), the minimise/maximise animations and the drop shadow:

* the window keeps WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU;
* WM_NCCALCSIZE gives the whole window to the client area (inset by the frame when maximised,
  so nothing spills onto the neighbouring monitor);
* WM_NCHITTEST answers the resize edges and HTCAPTION for the empty parts of the title row.

Windows 11 Snap Layouts on hover over the maximise button would need HTMAXBUTTON plus non-client
mouse handling; the prototype leaves that out. Other platforms use the system frame instead.
"""
from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QWidget

AVAILABLE = sys.platform == "win32"

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
HTCLIENT, HTCAPTION = 1, 2
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 10, 11, 12, 13, 14, 15, 16, 17
GWL_STYLE = -16
WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00080000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE NOMOVE NOZORDER NOACTIVATE FRAMECHANGED
SM_CXSIZEFRAME, SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 32, 33, 92
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND = 33, 2


def _edge(x: int, y: int, w: int, h: int, b: int) -> int:
    """Resize hit for a point in window pixels, or HTCLIENT."""
    left, right, top, bottom = x < b, x >= w - b, y < b, y >= h - b
    if top and left:
        return HTTOPLEFT
    if top and right:
        return HTTOPRIGHT
    if bottom and left:
        return HTBOTTOMLEFT
    if bottom and right:
        return HTBOTTOMRIGHT
    return HTLEFT if left else HTRIGHT if right else HTTOP if top else HTBOTTOM if bottom else HTCLIENT


if AVAILABLE:
    from ctypes import wintypes

    class _MARGINS(ctypes.Structure):
        _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi")
    _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, wintypes.UINT]
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _dwmapi.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(_MARGINS)]
    _dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


class NativeFrame:
    """Native frame behaviour for one frameless top-level widget (Windows only)."""

    def __init__(self, window: QWidget, is_caption: Callable[[QPoint], bool]) -> None:
        self.window = window
        self.is_caption = is_caption  # window-local logical point -> drag area of the title row?
        self.hwnd = 0

    def install(self) -> None:
        """Call once the native window exists (first show)."""
        if not AVAILABLE or self.hwnd:
            return
        self.hwnd = int(self.window.winId())
        style = _user32.GetWindowLongPtrW(self.hwnd, GWL_STYLE)
        style |= WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
        _user32.SetWindowLongPtrW(self.hwnd, GWL_STYLE, style)
        margins = _MARGINS(0, 0, 1, 0)  # one pixel of DWM frame keeps the native shadow
        _dwmapi.DwmExtendFrameIntoClientArea(self.hwnd, ctypes.byref(margins))
        pref = ctypes.c_int(DWMWCP_ROUND)  # rounded corners on Windows 11; ignored before
        _dwmapi.DwmSetWindowAttribute(self.hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref),
                                      ctypes.sizeof(pref))
        _user32.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, SWP_FLAGS)

    def _frame_px(self, horizontal: bool) -> int:
        dpi = 96
        get_dpi = getattr(_user32, "GetDpiForWindow", None)
        if get_dpi is not None:
            dpi = get_dpi(wintypes.HWND(self.hwnd)) or 96
        metric = getattr(_user32, "GetSystemMetricsForDpi", None)
        size_idx = SM_CXSIZEFRAME if horizontal else SM_CYSIZEFRAME
        if metric is not None:
            return metric(size_idx, dpi) + metric(SM_CXPADDEDBORDER, dpi)
        return _user32.GetSystemMetrics(size_idx) + _user32.GetSystemMetrics(SM_CXPADDEDBORDER)

    def handle(self, event_type, message) -> tuple[bool, int] | None:
        """For QWidget.nativeEvent: a (handled, result) pair, or None to let Qt handle the message."""
        if not AVAILABLE or not self.hwnd or bytes(event_type) != b"windows_generic_MSG":
            return None
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_NCCALCSIZE:
            if msg.wParam and _user32.IsZoomed(msg.hWnd):
                params = _NCCALCSIZE_PARAMS.from_address(msg.lParam)
                fx, fy = self._frame_px(True), self._frame_px(False)
                r = params.rgrc[0]
                r.left, r.top, r.right, r.bottom = r.left + fx, r.top + fy, r.right - fx, r.bottom - fy
            return True, 0
        if msg.message == WM_NCHITTEST:
            x = ctypes.c_short(msg.lParam & 0xFFFF).value
            y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
            rect = wintypes.RECT()
            _user32.GetWindowRect(msg.hWnd, ctypes.byref(rect))
            lx, ly = x - rect.left, y - rect.top
            if not _user32.IsZoomed(msg.hWnd):
                hit = _edge(lx, ly, rect.right - rect.left, rect.bottom - rect.top, self._frame_px(True))
                if hit != HTCLIENT:
                    return True, hit
            dpr = self.window.devicePixelRatioF() or 1.0
            if self.is_caption(QPoint(int(lx / dpr), int(ly / dpr))):
                return True, HTCAPTION
            return True, HTCLIENT
        return None
