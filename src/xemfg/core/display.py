"""Read-only configured-display targeting. No supported-mode enumeration or driver setters."""
from __future__ import annotations
from dataclasses import dataclass
import math
import sys

@dataclass(frozen=True)
class Display:
    name: str
    hz: float
    vrr: bool | None = None
    reason: str = ""
    primary: bool = False

def target(hz: float, vrr: bool | None) -> int:
    if not math.isfinite(hz) or not 1 <= hz <= 1000:
        raise ValueError("Configured refresh must be between 1 and 1000 Hz")
    return max(1, min(1000, math.floor(hz * (1 if vrr is False else .95) + .5)))

def displays() -> tuple[Display, ...]:
    try:
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is None:
            return ()
        primary = app.primaryScreen()
        result = []
        for screen in app.screens():
            hz = screen.refreshRate()
            if not math.isfinite(hz) or hz <= 0:
                continue
            state, reason = (None, "Driver enabled state unavailable on this platform")
            if sys.platform == "win32":
                from .windows.display import freesync
                state, reason = freesync(screen.name())
            result.append(Display(screen.name(), hz, state, reason, screen == primary))
        return tuple(result)
    except Exception:
        return ()

def resolve(config, available=None) -> tuple[int, str]:
    screens = displays() if available is None else available
    name = getattr(config, "target_display", "")
    screen = next((s for s in screens if s.name == name), None) if name else next(
        (s for s in screens if s.primary), screens[0] if screens else None)
    override = getattr(config, "target_vrr", "auto")
    vrr = {"on": True, "off": False}.get(override, screen.vrr if screen else None)
    hz = screen.hz if screen else 60.0
    fps = target(hz, vrr)
    state = "On" if vrr is True else "Off" if vrr is False else "Unknown"
    detail = (f"{screen.name}: {hz:g} Hz configured" if screen else
              "Selected display unavailable; assuming 60 Hz")
    detail += f"; VRR {state}" + (" (override)" if override != "auto" else "")
    detail += f"; {fps} FPS"
    if vrr is None:
        detail += "; conservative assumption: 95% of refresh"
    if screen and screen.reason and override == "auto":
        detail += ". " + screen.reason
    return fps, detail
