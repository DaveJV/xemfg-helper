"""Read-only Status Report, Diagnostics and Doctor text, built on the worker from existing core checks.

Nothing here writes. Every section is plain lines taken from the same core evidence the CLI and
TUI print (`ops.health`, `ops.fgstatus`, `ops.components`, `ops.diagnose`).
"""
from __future__ import annotations

from .contracts import Report

LEVEL_WORDS = {"ok": "Healthy", "outdated": "Update Available", "drifted": "Repair Needed", "broken": "Repair Needed",
               "missing": "Repair Needed", "removed": "Removed"}


def _finding_lines(findings) -> tuple[str, ...]:
    return tuple(f"{f.message}" for f in findings) or ("No findings.",)


def _safe(label: str, build) -> tuple[str, tuple[str, ...]]:
    try:
        return label, tuple(build())
    except Exception as exc:  # noqa: BLE001 - one unreadable check must not hide the others
        return label, (f"Could not read this part ({type(exc).__name__}: {exc}).",)


def status_report(ctx, game) -> Report:
    from ..core.ops import fgstatus
    from ..core.ops.components import rows
    from ..core.ops.health import check_entry

    sections = []
    state = ctx.state(game.exe.parent) if game.exe else None
    if state is not None:
        def components():
            checked, unverified = rows(ctx, state)
            out = [f"{r.component}: {r.installed}  (newest {r.newest}, {r.status})" for r in checked]
            return out + [f"Unverified combination: {u}" for u in unverified]

        sections.append(_safe("Components", components))
        entry = ctx.registry.entries.get(game.key)
        if entry is not None:
            sections.append(_safe("Health", lambda: _finding_lines(check_entry(ctx, entry).findings)))
        sections.append(_safe("Managed files", lambda: sorted(state.files)[:60]))
    sections.append(_safe("Frame generation input", lambda: [ln.strip() for ln in
                                                             fgstatus.build_status(ctx, game).lines()]))
    return Report(f"Status Report: {game.title}", tuple(sections))


def diagnose_report(ctx, game) -> Report:
    from ..core.ops.diagnose import diagnose

    found = diagnose(ctx, game)
    sections = [("Findings", tuple(f"{f.message}" + (f"  Suggested fix: {f.fix}" if f.fix else "")
                                  for f in found.findings) or ("No findings.",))]
    if found.facts:
        sections.append(("Facts", tuple(f"{k}: {v}" for k, v in found.facts.items())))
    if found.stack:
        sections.append(("Latest crash trace", tuple(found.stack)))
    note = f"Latest log: {found.log}" if found.log else "No RTXMFG log found yet. Run the game once to collect it."
    sections.append(("Game log", (note,)))
    return Report(f"Diagnostics: {game.title}", tuple(sections))


def doctor_report(ctx) -> Report:
    from ..core.ops.health import list_health

    sections = []
    for health in list_health(ctx):
        word = LEVEL_WORDS.get(health.status, health.status.title())
        sections.append((f"{health.title}: {word}", _finding_lines(health.findings) if health.findings
                         else ("No findings.",)))
    queued = getattr(getattr(ctx, "registry", None), "steam_queue", None)
    if queued:
        sections.append(("Queued Steam launch options",
                         (f"{len(queued)} entries are waiting for Steam to close.",)))
    return Report("Doctor", tuple(sections) or (("Nothing set up yet", ("No installs are recorded.",)),))


def prune_report(ctx) -> Report:
    """Which records point at a folder that is gone, and where each one moved. Reads only."""
    from ..core.ops.prune import plan_prune

    items = plan_prune(ctx)
    if not items:
        return Report("Stale Records", (("Nothing to prune", ("Every record points at a folder that exists.",)),))
    lines = tuple(f"{it.entry.title}: " + (f"moved to {it.relocated_to.parent} ({it.how})" if it.relocated_to
                                          else f"the folder is gone ({it.entry.exe_dir})") for it in items)
    return Report("Stale Records", (("Records that no longer match a folder", lines),
                                    ("Not changed here", ("Re-pointing or dropping a record is not enabled in this "
                                                          "window yet. Use `xemfg prune` on the command line.",)),))


def gc_report(ctx) -> Report:
    """What a cache clean-up would remove and how much space it frees. Builds a plan; writes nothing."""
    from ..core.ops.gc import build_gc

    result = build_gc(ctx)
    lines = tuple(sorted(result.plan.render().splitlines()))[:80] or ("Nothing to clean up.",)
    freed = f"{result.freed / 1_000_000:.1f} MB would be freed." if result.freed else "Nothing to free."
    return Report("Cache Clean-Up", (("Summary", (freed, "Kept: " + (result.summary() or "everything in use"))),
                                     ("Would remove", lines),
                                     ("Not changed here", ("Cleaning up is not enabled in this window yet. "
                                                           "Use `xemfg gc` on the command line.",))))
