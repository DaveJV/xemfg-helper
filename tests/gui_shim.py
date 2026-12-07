"""Test-only adapter: the old `window.config.apply/restore/adopt` vocabulary over the v2 lifecycle actions.

Lets the older native-backend tests keep asserting the same real behaviour (enabled state, a click that
starts the real job) without depending on widgets the v2 shell replaced.
"""
from __future__ import annotations

from xemfg.gui import lifecycle as L

BLOCKED_NOTE = "Blocked at the last scan"


class _Button:
    def __init__(self, window, aids):
        self.window, self.aids = window, aids

    def _live(self):
        game = self.window.state.selected
        if game is None:
            return []
        view = self.window._view_of(game)
        return [a for a in view.actions if a.id in self.aids and a.visible]

    def isEnabled(self):
        return any(a.enabled for a in self._live())

    def isHidden(self):
        return not self._live()

    def click(self):
        for a in self._live():
            if a.enabled:
                self.window._dispatch(a.id)
                return


class _Note:
    def __init__(self, window):
        self.window = window

    def text(self):
        game = self.window.state.selected
        if game is not None and L.facts_of(game, self.window.state.gpu).blocked_now:
            return BLOCKED_NOTE
        return ""


class ConfigShim:
    def __init__(self, window):
        self.apply = _Button(window, (L.SETUP, L.SAVE))
        self.restore = _Button(window, (L.REMOVE,))
        self.adopt = _Button(window, (L.MANAGE,))
        self.note = _Note(window)


def attach(window):
    window.config = ConfigShim(window)
    return window
