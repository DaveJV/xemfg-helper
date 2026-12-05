"""Managed readiness is presentation only; issues and operation state remain intact."""
from dataclasses import replace
import pytest
from PySide6.QtCore import Qt
from xemfg.gui.contracts import (GameEntry, Compatibility, OptiScalerStatus, Readiness,
                                 Issue, REVIEW, BLOCKED, CAUTION, UNSUPPORTED, WARNING)
from xemfg.gui.games_table import GamesModel, setup_tooltip_html
from xemfg.gui.details import GameDetails
from xemfg.gui.state import SETUP

def cases():
    base = GameEntry("managed", "Managed game", ("DirectX 12",), "Game.exe", "disposable",
                     Compatibility("native-fg", "Supported"), OptiScalerStatus(True, "Managed"),
                     readiness=Readiness(REVIEW, "Ready to preview"))
    def managed(update):
        return replace(base, optiscaler=replace(base.optiscaler, update=update))
    current, available, unknown = managed("current"), managed("available"), managed("")
    return (
        (current, "Up to date"),
        (available, "Update available"),
        (unknown, "Update status unknown"),
        (replace(available, readiness=Readiness(BLOCKED, "Game is running", (Issue("Game is running"),))), "Blocked"),
        (replace(available, readiness=Readiness(CAUTION, "Review loader warning",
                 (Issue("Review loader warning", kind=WARNING),))), "Check warnings"),
        (replace(unknown, key="new", title="Uninstalled game", optiscaler=OptiScalerStatus(False, "Not installed")),
         "Ready to install"),
    )

@pytest.mark.parametrize("game,label", cases())
def test_managed_readiness_presentation(qtbot, game, label):
    model = GamesModel()
    model.set_games([game])
    idx = model.index(0, SETUP)
    assert model.data(idx) == label
    assert model.data(idx, Qt.AccessibleTextRole) == label
    assert bool(setup_tooltip_html(game)) == bool(label)
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game)
    assert detail.status_box.isHidden() == (not label)
    assert game.setup.state == game.readiness.state
    assert game.setup.issues == game.readiness.issues
    if not label:
        detail.show_game(game, failure="Last operation failed")
        assert not detail.status_box.isHidden()
        assert "Last operation failed" in detail.status_body.text()


def test_managed_banner_reports_an_installed_current_setup_not_a_preview(qtbot):
    game = cases()[0][0]
    assert game.readiness_label() == "Installed and up to date"
    assert game.readiness_label(pending=True) == "Ready to preview"
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game)
    assert detail.status_title.text().startswith("Installed and up to date:")
    detail.show_game(game, pending=True)  # unapplied edits keep the preview wording
    assert detail.status_title.text().startswith("Ready to preview:")
    detail.show_game(game, failure="Last operation failed")  # a failed attempt never reads as success
    assert detail.status_title.text() == "Last attempt did not complete"
    blocked = cases()[3][0]
    assert blocked.readiness_label() == "Blocked"
    detail.show_game(blocked)
    assert detail.status_title.text().startswith("Blocked:")


@pytest.mark.parametrize("update", ["available", ""])
def test_managed_banner_never_claims_an_unverified_install_is_up_to_date(qtbot, update):
    game = replace(cases()[0][0], optiscaler=replace(cases()[0][0].optiscaler, update=update))
    assert game.readiness_label() == "Ready to preview"
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game)
    assert not detail.status_title.text().startswith("Installed and up to date")
    assert detail.status_title.text().startswith("Ready to preview:")


def test_failed_operation_never_reports_the_install_as_current(qtbot):
    from xemfg.gui.assessment import details_text
    from xemfg.gui.evidence_dialog import EvidenceDialog, evidence_review

    game = cases()[0][0]
    assert "Installed and up to date" in details_text(game)
    review = evidence_review(game, "Did not finish: boom")
    assert review.state_label == "Last attempt did not complete"
    dialog = EvidenceDialog(game, failure="Did not finish: boom")
    qtbot.addWidget(dialog)
    text = dialog.text.toPlainText()
    assert "Installed and up to date" not in text
    assert "Last attempt did not complete" in text


def test_stale_snapshot_after_an_unfinished_rescan_never_claims_current(qtbot):
    from xemfg.gui.assessment import details_text

    game = cases()[0][0]
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game, stale=True)
    assert detail.status_title.text().startswith("Rescan needed:")
    assert "Installed and up to date" not in details_text(game, stale=True)
    detail.show_game(game, pending=True, stale=True)  # unapplied edits still read as a preview
    assert detail.status_title.text().startswith("Ready to preview:")


@pytest.mark.parametrize("statuses,unverified,expected", [
    (("current",), (), "current"),
    (("current", "pinned"), (), "current"),
    (("update", "current"), (), "available"),
    (("current", "info"), (), "current"),
    (("update", "info"), (), "available"),
    (("current",), ("nightly",), "unknown"),
    (("info",), (), "unknown"),
    ((), (), "unknown"),
])
def test_managed_update_state_uses_local_component_rows(monkeypatch, statuses, unverified, expected):
    from types import SimpleNamespace

    import xemfg.core.ops.components as components
    from xemfg.gui import production

    class Row:
        def __init__(self, status):
            self.status = status
            self.installed = "?" if status == "info" else "v1"
            self.newest = {"info": "-", "update": "v2"}.get(status, "v1")

    monkeypatch.setattr(components, "rows",
                        lambda ctx, state: (tuple(Row(s) for s in statuses), list(unverified)))
    state = SimpleNamespace(components={"nightly": {"version": "n1"}})
    assert production._update_state(object(), state) == expected
    assert production._update_state(object(), SimpleNamespace(components={})) == "unknown"


def test_managed_update_state_is_unknown_for_an_unestablished_version(monkeypatch):
    from types import SimpleNamespace

    import xemfg.core.ops.components as components
    from xemfg.gui import production

    class Row:
        status, installed, newest = "update", "?", "v2"

    monkeypatch.setattr(components, "rows", lambda ctx, state: ((Row(),), []))
    assert production._update_state(
        object(), SimpleNamespace(components={"nightly": {"version": "?"}})) == "unknown"


def test_unsupported_setup_is_a_hard_block_for_apply(qtbot):
    """Any scan blocker stops the action, whether the UI calls it Blocked or Unsupported."""
    game = replace(cases()[0][0], readiness=Readiness(
        UNSUPPORTED, "A game-folder conflict", (Issue("A game-folder conflict"),)))
    assert game.setup_blocked
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game)
    assert "A game-folder conflict" in detail.status_title.text()


def test_uninstalled_ready_game_reads_ready_to_install_everywhere_visible(qtbot):
    from xemfg.gui.assessment import details_text
    game = cases()[-1][0]
    model = GamesModel()
    model.set_games([game])
    assert model.data(model.index(0, SETUP)) == "Ready to install"
    detail = GameDetails()
    qtbot.addWidget(detail)
    detail.show_game(game)
    assert detail.status_title.text().startswith("Ready to install:")
    assert "Setup: Ready to install" in details_text(game)
    assert game.setup.state == REVIEW  # the assessment itself is unchanged
