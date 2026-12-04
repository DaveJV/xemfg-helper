"""Aggregate the read-only non-Steam discovery sources.

The aggregate is intentionally not wired into ``library.discover_all``.  It
returns candidates with launcher evidence and leaves compatibility unchecked;
an adapter can map them to the existing ``Game`` type without changing this
package.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    nonsteam_battlenet,
    nonsteam_ea,
    nonsteam_epic,
    nonsteam_fs,
    nonsteam_gog,
    nonsteam_ubisoft,
)
from .nonsteam_env import WindowsEnv
from .nonsteam_model import Candidate, Limits, NonSteamSource
from .nonsteam_registry import (
    MemoryRegistry,
    RegistryReader,
    RegistryUnavailable,
    Win32Registry,
)
from .nonsteam_roots import scan_roots


@dataclass
class NonSteamDiscovery:
    candidates: list[Candidate] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncations: list[str] = field(default_factory=list)

    def by_key(self, key: str) -> Candidate | None:
        folded = key.casefold()
        return next((candidate for candidate in self.candidates if candidate.key.casefold() == folded), None)

    def by_source(self) -> dict[NonSteamSource, list[Candidate]]:
        out: dict[NonSteamSource, list[Candidate]] = {}
        for candidate in self.candidates:
            out.setdefault(candidate.source, []).append(candidate)
        return out


def _rank(candidate: Candidate) -> tuple[int, int, str]:
    return (candidate.record.rank, int(candidate.source is NonSteamSource.ROOT), candidate.title.casefold())


def _dedupe(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Keep one record per key, and never duplicate a launcher install with a root hit."""
    by_key: dict[str, Candidate] = {}
    for candidate in candidates:
        key = candidate.key.casefold()
        current = by_key.get(key)
        if current is None or _rank(candidate) < _rank(current):
            by_key[key] = candidate

    grouped: dict[str, list[Candidate]] = {}
    for candidate in by_key.values():
        grouped.setdefault(candidate.canonical_install, []).append(candidate)

    out: list[Candidate] = []
    for group in grouped.values():
        launchers = [candidate for candidate in group if candidate.source is not NonSteamSource.ROOT]
        if launchers:
            group = launchers
        seen_exes: set[str] = set()
        for candidate in sorted(group, key=_rank):
            exe_key = nonsteam_fs.canonical_path(candidate.exe) if candidate.exe else f"key:{candidate.key.casefold()}"
            if exe_key in seen_exes:
                continue
            seen_exes.add(exe_key)
            out.append(candidate)
    return sorted(out, key=lambda candidate: candidate.title.casefold())


def discover_nonsteam(
    *,
    reader: RegistryReader | None = None,
    env: WindowsEnv | None = None,
    limits: Limits | None = None,
    roots: Iterable[str | Path] = (),
    preserve_keys: Iterable[str] = (),
) -> NonSteamDiscovery:
    """Discover launcher installs and user-selected folders without writing anything.

    ``reader`` defaults to the real read-only Windows registry.  Tests and
    diagnostics can pass ``MemoryRegistry`` to avoid the machine.
    """
    limits = limits or Limits()
    env = env or WindowsEnv.default()
    result = NonSteamDiscovery()
    if reader is None:
        try:
            reader = Win32Registry()
        except RegistryUnavailable as exc:
            reader = MemoryRegistry()
            result.errors.append(f"Windows registry: {exc}")

    sources = (
        ("Epic", lambda: nonsteam_epic.discover(reader, env, limits, truncations=result.truncations)),
        ("GOG", lambda: nonsteam_gog.discover(reader, limits, truncations=result.truncations)),
        ("Ubisoft Connect", lambda: nonsteam_ubisoft.discover(reader, limits, truncations=result.truncations)),
        ("Battle.net", lambda: nonsteam_battlenet.discover(reader, limits, truncations=result.truncations)),
        ("EA app", lambda: nonsteam_ea.discover(reader, limits, truncations=result.truncations)),
    )
    found: list[Candidate] = []
    for label, discover in sources:
        try:
            found.extend(discover())
        except Exception as exc:  # noqa: BLE001 - one broken launcher must not hide the others
            result.errors.append(f"{label}: {exc}")

    root_scan = scan_roots(roots, limits, env, preserve_keys=preserve_keys)
    found.extend(root_scan.candidates)
    result.errors.extend(root_scan.errors)
    result.candidates = _dedupe(found)
    return result
