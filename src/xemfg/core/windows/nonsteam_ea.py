"""EA app (and legacy Origin) installed-game discovery (read-only).

Primary record
--------------
EA installers leave an Apps & features entry whose ``InstallLocation`` contains
``__Installer\\installerdata.xml``.  The XML is EA's installer manifest: it
carries localised titles, content IDs and the launcher's relative executable
path.  Lutris reads the same file for EA app games
(``lutris/services/ea_app.py``).

The install *location* comes from the generic uninstall registry view, so no
EA-specific registry key is guessed.  Legacy ``Electronic Arts\\EA Games``
``Install Dir`` keys are not used; they are Origin-era and not a reliable
current record.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import nonsteam_fs
from .nonsteam_model import Candidate, Evidence, Limits, NonSteamSource, RecordKind
from .nonsteam_registry import RegistryReader, read_uninstall_entries

_EA_REFERENCE = "Lutris services/ea_app.py; EA installerdata.xml"
_EA_INFRA = re.compile(
    r"^(?:ea app|origin|ea desktop|ea download manager|ea core|ea help|ea connect|"
    r"ea anticheat|eaac|ea games)$",
    re.IGNORECASE,
)
_REGISTRY_PREFIX = re.compile(r"^\[[^\]]*\]")


def _strip_namespaces(root: ET.Element) -> ET.Element:
    for element in root.iter():
        if isinstance(element.tag, str) and "}" in element.tag:
            element.tag = element.tag.split("}", 1)[1]
    return root


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().casefold() in {"1", "true", "yes"}


def read_installerdata(path: Path, limits: Limits | None = None) -> dict[str, str] | None:
    """Return title, relative exe, arguments and content id from installerdata.xml."""
    limits = limits or Limits()
    try:
        text = nonsteam_fs.read_text_limited(path, limits.max_manifest_bytes)
        root = _strip_namespaces(ET.fromstring(text))
    except (OSError, ValueError, ET.ParseError):
        return None

    localised: list[tuple[str, str]] = []
    for element in root.findall(".//gameTitles/gameTitle"):
        value = (element.text or "").strip()
        if value:
            localised.append((str(element.get("locale") or "").casefold(), value))
    for element in root.findall(".//localeInfo"):
        value = (element.findtext("title") or "").strip()
        if value:
            localised.append((str(element.get("locale") or "").casefold(), value))
    title = next((value for locale, value in localised if locale == "en_us"), localised[0][1] if localised else "")

    exe = ""
    args = ""
    for launcher in root.findall(".//runtime/launcher"):
        if _truthy(launcher.findtext("trial")):
            continue
        file_path = (launcher.findtext("filePath") or "").strip()
        if file_path:
            exe = _REGISTRY_PREFIX.sub("", file_path).lstrip("\\/")
            args = (launcher.findtext("parameters") or "").strip()
            break
    content_id = (root.findtext(".//contentIDs/contentID") or "").strip()
    return {"title": title, "exe": exe, "args": args, "content_id": content_id}


def discover(
    reader: RegistryReader | None,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[Candidate]:
    limits = limits or Limits()
    if reader is None:
        return []
    by_install: dict[str, Candidate] = {}
    for entry in read_uninstall_entries(reader, limits, truncations=truncations):
        install = nonsteam_fs.validate_install_dir(entry.get("installlocation"))
        if install is None or not install.is_dir():
            continue
        manifest = install / "__Installer" / "installerdata.xml"
        if not manifest.is_file():
            continue
        details = read_installerdata(manifest, limits)
        if details is None:
            continue
        display_name = str(entry.get("displayname") or "").strip()
        title = details["title"] or display_name or install.name
        if _EA_INFRA.match(title) or _EA_INFRA.match(install.name):
            continue
        if not details["content_id"] and not details["exe"]:
            continue
        preferred = nonsteam_fs.resolve_manifest_exe(install, details["exe"]) if details["exe"] else None
        choice = nonsteam_fs.choose_exe(install, limits, preferred)
        if choice.exe is None and not choice.candidates:
            continue
        candidate = Candidate(
            source=NonSteamSource.EA,
            key=f"ea:{details['content_id'] or entry.name}",
            title=title,
            install_dir=install,
            exe=choice.exe,
            exe_candidates=list(choice.candidates),
            exe_reason=choice.reason,
            record=RecordKind.MANIFEST,
            evidence=[
                Evidence(
                    kind=RecordKind.REGISTRY,
                    location=f"{entry.hive}\\{entry.path}\\{entry.name}",
                    detail="Apps & features InstallLocation",
                    documented=False,
                    reference=_EA_REFERENCE,
                ),
                Evidence(
                    kind=RecordKind.MANIFEST,
                    location=str(manifest),
                    detail=f"content id {details['content_id'] or 'unknown'}",
                    documented=False,
                    reference=_EA_REFERENCE,
                ),
            ],
        )
        identity = nonsteam_fs.canonical_path(install)
        current = by_install.get(identity)
        if current is None or _is_better(candidate, current):
            by_install[identity] = candidate
    return list(by_install.values())


def _is_better(candidate: Candidate, current: Candidate) -> bool:
    def score(value: Candidate) -> tuple[int, int]:
        return (int(value.exe is not None), int("content id unknown" not in " ".join(e.detail for e in value.evidence)))

    return score(candidate) > score(current)
