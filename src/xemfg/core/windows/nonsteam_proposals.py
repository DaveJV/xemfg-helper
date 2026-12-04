"""Launcher metadata that is intentionally a proposal, not guessed code.

These records are documented here so a future adapter can evaluate them with
real fixtures.  None of them is parsed by the discovery modules above.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Proposal:
    name: str
    location: str
    format: str
    status: str
    reason: str
    reference: str


PROPOSALS = (
    Proposal(
        name="Xbox app game folders",
        location=r"<drive>:\XboxGames and <drive>:\.GamingRoot",
        format=".GamingRoot bytes plus MicrosoftGame.config XML",
        status="not implemented",
        reason=(
            "Xbox app games are MSIXVC-packaged. They are not normal writable "
            "unpackaged game folders, and WindowsApps or ACLs must not be bypassed."
        ),
        reference="qres-gui qres_gui/stores/xbox.py (read-only example); Microsoft packaging docs",
    ),
    Proposal(
        name="Battle.net product.db",
        location=r"%PROGRAMDATA%\Battle.net\Agent\product.db",
        format="Protocol Buffers, undocumented schema",
        status="not implemented",
        reason=(
            "Playnite uses it as a fallback and Lutris parses a generated protobuf schema. "
            "The schema is undocumented, so no parser is guessed here."
        ),
        reference="Playnite BattleNetLibrary.cs; Lutris services/battlenet.py",
    ),
    Proposal(
        name="GOG Galaxy database",
        location=r"%PROGRAMDATA%\GOG.com\Galaxy\storage\galaxy-2.0.db",
        format="SQLite, undocumented schema",
        status="not implemented",
        reason="The registry and goggame-*.info records already cover installed games.",
        reference="GOG Galaxy install layout; Lutris util/gog.py reads goggame-*.info instead",
    ),
    Proposal(
        name="Ubisoft Connect configuration cache",
        location=(
            r"%LOCALAPPDATA%\Ubisoft Game Launcher\cache\configuration\configurations"
        ),
        format="YAML cache with embedded game info strings",
        status="not implemented",
        reason=(
            "It is a cache, not a stable install record, and parsing it would add a YAML "
            "dependency. The Installs registry key is the primary record."
        ),
        reference="Lutris services/ubisoft.py; Lutris util/ubisoft/consts.py",
    ),
    Proposal(
        name="EA legacy registry",
        location=r"HKLM\SOFTWARE\WOW6432Node\Electronic Arts\EA Games\<game>",
        format="Registry value Install Dir",
        status="not implemented",
        reason="Origin-era; current EA app installs are found through Apps & features and installerdata.xml.",
        reference="EA/Origin install records used by older library tools",
    ),
    Proposal(
        name="Battle.net legacy registry",
        location=r"HKLM\SOFTWARE\WOW6432Node\Blizzard Entertainment\<game>",
        format="Registry value InstallPath",
        status="not implemented",
        reason="Current Battle.net does not reliably create these keys; the --uid uninstall record is primary.",
        reference="Playnite BattleNetLibrary.cs comment about missing registry keys",
    ),
)
