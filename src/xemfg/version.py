"""The one version label shown by the CLI and the GUI."""
from __future__ import annotations

import sys
import tomllib
from importlib import metadata
from pathlib import Path


def _executable_version(path: str) -> str:
    """The ProductVersion string in an executable's version resource; "" when it cannot be read."""
    try:
        import pefile

        with pefile.PE(path, fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
            for info in getattr(pe, "FileInfo", ()):
                for entry in info:
                    for table in getattr(entry, "StringTable", ()):
                        value = table.entries.get(b"ProductVersion")
                        if value:
                            return value.decode("utf-8", "replace")
    except Exception:  # a version label must never stop the window
        pass
    return ""


def project_version() -> str:
    """The packaged executable's version, else the installed distribution or source tree version."""
    if getattr(sys, "frozen", False) and (packaged := _executable_version(sys.executable)):
        return packaged
    package = Path(__file__).resolve().parent
    for pyproject in (package / "data/project.toml", package.parent.parent / "pyproject.toml"):
        try:
            return tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
        except (OSError, KeyError, tomllib.TOMLDecodeError):
            continue
    try:
        return metadata.version("xemfg-helper")
    except metadata.PackageNotFoundError:
        return "unknown"
