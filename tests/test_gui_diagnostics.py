"""On-disk diagnostics used by the windowed application."""
import logging
import os

from xemfg.gui import diagnostics


def test_gui_log_persists_rotates_and_captures_exceptions(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "gui.log"
    monkeypatch.setattr(diagnostics, "log_path", lambda: path)
    with diagnostics.session_log():
        handler = next(h for h in diagnostics.log.handlers if isinstance(h, logging.FileHandler))
        handler.maxBytes = 2048
        for _ in range(20):
            diagnostics.log.info("x" * 1024)
        diagnostics.log.info("end of first session")
    assert "end of first session" in path.read_text(encoding="utf-8")
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "gui.log", "gui.log.1", "gui.log.2", "gui.log.3",
    ]

    with diagnostics.session_log():
        try:
            raise OSError("fixture error")
        except OSError:
            diagnostics.log.exception("Apply failed")
    text = path.read_text(encoding="utf-8")
    assert "end of first session" in text
    assert "Apply failed" in text
    assert "Traceback" in text
    assert "OSError: fixture error" in text


def test_log_redacts_credentials_signed_urls_and_the_account_folder(tmp_path, monkeypatch):
    path = tmp_path / "gui.log"
    monkeypatch.setattr(diagnostics, "log_path", lambda: path)
    monkeypatch.setattr(diagnostics.Path, "home", classmethod(lambda cls: tmp_path / "Some Person"))
    home = str(tmp_path / "Some Person")
    title = os.path.join(home, "Games", "Title")
    with diagnostics.session_log():
        diagnostics.log.warning("Authorization: Bearer abc123secret")
        diagnostics.log.warning("token ghp_abcdefgh12345678 and api_key=0123456789abcdef")
        diagnostics.log.warning("downloading https://objects.example/file.7z?sig=signedsecret&se=1 done")
        diagnostics.log.warning("proxy https://user:hunter2@proxy.example/path")
        diagnostics.log.warning("game at %s", title)
        diagnostics.log.warning("neighbour %s2", home)
        try:
            raise OSError(2, "missing", title)
        except OSError:
            diagnostics.log.exception("Apply failed")
    text = path.read_text(encoding="utf-8")
    for secret in ("abc123secret", "ghp_abcdefgh", "0123456789abcdef", "signedsecret", "hunter2"):
        assert secret not in text
    assert "https://objects.example/file.7z?[redacted] done" in text
    shortened = os.path.join("~", "Games", "Title")
    assert f"game at {shortened}" in text
    assert repr(shortened) in text  # the traceback prints the path with repr() escaping
    assert text.count("Some Person") == 1 and "Some Person2" in text  # only the unrelated sibling name
