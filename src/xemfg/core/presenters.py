"""Plain text presentation of observed compatibility evidence, for any frontend.

These functions never probe hardware, read game files, or assert compatibility
beyond the supplied report. Returned strings are literal text, not markup.
"""
from __future__ import annotations

from .models import CompatReport, Game, Tier


def short_reason(r) -> str:
    """A few words for the tier column of a game that cannot be selected."""
    if r.tier != Tier.INCOMPATIBLE:
        return r.tier.label
    why = (r.reasons or [""])[0]
    if why.startswith("anti-cheat"):
        return "✗ anti-cheat"
    if why.startswith("32-bit"):
        return "✗ 32-bit exe"
    if "no D3D12" in why:
        return "✗ no DX12"
    return "✗ nothing to hook"


def api_label(report: CompatReport) -> str:
    """Observed API names in report order; unknown when none were observed."""
    return ", ".join(report.graphics_api) or "Unknown"


def exe_label(game: Game) -> str:
    """Executable relative to the install root, retaining external paths as given."""
    if game.exe is None:
        return "Not selected" if game.exe_candidates else "Not found"
    try:
        return str(game.exe.relative_to(game.install_dir))
    except ValueError:
        return str(game.exe)


def pair_conflict_warning(report: CompatReport, selected_input: str | None) -> str | None:
    """The duplicate Streamline-pair warning when the selected input needs one unique pair.

    `compat` keeps this out of `report.warnings` for a native-FSR game; callers that know the
    live, recorded or explicit input use this to surface it for the DLSS route. None when the
    selected input is not DLSSG, no duplicate-pair conflict was observed, or it is already present.
    """
    from .fginput import DLSSG, STREAMLINE_PAIR_AMBIGUITY, normalize_input

    if normalize_input(selected_input) != DLSSG:
        return None
    for conflict in report.evidence_conflicts:
        if conflict.startswith(STREAMLINE_PAIR_AMBIGUITY):
            line = f"DLSS evidence conflict: {conflict}"
            return None if line in report.warnings else line
    return None


def evidence_lines(game: Game, report: CompatReport) -> list[str]:
    """A fresh tooltip/detail snapshot sourced solely from game and report data."""
    lines = [f"Tier: {report.tier.label}", f"API: {api_label(report)}",
             f"Exe: {exe_label(game)}", f"FG input: {report.fg_input or 'None'}"]
    for label, values in (("Reason", report.reasons), ("Warning", report.warnings),
                          ("Flag", report.flags), ("Input", report.inputs),
                          ("Anti-cheat", report.anti_cheat),
                          ("Evidence conflict", report.evidence_conflicts)):
        lines.extend(f"{label}: {value}" for value in values)
    if game.exe_reason:
        lines.append(f"Exe selection: {game.exe_reason}")
    for label, dll in (("DLSS upscaling", report.dlss_upscaling),
                       ("DLSS frame generation", report.dlss_frame_generation)):
        if dll is not None:
            lines.append(f"{label}: {dll.version or 'unknown version'} ({dll.path})")
    if report.streamline.present:
        lines.append(f"Streamline SDK: {report.streamline.version or 'unknown version'}")
        for dll in report.streamline.plugins:
            lines.append(f"Streamline DLL: {dll.name} {dll.version or 'unknown version'} ({dll.path})")
    for dll in report.evidence.fsr_dlls:
        lines.append(f"FSR DLL: {dll.name} {dll.version or 'unknown version'} ({dll.path})")
    if report.engine:
        lines.append(f"Engine: {report.engine}")
    if report.optiscaler_proxy:
        lines.append(f"OptiScaler: {report.optiscaler_version or 'unknown version'} ({report.optiscaler_proxy})")
    if report.cyboman:
        lines.append(f"cyboman: {report.cyboman}")
    lines.extend(f"Foreign proxy: {p.name} ({p.kind})" for p in report.foreign_proxies)
    return lines
