"""Typed, immutable presentation of a change under review, for any front end.

A front end never parses ``Plan.render()`` to decide what a plan means. This module walks the
actual ``Plan`` operations, staged metadata writes, text changes and launch changes and emits
literal strings plus typed groups. The exact rendered plan is kept separately as ``technical``
so it can be shown, selected and copied behind a collapsed disclosure.

The module reads the plan only (and whether each planned destination exists). It never probes
the machine or authorizes a write. Core execution still owns every safety gate, and the plan's own expectations still bind
the preview to the files it was built from.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

STATE_DIR = ".xemfg"  # state.STATE_DIR; repeated so front ends can import these types without core I/O

# Row and group tones. Restrained state colours only: no decorative colour.
MUTED = "muted"
INFO = "info"
OK = "ok"
WARN = "warn"
BAD = "bad"

# Review states. They describe what the backend has already established, never a promise.
READY = "ready"
CAUTION = "caution"
BLOCKED = "blocked"


@dataclass(frozen=True)
class ReviewRow:
    """One labelled fact or change. Values are literal text, never markup."""

    label: str
    value: str = ""
    note: str = ""
    tone: str = MUTED


@dataclass(frozen=True)
class ReviewGroup:
    """A meaningful group of rows, in the order a person needs to read them."""

    key: str  # blockers | warnings | current | new | settings | launch | changes | preserved | ...
    title: str
    rows: tuple[ReviewRow, ...]
    tone: str = ""


@dataclass(frozen=True)
class PlanReview:
    """Everything one confirmation screen needs, built from the real plan and its review."""

    action: str  # apply | restore | adopt | launcher | confirm | evidence | error
    heading: str
    sentence: str  # one concise sentence
    state: str
    state_label: str
    impact: str  # the prioritized consequence, in one line
    groups: tuple[ReviewGroup, ...] = ()
    confirm_label: str = "Continue"  # "" for a read-only screen
    cancel_label: str = "Cancel"
    technical: str = ""
    empty: bool = False  # the plan changes no file at all

    @property
    def blocked(self) -> bool:
        return self.state == BLOCKED


def _rel(plan, path: Path) -> str:
    """The plan's own base makes the display short; the full path stays in the technical text."""
    try:
        return Path(path).relative_to(plan.base).as_posix() if plan.base else str(path)
    except ValueError:
        return str(path)


def staged_state(plan) -> dict | None:
    """The install record this plan will write, decoded from its own staged bytes."""
    for write in plan.staged:
        if write.path.name == "state.json" and write.path.parent.name == STATE_DIR:
            return json.loads(write.data)
    return None


def _parts(plan, path: Path) -> tuple[str, ...]:
    return Path(_rel(plan, path)).parts


def _is_backup(plan, path: Path) -> bool:
    return _parts(plan, path)[:2] == (STATE_DIR, "backups")


def _classify(plan, op) -> tuple[str, ReviewRow]:
    """(group, row) for one file operation, decided from the operation's own kind and paths."""
    label = _rel(plan, op.dest)
    own = _parts(plan, op.dest)[:1] == (STATE_DIR,)
    group = "records" if own else "changes"
    if op.kind in ("copy", "write"):
        if op.kind == "copy" and _is_backup(plan, op.dest):
            return "backups", ReviewRow(label, "Back up original", tone=OK)
        if op.kind == "copy" and op.src is not None and _is_backup(plan, op.src):
            return group, ReviewRow(label, "Restore original", tone=OK)
        if op.dest.exists():
            return group, ReviewRow(label, "Replace", tone=WARN)
        return group, ReviewRow(label, "Add", tone=OK)
    if op.kind == "delete":
        return group, ReviewRow(label, "Remove", tone=MUTED if own else BAD)
    if op.kind == "mkdir":
        return "folders", ReviewRow(label, "Create folder")
    if op.kind == "rmdir":
        return "folders", ReviewRow(label, "Remove if empty")
    return group, ReviewRow(label, op.kind, tone=WARN)  # never expected, but never hidden


BULK = 3  # more rows than this of one kind in one managed folder are counted, not listed


def _bulk_key(group: str, row: ReviewRow) -> str:
    if group in ("backups", "folders"):
        return group
    parts = Path(row.label).parts
    if group == "records":
        return STATE_DIR
    if len(parts) > 1 and parts[0] == "OptiScaler" and parts[-2] != "plugins":
        return "OptiScaler"
    return ""


def _compact(group: str, rows: list[ReviewRow]) -> list[ReviewRow]:
    """Count large sets of like operations. Every path stays listed in the technical details."""
    buckets: dict[tuple[str, str], list[ReviewRow]] = {}
    for row in rows:
        buckets.setdefault((_bulk_key(group, row), row.value), []).append(row)
    out: list[ReviewRow] = []
    for (key, verb), items in buckets.items():
        if not key or len(items) <= BULK:
            out.extend(items)
            continue
        what = ("original files" if key == "backups" else "folders" if key == "folders"
                else f"files in {key}")
        examples = ", ".join(Path(i.label).name for i in items[:BULK])
        out.append(ReviewRow(f"{len(items)} {what}", verb, f"Including {examples}", items[0].tone))
    return out


def _staged_row(plan, write) -> ReviewRow:
    own = write.path.parent.name == STATE_DIR
    label = _rel(plan, write.path) if own else f"Helper registry ({write.path.name})"
    return ReviewRow(label, "Update record" if write.path.exists() else "Add record")


def plan_review(plan, *, action: str, heading: str, sentence: str, state: str = READY,
                state_label: str = "Ready to confirm", impact: str = "",
                current: Iterable[ReviewRow] = (), new: Iterable[ReviewRow] = (),
                preserved: Iterable[ReviewRow] = (), blockers: Iterable[str] = (),
                warnings: Iterable[str] = (), settings: Iterable[ReviewRow] = (),
                current_title: str = "Current", new_title: str = "After this change",
                confirm_label: str = "Continue", technical: str | None = None) -> PlanReview:
    """Build a review from the actual plan plus facts the caller already established.

    ``current``/``new`` are the caller's typed values from the live record and the requested
    selection. ``settings`` are the caller's typed key changes for OptiScaler.ini. ``preserved``
    names what the operation deliberately leaves alone. ``blockers`` and ``warnings`` come from
    the backend review; the plan's own warnings are always included. Nothing parses rendered text.
    """
    groups: list[ReviewGroup] = []

    blocked_rows = tuple(ReviewRow(text, tone=BAD) for text in blockers if text)
    if blocked_rows:
        groups.append(ReviewGroup("blockers", "Blocks this change", blocked_rows, BAD))
        state = BLOCKED

    notices = dict.fromkeys(t for t in (*plan.warnings, *warnings) if t)
    if notices:
        groups.append(ReviewGroup("warnings", "Warnings",
                                  tuple(ReviewRow(text, tone=WARN) for text in notices), WARN))
        if state == READY:
            state, state_label = CAUTION, "Check the warnings"

    current_rows = tuple(current)
    if current_rows:
        groups.append(ReviewGroup("current", current_title, current_rows))
    new_rows = tuple(new)
    if new_rows:
        groups.append(ReviewGroup("new", new_title, new_rows))

    files: dict[str, list[ReviewRow]] = {"changes": [], "backups": [], "records": [], "folders": []}
    for op in plan.ops:
        group, row = _classify(plan, op)
        files[group].append(row)
    for write in plan.staged:
        files["records"].append(_staged_row(plan, write))
        if write.backup_path is not None:
            files["records"].append(ReviewRow(_rel(plan, write.backup_path), "Add backup"))

    setting_rows = list(settings)
    launch_labels = {getattr(change, "label", "") for change in plan.launch_changes}
    for text in plan.texts:
        if text.label in launch_labels or (setting_rows and text.label == "OptiScaler.ini"):
            continue
        setting_rows.append(ReviewRow(text.label, "Edit settings", "See technical details", WARN))
    launch_rows = []
    for change in plan.launch_changes:
        target = getattr(change, "target", None)
        name = getattr(target, "display", None) or getattr(change, "label", "") or "Launcher"
        launch_rows.append(ReviewRow(str(name), str(change.proposed) or "(empty)",
                                     f"Now: {change.observed or '(empty)'}", WARN))

    if setting_rows:
        groups.append(ReviewGroup("settings", "OptiScaler and launcher settings", tuple(setting_rows)))
    if launch_rows:
        groups.append(ReviewGroup("launch", "Launch options", tuple(launch_rows)))
    for key, title in (("changes", "Game files"), ("backups", "Backups"),
                       ("records", "Management records"), ("folders", "Folders")):
        if files[key]:
            groups.append(ReviewGroup(key, title, tuple(_compact(key, files[key]))))

    preserved_rows = tuple(preserved)
    if preserved_rows:
        groups.append(ReviewGroup("preserved", "Preserved", preserved_rows))

    return PlanReview(
        action=action,
        heading=heading,
        sentence=sentence,
        state=state,
        state_label=state_label,
        impact=impact or ("Nothing is written until you confirm." if not plan.empty
                          else "This plan changes nothing on disk."),
        groups=tuple(groups),
        confirm_label=confirm_label,
        technical=plan.render(verbose=True) if technical is None else technical,
        empty=plan.empty,
    )


def decision_review(*, action: str, heading: str, sentence: str, impact: str = "",
                    state: str = READY, state_label: str = "Please confirm",
                    confirm_label: str = "Continue", technical: str = "",
                    details: Iterable[tuple[str, str, str]] = (),
                    preserved: Iterable[ReviewRow] = ()) -> PlanReview:
    """A confirmation for a worker prompt that has no file plan (for example a launcher close).

    Core text is kept literal in the sentence; the caller may add typed details and the exact
    prompt behind the disclosure. Nothing here infers meaning from the text.
    """
    groups: list[ReviewGroup] = []
    rows = tuple(ReviewRow(label, value, note) for label, value, note in details)
    if rows:
        groups.append(ReviewGroup("details", "Details", rows))
    kept = tuple(preserved)
    if kept:
        groups.append(ReviewGroup("preserved", "Preserved", kept))
    return PlanReview(action=action, heading=heading, sentence=sentence, state=state,
                      state_label=state_label, impact=impact, groups=tuple(groups),
                      confirm_label=confirm_label, technical=technical)
