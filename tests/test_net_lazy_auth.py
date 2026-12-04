"""Previews must not touch GitHub CLI credentials; real API requests still authenticate."""
from types import SimpleNamespace

from xemfg.core import net


def _fake_gh(monkeypatch, calls, token="fixture-secret"):
    """Make `gh` look installed and record every invocation (and any profile it might write)."""
    import shutil
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda name: "C:/fake/bin/gh.exe" if name == "gh" else None)

    def run(cmd, *args, **kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout=token + "\n", stderr="")

    monkeypatch.setattr(subprocess, "run", run)


def _recording_get(requests):
    def get(url, **kwargs):
        requests.append((url, kwargs))
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {})

    return get


def test_auth_is_deferred_until_first_actual_api_request(monkeypatch):
    calls, requests = [], []
    monkeypatch.setattr(net, "_gh_token", lambda: calls.append("auth") or "fixture-secret")
    fetcher = net.HttpFetcher()
    try:
        assert calls == []
    finally:
        fetcher.client.close()
    fetcher.client = SimpleNamespace(get=_recording_get(requests))
    fetcher.get_json("https://example.com/public")
    assert calls == []
    fetcher.get_json("https://api.github.com/repos/example/fixture")
    fetcher.get_json("https://api.github.com/repos/example/fixture")
    assert calls == ["auth"]
    assert requests[1][1]["headers"]["Authorization"] == "Bearer fixture-secret"
    assert "Authorization" not in requests[0][1]["headers"]


def test_dry_run_preview_does_not_consult_gh_or_write_a_profile(world, tmp_path, monkeypatch):
    from fakes import TIER_FILES
    from fakeset import make_ctx, setup_sets
    from xemfg.core.ops import apply

    _, fake = setup_sets(world)
    world.faugus_game("preview", "Preview Game", tmp_path / "Preview", TIER_FILES["native"])
    ctx = make_ctx(world, fake)
    # The frozen dry-run path constructs this real fetcher while preparing the preview.
    ctx.fetcher_factory = net.HttpFetcher
    ctx._fetcher = None

    profile = tmp_path / "gh-profile"
    monkeypatch.setenv("GH_CONFIG_DIR", str(profile))
    calls = []
    _fake_gh(monkeypatch, calls)

    preview = apply.build(ctx, ctx.resolve("Preview Game"), apply.Request(), dry_run=True)

    assert any("would download" in note for note in preview.plan.notes)
    assert calls == [], "building a preview must not invoke gh"
    assert not profile.exists(), "building a preview must not write a GitHub CLI profile"
    assert all("fixture-secret" not in message for message in ctx.ui.messages)


def test_explicit_authorization_header_does_not_consult_gh(monkeypatch):
    calls, requests = [], []
    _fake_gh(monkeypatch, calls)
    fetcher = net.HttpFetcher()
    fetcher.client.close()
    fetcher.client = SimpleNamespace(get=_recording_get(requests))
    fetcher._get("https://api.github.com/repos/example/fixture",
                 headers={"Authorization": "Bearer caller-supplied"})
    assert calls == []
    assert requests[0][1]["headers"]["Authorization"] == "Bearer caller-supplied"
