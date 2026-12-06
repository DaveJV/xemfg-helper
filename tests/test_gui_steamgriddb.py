"""Optional SteamGridDB integration: mocked network, real Qt widgets, no real key.

Every HTTP call is replaced by a recording fake. Nothing here reads a credential store, opens a
socket, or needs a SteamGridDB account.
"""
from __future__ import annotations

from dataclasses import replace

import json
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")

from xemfg.gui import steamgriddb
from xemfg.gui.contracts import (Compatibility, GameEntry, OptiScalerStatus, SgdbArtwork, SgdbGame,
                                 SgdbStatus, SettingsSnapshot)
from xemfg.gui.steamgriddb import (ArtworkCache, MemoryCredentialStore, SgdbError, SgdbGameRef,
                                   StateStore, SteamGridDBClient, SteamGridDBService)


def png_bytes(width: int = 600, height: int = 900) -> bytes:
    data = (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + bytes((8, 6, 0, 0, 0)) + b"\x00" * 40)
    assert len(data) >= 64
    return data


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self, size=-1):
        if size is None or size < 0:
            chunk, self._body = self._body, b""
        else:
            chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RecordingOpener:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout=None):
        self.requests.append({
            "url": request.full_url,
            "headers": {k.lower(): v for k, v in request.header_items()},
        })
        self.timeouts.append(timeout)
        if not self.responses:
            raise AssertionError("unexpected request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def json_response(payload: dict, status: int = 200) -> FakeResponse:
    return FakeResponse(status, json.dumps(payload).encode("utf-8"),
                        {"Content-Type": "application/json"})


class FakeClient:
    def __init__(self) -> None:
        self.calls = []
        self.candidates_result = (SgdbArtwork(7, "portrait",
                                              "https://cdn2.steamgriddb.com/file/one.png",
                                              score=12.0, style="alternate"),)
        self.download_result = (png_bytes(), ".png")

    def validate_key(self, key):
        self.calls.append(("validate", key))
        return "The key is valid."

    def search(self, key, term):
        self.calls.append(("search", key, term))
        return (SgdbGame(12, "Test Game", True),)

    def game_by_steam_appid(self, key, appid):
        self.calls.append(("steam", key, appid))
        return (12, "Test Game")

    def candidates(self, key, game_id, kind):
        self.calls.append(("candidates", key, game_id, kind))
        if kind == "header":
            return (SgdbArtwork(8, "header", "https://cdn2.steamgriddb.com/file/two.png",
                                score=3.0, style="alternate"),)
        return self.candidates_result

    def download(self, url):
        self.calls.append(("download", url))
        return self.download_result


@pytest.fixture
def service(tmp_path):
    credentials = MemoryCredentialStore()
    credentials.set("test-key-123456")
    return SteamGridDBService(tmp_path / "data/steamgriddb.json", tmp_path / "cache",
                              client=FakeClient(), credentials=credentials)


# ---------------------------------------------------------------- API client, mocked transport


def test_validate_and_search_use_only_the_documented_api_host_and_bearer_header():
    opener = RecordingOpener([json_response({"success": True, "data": {"id": 1, "name": "Game"}}),
                              json_response({"success": True, "data": [
                                  {"id": 12, "name": "Halo Infinite", "verified": True}]})])
    client = SteamGridDBClient(opener=opener, timeout=3)

    assert "valid" in client.validate_key("test-key-123456")
    games = client.search("test-key-123456", "Halo Infinite")

    assert games == (SgdbGame(12, "Halo Infinite", True),)
    assert opener.requests[0]["url"] == "https://www.steamgriddb.com/api/v2/games/id/1"
    assert opener.requests[1]["url"] == (
        "https://www.steamgriddb.com/api/v2/search/autocomplete/Halo%20Infinite")
    for request in opener.requests:
        assert request["headers"]["authorization"] == "Bearer test-key-123456"
        assert request["url"].startswith("https://www.steamgriddb.com/api/v2/")
    assert opener.timeouts == [3, 3]


def test_401_429_and_server_failures_have_safe_messages_without_the_key():
    for status, kind in ((401, "auth"), (429, "rate_limit"), (503, "server")):
        client = SteamGridDBClient(opener=RecordingOpener([FakeResponse(status)]), timeout=2)
        with pytest.raises(SgdbError) as caught:
            client.validate_key("super-secret-key")
        assert caught.value.kind == kind and caught.value.status == status
        assert "super-secret-key" not in str(caught.value)


def test_timeout_network_and_bad_json_are_reported_without_the_key():
    import urllib.error

    class TimeoutOpener:
        def open(self, request, timeout=None):
            raise urllib.error.URLError(TimeoutError("timed out"))

    with pytest.raises(SgdbError) as caught:
        SteamGridDBClient(opener=TimeoutOpener(), timeout=2).validate_key("super-secret-key")
    assert caught.value.kind == "timeout" and "super-secret-key" not in str(caught.value)

    with pytest.raises(SgdbError) as caught:
        SteamGridDBClient(opener=RecordingOpener([FakeResponse(200, b"not json")]),
                          timeout=2).validate_key("super-secret-key")
    assert caught.value.kind == "bad_response" and "super-secret-key" not in str(caught.value)


def test_candidates_filter_unsafe_urls_tags_and_unlisted_styles():
    payload = {"success": True, "data": [
        {"id": 1, "score": 9, "style": "alternate", "url": "https://cdn2.steamgriddb.com/ok.png",
         "thumb": "https://cdn2.steamgriddb.com/t.png", "tags": []},
        {"id": 2, "score": 8, "style": "alternate", "url": "https://evil.example/bad.png", "tags": []},
        {"id": 3, "score": 7, "style": "alternate", "url": "https://cdn2.steamgriddb.com/nsfw.png",
         "tags": ["nsfw"]},
        {"id": 4, "score": 6, "style": "mystery", "url": "https://cdn2.steamgriddb.com/x.png"},
        {"id": 5, "score": 5, "style": "no_logo", "url": "http://cdn2.steamgriddb.com/insecure.png"},
    ]}
    opener = RecordingOpener([json_response(payload)])
    rows = SteamGridDBClient(opener=opener).candidates("key-123", 12, "portrait")
    assert [row.id for row in rows] == [1]
    assert "dimensions=600x900" in opener.requests[0]["url"]
    assert "nsfw=false" in opener.requests[0]["url"]


def test_image_download_has_no_authorization_and_validates_bounds():
    opener = RecordingOpener([FakeResponse(200, png_bytes(), {"Content-Type": "image/png",
                                                              "Content-Length": "100"})])
    data, extension = SteamGridDBClient(opener=opener).download(
        "https://cdn2.steamgriddb.com/file/one.png?size=2#fragment")
    assert extension == ".png" and data.startswith(b"\x89PNG")
    assert "authorization" not in opener.requests[0]["headers"]
    assert opener.requests[0]["url"] == "https://cdn2.steamgriddb.com/file/one.png?size=2"

    oversized = RecordingOpener([FakeResponse(200, b"x", {"Content-Type": "image/png",
                                                          "Content-Length": str(10 ** 9)})])
    with pytest.raises(SgdbError) as caught:
        SteamGridDBClient(opener=oversized).download("https://cdn2.steamgriddb.com/big.png")
    assert caught.value.kind == "too_large"

    bad_type = RecordingOpener([FakeResponse(200, b"<html>" * 20, {"Content-Type": "text/html"})])
    with pytest.raises(SgdbError):
        SteamGridDBClient(opener=bad_type).download("https://cdn2.steamgriddb.com/page")


@pytest.mark.parametrize("url", [
    "http://cdn2.steamgriddb.com/a.png",
    "https://cdn2.steamgriddb.com.evil.example/a.png",
    "https://user:pass@cdn2.steamgriddb.com/a.png",
    "https://cdn2.steamgriddb.com:8443/a.png",
    "https://evil.example/a.png",
])
def test_artwork_urls_outside_the_https_cdn_are_refused(url):
    with pytest.raises(SgdbError):
        steamgriddb.validate_image_url(url)


def test_redirects_are_refused_before_they_can_carry_the_key():
    with pytest.raises(SgdbError) as caught:
        steamgriddb._NoRedirect().redirect_request(None, None, 302, "Found", {},
                                                   "https://evil.example/steal")
    assert caught.value.kind == "redirect"


def test_image_validation_rejects_bad_magic_and_extreme_dimensions():
    assert steamgriddb.validate_image(png_bytes(600, 900), "image/png") == ".png"
    with pytest.raises(SgdbError):
        steamgriddb.validate_image(b"not an image" * 20, "image/png")
    with pytest.raises(SgdbError):
        steamgriddb.validate_image(png_bytes(9000, 9000), "image/png")
    with pytest.raises(SgdbError):
        steamgriddb.validate_image(png_bytes(600, 900), "image/gif")


# ---------------------------------------------------------------- local state, cache and service


def test_state_round_trip_ignores_bad_files_and_never_stores_a_key(tmp_path):
    path = tmp_path / "state.json"
    store = StateStore(path)
    store.set_match("steam:1", 42, "Game")
    store.choices["steam:1"] = {"portrait": {"url": "https://cdn2.steamgriddb.com/a.png", "id": 1}}
    store.save()
    loaded = StateStore(path)
    assert loaded.match("steam:1") == (42, "Game")
    assert loaded.choices["steam:1"]["portrait"]["id"] == 1
    assert "key" not in path.read_text(encoding="utf-8").lower()

    path.write_text("{not json", encoding="utf-8")
    assert StateStore(path).matches == {}

    path.write_text(json.dumps({"version": 1, "opt_in": "yes", "matches": {"x": {"id": "bad"}}}),
                    encoding="utf-8")
    corrupt = StateStore(path)
    assert corrupt.opt_in is False and corrupt.matches == {}


def test_cache_is_bounded_and_content_addressed(tmp_path):
    cache = ArtworkCache(tmp_path / "cache", max_files=2, max_bytes=10000)
    first = cache.put("https://cdn2.steamgriddb.com/a.png", png_bytes(), ".png")
    second = cache.put("https://cdn2.steamgriddb.com/b.png", png_bytes(), ".png")
    third = cache.put("https://cdn2.steamgriddb.com/c.png", png_bytes(), ".png")
    assert cache.count() == 2  # one of the three was pruned to stay under the file limit
    assert sum(path.exists() for path in (first, second, third)) == 2
    assert cache.path_for("https://cdn2.steamgriddb.com/c.png") == third


def test_accept_key_stores_only_after_validation(tmp_path):
    credentials = MemoryCredentialStore()
    service = SteamGridDBService(tmp_path / "data/steamgriddb.json", tmp_path / "cache",
                                 client=FakeClient(), credentials=credentials)
    result = service.accept_key("new-key-123456")
    assert result.ok and result.changed and result.message.startswith("Valid")
    assert credentials.get() == "new-key-123456"
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"new-key-123456" not in path.read_bytes(), path


def test_accept_key_never_replaces_a_working_key_on_failure(tmp_path):
    class Rejecting(FakeClient):
        def validate_key(self, key):
            self.calls.append(("validate", key))
            raise SgdbError("auth", "SteamGridDB rejected the API key (401).", 401)

    class Offline(FakeClient):
        def validate_key(self, key):
            self.calls.append(("validate", key))
            raise SgdbError("network", "Cannot reach SteamGridDB. Local artwork still works.")

    for client, transient in ((Rejecting(), False), (Offline(), True)):
        credentials = MemoryCredentialStore()
        credentials.set("working-key")
        service = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                     client=client, credentials=credentials)
        result = service.accept_key("unverified-key")
        assert not result.ok and result.transient is transient
        assert credentials.get() == "working-key"
        assert "unverified-key" not in result.message


def test_accept_key_rejects_an_empty_or_malformed_key_without_a_request(service):
    before = service.credentials.get()
    for key in ("", "bad key with spaces"):
        result = service.accept_key(key)
        assert not result.ok and not result.transient
    assert service.client.calls == []
    assert service.credentials.get() == before


def test_service_saves_key_only_in_credentials_and_never_in_state_or_cache(service, tmp_path):
    assert service.save_key("test-key-123456").ok
    assert service.validate_key().ok
    chosen = service.choose_art("steam:1", "portrait",
                                "https://cdn2.steamgriddb.com/file/one.png", 7)
    assert chosen.ok and chosen.changed
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"test-key-123456" not in path.read_bytes(), path
    assert service.credentials.get() == "test-key-123456"


def test_local_art_wins_but_an_explicit_replacement_wins_over_local(service):
    service.choose_art("steam:1", "portrait", "https://cdn2.steamgriddb.com/file/one.png", 7)
    portrait, header = service.resolve_art("steam:1", "/steam/local.png", "/steam/header.png")
    assert Path(portrait).suffix == ".png" and Path(portrait).is_file()
    assert header == "/steam/header.png"  # no replacement for the header: local is kept


def test_missing_fetch_needs_opt_in_and_skips_local_art(service):
    ref = SgdbGameRef("steam:1", "Test Game", steam_appid="1")
    disabled = service.fetch_missing([ref])
    assert not disabled.ok and "Enable" in disabled.message
    assert not [call for call in service.client.calls if call[0] == "download"]

    service.set_opt_in(True)
    fetched = service.fetch_missing([ref])
    assert fetched.ok and fetched.changed
    portrait, header = service.resolve_art("steam:1", None, None)
    assert Path(portrait).is_file() and Path(header).is_file()

    downloads = len([call for call in service.client.calls if call[0] == "download"])
    again = service.fetch_missing([ref])
    assert again.ok and not again.changed
    assert len([call for call in service.client.calls if call[0] == "download"]) == downloads

    local = service.fetch_missing([SgdbGameRef("steam:2", "Local", has_portrait=True,
                                               has_header=True)])
    assert local.ok and not local.changed


def test_fetch_stops_on_rate_limit_without_losing_cached_work(tmp_path):
    class LimitedClient(FakeClient):
        def candidates(self, key, game_id, kind):
            raise SgdbError("rate_limit", "SteamGridDB's rate limit was reached (429).", 429)

    credentials = MemoryCredentialStore()
    credentials.set("test-key-123456")
    service = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                 client=LimitedClient(), credentials=credentials)
    service.set_opt_in(True)
    result = service.fetch_missing([SgdbGameRef("steam:1", "Test", steam_appid="1")])
    assert not result.ok and result.status is not None
    assert "rate limit" in result.message.lower()


def test_safe_store_is_labelled_session_only_when_the_os_store_is_disabled(monkeypatch):
    from xemfg.gui.steamgriddb import SafeCredentialStore

    monkeypatch.setenv("XEMFG_DISABLE_OS_CREDENTIALS", "1")
    store = SafeCredentialStore()
    assert not store.persistent
    assert "session" in store.label.lower()
    assert store.set("test-key-123456") and store.get() == "test-key-123456"


def test_without_a_key_no_search_reaches_the_client(service):
    service.credentials.delete()
    result = service.search("Anything")
    assert not result.ok and "key" in result.message.lower()
    assert service.client.calls == []


# ---------------------------------------------------------------- Qt settings page


def make_game() -> GameEntry:
    return GameEntry(
        key="steam:1", title="Test Game", apis=("DirectX 12",), executable="Game.exe",
        install_dir="/games/Test", compatibility=Compatibility("native-fg", "Native FG"),
        optiscaler=OptiScalerStatus(False, "Not checked"))


def test_settings_page_opt_in_and_valid_key_enable_fetch_immediately(qtbot):
    from xemfg.gui.settings_page import SettingsPage

    page = SettingsPage()
    qtbot.addWidget(page)
    page.show_settings(SettingsSnapshot())
    page.show_sgdb(SgdbStatus(key_present=True, opt_in=False), (make_game(),))
    assert not page.sgdb_fetch.isEnabled()
    assert "Allow downloading missing artwork" in page.sgdb_fetch_info.text()

    opted = []
    page.sgdb_opt_in_requested.connect(opted.append)
    page.sgdb_opt_in.setChecked(True)
    assert opted == [True]
    page.update_sgdb_status(SgdbStatus(configured=True, key_present=True, opt_in=True))
    assert page.sgdb_opt_in.isChecked()  # the confirmed permission is reflected at once
    assert page.sgdb_fetch.isEnabled()   # no rescan or restart needed
    assert page.sgdb_fetch_info.text() == ""

    page.sgdb_opt_in.setChecked(False)
    assert opted == [True, False]
    page.update_sgdb_status(SgdbStatus(configured=True, key_present=True, opt_in=False))
    assert not page.sgdb_opt_in.isChecked()
    assert not page.sgdb_fetch.isEnabled()


def test_settings_page_fetch_explains_a_missing_key_or_no_eligible_art(qtbot):
    from xemfg.gui.settings_page import SettingsPage

    page = SettingsPage()
    qtbot.addWidget(page)
    page.show_settings(SettingsSnapshot())
    page.show_sgdb(SgdbStatus(key_present=False, opt_in=True), (make_game(),))
    assert not page.sgdb_fetch.isEnabled()
    assert "valid API key" in page.sgdb_fetch_info.text()

    page.update_sgdb_status(SgdbStatus(configured=True, key_present=True, opt_in=True))
    assert page.sgdb_fetch.isEnabled()

    covered = replace(make_game(), art_portrait="/art/portrait.png", art_header="/art/header.png")
    page.show_sgdb(SgdbStatus(configured=True, key_present=True, opt_in=True), (covered,))
    assert not page.sgdb_fetch.isEnabled()
    assert "No library game is missing" in page.sgdb_fetch_info.text()

    page.show_sgdb(SgdbStatus(configured=True, key_present=True, opt_in=True), ())
    assert not page.sgdb_fetch.isEnabled()
    assert "Add a game" in page.sgdb_fetch_info.text()


def test_opt_in_is_persisted_and_reverted_when_the_state_cannot_be_saved(tmp_path, monkeypatch):
    credentials = MemoryCredentialStore()
    service = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                 client=FakeClient(), credentials=credentials)
    assert not service.status().opt_in
    assert service.set_opt_in(True).ok
    assert service.status().opt_in

    reloaded = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                  client=FakeClient(), credentials=credentials)
    assert reloaded.status().opt_in  # explicit consent survives a restart

    def broken_save():
        raise OSError("disk is full")

    monkeypatch.setattr(service.state, "save", broken_save)
    result = service.set_opt_in(False)
    assert not result.ok
    assert service.status().opt_in  # an unpersisted toggle is not shown as consent


def _real_sgdb_window(qtbot, service):
    from types import SimpleNamespace

    from xemfg.gui.core_worker import CoreWorker
    from xemfg.gui.main_window import MainWindow

    worker = CoreWorker(lambda ui: SimpleNamespace(steamgriddb=service))
    window = MainWindow(worker=worker, native_frame=False, auto_scan=False)
    qtbot.addWidget(window)
    return window


def _close_window(window, qtbot):
    window.close()
    qtbot.waitUntil(lambda: window._stopped, timeout=5000)


def _assert_controls_recovered(window):
    page = window.settings_page
    assert window.scan_button.isEnabled()
    for button in (window.add_library, window.add_game, window.manage_libraries):
        assert button.isEnabled()
    assert window.config.isEnabled()
    assert page.sgdb_retry.isEnabled() and page.sgdb_clear.isEnabled()
    assert page.sgdb_opt_in.isEnabled()
    assert page.updates_section.refresh.isEnabled()
    assert window.table.isEnabled()
    assert all(button.isEnabled() for button in window.title_bar.tabs.buttons())


def test_valid_key_with_real_worker_restores_every_control_and_fetch(qtbot, tmp_path):
    from xemfg.gui.core_worker import Outcome
    from xemfg.gui.steamgriddb import MemoryCredentialStore, SgdbResult, SteamGridDBService

    credentials = MemoryCredentialStore()
    service = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                 client=FakeClient(), credentials=credentials)
    assert service.set_opt_in(True).ok
    window = _real_sgdb_window(qtbot, service)
    page = window.settings_page
    page.show_sgdb(SgdbStatus(key_present=False, opt_in=True), (make_game(),))
    page.sgdb_key.setText("test-key-123456")
    page.sgdb_key.editingFinished.emit()
    qtbot.waitUntil(lambda: not window._is_busy(), timeout=8000)
    qtbot.waitUntil(lambda: page.sgdb_key_status.text() == "Valid", timeout=8000)

    _assert_controls_recovered(window)
    assert page.sgdb_fetch.isEnabled()  # valid saved key + consent + a game missing art
    window.title_bar.tabs.button(1).click()
    assert window.pages.currentWidget() is page

    # A stale request id must not disable anything or steal the active state.
    window._completed(Outcome(999, "ok", report=SgdbResult(True, "stale")))
    _assert_controls_recovered(window)
    _close_window(window, qtbot)


@pytest.mark.parametrize("mode", ["invalid", "network", "exception", "save-failure"])
def test_failed_key_check_also_releases_global_busy(qtbot, tmp_path, monkeypatch, mode):
    from xemfg.gui.steamgriddb import MemoryCredentialStore, SteamGridDBService

    class FailingClient(FakeClient):
        def validate_key(self, key):
            self.calls.append(("validate", key))
            if mode == "invalid":
                raise SgdbError("auth", "SteamGridDB rejected the API key (401).", 401)
            if mode == "network":
                raise SgdbError("network", "Cannot reach SteamGridDB. Local artwork still works.")
            return "The key is valid."

    class FailingStore(MemoryCredentialStore):
        def set(self, secret):
            raise OSError("credential store unavailable")

    credentials = FailingStore() if mode == "save-failure" else MemoryCredentialStore()
    service = SteamGridDBService(tmp_path / "data/state.json", tmp_path / "cache",
                                 client=FailingClient(), credentials=credentials)
    if mode == "exception":
        def explode(key):
            raise RuntimeError("unexpected failure")
        monkeypatch.setattr(service, "accept_key", explode)
    window = _real_sgdb_window(qtbot, service)
    page = window.settings_page
    page.show_sgdb(SgdbStatus(key_present=False, opt_in=True), (make_game(),))
    page.sgdb_key.setText("test-key-123456")
    page.sgdb_key.editingFinished.emit()
    qtbot.waitUntil(lambda: not window._is_busy(), timeout=8000)
    qtbot.waitUntil(lambda: page.sgdb_key_status.text() != "Checking the key…", timeout=8000)

    _assert_controls_recovered(window)
    assert page.sgdb_key_status.text().startswith(("Not saved", "Valid"))  # never left mid-check
    if mode != "save-failure":
        assert page.sgdb_key_status.text().startswith("Not saved")
        assert not page.sgdb_fetch.isEnabled()
    _close_window(window, qtbot)


def test_settings_page_key_is_masked_show_hide_validate_clear_and_links(qtbot):
    from PySide6.QtWidgets import QApplication, QLineEdit

    from xemfg.gui.settings_page import SettingsPage

    page = SettingsPage()
    qtbot.addWidget(page)
    page.show_settings(SettingsSnapshot())
    page.show_sgdb(SgdbStatus(configured=True, key_present=True, storage="Windows Credential Manager",
                              opt_in=False, cached=2), (make_game(),))
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Password
    assert "credential manager" in page.sgdb_storage.text().lower()
    assert "steamgriddb.com/profile/preferences" in page.sgdb_links.text()
    assert "steamgriddb.com/terms" in page.sgdb_links.text()
    assert page.sgdb_opt_in.isChecked() is False
    assert not page.sgdb_fetch.isEnabled()  # the batch button waits for the explicit opt-in
    page.show_sgdb(SgdbStatus(configured=True, key_present=True, storage="Windows Credential Manager",
                              opt_in=True, cached=2), (make_game(),))
    assert page.sgdb_fetch.isEnabled()

    # A saved credential is never loaded into the field, so there is nothing to reveal yet.
    assert page.sgdb_key.text() == ""
    assert not page.sgdb_show.isEnabled()
    page.sgdb_show.setChecked(True)  # nothing can be revealed while the field is empty
    assert not page.sgdb_show.isChecked()
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Password

    page.sgdb_key.setText("test-key-123456")
    assert page.sgdb_show.isEnabled()
    page.sgdb_show.setChecked(True)
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Normal
    assert page.sgdb_show.text() == "&Hide"
    page.sgdb_show.setChecked(False)
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Password
    assert page.sgdb_show.text() == "&Show"

    checked, cleared, opted = [], [], []
    page.sgdb_accept_key_requested.connect(checked.append)
    page.sgdb_clear_key_requested.connect(lambda: cleared.append(True))
    page.sgdb_opt_in_requested.connect(opted.append)

    page.sgdb_key.setText("test-key-123456")
    assert checked == []  # typing alone never sends a request
    page.sgdb_key.editingFinished.emit()
    assert checked == ["test-key-123456"]  # one check when editing finishes
    page.sgdb_key.editingFinished.emit()
    assert checked == ["test-key-123456"]  # the unchanged text is not checked again
    page.show_sgdb_key_result("Valid. Saved.", True)
    assert page.sgdb_key_status.text() == "Valid"
    assert "34c38f" in page.sgdb_key_status.styleSheet()
    page.show_sgdb(SgdbStatus(configured=True, key_present=True, opt_in=True,
                              storage="Windows Credential Manager"), (make_game(),))
    assert page.sgdb_key_status.text() == "Valid"  # survives the status refresh after saving
    page.show_sgdb_key_result("SteamGridDB rejected the API key (401).", False)
    assert page.sgdb_key_status.text().startswith("Not saved: ")
    assert "f2b84b" in page.sgdb_key_status.styleSheet()
    page.show_sgdb_key_result("SteamGridDB did not answer in time.", False, True)
    assert page.sgdb_key_status.text().startswith("Not saved, could not verify: ")
    page.sgdb_key.editingFinished.emit()
    assert checked == ["test-key-123456"]  # focus changes do not repeat a failed check
    page.sgdb_retry.click()
    assert checked[-1] == "test-key-123456"  # Retry checks the same text again
    page.sgdb_opt_in.setChecked(False)
    page.sgdb_opt_in.setChecked(True)
    assert opted == [False, True]
    page.sgdb_show.setChecked(True)
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Normal
    page.sgdb_clear.click()
    assert cleared == [True] and page.sgdb_key.text() == ""
    # Clearing the field returns to the masked state and removes the reveal control.
    assert page.sgdb_key.echoMode() == QLineEdit.EchoMode.Password
    assert page.sgdb_show.text() == "&Show"
    assert not page.sgdb_show.isChecked()
    assert not page.sgdb_show.isEnabled()

    page.show_sgdb(SgdbStatus(), (make_game(),), demo=True)
    assert not page.sgdb.isEnabled()
    assert "Demo mode" in page.sgdb_status.text()


def test_bridge_scan_reads_cached_replacement_without_network_and_keeps_local_header(tmp_path):
    from types import SimpleNamespace

    from xemfg.core.models import CompatReport, Game, Source, Tier
    from xemfg.gui.bridge import ReadOnlyContext

    steam = tmp_path / "Steam"
    cache = steam / "appcache/librarycache"
    cache.mkdir(parents=True)
    (cache / "1_header.png").write_bytes(png_bytes(460, 215))
    game = Game("steam:1", "Test Game", Source.STEAM, tmp_path / "Test", tmp_path / "Test/Game.exe", [],
                appid="1")
    report = CompatReport(Tier.NATIVE_FG, "FSRFG", reasons=[], warnings=[], graphics_api=["DirectX 12"])

    class FakeContext:
        def __init__(self):
            self.paths = SimpleNamespace(cache_dir=tmp_path / "cache", data_dir=tmp_path / "data",
                                         config_file=tmp_path / "config.toml",
                                         manifest_file=tmp_path / "manifest.toml")
            self.manifest = None
            self.config = SimpleNamespace(roots=[], dmfg_target=171, default_proxy="dxgi.dll",
                                          fsr4="official", exe_overrides={})
            credentials = MemoryCredentialStore()
            credentials.set("test-key-123456")
            self.steamgriddb = SteamGridDBService(tmp_path / "data/steamgriddb.json",
                                                  tmp_path / "cache/steamgriddb",
                                                  client=FakeClient(), credentials=credentials)
            self.steamgriddb.choose_art("steam:1", "portrait",
                                        "https://cdn2.steamgriddb.com/file/one.png", 7)

        def library(self, **kwargs):
            return SimpleNamespace(games=[game], errors=[], steam=SimpleNamespace(root=steam))

        def compat(self, item):
            return report

        def gpu_selection(self):
            raise RuntimeError("no GPU adapter in this fixture")

    adapter = ReadOnlyContext(lambda ui: FakeContext(), SimpleNamespace())
    result = adapter.scan(lambda: None)
    entry = result.snapshot.games[0]
    assert entry.art_portrait and Path(entry.art_portrait).is_file()
    assert Path(entry.art_portrait).is_relative_to(tmp_path / "cache")
    assert entry.art_header == str((cache / "1_header.png").resolve())  # local art still wins here
    assert result.snapshot.sgdb is not None and result.snapshot.sgdb.configured
    assert result.snapshot.sgdb.cached == 1


def test_main_window_routes_explicit_steamgriddb_actions_and_rescans_only_after_a_change(qtbot):
    from PySide6.QtCore import QObject, Signal

    from xemfg.gui.contracts import SgdbArtChoice
    from xemfg.gui.core_worker import Outcome
    from xemfg.gui.main_window import MainWindow
    from xemfg.gui.steamgriddb import SgdbResult

    class FakeWorker(QObject):
        completed = Signal(object)
        prompt = Signal(object)
        notice = Signal(object)
        stopped = Signal()

        def __init__(self):
            super().__init__()
            self.calls = []

        def submit(self, operation="scan", request=None):
            self.calls.append((operation, request))
            return len(self.calls)

        def cancel(self, request_id):
            pass

        def respond(self, prompt, answer):
            return False

        def close(self):
            pass

        def wait(self, timeout_ms=0):
            return True

    worker = FakeWorker()
    window = MainWindow(worker=worker, native_frame=False, auto_scan=False)
    qtbot.addWidget(window)

    window._sgdb_search("Test Game")
    assert worker.calls[-1] == ("sgdb_search", "Test Game")
    worker.completed.emit(Outcome(1, "ok", report=SgdbResult(
        True, "One result", games=(SgdbGame(12, "Test Game", True),))))
    qtbot.waitUntil(lambda: window.settings_page.sgdb_results.count() == 1)
    assert window.settings_page.sgdb_results.item(0).text().startswith("Test Game")
    assert [call[0] for call in worker.calls] == ["sgdb_search"]  # search does not rescan

    window.settings_page.show_sgdb(SgdbStatus(), (make_game(),))
    window._sgdb_accept_key("test-key-123456")
    assert worker.calls[-1] == ("sgdb_accept_key", "test-key-123456")
    worker.completed.emit(Outcome(2, "ok", report=SgdbResult(
        True, "Valid. Saved.", status=SgdbStatus(configured=True, key_present=True, opt_in=False),
        changed=True)))
    qtbot.waitUntil(lambda: window.settings_page.sgdb_key_status.text() == "Valid")
    assert [call[0] for call in worker.calls] == ["sgdb_search", "sgdb_accept_key"]  # no rescan needed
    assert not window.settings_page.sgdb_fetch.isEnabled()  # explicit download permission is still off

    window._sgdb_opt_in(True)
    assert worker.calls[-1] == ("sgdb_set_opt_in", True)
    worker.completed.emit(Outcome(3, "ok", report=SgdbResult(
        True, "Missing-art fetching is enabled.", status=SgdbStatus(
            configured=True, key_present=True, opt_in=True), changed=True)))
    qtbot.waitUntil(lambda: window.settings_page.sgdb_fetch.isEnabled())
    assert window.settings_page.sgdb_opt_in.isChecked()
    assert [call[0] for call in worker.calls] == [
        "sgdb_search", "sgdb_accept_key", "sgdb_set_opt_in"]  # permission change needs no rescan

    window._sgdb_choose_art(SgdbArtChoice("steam:1", "portrait",
                                          "https://cdn2.steamgriddb.com/file/one.png", 7))
    assert worker.calls[-1][0] == "sgdb_choose_art"
    worker.completed.emit(Outcome(4, "ok", report=SgdbResult(True, "Saved", changed=True)))
    qtbot.waitUntil(lambda: worker.calls[-1][0] == "scan")
    window._stopped = True
    window.close()


def test_settings_page_match_and_artwork_actions_are_explicit(qtbot):
    from xemfg.gui.settings_page import SettingsPage

    page = SettingsPage()
    qtbot.addWidget(page)
    page.show_settings(SettingsSnapshot())
    page.show_sgdb(SgdbStatus(configured=True, key_present=True), (make_game(),))
    page.show_sgdb_search([SgdbGame(12, "Test Game", True)], "Found one")
    assert page.sgdb_results.count() == 1
    searched, matched, requested, chosen = [], [], [], []
    page.sgdb_search_requested.connect(searched.append)
    page.sgdb_match_requested.connect(matched.append)
    page.sgdb_candidates_requested.connect(requested.append)
    page.sgdb_choose_art_requested.connect(chosen.append)

    page.sgdb_search.setText("Test Game")
    page.sgdb_search_button.click()
    assert searched == ["Test Game"]
    page.sgdb_results.setCurrentRow(0)
    page.sgdb_match.click()
    assert matched and matched[0].game_id == 12
    page.sgdb_find.click()
    assert requested and requested[0].kind == "portrait"
    page.show_sgdb_artwork([SgdbArtwork(7, "portrait", "https://cdn2.steamgriddb.com/a.png")],
                           "One result")
    page.sgdb_artwork.setCurrentRow(0)
    page.sgdb_use.click()
    assert chosen and chosen[0].art_id == 7
