"""Bounded frozen scan verification must never discover the user's launchers."""
from pathlib import Path
import pytest
from xemfg.gui.smoke import isolated_context


def test_requires_disposable_marker(tmp_path):
    with pytest.raises(ValueError, match="marked"):
        isolated_context(None, tmp_path, tmp_path / "profile")


def test_isolated_discovery_never_calls_system_discovery(tmp_path, monkeypatch):
    from xemfg.core.discovery import library
    from xemfg.core.context import ScriptedUI
    def forbidden(*args, **kwargs):
        raise AssertionError("system discovery called")
    monkeypatch.setattr(library, "discover_all", forbidden)
    root = tmp_path / "library"
    root.mkdir()
    (root / ".xemfg-disposable-library").touch()
    ctx = isolated_context(ScriptedUI(), root, tmp_path / "profile")
    assert ctx.library(refresh=True).games == []
    assert ctx.locations.steam_roots == []
    assert not (tmp_path / "profile").exists()
    with pytest.raises(RuntimeError, match="network disabled"):
        ctx.fetcher_factory()


def test_scan_library_alone_refuses_normal_startup(tmp_path, monkeypatch):
    from xemfg.gui import app
    messages = []
    monkeypatch.setattr(app, "alert", lambda message, **kwargs: messages.append(message))
    assert app.main(["--scan-library", str(tmp_path)]) == 2
    assert "requires --scan-smoke" in messages[0]
