"""Worker-side facts for one confirmation screen, from the live record and the actual plan.

Built on the worker thread after the plan's expectations are recorded, and before the prompt. It
reads the current install record and OptiScaler.ini, writes nothing and authorizes nothing. The
exact consent prompt stays unchanged and leads the technical details.
"""
from __future__ import annotations

import re

from ..core import ini as ini_mod
from ..core.review import (BAD, INFO, MUTED, OK, WARN, PlanReview, ReviewRow, plan_review, staged_state)
from .production import INPUT_LABELS

INI = "OptiScaler.ini"
UNCHANGED = "Unchanged"


_VARIANT = re.compile(r"(?:(?P<version>\d[\d.]*?)(?P<lite>l?)-)?(?P<kind>exact|lossy)(?P<old>-l)?")


def _cyboman(variant: str) -> str | None:
    found = _VARIANT.fullmatch(variant)
    if not found:
        return None
    lite = "Lite" if found["lite"] or found["old"] else ""
    return " ".join(p for p in ("Cyboman", found["version"], lite, found["kind"].capitalize()) if p)


def fsr4_label(options: dict, components: dict) -> str:
    """What the record says is in OptiScaler's FSR4 slot, in words."""
    record = components.get("fsr4") or {}
    choice = str(options.get("fsr4") or "")
    kind = record.get("kind") or choice.partition(":")[0]
    version = str(record.get("version") or "")
    # a kept build is recorded as "<variant> (<family>, <release>)"; a managed one has "variant"
    for variant in (str(record.get("variant") or ""), version.partition(" ")[0], choice.rpartition(":")[2]):
        if label := _cyboman(variant):
            return label
    if kind == "cyboman":
        return f"Cyboman {record.get('variant') or choice.partition(':')[2]}"
    if kind == "official":
        return f"AMD official {version or choice.partition(':')[2]}".strip()
    if kind == "kept":
        return "Your own DLL"
    if kind == "original":
        return "Original slot contents"
    if kind in ("nightly", "none"):
        return "Included with OptiScaler"
    return choice or "No FSR4 choice recorded"


def _settings(options: dict, components: dict, set_id: str) -> tuple[tuple[str, str], ...]:
    token = str(options.get("fg_input") or "")
    target = options.get("dmfg_target")
    return (("Target mode", options.get("dmfg_mode", "manual").capitalize()),
            ("NVIDIA GPU spoofing", str(options.get("gpu_spoof")) if options.get("gpu_spoof") is not None else "Preserve current INI"),
            ("Dynamic MFG target", f"{target} FPS" if target else "Not recorded"),
            ("Frame generation input", INPUT_LABELS.get(token, token or "Not recorded")),
            ("FSR4 upscaler", fsr4_label(options, components)),
            ("Loader file", str(options.get("proxy") or "Not recorded")),
            ("XeMFG set", set_id))


def _compare(current, new: dict) -> tuple[ReviewRow, ...]:
    before = dict(_settings(current.options, current.components, current.set)) if current else {}
    rows = [ReviewRow("Management", "Managed by XeMFG Helper",
                      UNCHANGED if current else "Currently not managed", MUTED if current else INFO)]
    for label, value in _settings(new.get("options", {}), new.get("components", {}), new.get("set", "")):
        old = before.get(label)
        if old is None:
            rows.append(ReviewRow(label, value))
        elif old == value:
            rows.append(ReviewRow(label, value, UNCHANGED))
        else:
            rows.append(ReviewRow(label, value, f"Was {old}", INFO))
    return tuple(rows)


def _ini_keys(text: str) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    section = ""
    for line in text.splitlines():
        header = ini_mod.SECTION.match(line)
        if header:
            section = header.group(1).strip()
            continue
        found = ini_mod.KEYLINE.match(line)
        if found:
            out.setdefault((section, found.group(2).strip()), found.group(4))
    return out


def ini_changes(plan, exe_dir) -> tuple[tuple[ReviewRow, ...], bool]:
    """Key-by-key changes the plan's own OptiScaler.ini bytes make; (rows, edits an existing file)."""
    path = exe_dir / INI
    for op in plan.ops:
        if op.dest != path or op.kind != "write":
            continue
        new = _ini_keys(op.data.decode("utf-8", errors="surrogateescape"))
        if not path.is_file():
            return (ReviewRow(INI, "New file", "Created with the XeMFG settings", OK),), False
        old = _ini_keys(ini_mod.read_text(path))
        rows = []
        for key in dict.fromkeys((*old, *new)):
            a, b = old.get(key), new.get(key)
            if a == b:
                continue
            value = "Removed" if b is None else b or "(empty)"
            note = "Not set now" if a is None else f"Was {a or '(empty)'}"
            rows.append(ReviewRow(f"[{key[0]}] {key[1]}", value, note, BAD if b is None else INFO))
        return tuple(rows), True
    return (), False


def _kept_rows(files: dict) -> tuple[ReviewRow, ...]:
    return tuple(ReviewRow(rel, "Left in place") for rel, item in files.items()
                 if (item["action"] if isinstance(item, dict) else item.action) == "kept")


def technical_text(plan, message: str) -> str:
    """The exact prompt first, then every path and the file hashes the preview is bound to."""
    lines = [message, "", "All planned operations (full paths)"]
    for op in plan.ops:
        source = f"  <-  {op.src}" if op.src is not None else ""
        lines.append(f"  {op.kind}  {op.dest}{source}")
    lines += [f"  record  {write.path}" for write in plan.staged]
    lines += [f"  backup  {write.backup_path}" for write in plan.staged if write.backup_path]
    for change in plan.texts:
        lines += ["", change.label, *(f"  {line}" for line in change.diff.splitlines())]
    if plan.expectations:
        lines += ["", "Files must still match when you confirm (SHA256)"]
        lines += [f"  {'absent' if e.absent else e.sha256}  {e.path}" for e in plan.expectations]
    return "\n".join(lines)


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _file_impact(plan, exe_dir) -> str:
    """Game-folder consequences counted from the operations; XeMFG's own folder is not a game file."""
    own = exe_dir / ".xemfg"
    ops = [op for op in plan.ops if own not in op.dest.parents and op.dest != own]
    writes = [op for op in ops if op.kind in ("copy", "write")]
    replaced = sum(op.dest.exists() for op in writes)
    removed = sum(op.kind == "delete" for op in ops)
    parts = [f"{_count(n, 'file')} {verb}" for n, verb in
             ((len(writes) - replaced, "added"), (replaced, "replaced"), (removed, "removed")) if n]
    return ", ".join(parts) or "No game files change"


def update_review(ctx, game, plan, *, label: str, current: str, target: str,
                  message: str) -> PlanReview:
    """The confirmation for one explicit component update; recorded game settings are preserved."""
    exe_dir = game.exe.parent
    state = ctx.state(exe_dir)
    new = staged_state(plan)
    backed_up = any(op.kind == "copy" and (exe_dir / ".xemfg" / "backups") in op.dest.parents
                    for op in plan.ops)
    return plan_review(
        plan,
        action="update",
        heading=f"Update XeMFG for {game.title}",
        sentence="Close the game and its launcher, then confirm to replace the listed components.",
        impact=(f"{_file_impact(plan, exe_dir)}. Your recorded per-game configuration is preserved."
                + (" Originals are backed up first." if backed_up else "")),
        current=(ReviewRow(label, current),),
        new=(ReviewRow(label, target, f"Was {current}", INFO),),
        preserved=(ReviewRow("Per-game configuration", "Unchanged",
                             "Frame-generation input, Dynamic MFG target, FSR4 choice and spoofing stay recorded"),
                   ReviewRow("Other game files", "Not changed")),
        settings=_compare(state, new) if new else (),
        confirm_label="Update",
        technical=technical_text(plan, message),
    )


def game_review(ctx, game, plan, *, action: str, message: str) -> PlanReview:
    """The confirmation screen for one apply, restore or adopt plan."""
    exe_dir = game.exe.parent
    current = ctx.state(exe_dir)
    new = staged_state(plan)
    changes, edits_ini = ini_changes(plan, exe_dir)
    preserved: list[ReviewRow] = []
    warnings: list[str] = []
    common = dict(action=action, technical=technical_text(plan, message), settings=changes)

    if action == "adopt":
        live = ini_mod.Ini(ini_mod.read_text(exe_dir / INI))
        options = new.get("options", {})
        rows = []
        for label, value in _settings(options, new.get("components", {}), new.get("set", "")):
            note, tone = "Recognized from the installed files", MUTED
            if label == "Dynamic MFG target":
                raw = live.get("XeFG", "FramerateTargetDMFG")
                note = "Read from OptiScaler.ini"
                if raw is None:
                    note, tone = "Not set in OptiScaler.ini; this value is only recorded", WARN
                elif raw.strip() != str(options.get("dmfg_target")):
                    note, tone = f"OptiScaler.ini says {raw}; it is left unchanged", WARN
            elif label == "Frame generation input":
                raw = live.get("FrameGen", "FGInput")
                note = "Read from OptiScaler.ini"
                if "FGInput" not in new.get("ini", {}).get("keys", {}).get("FrameGen", {}):
                    value = raw if raw is not None else "Not set"
                    note, tone = "Not managed; OptiScaler.ini is left unchanged", WARN
            rows.append(ReviewRow(label, value, note, tone))
        preserved = [ReviewRow("Game files", "Not changed"),
                     ReviewRow(INI, "Not edited", "Your other lines and sections stay yours"),
                     *_kept_rows(new.get("files", {}))]
        return plan_review(
            plan, heading=f"Manage Setup for {game.title}",
            sentence="Close the game and its launcher, then confirm to let XeMFG Helper manage this setup.",
            impact="Only the install record and the helper registry are written. No game files or settings change.",
            current=(ReviewRow("Management", "Manual XeMFG setup", "Not managed by XeMFG Helper"),),
            new=rows, new_title="Setup to record", preserved=preserved,
            confirm_label="Manage Setup", **common)

    if edits_ini:
        preserved.append(ReviewRow(f"Other {INI} settings", UNCHANGED))

    if action == "restore":
        before = tuple(ReviewRow(label, value) for label, value in
                       _settings(current.options, current.components, current.set))
        preserved += _kept_rows(current.files)
        if not changes and (exe_dir / INI).is_file() and not any(op.dest == exe_dir / INI for op in plan.ops):
            preserved.append(ReviewRow(INI, "Left as it is"))
        restores = any(op.kind == "copy" and op.src is not None and exe_dir / ".xemfg" / "backups" in op.src.parents
                       for op in plan.ops)
        outcome = "Originals are put back from backup" if restores else "No original files need putting back"
        return plan_review(
            plan, heading=f"Remove XeMFG from {game.title}",
            sentence="Close the game and its launcher, then confirm to remove the XeMFG setup.",
            impact=f"{_file_impact(plan, exe_dir)}. The XeMFG install record and its backups are removed.",
            current=before, current_title="Installed now",
            new=(ReviewRow("XeMFG setup", "Removed", outcome, INFO),),
            new_title="After removing", preserved=preserved, confirm_label="Remove XeMFG", **common)

    preserved += _kept_rows(new.get("files", {})) if new else ()
    verb = "Repair" if action == "repair" else ("Save Changes" if current is not None else "Set Up XeMFG")
    if (ctx.host.name != "windows" and getattr(ctx.host, "writes_launch_options", True)
            and not game.launch_target):
        warnings.append("No launcher entry can be updated. Add the launch option shown in the technical "
                        "details yourself.")
    backed_up = any(op.kind == "copy" and (exe_dir / ".xemfg" / "backups") in op.dest.parents for op in plan.ops)
    return plan_review(
        plan, heading=(f"Repair XeMFG for {game.title}" if verb == "Repair" else
                       f"Save Changes for {game.title}" if verb == "Save Changes" else
                       f"Set Up XeMFG for {game.title}"),
        sentence="Close the game and its launcher, then confirm to write these changes.",
        impact=f"{_file_impact(plan, exe_dir)}." + (" Originals are backed up first." if backed_up else ""),
        new=_compare(current, new) if new else (), new_title="Configuration", preserved=preserved,
        warnings=warnings, confirm_label=verb, **common)
