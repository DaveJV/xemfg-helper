"""One lifecycle state per game, computed once from the real scan evidence. No Qt, no file access.

`facts_of(game, gpu)` reads what the scan already observed (ownership record, recognized manual
files, OpenFG, an unrecognized OptiScaler copy, anti-cheat, bitness, executable ties, readiness
blockers, recorded-file health, update state). `resolve(facts, ctx)` maps those facts to ONE state,
the status badges, the filter, the one primary action and the enabled/disabled state of every other
action together with the reason. The Games page renders this and nothing else, so a row, the game
page and the plan a write shows cannot disagree about what the game is.

Nothing here authorizes a write. The native write gate runs again before and during every change.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import BLOCKER, CHOOSE, WARNING, GameEntry, RenderGpu

# ---------------------------------------------------------------- states
READY, READY_WARN, NEEDS_EXE, UNSUPPORTED, CONFLICT, MANUAL = (
    "ready", "ready_warn", "needs_exe", "unsupported", "conflict", "manual")
BLOCKED = "blocked"  # a live safety check (game or launcher running) must be cleared first
ON, UPDATE, REPAIR, READ_ONLY = "on", "update", "repair", "read_only"
ALL_STATES = (READY, READY_WARN, NEEDS_EXE, UNSUPPORTED, CONFLICT, MANUAL, BLOCKED, ON, UPDATE, REPAIR, READ_ONLY)

# Filters partition the library: every game is in exactly one non-"all" filter, so counts add up.
FILTERS = (("all", "All Games"), ("installed", "Installed"), ("ready", "Ready"), ("action", "Action Needed"),
           ("unsupported", "Unsupported"))
FILTER_OF = {ON: "installed", UPDATE: "installed", REPAIR: "installed", READY: "ready", READY_WARN: "ready",
             NEEDS_EXE: "action", MANUAL: "action", CONFLICT: "action", BLOCKED: "action",
             UNSUPPORTED: "unsupported"}
INSTALLED_STATES = (ON, UPDATE, REPAIR)

# Action ids
SETUP, PREVIEW, CHOOSE_EXE, MANAGE, UPDATE_A, REPAIR_A = (
    "setup", "preview", "choose_exe", "manage", "update", "repair")
SAVE, DISCARD, REMOVE = "save", "discard", "remove"
DETAILS, STATUS, DIAGNOSE, FG_INPUT, FSR4, CHANGE_EXE = (
    "details", "status", "diagnose", "fg_input", "fsr4", "change_exe")
MENU_ACTIONS = (DETAILS, STATUS, DIAGNOSE, FG_INPUT, FSR4, CHANGE_EXE)

@dataclass(frozen=True)
class Facts:
    """Everything the scan observed about one game."""
    installed: bool = False          # a managed install is recorded on disk (.xemfg/state.json)
    repair_issues: tuple = ()        # recorded files or keys that changed or went missing
    update_available: bool = False
    manual_found: bool = False       # recognized manual XeMFG files, not managed
    manual_adoptable: bool = False   # the recognized files can be recorded now
    manual_note: str = ""            # why a recognized manual setup cannot be managed yet
    openfg: bool = False
    foreign: str = ""                # an OptiScaler copy XeMFG does not recognize (its loader file)
    anticheat: tuple = ()
    tier: str = "native-fg"          # native-fg | upscaler | dlssg-only | unknown | incompatible
    bits32: bool = False
    needs_exe: bool = False          # several executables tie and none is chosen
    can_change_exe: bool = False     # more than one executable candidate exists
    warnings: tuple = ()
    blocked_now: tuple = ()          # ((text, next step), ...) live safety blockers
    amd_fsr4: bool = False           # AMD render GPU and FSR4 choices exist for this game
    summary: str = ""                # the scan's one-line compatibility summary
    input_choices: int = 2           # frame generation inputs that can be chosen
    fsr4_choices: int = 2            # FSR4 DLL choices that can be chosen


@dataclass(frozen=True)
class Ctx:
    writes_ok: bool = True
    write_reason: str = ""           # e.g. "Game folders are read-only here"
    write_fix: str = ""
    busy: bool = False
    dirty: bool = False              # edits not yet saved
    stale: bool = False              # a change finished and the confirming rescan has not


@dataclass(frozen=True)
class Act:
    id: str
    label: str
    kind: str                        # primary | secondary | danger | link | menu
    visible: bool = True
    enabled: bool = True
    why: str = ""                    # tooltip / reason when disabled


@dataclass(frozen=True)
class View:
    state: str
    base: str
    badge: str
    short_badge: str
    tone: str
    headline: str
    actions: tuple
    editable: bool                   # the "Settings for this game" controls
    edit_note: str
    underlying: str = ""             # for READ_ONLY: what the state would be with writes available
    badges: tuple = ()               # ((text, tone), ...) status facts, Title Case, never actions
    reason: str = ""                 # one short phrase shown beside the badges in the list

    def act(self, action_id: str) -> Act:
        return next(a for a in self.actions if a.id == action_id)


# ---------------------------------------------------------------- evidence -> facts

def facts_of(game: GameEntry, gpu: RenderGpu | None = None) -> Facts:
    from .state import fsr4_visible

    opt, setup = game.optiscaler, game.setup
    warnings = tuple(i.text for i in setup.issues if i.kind == WARNING)
    blocked = ()
    if setup.state == "blocked" and not game.anticheat and not opt.openfg:
        blocked = tuple((i.text, i.next_step) for i in setup.issues if i.kind == BLOCKER) or (
            (setup.headline, ""),)
    return Facts(
        installed=opt.installed, repair_issues=tuple(opt.repair), update_available=opt.update == "available",
        manual_found=opt.manual_xemfg and not opt.installed, manual_adoptable=opt.adoptable,
        manual_note=opt.summary if opt.manual_xemfg and not opt.adoptable else "",
        openfg=opt.openfg, foreign=opt.foreign if not opt.installed and not opt.manual_xemfg else "",
        anticheat=tuple(game.anticheat), tier=game.compatibility.tier, bits32=game.bits32,
        needs_exe=setup.state == CHOOSE, can_change_exe=len(game.executable_candidates) > 1,
        warnings=warnings, blocked_now=blocked,
        amd_fsr4=bool(gpu is not None and fsr4_visible(gpu, game)), summary=game.compatibility.summary,
        input_choices=sum(o.enabled for o in game.input_options),
        fsr4_choices=sum(o.enabled for o in game.fsr4_options))


# ---------------------------------------------------------------- reasons

def unsupported_reason(f: Facts) -> str:
    if f.anticheat:
        return f"Anti-cheat detected ({', '.join(f.anticheat)})"
    if f.bits32:
        return "32-bit game"
    if f.tier == "dlssg-only":
        return "Only DLSS frame generation found"
    if f.tier == "incompatible":
        return "No supported graphics API found"
    if f.tier == "unknown":
        return "Compatibility unknown"
    return ""


def short_reason(f: Facts) -> str:
    if f.anticheat:
        return "Anti-cheat detected"
    if f.bits32:
        return "32-bit game"
    if f.tier == "dlssg-only":
        return "DLSS-only game"
    return "No supported graphics API" if f.tier == "incompatible" else "Compatibility unknown"


def base_state(f: Facts) -> str:
    if f.installed:
        if f.repair_issues:
            return REPAIR
        return UPDATE if f.update_available and not f.openfg else ON
    if f.manual_found:
        return MANUAL
    if f.openfg or f.foreign:
        return CONFLICT
    if f.needs_exe:
        return NEEDS_EXE
    if unsupported_reason(f):
        return UNSUPPORTED
    if f.blocked_now:
        return BLOCKED
    return READY_WARN if f.warnings else READY


def conflict_name(f: Facts) -> str:
    return "OpenFG" if f.openfg else (f.foreign or "Another OptiScaler copy")


def _first_sentence(text: str) -> str:
    text = text.strip()
    return text[:1].upper() + text[1:] if text else ""


# ---------------------------------------------------------------- the contract

def resolve(f: Facts, c: Ctx) -> View:
    base = base_state(f)
    state = READ_ONLY if not c.writes_ok else base
    installed = base in INSTALLED_STATES
    live = f.blocked_now[0][0] if f.blocked_now else ""
    why_w = ""
    if not c.writes_ok:
        why_w = c.write_reason
    elif c.busy:
        why_w = "Another change is in progress."
    elif c.stale:
        why_w = "Waiting for the scan to finish."
    elif f.blocked_now:
        why_w = (live + (" " + f.blocked_now[0][1] if f.blocked_now[0][1] else "")).strip()
    writes = c.writes_ok and not c.busy and not c.stale and not f.blocked_now
    # Removing stays reachable while a live check blocks other writes (recovery); the native gate still
    # checks it again and refuses with its exact reason.
    remove_ok = c.writes_ok and not c.busy and not c.stale

    bmap = {READY: (("Ready", "neutral"),), READY_WARN: (("Ready", "neutral"),),
            NEEDS_EXE: (("Action Needed", "warn"),), BLOCKED: (("Action Needed", "warn"),),
            UNSUPPORTED: (("Unsupported", "muted"),),
            CONFLICT: (("Conflict Detected", "bad"),), MANUAL: (("Existing Setup Detected", "info"),),
            ON: (("Installed", "ok"),), UPDATE: (("Installed", "ok"), ("Update Available", "info")),
            REPAIR: (("Installed", "ok"), ("Repair Needed", "warn"))}
    status_badges = bmap[base]
    if installed and f.openfg:
        status_badges += (("Conflict Detected", "bad"),)
    # Read Only is an overlay: the real status stays visible, so filters and counts match the badges.
    badges = status_badges + (("Read Only", "muted"),) if state == READ_ONLY else status_badges
    short = badges[0][0]
    badge = " + ".join(t for t, _ in badges)
    loader_taken = any("already used by" in w for w in f.warnings)
    reason = {READY_WARN: "Loader name already in use" if loader_taken else "Warnings to check", NEEDS_EXE: "Executable not chosen",
              BLOCKED: _first_sentence(live).rstrip(".")[:40],
              UNSUPPORTED: short_reason(f),
              CONFLICT: ("OpenFG is present" if f.openfg else "Other OptiScaler copy"),
              MANUAL: "Set up by hand", REPAIR: "A managed file or key changed",
              }.get(base, "")
    if installed and f.openfg:
        reason = "OpenFG is present"
    name = conflict_name(f)
    warn_text = "; ".join(_first_sentence(w).rstrip(".") for w in f.warnings)
    manual_head = ("XeMFG files were added by hand. Manage this setup to let the app maintain it. "
                   "Your files are not changed.")
    if f.manual_found and not f.manual_adoptable:
        manual_head = ("XeMFG files were added by hand and cannot be managed yet. "
                       + (f.manual_note.rstrip(".") + "." if f.manual_note else ""))
    headline = {
        READY: "XeMFG can be set up for this game. Nothing is written until you confirm a preview.",
        READY_WARN: "XeMFG can be set up, but check the warnings first: " + warn_text + ".",
        NEEDS_EXE: "More than one executable looks like the game. Choose the one that starts it.",
        BLOCKED: (live.rstrip(".") + ". " + (f.blocked_now[0][1] if f.blocked_now and f.blocked_now[0][1] else "")
                  ).strip(),
        UNSUPPORTED: f"{unsupported_reason(f) or f.summary}. XeMFG does not set up this game.",
        CONFLICT: (f"{name} is already set up in this game's folder. XeMFG will not replace it. "
                   "Remove it, then scan again." if f.openfg else
                   f"An OptiScaler copy ({name}) that XeMFG did not set up is in this game's folder. "
                   "XeMFG will not replace it. Remove it, then scan again."),
        MANUAL: manual_head,
        ON: "XeMFG is installed and up to date for this game.",
        UPDATE: "XeMFG is installed. Newer components are available.",
        REPAIR: "XeMFG is installed, but something changed: " + "; ".join(f.repair_issues) + ".",
        READ_ONLY: f"{c.write_reason}. {c.write_fix}".strip(),
    }[state]
    if installed and f.openfg:
        headline += " OpenFG is also present, so XeMFG will not change this folder. You can still remove XeMFG."

    A: list[Act] = []

    def add(i, label, kind, visible=True, enabled=True, why=""):
        A.append(Act(i, label, kind, visible, enabled and visible, why if not enabled else ""))

    # ---- primary / secondary (one primary at most)
    setup_vis = state in (READY, READY_WARN, BLOCKED)
    add(SETUP, "Set Up XeMFG…", "primary", setup_vis, writes, why_w)
    # Choosing an executable writes only the app's own settings, never a game file, so it stays available
    # while game writes are locked.
    add(CHOOSE_EXE, "Choose Executable…", "primary", base == NEEDS_EXE and state in (NEEDS_EXE, READ_ONLY),
        not c.busy and not c.stale, "Another change is in progress." if c.busy else
        "Waiting for the scan to finish." if c.stale else "")
    manage_ok = writes and f.manual_adoptable
    add(MANAGE, "Manage Setup…", "primary", state == MANUAL, manage_ok,
        why_w or (f.manual_note or "This setup cannot be managed yet."))
    update_ok = writes and not f.openfg
    add(UPDATE_A, "Update…", "primary", state == UPDATE, update_ok, why_w)
    repair_ok = writes and not f.openfg
    add(REPAIR_A, "Repair…", "primary", state == REPAIR, repair_ok,
        why_w or ("OpenFG is present, so XeMFG will not change this folder." if f.openfg else ""))
    previewable = base in (READY, READY_WARN, BLOCKED)
    add(PREVIEW, "Preview Changes", "secondary", previewable and state in (READY, READY_WARN, BLOCKED, READ_ONLY),
        writes, why_w)
    add(SAVE, "Save Changes", "secondary", installed, writes and c.dirty and not f.openfg,
        why_w or ("OpenFG is present, so XeMFG will not change this folder." if f.openfg else "No edits to save."))
    add(DISCARD, "Discard Changes", "link",
        c.dirty and state not in (UNSUPPORTED, CONFLICT, READ_ONLY, NEEDS_EXE, MANUAL), not c.busy)
    add(REMOVE, "Remove XeMFG…", "danger", installed, remove_ok,
        c.write_reason if not c.writes_ok else ("Another change is in progress." if c.busy else
        "Waiting for the scan to finish." if c.stale else ""))
    # ---- More menu: always reachable, enabled by what is true for this game
    add(DETAILS, "View Details…", "menu", True, True)
    add(STATUS, "View Status Report…", "menu", installed, not c.busy, "Only for games XeMFG has set up.")
    add(DIAGNOSE, "Run Diagnostics…", "menu", installed, not c.busy, "Only for games XeMFG has set up.")
    # Switching input or FSR4 DLL is a Save Changes with one field changed: the same previewed, gated plan.
    switch_why = why_w or ("OpenFG is present, so XeMFG will not change this folder." if f.openfg else "")
    switch_ok = writes and not f.openfg
    add(FG_INPUT, "Switch Frame Generation Input…", "menu", installed, switch_ok and f.input_choices > 1,
        switch_why or "This game offers no other frame generation input.")
    add(FSR4, "Change FSR4 DLL…", "menu", installed and f.amd_fsr4, switch_ok and f.fsr4_choices > 1,
        switch_why or "There is no other FSR4 DLL to choose for this game.")
    add(CHANGE_EXE, "Change Executable…", "menu", f.can_change_exe and base not in (UNSUPPORTED, CONFLICT),
        not c.busy and not c.stale, "Another change is in progress." if c.busy else
        "Waiting for the scan to finish." if c.stale else "")

    editable = state in (READY, READY_WARN, BLOCKED) or state in INSTALLED_STATES
    if state in INSTALLED_STATES:
        note = "Edits are saved when you choose Save Changes."
    elif editable:
        note = "These choices are used when you set up XeMFG. Nothing is written yet."
    elif state == READ_ONLY:
        note = c.write_reason + ". Choices are shown for reference."
    elif state == NEEDS_EXE:
        note = "Choose the executable first."
    else:
        note = "Not available for this game."
    editable = editable and c.writes_ok and not f.openfg and not (state == BLOCKED)
    return View(state, base, badge, short, badges[0][1], headline, tuple(A), editable, note,
                underlying=base if state == READ_ONLY else "", badges=badges, reason=reason)


def view_of(game: GameEntry, gpu: RenderGpu | None, ctx: Ctx) -> View:
    return resolve(facts_of(game, gpu), ctx)
