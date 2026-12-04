"""Shared data types for read-only non-Steam candidate discovery on Windows.

These modules answer one question: which game installations can be found from
launcher records or from folders the user selected?  They never write a
launcher, game or registry value, and finding an installation does not mean it
is compatible with XeMFG.  Compatibility analysis stays a separate step.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from pathlib import Path


class NonSteamSource(str, enum.Enum):
    EPIC = "epic"
    GOG = "gog"
    UBISOFT = "ubisoft"
    BATTLENET = "battlenet"
    EA = "ea"
    ROOT = "root"


class RecordKind(str, enum.Enum):
    """How direct the installation record is, strongest first."""

    MANIFEST = "manifest"  # per-game manifest or installer data file
    REGISTRY = "registry"  # launcher install or uninstall record
    FOLDER = "folder"  # user-selected folder scan

    @property
    def rank(self) -> int:
        return {self.MANIFEST: 0, self.REGISTRY: 1, self.FOLDER: 2}[self]


class CompatState(str, enum.Enum):
    """Discovery alone cannot confirm that a game works with XeMFG."""

    UNCHECKED = "unchecked"


@dataclass(frozen=True)
class Evidence:
    kind: RecordKind
    location: str
    detail: str = ""
    documented: bool = True
    reference: str = ""


@dataclass(frozen=True)
class Limits:
    """Hard bounds applied to every registry and filesystem read."""

    max_depth: int = 6
    max_folders: int = 20_000
    max_entries_per_folder: int = 10_000
    max_manifest_files: int = 2_000
    max_manifest_bytes: int = 4 << 20
    max_registry_entries: int = 5_000


@dataclass
class Candidate:
    """One installed-looking game found without touching the game or launcher."""

    source: NonSteamSource
    key: str
    title: str
    install_dir: Path
    exe: Path | None = None
    exe_candidates: list[Path] = field(default_factory=list)
    exe_reason: str = ""
    record: RecordKind = RecordKind.REGISTRY
    evidence: list[Evidence] = field(default_factory=list)
    compat: CompatState = CompatState.UNCHECKED

    @property
    def canonical_install(self) -> str:
        from .nonsteam_fs import canonical_path

        return canonical_path(self.install_dir)

    @property
    def discovered_only(self) -> bool:
        return self.compat is CompatState.UNCHECKED
