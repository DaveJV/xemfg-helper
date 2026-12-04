"""Read-only registry access for Windows launcher install records.

Only ``KEY_READ`` is used.  The concrete Windows implementation imports
``winreg`` lazily so the rest of the core can be imported on other systems, and
``MemoryRegistry`` provides the same contract for fixture-driven tests.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from .nonsteam_model import Limits

HKLM = "HKLM"
HKCU = "HKCU"

UNINSTALL_KEYS = (
    (HKLM, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (HKLM, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
)

# A result limit alone does not bound work when children cannot be opened: the
# enumeration would keep trying forever.  Attempts are capped independently of
# successful results, and per-key values are capped before they are collected.
_ATTEMPTS_PER_RESULT = 4
_MAX_VALUE_ATTEMPTS = 512
_ERROR_NO_MORE_ITEMS = 259


class RegistrySubkeys(list):
    """List of subkeys that also reports whether enumeration was incomplete."""

    def __init__(self, iterable=(), *, truncated: bool = False) -> None:
        super().__init__(iterable)
        self.truncated = truncated


class RegistryUnavailable(RuntimeError):
    """The platform has no Windows registry (or it could not be opened)."""


class RegistryReader(Protocol):
    def subkeys(self, hive: str, path: str, *, limit: int = 5_000) -> list[tuple[str, Mapping[str, object]]]:
        """Immediate subkeys of ``hive\\path`` with lower-cased value names.

        Implementations may return a :class:`RegistrySubkeys` list carrying a
        ``truncated`` flag; callers must treat a plain list as complete.
        """

    def value(self, hive: str, path: str, name: str) -> object | None:
        """A single value, or ``None`` when the key or value is absent."""


class Win32Registry:
    """Real registry reader using only ``KEY_READ`` (no writes, no elevation)."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise RegistryUnavailable("the Windows registry is only available on Windows")

    @staticmethod
    def _hive(hive: str):
        import winreg

        if hive == HKLM:
            return winreg.HKEY_LOCAL_MACHINE
        if hive == HKCU:
            return winreg.HKEY_CURRENT_USER
        raise ValueError(f"unknown registry hive: {hive}")

    def _open(self, hive: str, path: str):
        import winreg

        views = (getattr(winreg, "KEY_WOW64_64KEY", 0), 0)
        for view in dict.fromkeys(views):
            try:
                return winreg.OpenKey(self._hive(hive), path, 0, winreg.KEY_READ | view)
            except OSError:
                continue
        return None

    def subkeys(self, hive: str, path: str, *, limit: int = 5_000) -> RegistrySubkeys:
        import winreg

        key = self._open(hive, path)
        if key is None:
            return RegistrySubkeys()
        out = RegistrySubkeys()
        attempts = 0
        attempt_limit = max(1, limit * _ATTEMPTS_PER_RESULT)
        with key:
            index = 0
            while attempts < attempt_limit:
                try:
                    name = winreg.EnumKey(key, index)
                except OSError as exc:
                    index += 1
                    attempts += 1
                    if getattr(exc, "winerror", None) != _ERROR_NO_MORE_ITEMS:
                        out.truncated = True
                    break
                index += 1
                attempts += 1
                if len(out) >= limit:
                    # A further child exists, so the result set is incomplete.
                    out.truncated = True
                    break
                parent_path = path.rstrip("\\")
                sub = self._open(hive, parent_path + "\\" + name)
                if sub is None:
                    # An unreadable child leaves the evidence incomplete.
                    out.truncated = True
                    continue
                try:
                    with sub:
                        values: dict[str, object] = {}
                        value_index = 0
                        while value_index < _MAX_VALUE_ATTEMPTS:
                            try:
                                value_name, value, _ = winreg.EnumValue(sub, value_index)
                            except OSError as exc:
                                if getattr(exc, "winerror", None) != _ERROR_NO_MORE_ITEMS:
                                    out.truncated = True
                                break
                            values[str(value_name).lower()] = value
                            value_index += 1
                        else:
                            # The loop stopped at the cap rather than at the end.
                            out.truncated = True
                        out.append((name, values))
                except OSError:
                    out.truncated = True
                    continue
            if attempts >= attempt_limit and len(out) < limit:
                out.truncated = True
        return out

    def value(self, hive: str, path: str, name: str) -> object | None:
        import winreg

        key = self._open(hive, path)
        if key is None:
            return None
        with key:
            try:
                return winreg.QueryValueEx(key, name)[0]
            except OSError:
                return None


def _normalise(path: str) -> str:
    return str(path).strip().strip("\\").casefold()


@dataclass
class MemoryRegistry:
    """In-memory ``RegistryReader`` for tests and contract checks.

    Keys and value names are matched case-insensitively, like the real registry.
    Nested keys are supported; ``subkeys`` returns only immediate children.
    """

    keys: dict[tuple[str, str], dict[str, object]] = field(default_factory=dict)

    def add(self, hive: str, path: str, values: Mapping[str, object] | None = None) -> None:
        key = (hive.upper(), _normalise(path))
        self.keys.setdefault(key, {}).update({str(name).lower(): value for name, value in (values or {}).items()})

    def subkeys(self, hive: str, path: str, *, limit: int = 5_000) -> RegistrySubkeys:
        prefix = _normalise(path) + "\\"
        out = RegistrySubkeys()
        attempts = 0
        attempt_limit = max(1, limit * _ATTEMPTS_PER_RESULT)
        for (key_hive, key_path), values in sorted(self.keys.items()):
            if key_hive != hive.upper() or not key_path.startswith(prefix):
                continue
            attempts += 1
            if attempts > attempt_limit:
                out.truncated = True
                break
            remainder = key_path[len(prefix):]
            if not remainder or "\\" in remainder:
                continue
            if len(out) >= limit:
                out.truncated = True
                break
            items = list(values.items())
            if len(items) > _MAX_VALUE_ATTEMPTS:
                out.truncated = True
            out.append((remainder, dict(items[:_MAX_VALUE_ATTEMPTS])))
        return out

    def value(self, hive: str, path: str, name: str) -> object | None:
        return self.keys.get((hive.upper(), _normalise(path)), {}).get(str(name).lower())


@dataclass(frozen=True)
class RegistryEntry:
    hive: str
    path: str
    name: str
    values: Mapping[str, object]

    def get(self, name: str, default: object = None) -> object:
        return self.values.get(str(name).lower(), default)


def _report(truncations: list[str] | None, message: str) -> None:
    if truncations is not None and message not in truncations:
        truncations.append(message)


def read_uninstall_entries(
    reader: RegistryReader,
    limits: Limits | None = None,
    *,
    truncations: list[str] | None = None,
) -> list[RegistryEntry]:
    """Every Apps & features entry from both registry views and HKCU, de-duplicated.

    ``truncations`` (when supplied) receives human-readable notes for every
    enumeration that hit a result, attempt or per-key value bound.  A plain
    reader that returns a normal list is treated as complete.
    """
    limits = limits or Limits()
    out: list[RegistryEntry] = []
    seen: set[tuple[str, str, str]] = set()
    for hive, path in UNINSTALL_KEYS:
        subkeys = reader.subkeys(hive, path, limit=limits.max_registry_entries)
        if getattr(subkeys, "truncated", False):
            _report(
                truncations,
                f"{hive}\\{path}: registry enumeration truncated at the configured bound",
            )
        for name, values in subkeys:
            identity = (hive, _normalise(path), _normalise(name))
            if identity in seen:
                continue
            if len(out) >= limits.max_registry_entries:
                _report(
                    truncations,
                    f"{hive}\\{path}: registry result bound {limits.max_registry_entries} reached",
                )
                return out
            seen.add(identity)
            out.append(RegistryEntry(hive, path, name, values))
    return out
