"""Read-only Windows discovery and safety evidence adapters.

This package is deliberately standalone:

* registry, Steam location/process and DLL evidence readers share this package;
* library integration maps candidates to Game without deploying anything;
* it only reads launcher manifests/registry records and user-selected folders;
* it never writes a launcher, game, registry or launch-option value;
* ``Candidate.compat`` always starts ``CompatState.UNCHECKED``.  A caller must
  run the existing compatibility analysis before treating a found game as
  compatible.

Integration contract
--------------------
Pass the existing persisted roots (``Config.roots``) to
``discover_nonsteam(roots=...)``.  Each returned ``Candidate`` maps directly to
the existing ``Game`` fields: ``key``, ``title``, ``install_dir``, ``exe``,
``exe_candidates`` and ``exe_reason``.  When ``exe`` is ``None`` and
``exe_candidates`` is non-empty, ask the user which executable to use and
persist the answer through the existing ``config.exe_overrides`` mechanism.
The package does not add a second root store or a second executable-choice
store.

Provenance and licensing
------------------------
The ``Evidence.reference`` and ``Proposal.reference`` strings record where a
launcher record format was observed (for example Lutris adapters and Playnite
library plugins).  They are provenance metadata only: this package contains its
own readers and does not vendor or copy upstream implementation code.  The
referenced projects carry their own licenses (Lutris is GPL-3.0; Playnite and
its PlayniteExtensions library plugins are MIT), which have not been reviewed
for redistribution here.  Confirm license compatibility before treating those
references as clearance to reuse upstream code or data.
"""
from __future__ import annotations

from .nonsteam_discover import NonSteamDiscovery, discover_nonsteam
from .nonsteam_env import WindowsEnv
from .nonsteam_model import (
    Candidate,
    CompatState,
    Evidence,
    Limits,
    NonSteamSource,
    RecordKind,
)
from .nonsteam_proposals import PROPOSALS, Proposal
from .nonsteam_registry import (
    HKCU,
    HKLM,
    MemoryRegistry,
    RegistryEntry,
    RegistryReader,
    RegistryUnavailable,
    Win32Registry,
    read_uninstall_entries,
)
from .nonsteam_roots import RootScanResult, scan_roots

__all__ = [
    "HKCU",
    "HKLM",
    "PROPOSALS",
    "Candidate",
    "CompatState",
    "Evidence",
    "Limits",
    "MemoryRegistry",
    "NonSteamDiscovery",
    "NonSteamSource",
    "Proposal",
    "RecordKind",
    "RegistryEntry",
    "RegistryReader",
    "RegistryUnavailable",
    "RootScanResult",
    "Win32Registry",
    "WindowsEnv",
    "discover_nonsteam",
    "read_uninstall_entries",
    "scan_roots",
]

# Keep discovery exports and the native GPU API available from the integrated package.
from .gpu_win import GpuSnapshot, detect as detect_gpus, snapshot as gpu_snapshot
__all__ += ["GpuSnapshot", "detect_gpus", "gpu_snapshot"]
