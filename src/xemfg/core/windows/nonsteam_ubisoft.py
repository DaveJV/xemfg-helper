"""Ubisoft Connect installed-game discovery (read-only).

Primary record
--------------
``HKLM\\SOFTWARE\\WOW6432Node\\Ubisoft\\Launcher\\Installs\\<install id>``
value ``InstallDir``.  Ubisoft Connect is a 32-bit application, so the
``WOW6432Node`` path is the usual one; the 64-bit path is also read because
some installations write there.  Lutris reads the same key
(``lutris/util/ubisoft/helpers.py``).

The install id is also the suffix of the Apps & features key
``Uplay Install <id>``, whose ``DisplayName`` supplies the title.  Ubisoft does
not record the executable in either place, so the shared bounded executable
ranker is used and a tie is returned for explicit user selection.
"""
from __future__ import annotations

from . import nonsteam_fs
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind
from .nonsteam_registry import HKLM, RegistryReader, read_uninstall_entries

_UBI_INSTALL_KEYS = (
    r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs",
    r"SOFTWARE\Ubisoft\Launcher\Installs",
)
_UBI_REFERENCE = "Lutris util/ubisoft/helpers.py; Ubisoft Connect Apps & features records"
_UNINSTALL_PREFIX = "uplay install "


def _titles(
    reader: RegistryReader,
    limits: Limits,
    truncations: list[str] | None = None,
) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in read_uninstall_entries(reader, limits, truncations=truncations):
        name = entry.name.casefold()
        if not name.startswith(_UNINSTALL_PREFIX):
            continue
        install_id = entry.name[len(_UNINSTALL_PREFIX):].strip()
        title = str(entry.get("displayname") or "").strip()
        if install_id and title:
            out[install_id.casefold()] = title
    return out


def discover(
    reader: RegistryReader | None,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[Candidate]:
    limits = limits or Limits()
    if reader is None:
        return []
    titles = _titles(reader, limits, truncations)
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for key_path in _UBI_INSTALL_KEYS:
        subkeys = reader.subkeys(HKLM, key_path, limit=limits.max_registry_entries)
        if getattr(subkeys, "truncated", False) and truncations is not None:
            truncations.append(
                f"{HKLM}\\{key_path}: Ubisoft registry enumeration truncated at the configured bound"
            )
        for install_id, values in subkeys:
            install = nonsteam_fs.validate_install_dir(values.get("installdir"))
            if install is None or not install.is_dir():
                continue
            identity = f"{install_id.casefold()}:{nonsteam_fs.canonical_path(install)}"
            if identity in seen:
                continue
            seen.add(identity)
            choice = nonsteam_fs.choose_exe(install, limits)
            if choice.exe is None and not choice.candidates:
                continue
            candidates.append(Candidate(
                source=NonSteamSource.UBISOFT,
                key=f"ubisoft:{install_id}",
                title=titles.get(install_id.casefold()) or install.name,
                install_dir=install,
                exe=choice.exe,
                exe_candidates=list(choice.candidates),
                exe_reason=choice.reason,
                record=RecordKind.REGISTRY,
                evidence=[Evidence(
                    kind=RecordKind.REGISTRY,
                    location=f"{HKLM}\\{key_path}\\{install_id}",
                    detail="Ubisoft Connect InstallDir",
                    documented=False,
                    reference=_UBI_REFERENCE,
                )],
            ))
    return candidates
