"""Platform-specific locations and names.

Everything that differs between operating systems lives here or in `host.py`. The public
defaults (`Paths.default`, `LauncherLocations.default`, `process_running`) ask the current
`Host`; the per-OS functions below are what the hosts call. This module imports nothing from
the rest of the core at import time, so `host.py` can import it without a cycle.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Proxy file names OptiScaler can be installed under, in preference order.
# Same list as OptiScaler's own setup scripts.
PROXY_NAMES = (
    "dxgi.dll",
    "winmm.dll",
    "version.dll",
    "dbghelp.dll",
    "d3d12.dll",
    "wininet.dll",
    "winhttp.dll",
)
# Names other mods commonly use; never ours, but relevant for conflict reporting.
OTHER_PROXY_NAMES = ("dinput8.dll", "d3d11.dll", "d3d9.dll", "xinput1_3.dll", "xinput1_4.dll", "dsound.dll")


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var)
    return Path(v) if v else Path.home() / default


@dataclass
class Paths:
    """Where xemfg keeps its own files."""

    config_dir: Path
    data_dir: Path
    cache_dir: Path

    @classmethod
    def default(cls) -> "Paths":
        from .host import current_host

        return current_host().paths()

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def registry_file(self) -> Path:
        return self.data_dir / "registry.json"

    @property
    def manifest_file(self) -> Path:
        return self.data_dir / "manifest.toml"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def library_snapshot(self) -> Path:
        return self.cache_dir / "library.json"


@dataclass
class LauncherLocations:
    """Candidate locations of the launchers' own files."""

    steam_roots: list[Path] = field(default_factory=list)
    faugus_data: list[Path] = field(default_factory=list)  # dirs holding games.json
    faugus_config: list[Path] = field(default_factory=list)  # dirs holding config.json

    @classmethod
    def default(cls) -> "LauncherLocations":
        from .host import current_host

        return current_host().launcher_locations()


def dll_override_name(proxy: str) -> str:
    """'dxgi.dll' -> 'dxgi' (the form WINEDLLOVERRIDES uses)."""
    return proxy[:-4] if proxy.lower().endswith(".dll") else proxy


def process_running(names: tuple[str, ...]) -> bool:
    """True if a process matching one of `names` runs. Asks the current host (Windows: refuses)."""
    from .host import current_host

    return current_host().process_running(names)


# ------------------------------------------------------------------ Linux


def linux_paths() -> Paths:
    return Paths(
        _xdg("XDG_CONFIG_HOME", ".config") / "xemfg",
        _xdg("XDG_DATA_HOME", ".local/share") / "xemfg",
        _xdg("XDG_CACHE_HOME", ".cache") / "xemfg",
    )


def linux_launcher_locations() -> LauncherLocations:
    home = Path.home()
    data = _xdg("XDG_DATA_HOME", ".local/share")
    conf = _xdg("XDG_CONFIG_HOME", ".config")
    flatpak_steam = home / ".var/app/com.valvesoftware.Steam"
    flatpak_faugus = home / ".var/app/io.github.Faugus.faugus-launcher"
    return LauncherLocations(
        steam_roots=[
            data / "Steam",
            home / ".steam/steam",
            home / ".steam/root",
            flatpak_steam / ".local/share/Steam",
        ],
        faugus_data=[data / "faugus-launcher", flatpak_faugus / "data/faugus-launcher"],
        faugus_config=[conf / "faugus-launcher", flatpak_faugus / "config/faugus-launcher"],
    )


def linux_process_running(names: tuple[str, ...], proc: Path = Path("/proc")) -> bool:
    """True if a process whose comm/cmdline matches one of `names` is running (Linux /proc)."""
    if not proc.is_dir():  # pragma: no cover
        return False
    for p in proc.iterdir():
        if not p.name.isdigit():
            continue
        try:
            comm = (p / "comm").read_text().strip()
            cmd = (p / "cmdline").read_bytes().split(b"\0")[0].decode(errors="ignore")
        except OSError:
            continue
        base = os.path.basename(cmd)
        if comm in names or base in names:
            return True
    return False


# ------------------------------------------------------------------ Windows


def windows_paths() -> Paths:
    """%LOCALAPPDATA%/xemfg/{config,data,cache}: user data the installer never touches."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "xemfg"
    return Paths(base / "config", base / "data", base / "cache")
