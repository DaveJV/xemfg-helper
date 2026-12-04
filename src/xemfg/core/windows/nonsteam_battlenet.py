"""Battle.net installed-game discovery (read-only).

Primary record
--------------
Blizzard games register an Apps & features entry whose uninstall command runs
Battle.net's uninstaller with ``--uid=<product>``.  Playnite's Battle.net
library finds installed games exactly this way (``BattleNetLibrary.cs``), using
the entry's ``InstallLocation`` and ``DisplayName``.

``C:\\ProgramData\\Battle.net\\Agent\\product.db`` is also an install record, but
it is a Protocol Buffers file with an undocumented schema.  It is deliberately
not parsed; a future adapter should treat a verified product.db parser as a
separate, proposal-only addition.  The legacy
``HKLM\\SOFTWARE\\WOW6432Node\\Blizzard Entertainment\\<game>`` ``InstallPath``
keys are likewise not used because current Battle.net does not reliably write
them.
"""
from __future__ import annotations

import re

from . import nonsteam_fs
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind
from .nonsteam_registry import RegistryReader, read_uninstall_entries

_UID = re.compile(r"--uid=([\w.-]+)", re.IGNORECASE)
_BNET_REFERENCE = "Playnite BattleNetLibrary.cs uninstall --uid records"
_INFRA_UIDS = {"battle.net", "agent", "bna", "blizzard"}
_INFRA_TITLES = {"battle.net", "blizzard battle.net", "battle.net update agent"}


def discover(
    reader: RegistryReader | None,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[Candidate]:
    limits = limits or Limits()
    if reader is None:
        return []
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for entry in read_uninstall_entries(reader, limits, truncations=truncations):
        uninstall = str(entry.get("uninstallstring") or "")
        match = _UID.search(uninstall)
        if match is None or "battle.net" not in uninstall.casefold():
            continue
        uid = match.group(1).strip()
        if not uid or uid.casefold() in _INFRA_UIDS:
            continue
        install = nonsteam_fs.validate_install_dir(entry.get("installlocation"))
        if install is None or not install.is_dir():
            continue
        identity = f"{uid.casefold()}:{nonsteam_fs.canonical_path(install)}"
        if identity in seen:
            continue
        seen.add(identity)
        title = str(entry.get("displayname") or install.name).strip()
        if title.casefold() in _INFRA_TITLES:
            continue
        choice = nonsteam_fs.choose_exe(install, limits)
        if choice.exe is None and not choice.candidates:
            continue
        candidates.append(Candidate(
            source=NonSteamSource.BATTLENET,
            key=f"battlenet:{uid.casefold()}",
            title=title or install.name,
            install_dir=install,
            exe=choice.exe,
            exe_candidates=list(choice.candidates),
            exe_reason=choice.reason,
            record=RecordKind.REGISTRY,
            evidence=[Evidence(
                kind=RecordKind.REGISTRY,
                location=f"{entry.hive}\\{entry.path}\\{entry.name}",
                detail=f"Battle.net --uid={uid}",
                documented=False,
                reference=_BNET_REFERENCE,
            )],
        ))
    return candidates
