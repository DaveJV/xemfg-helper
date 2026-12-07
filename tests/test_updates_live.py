"""Live upstream component discovery, the v1.7.3 MFG Unlocker release, and safe updates.

The routes mirror the authoritative upstream facts verified on 2026-12-05:
dashdogy/MFG-Unlocker v1.7.3 pairs with the unchanged mfgunlocker-v1.7.2
OptiScaler build and nightly-20261122. It is a component release, not an
XeMFG Helper application version.
"""
from __future__ import annotations

import json

import pytest

from xemfg.core import manifest
from xemfg.core.context import ScriptedUI
from xemfg.core.ops import apply, components, install as install_ops
from xemfg.core.ops.check import refresh
from xemfg.core.upstream import parse_which_build

from fakes import TIER_FILES, FakeFetcher
from fakeset import make_ctx, setup_sets, sha, zipbytes

GH = "https://github.com"
API = "https://api.github.com/repos"
RAW = "https://raw.githubusercontent.com"

DOCS = """# MFG Unlocker

## Which OptiScaler build

MFG Unlocker V1.7.3 works with a current upstream OptiScaler 10 nightly,
nightly-20261122 or newer.

Our OptiScaler build is optional and unchanged for V1.7.3:
[OptiScaler for MFG Unlocker V1.7.2](https://github.com/dashdogy/OptiScaler/releases/tag/mfgunlocker-v1.7.2).

## Next
"""


def live_routes() -> tuple[dict, bytes]:
    mfgu_dll = b"MZ MFGUnlocker 1.7.3"
    mfgu_zip = zipbytes({"MFGUnlocker.dll": mfgu_dll})
    nightly_zip = zipbytes({"OptiScaler.dll": b"MZ OptiScaler nightly 20261122"})
    sums = f"{sha(mfgu_zip).upper()}  MFGUnlocker-v1.7.3.zip\n{sha(mfgu_dll).upper()}  MFGUnlocker.dll\n"
    routes = {
        f"{API}/dashdogy/MFG-Unlocker/releases/latest": {"tag_name": "v1.7.3"},
        f"{RAW}/dashdogy/MFG-Unlocker/v1.7.3/docs/optiscaler.md": DOCS,
        f"{GH}/dashdogy/MFG-Unlocker/releases/download/v1.7.3/SHA256SUMS.txt": sums,
        f"{GH}/dashdogy/MFG-Unlocker/releases/download/v1.7.3/MFGUnlocker-v1.7.3.zip": mfgu_zip,
        f"{API}/dashdogy/OptiScaler/releases/tags/mfgunlocker-v1.7.2": {"assets": [
            {"name": "OptiScaler.dll", "digest": "sha256:" + "a" * 64}]},
        f"{API}/optiscaler/OptiScaler-nightly/releases/tags/nightly-20261122": {"assets": [
            {"name": "OptiScaler_v10.0.0-pre1_20261122_ab1f3d49.7z",
             "digest": "sha256:" + sha(nightly_zip)}]},
        f"{GH}/optiscaler/OptiScaler-nightly/releases/download/nightly-20261122/"
        "OptiScaler_v10.0.0-pre1_20261122_ab1f3d49.7z": nightly_zip,
        f"{API}/optiscaler/OptiScaler-nightly/releases?per_page=30": [{"tag_name": "nightly-20261122"}],
        f"{API}/zgauthier2000/fsr4-shader-performance-overrides/releases?per_page=30": [
            {"tag_name": "dll-2026-11-22"}],
        f"{API}/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/releases/latest": {"tag_name": "v2.4.0"},
        f"{GH}/zgauthier2000/fsr4-shader-performance-overrides/releases/download/dll-2026-11-22/"
        "SHA256SUMS": (__import__("pathlib").Path(__file__).parent / "data/cy-sums.txt").read_text(),
    }
    return routes, mfgu_dll


def installed_world(world, tmp_path):
    """A managed game whose recorded per-game configuration must survive an update."""
    _m, installed_fetcher = setup_sets(world)
    root = world.faugus_game("g", "Game", tmp_path / "G", TIER_FILES["native"])
    ctx = make_ctx(world, installed_fetcher)
    game = ctx.resolve("Game")
    assert install_ops.install(
        ctx, game, apply.Request(fsr4="cyboman:exact-l", dmfg_target=144, fg_input="FSRFG"),
        yes=True).ok
    return root, game.key


def test_v173_is_a_component_and_check_reports_it_live(world, tmp_path):
    from xemfg.gui.production import live_status
    from xemfg.version import project_version

    routes, _ = live_routes()
    root, key = installed_world(world, tmp_path)
    ctx = make_ctx(world, FakeFetcher(routes))

    assert parse_which_build(DOCS, "v1.7.3") == ("mfgunlocker-v1.7.2", "nightly-20261122")
    report = live_status(ctx, project_version())

    assert report.live and report.available and not report.error
    mfgu = next(item for item in report.upstream if item.component == "mfgu")
    assert mfgu.installed == "v-t1" and mfgu.available == "v1.7.3" and mfgu.status == "update"
    assert "MFG Unlocker" in mfgu.label and "component" in mfgu.label.lower()
    game_row = next(item for item in report.games
                    if item.game_key == key and item.component == "mfgu")
    assert game_row.version == "v1.7.3" and game_row.status == "update"
    details = "\n".join(report.details)
    assert f"XeMFG Helper (application): {project_version()}" in details
    assert "MFG Unlocker (XeMFG component): known v-t1; available v1.7.3" in details
    assert "not the XeMFG Helper application version" in details
    assert "XeMFG v1.7.3" not in report.summary
    assert "component update" in report.summary


def test_unreachable_upstream_never_claims_an_update(world, tmp_path):
    from xemfg.gui.production import live_status
    from xemfg.version import project_version

    installed_world(world, tmp_path)
    report = live_status(make_ctx(world, FakeFetcher({})), project_version())

    assert not report.live and not report.available and report.error
    assert "could not be read" in report.summary
    assert not any(item.status == "update" for item in report.upstream)
    assert all(item.available in ("", "unknown") for item in report.upstream)
    assert "v1.7.3" not in "\n".join(report.details)


def test_explicit_update_preserves_per_game_configuration(world, tmp_path):
    from xemfg.gui.contracts import UpdateRequest
    from xemfg.gui.operations import execute_update

    routes, mfgu_dll = live_routes()
    root, key = installed_world(world, tmp_path)
    ui = ScriptedUI()

    class ReviewUI(ScriptedUI):
        def confirm_review(self, review, message):
            self.confirms.append(message)
            return True

    ui = ReviewUI()
    ctx = make_ctx(world, FakeFetcher(routes), ui=ui)
    refresh(ctx)
    ctx.reload_manifest()
    before = json.loads((root / ".xemfg/state.json").read_text())
    options_before = before["options"]
    ini_before = (root / "OptiScaler.ini").read_text()
    fsr4_before = (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes()

    result = execute_update(ctx, ui, lambda: None, UpdateRequest(key, "mfgu", "v1.7.3"))

    assert result.ok and result.written and result.message == "Updated"
    after = json.loads((root / ".xemfg/state.json").read_text())
    assert after["options"] == options_before
    assert after["components"]["mfgu"]["version"] == "v1.7.3"
    assert after["components"]["nightly"]["version"] == "nightly-t1"
    assert after["components"]["optiscaler"]["version"] == "mfgu-t1"
    assert after["components"]["fsr4"]["version"] == "dll-t1"
    assert (root / "OptiScaler/plugins/MFGUnlocker.asi").read_bytes() == mfgu_dll
    assert (root / "OptiScaler.ini").read_text() == ini_before
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == fsr4_before
    assert ui.confirms and "recorded frame-generation, target and FSR4 settings are preserved" in ui.confirms[-1]


def test_openfg_conflicted_managed_game_is_not_offered_or_counted(world, tmp_path):
    """A managed game with a separate OpenFG setup keeps its record but gets no update offer."""
    from xemfg.gui.production import live_status
    from xemfg.version import project_version

    routes, _ = live_routes()
    root, key = installed_world(world, tmp_path)
    ctx = make_ctx(world, FakeFetcher(routes))
    offered = live_status(ctx, project_version())
    assert any(item.game_key == key and item.status == "update" for item in offered.games)

    state_before = (root / ".xemfg/state.json").read_bytes()
    registry_before = world.paths.registry_file.read_bytes()
    (root / "OpenFgRuntime.dll").write_bytes(b"MZ OpenFG runtime")
    report = live_status(ctx, project_version())

    assert not any(item.game_key == key for item in report.games)
    details = "\n".join(report.details)
    assert "OpenFG setup detected" in details and "OpenFgRuntime.dll" in details
    assert "No component update is offered" in report.summary
    assert (root / ".xemfg/state.json").read_bytes() == state_before
    assert world.paths.registry_file.read_bytes() == registry_before


def test_openfg_conflicted_game_is_not_outdated_or_eligible_for_batch_update(world, tmp_path):
    """Health and a batch update treat a late OpenFG setup as a conflict, not an available update."""
    import pytest

    from xemfg.core.ops import health
    from xemfg.core.ops.common import OpError

    world.faugus_game("h", "Other", tmp_path / "H", TIER_FILES["native"])
    root, key = installed_world(world, tmp_path)
    _m, fetcher = setup_sets(world)
    ui = ScriptedUI(answer=False)
    ctx = make_ctx(world, fetcher, ui=ui)
    assert install_ops.install(ctx, ctx.resolve("Other"), apply.Request(fsr4="cyboman:exact-l"),
                               yes=True).ok
    ctx.manifest.current = "t2"
    ctx.manifest.set_latest_from("t2")
    entry = ctx.registry.get(key)
    assert health.check_entry(ctx, entry).status == "outdated"

    state_before = (root / ".xemfg/state.json").read_bytes()
    registry_before = world.paths.registry_file.read_bytes()
    (root / "OpenFgRuntime.dll").write_bytes(b"MZ OpenFG runtime")
    game = ctx.resolve("Game")

    report = health.check_entry(ctx, entry)
    assert report.status == "ok"  # list, status, doctor and the TUI banner stay quiet
    assert not any(f.fix.startswith("xemfg update") for f in report.findings)
    assert any("OpenFG is installed" in f.message for f in report.findings)
    with pytest.raises(OpError, match="OpenFG"):
        components.plan_update(ctx, game)

    results = install_ops.update_batch(ctx, [game, ctx.resolve("Other")])
    assert ui.confirms == ["Update 1 install(s)?"]  # only the eligible game is counted
    assert results[0].ok and "not offered" in results[0].message
    assert not results[1].ok  # the scripted answer declined the eligible game
    assert (root / ".xemfg/state.json").read_bytes() == state_before
    assert world.paths.registry_file.read_bytes() == registry_before


def test_updates_page_offers_only_explicit_per_game_updates(qtbot):
    from xemfg.gui.contracts import (Compatibility, GameEntry, LocalStatus, OptiScalerStatus, UpdateItem)
    from xemfg.gui.updates_page import UpdatesPage

    page = UpdatesPage()
    qtbot.addWidget(page)
    item = UpdateItem("mfgu", "MFG Unlocker (XeMFG component)", "v1.7.2", "v1.7.3", "update",
                      version="v1.7.3", game_key="faugus:g", game_title="Game")
    status = LocalStatus(True, "Upstream checked. 1 component update available.", (), app_version="x",
                         upstream=(item,), games=(item,), live=True)
    game = GameEntry("faugus:g", "Game", (), "G.exe", "C:/g", Compatibility("native-fg", "s"),
                     OptiScalerStatus(True, "Managed", update="available",
                                      update_rows=(("MFG Unlocker", "v1.7.2", "v1.7.3"),)))
    page.render([game], 1, status, writes_ok=True, write_reason="", busy=False, checking=False, error="", dpr=1.0)
    assert page.summary.text() == "1 game has an update available"
    assert not page.all_button.isVisibleTo(page)  # one update: that row's button is the primary
    row, button = page.rows["faugus:g"]
    assert button.text() == "Update…" and button.isEnabled()
    seen = []
    page.update_requested.connect(seen.append)
    button.click()
    assert seen == ["faugus:g"]


def test_update_badge_counts_only_live_unique_eligible_updates():
    from dataclasses import replace

    from xemfg.gui.contracts import LocalStatus, UpdateItem, UpdateRequest
    from xemfg.gui.state import eligible_update_count, without_applied_update

    def item(key, component="mfgu", status="update", version="v1.7.3", available="v1.7.3"):
        return UpdateItem(component, f"{component} (XeMFG component)", "v1.7.2", available, status,
                          version=version, game_key=key, game_title=key)

    mfgu = item("faugus:g")
    duplicate = item("faugus:g")
    fsr4 = item("faugus:g", component="fsr4", version="dll-2", available="dll-2")
    pinned = item("faugus:h", status="pinned", version="")
    missing_version = item("faugus:h", version="", available="v1.7.4")
    upstream_only = item("", component="nightly", version="nightly-2", available="nightly-2")
    status = LocalStatus(True, "Upstream checked.", (), upstream=(upstream_only,),
                         games=(mfgu, duplicate, fsr4, pinned, missing_version, upstream_only), live=True)

    assert eligible_update_count(status) == 2
    assert eligible_update_count(replace(status, live=False)) == 0
    assert eligible_update_count(None) == 0

    after = without_applied_update(status, UpdateRequest("faugus:g", "mfgu", "v1.7.3"))
    assert eligible_update_count(after) == 1
    assert not any(row.component == "mfgu" and row.version == "v1.7.3" for row in after.games)
    assert "1 component update available" in after.summary
    cleared = without_applied_update(after, UpdateRequest("faugus:g", "fsr4", "dll-2"))
    assert eligible_update_count(cleared) == 0
    assert "match the latest releases" in cleared.summary


def test_http_fetcher_stop_interrupts_retry_backoff():
    import httpx

    from xemfg.core.net import HttpFetcher

    class Client:
        calls = 0

        def get(self, *args, **kwargs):
            self.calls += 1
            raise httpx.ConnectError("offline")

    class Stop(Exception):
        pass

    fetcher = HttpFetcher(retries=3)
    fetcher.client = Client()
    checks = {"count": 0}

    def stop():
        checks["count"] += 1
        if checks["count"] >= 2:
            raise Stop()

    fetcher.set_stop(stop)
    with pytest.raises(Stop):
        fetcher.get_text("https://example.invalid/release")
    assert fetcher.client.calls == 1  # the first retry pause was interrupted, not slept through
    fetcher.set_stop(None)


def test_reconcile_drops_updates_for_gone_and_blocked_games():
    from types import SimpleNamespace

    from xemfg.gui.contracts import LocalStatus, UpdateItem
    from xemfg.gui.state import eligible_update_count, reconcile_updates

    def item(key):
        return UpdateItem("mfgu", "MFG Unlocker (XeMFG component)", "v1.7.2", "v1.7.3", "update",
                          version="v1.7.3", game_key=key, game_title=key)

    def game(key, *, blocked=False, openfg=False, installed=True,
             summary="Managed by XeMFG Helper"):
        return SimpleNamespace(key=key, setup_blocked=blocked,
                               optiscaler=SimpleNamespace(openfg=openfg, installed=installed,
                                                          manual_xemfg=False, summary=summary))

    alpha, beta, gamma = item("alpha"), item("beta"), item("gamma")
    status = LocalStatus(True, "Upstream checked. 3 component updates available.", (),
                         games=(alpha, beta, gamma), live=True)
    games = (game("alpha"), game("beta", blocked=True), game("gamma", openfg=True))

    reconciled = reconcile_updates(status, games)
    assert reconciled.games == (alpha,)
    assert eligible_update_count(reconciled) == 1
    assert "1 component update available" in reconciled.summary

    # A later scan that proves the setup was restored drops its stale update row.
    restored = reconcile_updates(reconciled, (game("alpha", installed=False, summary="Not installed"),))
    assert restored.games == ()
    assert eligible_update_count(restored) == 0

    cleared = reconcile_updates(reconciled, (game("beta"),))
    assert cleared.games == ()
    assert eligible_update_count(cleared) == 0
    assert "No managed game is recorded yet" in cleared.summary
    # A non-live local comparison is never rewritten or dropped.
    local = LocalStatus(False, "Local metadata only", (), games=(alpha,), live=False)
    assert reconcile_updates(local, ()) is local


def test_bundled_component_and_app_versions_are_different_things():
    from xemfg.version import project_version

    m = manifest.Manifest.parse(manifest.bundled_text())
    assert project_version().startswith("0.4.0")
    assert m.current_set.mfgu_version == "v1.7.2"  # component data, not the application version
