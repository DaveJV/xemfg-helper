"""Best-effort Steam artwork lookup. Local metadata only; no downloads or writes."""
from __future__ import annotations

import os
from itertools import islice
from pathlib import Path
from typing import Literal

# Bounds apply even when a cache directory contains unrelated or hostile entries.
MAX_ENTRIES = 128
MAX_BYTES = 32 * 1024 * 1024
_NAMES = {"capsule": "library_600x900", "header": "header", "hero": "library_hero"}
_EXTENSIONS = (".jpg", ".png", ".jpeg", ".webp")


def steam_art(steam_root: Path, appid: str,
              kind: Literal["capsule", "header", "hero"]) -> Path | None:
    """Find flat or appid/hash cached art; None on invalid input or missing art.

    Probes fixed filenames, then at most 128 direct hash directories. Does not
    recurse, follow artwork outside the cache, read image bytes, or decode them.
    Returned paths are resolved; callers must handle files disappearing later.
    """
    if not isinstance(appid, str) or not appid or len(appid) > 20 or not all('0' <= c <= '9' for c in appid):
        return None
    if kind not in _NAMES:
        return None
    try:
        cache = (Path(steam_root) / "appcache" / "librarycache").resolve()
        def probe(directory: Path, stem: str) -> Path | None:
            for ext in _EXTENSIONS:
                candidate = (directory / (stem + ext)).resolve()
                if not candidate.is_relative_to(cache):
                    continue
                if candidate.is_file() and 0 < candidate.stat().st_size <= MAX_BYTES:
                    return candidate
            return None

        name = _NAMES[kind]
        found = probe(cache, f"{appid}_{name}")
        if found:
            return found
        folder = (cache / appid).resolve()
        if not folder.is_relative_to(cache):
            return None
        found = probe(folder, name)
        if found:
            return found
        with os.scandir(folder) as entries:
            children = sorted((Path(e.path) for e in islice(entries, MAX_ENTRIES)
                               if e.is_dir(follow_symlinks=False)), key=lambda p: p.name)
        for child in children:
            found = probe(child, name)
            if found:
                return found
    except (OSError, ValueError, RuntimeError):
        return None
    return None
