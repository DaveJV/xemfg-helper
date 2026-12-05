"""Setup status, warnings and compatibility facts for one game; raw scan output stays collapsed."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from ..core.review import BAD, BLOCKED, CAUTION, MUTED, OK, READY, WARN, PlanReview, ReviewGroup, ReviewRow
from .assessment import ESTIMATE_NOTE, SECTIONS, details_text
from .contracts import BLOCKER, FOUND, INFO, MISSING, WARNING, GameEntry
from .contracts import BLOCKED as SETUP_BLOCKED
from .contracts import CAUTION as SETUP_CAUTION
from .contracts import CHOOSE, UNSUPPORTED
from .review_dialog import ReviewDialog


def evidence_text(game: GameEntry, failure: str = "", *, stale: bool = False) -> str:
    return details_text(game, failure, stale=stale)


def evidence_review(game: GameEntry, failure: str = "", *, stale: bool = False) -> PlanReview:
    """The typed scan facts of one game: failures and blockers first, then support and gaps."""
    compat, setup = game.compatibility, game.setup
    groups: list[ReviewGroup] = []

    def add(key: str, title: str, rows, tone: str = "") -> None:
        if rows:
            groups.append(ReviewGroup(key, title, tuple(rows), tone))

    if failure:
        add("failure", "Last attempt", [ReviewRow(failure, tone=BAD)], BAD)

    shown = {setup.headline}
    for kind, key, title, tone in ((BLOCKER, "blockers", "Blocks setup", BAD),
                                   (WARNING, "warnings", "Warnings", WARN)):
        rows = []
        for issue in setup.issues:
            if issue.kind != kind:
                continue
            if issue.text != setup.headline:
                rows.append(ReviewRow(issue.text, note=f"Next step: {issue.next_step}" if issue.next_step else ""))
            elif issue.next_step:
                rows.append(ReviewRow(f"Next step: {issue.next_step}"))
            shown.add(issue.text)
        for item in compat.evidence:
            if item.kind == kind and item.text not in shown:
                rows.append(ReviewRow(item.text, note=f"Next step: {item.next_step}" if item.next_step else ""))
                shown.add(item.text)
        add(key, title, rows, tone)

    add("game", "Game", [
        ReviewRow("OptiScaler", game.optiscaler.summary),
        ReviewRow("Executable", game.executable or "Not found"),
        ReviewRow("Install folder", game.install_dir)])
    estimate = [ReviewRow(compat.summary)]
    for kind, title in SECTIONS:
        if kind in (FOUND, INFO, MISSING):
            texts = [i.text for i in compat.evidence if i.kind == kind]
            if texts:
                estimate.append(ReviewRow(title, "\n".join(texts), tone=OK if kind == FOUND else MUTED))
    add("estimate", f"Compatibility estimate: {compat.label}", estimate)

    if setup.state in (SETUP_BLOCKED, UNSUPPORTED):
        state = BLOCKED
    elif setup.state in (SETUP_CAUTION, CHOOSE) or failure:
        state = CAUTION
    else:
        state = READY
    return PlanReview(action="evidence", heading=game.title, sentence=ESTIMATE_NOTE, state=state,
                      state_label=game.readiness_label(failed=bool(failure), stale=stale),
                      impact=setup.headline, groups=tuple(groups),
                      confirm_label="", technical=evidence_text(game, failure, stale=stale))


class EvidenceDialog(ReviewDialog):
    def __init__(self, game: GameEntry, parent: QWidget | None = None, *, failure: str = "",
                 stale: bool = False) -> None:
        review = evidence_review(game, failure, stale=stale)
        # A read-only screen is never "blocked" in the confirm sense: its only button is Close.
        super().__init__(review, parent, title=f"Details: {game.title}")
        self.setAccessibleName("Game details")
        self.text = self.details.text
        self.text.setAccessibleName("Details and evidence")
