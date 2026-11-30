"""The single PE FileVersion reader used by xemfg.

A version resource is read the same way for FSR4 DLLs, OptiScaler and the game's DLSS/Streamline
files, so `4.1.2.4555` always means the same thing and the answer does not depend on the caller.
"""
from __future__ import annotations

from pathlib import Path


def pe_file_version(path: Path) -> str | None:
    """FileVersion from the PE version resource, e.g. 4.1.2.4555; None if it has none or is not a PE."""
    try:
        import pefile

        pe = pefile.PE(str(path), fast_load=True)
        try:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
            info = getattr(pe, "VS_FIXEDFILEINFO", None)
        finally:
            pe.close()
        if not info:
            return None
        f = info[0]
        return f"{f.FileVersionMS >> 16}.{f.FileVersionMS & 0xFFFF}.{f.FileVersionLS >> 16}.{f.FileVersionLS & 0xFFFF}"
    except Exception:
        return None


def version_tuple(text: str | None) -> tuple[int, ...]:
    """'4.1.2.4555' -> (4, 1, 2, 4555); () when any part is not a number."""
    try:
        return tuple(int(x) for x in (text or "").split("."))
    except ValueError:
        return ()
