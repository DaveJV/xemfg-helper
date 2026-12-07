"""Structured decision dialogs: typed facts from real plans, safe defaults, collapsed exact detail."""
import json

from PySide6.QtWidgets import QApplication, QLabel

from xemfg.core.plan import Plan
from xemfg.core.review import BLOCKED, CAUTION, decision_review, plan_review
from xemfg.gui.review_dialog import ChoiceDialog, ReviewDialog, TextLabel


def make_plan(tmp_path):
    base = tmp_path / "Game"
    (base / "OptiScaler").mkdir(parents=True)
    (base / "dxgi.dll").write_bytes(b"old")
    source = tmp_path / "payload.dll"
    source.write_bytes(b"new")
    plan = Plan("apply", base=base)
    plan.copy(base / "dxgi.dll", base / ".xemfg/backups/1/dxgi.dll", note="backup")
    plan.copy(source, base / "dxgi.dll")
    for n in range(9):
        plan.copy(source, base / "OptiScaler" / f"part{n}.dll")
    plan.delete(base / "old.asi")
    plan.warnings.append("<b>literal</b> warning")
    return plan


def rows(review, key):
    return next(g.rows for g in review.groups if g.key == key)


def test_plan_review_groups_real_operations_without_hiding_replacements_or_removals(tmp_path):
    review = plan_review(make_plan(tmp_path), action="apply", heading="h", sentence="s", technical="exact")
    assert review.state == CAUTION and review.technical == "exact"
    assert [g.key for g in review.groups][0] == "warnings"
    changes = {(r.label, r.value) for r in rows(review, "changes")}
    assert changes == {("dxgi.dll", "Replace"), ("9 files in OptiScaler", "Add"), ("old.asi", "Remove")}
    assert rows(review, "backups")[0].value == "Back up original"


def test_blocked_review_offers_no_confirmation(qtbot, tmp_path):
    review = plan_review(make_plan(tmp_path), action="apply", heading="h", sentence="s",
                         blockers=("The game is running.",))
    assert review.state == BLOCKED
    dialog = ReviewDialog(review)
    qtbot.addWidget(dialog)
    assert dialog.confirm_button is None and dialog.safe_button.isDefault()


def test_dialog_is_literal_collapsed_and_cancel_by_default(qtbot, tmp_path):
    exact = "Apply configuration for X?\n\n/a/very/long/" + "segment_" * 20 + "file.dll"
    review = plan_review(make_plan(tmp_path), action="apply", heading="<i>h</i>", sentence="s",
                         confirm_label="Apply configuration", technical=exact)
    dialog = ReviewDialog(review)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.details.text.isHidden() and dialog.details.text.toPlainText() == exact
    assert dialog.safe_button.isDefault() and not dialog.confirm_button.autoDefault()
    assert dialog.confirm_button.text() == "Apply configuration"
    assert any(label.text() == "<i>h</i>" for label in dialog.findChildren(QLabel))
    dialog.details.toggle.click()
    assert dialog.details.text.isVisible()
    label = TextLabel("C:/" + "abcdefgh" * 10)
    qtbot.addWidget(label)
    label.copy()
    assert QApplication.clipboard().text() == "C:/" + "abcdefgh" * 10


def test_choice_dialog_returns_only_a_confirmed_choice(qtbot):
    dialog = ChoiceDialog("Choose", "Which?", ["a.exe", "b.exe"])
    qtbot.addWidget(dialog)
    assert dialog.safe_button.isDefault()
    dialog.options.setCurrentRow(1)
    assert dialog.choice() == 1
    empty = ChoiceDialog("Choose", "Which?", [])
    qtbot.addWidget(empty)
    assert empty.choice() is None and not empty.confirm_button.isEnabled()


def test_unplanned_question_keeps_all_wording():
    review = decision_review(action="confirm", heading="Please confirm", sentence="Continue?")
    assert review.sentence == "Continue?" and review.groups == ()
    assert json.dumps(review.technical) == '""'


def test_a_tall_review_keeps_its_buttons_on_screen(qtbot):
    """A dialog that grows to fit its content must not push Cancel and confirm below the screen edge."""
    from PySide6.QtWidgets import QApplication, QWidget

    from xemfg.core.review import PlanReview, ReviewGroup, ReviewRow
    from xemfg.gui.review_dialog import ReviewDialog

    area = QApplication.primaryScreen().availableGeometry()
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.setGeometry(area.left(), area.top() + area.height() // 2, area.width(), area.height() // 2 + 200)
    parent.show()
    rows = tuple(ReviewRow(f"file {i}", "Add") for i in range(60))
    review = PlanReview("apply", "Set Up XeMFG for Test", "s", "ready", "Ready to confirm", "i",
                        (ReviewGroup("changes", "Game files", rows),), confirm_label="Set Up XeMFG")
    dialog = ReviewDialog(review, parent)
    dialog.show()
    qtbot.wait(50)
    assert dialog.frameGeometry().bottom() <= area.bottom()
    assert dialog.frameGeometry().top() >= area.top()
    dialog.close()
