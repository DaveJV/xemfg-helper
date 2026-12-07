"""Plain-English presentation of backend compatibility and readiness facts. No Qt, no core imports.

Inputs are the core `Game`, `CompatReport` and Windows readiness review objects, read by attribute.
Nothing here probes the machine or decides whether a write is allowed: the core gate does that again
before and during every write. This module only sorts what the backend already reported into
observed support, neutral facts, not detected, warnings and blockers.
"""
from __future__ import annotations

from .contracts import (BLOCKED, BLOCKER, CAUTION, CHOOSE, FOUND, INFO, LOCKED, MISSING, READY_TIERS, REVIEW,
                        UNCHECKED, UNSUPPORTED, WARNING, Compatibility, EvidenceItem, GameEntry, Issue, Readiness)

API_NAMES = {"d3d12": "DirectX 12", "d3d11": "DirectX 11", "d3d10": "DirectX 10", "d3d9": "DirectX 9",
             "vulkan": "Vulkan", "opengl": "OpenGL"}
INPUT_NAMES = {"dlss": "DLSS", "xess": "XeSS", "fsr31": "FSR 3.1"}
LAUNCHER_NAMES = {"steam": "Steam", "epic": "Epic Games", "gog": "GOG Galaxy", "ubisoft": "Ubisoft Connect",
                  "battlenet": "Battle.net", "ea": "the EA app"}

# How each kind is marked wherever facts are listed. Only observed support gets a check mark.
MARKS = {FOUND: "✓", INFO: "•", MISSING: "–", WARNING: "!", BLOCKER: "✕"}
SECTIONS = ((BLOCKER, "Blocks setup"), (WARNING, "Warnings"), (FOUND, "Found"), (INFO, "Information"),
            (MISSING, "Not detected"))
_ORDER = {kind: i for i, (kind, _) in enumerate(SECTIONS)}

ESTIMATE_NOTE = ("Compatibility is estimated from the game's files. It does not guarantee that frame "
                 "generation will work with your game version, driver or settings.")
_STREAMLINE_PAIR_AMBIGUITY = "more than one game-local Streamline pair candidate"


def api_names(apis) -> tuple[str, ...]:
    return tuple(API_NAMES.get(str(a).lower(), str(a)) for a in apis)


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def _upscalers(report) -> str:
    return ", ".join(INPUT_NAMES[i] for i in ("dlss", "xess", "fsr31") if i in report.inputs)


def summary(game, report) -> str:
    """One line saying why the compatibility tier was chosen. Unrecognised reasons pass through."""
    why = str(next(iter(report.reasons), "") or report.tier.label)
    if game.exe is None:
        if game.exe_candidates:
            return "Several possible executables; none chosen"
        if why.startswith("Linux-native"):
            return "Linux version only; no Windows executable"
        return "No game executable found"
    if why.startswith("anti-cheat:"):
        return f"Anti-cheat detected: {', '.join(report.anti_cheat) or why.split(':', 1)[1].strip()}"
    if why.startswith("32-bit"):
        return "32-bit game; a 64-bit game is required"
    if why.endswith("(no D3D12 or Vulkan)"):
        return f"Needs DirectX 12 or Vulkan; found {', '.join(api_names(report.graphics_api))}"
    if why.startswith("game ships FSR frame generation"):
        return "Includes FSR 3.0 frame generation" if "3.0" in why else "Includes FSR frame generation"
    if why.startswith("upscaler input:") and _upscalers(report):
        return f"Frame generation can use the {_upscalers(report)} upscaler"
    if why.startswith("only DLSS frame generation"):
        return "Only DLSS frame generation found"
    if why.startswith("could not tell the graphics API"):
        return "Graphics API not detected and no upscaler found"
    if why.startswith("nothing to hook"):
        return "No supported frame generation or upscaler found"
    return why


def facts(game, report, *, managed: bool = False, manual_xemfg: bool = False,
          default_proxy: str = "dxgi.dll", mod_labels=None,
          selected_input: str | None = None) -> tuple[EvidenceItem, ...]:
    """The report as typed, readable facts: blockers first, then warnings, support, information, gaps.

    `selected_input` is the frame-generation input the game would use now (live INI or the
    recommended default). Duplicate Streamline copies are technical detail unless that input is
    the DLSS/Streamline route, which needs one unique pair.
    """
    labels = mod_labels or {}
    out: list[EvidenceItem] = []
    selected = selected_input or report.fg_input
    native_fs = str(selected or "").strip().casefold() in ("fsrfg", "fsrfg30")

    def add(kind: str, text: str, next_step: str = "", affects_setup: bool = True) -> None:
        out.append(EvidenceItem(text, kind, next_step, affects_setup))

    tier = report.tier.value
    why = str(next(iter(report.reasons), ""))
    apis = api_names(report.graphics_api)

    if report.anti_cheat:
        add(BLOCKER, f"Anti-cheat detected: {', '.join(report.anti_cheat)}.",
            "This window does not set up games that use anti-cheat.")
    if getattr(report, "openfg", ()):
        add(BLOCKER, f"OpenFG is installed in this game folder ({', '.join(report.openfg)}).",
            "XeMFG Helper does not replace another frame-generation setup. Remove or rename "
            "OpenFG, then select Scan Again.")
    if game.exe is None:
        if game.exe_candidates:
            add(BLOCKER, "Several files could start this game, and none is chosen.",
                "Select Choose Executable on the game page.")
        else:
            add(BLOCKER, f"{summary(game, report)}.",
                "Check the install folder, or use Add Game Executable.")
    elif why.startswith("32-bit"):
        add(BLOCKER, "This is a 32-bit game. A 64-bit game is required.")
    elif why.endswith("(no D3D12 or Vulkan)"):
        add(BLOCKER, f"{summary(game, report)}.")
    elif tier == "dlssg-only":
        add(BLOCKER, "Only DLSS frame generation was found, which this window cannot set up.")
    elif tier == "unknown":
        add(BLOCKER, "Compatibility could not be confirmed: no graphics API or upscaler was detected.",
            "Check that the executable shown is the game itself.")
    elif why.startswith("nothing to hook"):
        add(BLOCKER, "No supported frame generation or upscaler was found.")
    elif tier not in READY_TIERS and not report.anti_cheat:
        add(BLOCKER, f"{_upper_first(summary(game, report))}.")

    if game.exe is not None:
        if "DirectX 12" in apis:
            add(FOUND, "DirectX 12 detected")
        for name in apis:
            if name != "DirectX 12":
                add(INFO, f"{name} also detected" if "DirectX 12" in apis else f"{name} detected")
        if not apis:
            add(MISSING, "Graphics API not detected")
        if "fsrfg" in report.inputs:
            add(FOUND, "FSR frame generation files")
        if "fsr30fg" in report.inputs:
            add(FOUND, "FSR 3.0 frame generation files")
        if _upscalers(report):
            add(FOUND, f"Upscaler files: {_upscalers(report)}")
        if "dlssg" in report.inputs:
            add(INFO, "DLSS frame generation files")
        if not {"fsrfg", "fsr30fg"} & set(report.inputs):
            add(MISSING, "No FSR frame generation files")
        if not _upscalers(report):
            add(MISSING, "No upscaler files")
        if not report.anti_cheat:
            add(MISSING, "No known anti-cheat files")
    if report.engine:
        add(INFO, f"Engine: {report.engine}")

    for proxy in report.foreign_proxies:
        owner = labels.get(proxy.kind, proxy.kind)
        add(WARNING, f"{proxy.name} is already used by {owner}.",
            "XeMFG Helper will not overwrite it. You may be asked to choose another loader name."
            if proxy.name.casefold() == default_proxy.casefold() else "XeMFG Helper leaves this file in place.",
            affects_setup=proxy.name.casefold() == default_proxy.casefold())
    if report.optiscaler_proxy:
        if managed:
            add(INFO, f"OptiScaler set up by XeMFG Helper as {report.optiscaler_proxy}")
        elif manual_xemfg:
            add(INFO, f"XeMFG files are installed manually as {report.optiscaler_proxy}, outside management.",
                "Use Manage Setup to record them without changing game files.")
        else:
            same = report.optiscaler_proxy.casefold() == default_proxy.casefold()
            add(WARNING, f"OptiScaler is already installed as {report.optiscaler_proxy}, outside XeMFG Helper.",
                "Check the preview carefully before replacing a manual install." if same else
                f"Applying is refused while your default loader is {default_proxy}.")
    for conflict in report.evidence_conflicts:
        if native_fs and conflict.startswith(_STREAMLINE_PAIR_AMBIGUITY):
            continue  # the selected native FSR input does not need a unique Streamline pair
        add(WARNING, f"Conflicting DLSS information: {conflict}", affects_setup=False)
    for warning in report.warnings:
        if warning.startswith(("DLSS evidence conflict:", "anti-cheat files detected")):
            continue  # already listed from the structured fields
        if warning.startswith("FG from upscaler inputs"):
            add(WARNING, "Frame generation from an upscaler can cause ghosting on the HUD.", affects_setup=False)
        elif warning.startswith("Vulkan game"):
            add(WARNING, "Vulkan: XeFG needs dashdogy's OptiScaler build.")
        else:
            add(WARNING, warning)
    if any(str(flag).startswith("Unity:") for flag in report.flags):
        add(INFO, "Unity: the game may need the -force-d3d12 argument")
    return tuple(sorted(out, key=lambda item: _ORDER[item.kind]))


def compatibility(game, report, technical=(), **context) -> Compatibility:
    return Compatibility(str(report.tier.value), summary(game, report), facts(game, report, **context),
                         tuple(map(str, technical)))


# ------------------------------------------------------------------ setup status


def live_issues(review, source: str) -> tuple[Issue, ...]:
    """Blockers from a read-only Windows readiness review (`windows.beta.BetaReview`)."""
    evidence = review.readiness
    process, launcher = evidence.process, evidence.launcher
    blockers = [str(b) for b in review.blockers]
    out: list[Issue] = []

    if process is None or not process.allows_deployment:
        if process is not None and process.state.value == "running":
            out.append(Issue("The game is running.", "Close the game, then select Scan Again."))
        else:
            out.append(Issue("Could not confirm that the game is closed.",
                             "Close the game and any tools started from its folder, then select Scan Again."))
    stable = launcher is not None and launcher.allows_deployment
    name = LAUNCHER_NAMES.get(source)
    if source == "steam":
        if not stable:
            state = launcher.state.value if launcher is not None else "unknown"
            text, step = {
                "running": ("Steam reports this game as running.", "Close the game, then select Scan Again."),
                "updating": ("Steam is updating this game or has not finished installing it.",
                             "Let Steam finish, exit Steam, then select Scan Again."),
                "damaged": ("Steam reports this install as incomplete or damaged.",
                            "Verify the game files in Steam, exit Steam, then select Scan Again."),
            }.get(state, ("Steam's update status for this game could not be confirmed.",
                          "Let Steam finish any updates, exit Steam, then select Scan Again."))
            out.append(Issue(text, step))
        if any(b.startswith("Close the game and launchers") for b in blockers):
            out.append(Issue("Steam is running.", "Exit Steam completely, then select Scan Again."))
    elif name:
        if not stable:
            # The production check never receives updater evidence for these launchers: always blocked.
            out.append(Issue(f"Setup is blocked for games installed through {name}: "
                             "XeMFG Helper cannot check for pending updates."))
    elif not stable:
        out.append(Issue("The launcher's update status could not be confirmed."))
    if source not in LAUNCHER_NAMES or source == "steam":
        if any(b.startswith("Launcher close state is unknown") for b in blockers):
            out.append(Issue("Could not confirm that the launcher is closed.", "Close it, then select Scan Again."))
    if any(b.startswith("proxy ") for b in blockers):
        out.append(Issue("The game may not load the chosen loader file.",
                         "Details has the exact reason. Choose another default loader in Settings, "
                         "then select Scan Again."))
    if not out and blockers:  # never drop a blocker this module does not recognise
        out.extend(Issue(b) for b in blockers)
    return tuple(out)


def failed_check(error: str) -> Issue:
    return Issue("The safety checks could not run for this game.", "Select Scan Again to retry.")


def readiness(game, compat: Compatibility, *, mode: str, live: tuple[Issue, ...] = (),
              technical: tuple[str, ...] = ()) -> Readiness:
    """`mode`: "live" (checks ran now), "apply" (checks run on apply) or "locked" (no writes here).

    Only genuine setup warnings (for example another mod owning the loader name) come from the
    compatibility evidence. Static loader-import observations stay in `technical`, for the details
    dialog only, so they never turn the result CAUTION or appear as a user-facing warning.
    """
    blockers = tuple(Issue(i.text, i.next_step) for i in compat.evidence if i.kind == BLOCKER)
    warnings = tuple(Issue(i.text, i.next_step, WARNING) for i in compat.evidence
                     if i.kind == WARNING and i.affects_setup)

    def result(state: str, headline: str, issues) -> Readiness:
        return Readiness(state, headline, tuple(issues), tuple(technical))

    if game.exe is None and game.exe_candidates:
        headline = blockers[0].text if blockers else "Choose which executable starts this game."
        return result(CHOOSE, headline, blockers + warnings)
    if not compat.ready or blockers:
        hard_conflict = any(i.text.startswith(("Anti-cheat", "OpenFG")) for i in blockers)
        headline = blockers[0].text if blockers else f"{compat.summary}."
        return result(BLOCKED if hard_conflict else UNSUPPORTED, headline, blockers + warnings)
    if live:
        return result(BLOCKED, live[0].text, tuple(live) + warnings)
    if mode == "locked":
        return result(LOCKED, "Game changes are disabled here.", warnings)
    if warnings:
        return result(CAUTION, warnings[0].text, warnings)
    if mode == "apply":
        return result(UNCHECKED, "Safety checks run before anything is written.", ())
    return result(REVIEW, "No blockers found in the last scan.", ())


def failure_message(error: str, blocked: bool) -> str:
    """A short, readable account of an apply or restore that did not complete."""
    text = str(error or "").strip()
    known = (("process: running", "the game is running"),
             ("process: unknown", "could not confirm that the game is closed"),
             ("Close the game and launchers", "the launcher is running"),
             ("Launcher close state is unknown", "could not confirm that the launcher is closed"),
             ("launcher: ", "the launcher's update status is not confirmed"),
             ("anti-cheat", "anti-cheat was detected"),
             ("proxy ", "the game may not load the chosen loader file"))
    reasons = [plain for marker, plain in known if marker in text]
    if blocked:
        return f"Nothing was changed: {'; '.join(reasons) if reasons else text or 'the change was refused'}."
    return f"Did not finish: {text or 'unknown error'}"


# ------------------------------------------------------------------ full text


def details_text(game: GameEntry, failure: str = "", *, stale: bool = False) -> str:
    """Everything known about one game as selectable literal text: summary first, raw output last."""
    compat, setup = game.compatibility, game.setup
    lines = [f"Setup: {game.readiness_label(failed=bool(failure), stale=stale)}", f"  {setup.headline}"]
    for issue in setup.issues:
        if issue.text != setup.headline:
            lines.append(f"  {MARKS[issue.kind]} {issue.text}")
        if issue.next_step:
            lines.append(f"    Next step: {issue.next_step}")
    if failure:
        lines += ["", "Last attempt", *(f"  {line}" for line in failure.splitlines())]
    lines += ["", f"Compatibility estimate: {compat.label}", f"  {compat.summary}", f"  {ESTIMATE_NOTE}"]
    for kind, title in SECTIONS:
        items = [i for i in compat.evidence if i.kind == kind]
        if items:
            lines += ["", title]
            lines += [f"  {MARKS[kind]} {i.text}" for i in items]
    if not compat.evidence:
        lines += ["", "No evidence recorded."]
    lines += ["", "Game", f"  Executable: {game.executable or 'Not found'}", f"  Install folder: {game.install_dir}",
              f"  OptiScaler: {game.optiscaler.summary}"]
    raw = [*compat.technical, *setup.technical]
    if game.optiscaler.detail:
        raw += game.optiscaler.detail.splitlines()
    if raw:
        lines += ["", "Technical details"]
        lines += [f"  {line}" for line in raw]
    return "\n".join(lines)
