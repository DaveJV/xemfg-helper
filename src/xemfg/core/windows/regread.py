"""Read-only Windows registry access behind a small injectable interface.

`WinregReader` wraps the stdlib ``winreg`` module (or a stand-in with the same
names) and only ever opens keys with ``KEY_READ`` plus an optional WOW64 view
flag. It never creates, writes or deletes anything. `MappingRegistry` is a
dict-backed reader for tests and for hosts without a registry.

Reads never raise: a missing key, a missing value, access denied or a host
without ``winreg`` all come back as ``None``.
"""
from __future__ import annotations

import ntpath
from dataclasses import dataclass
from typing import Any, Mapping

HKCU = "HKCU"
HKLM = "HKLM"

# Registry views. DEFAULT is whatever the running process sees; on 64-bit
# Windows VIEW_32 maps HKLM\SOFTWARE to HKLM\SOFTWARE\WOW6432Node.
VIEW_DEFAULT = "default"
VIEW_32 = "32"
VIEW_64 = "64"

# Win32 constants, used when the wrapped module does not define them.
KEY_READ = 0x20019
KEY_WOW64_64KEY = 0x0100
KEY_WOW64_32KEY = 0x0200
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_DWORD = 4
REG_QWORD = 11

_HIVE_ATTRS = {HKCU: "HKEY_CURRENT_USER", HKLM: "HKEY_LOCAL_MACHINE"}


@dataclass(frozen=True)
class RegValue:
    data: Any
    type: int  # REG_* constant


class RegistryReader:
    """Interface: implement `read_value`; `read_str` / `read_int` build on it."""

    def read_value(self, hive: str, subkey: str, name: str, *, view: str = VIEW_DEFAULT) -> RegValue | None:
        raise NotImplementedError

    def read_str(self, hive: str, subkey: str, name: str, *, view: str = VIEW_DEFAULT) -> str | None:
        """REG_SZ / REG_EXPAND_SZ value (expanded), or None. Empty strings count as None."""
        v = self.read_value(hive, subkey, name, view=view)
        if v is None or not isinstance(v.data, str):
            return None
        if v.type == REG_EXPAND_SZ:
            return self._expand(v.data) or None
        if v.type == REG_SZ:
            return v.data or None
        return None

    def read_int(self, hive: str, subkey: str, name: str, *, view: str = VIEW_DEFAULT) -> int | None:
        """REG_DWORD / REG_QWORD value, or None."""
        v = self.read_value(hive, subkey, name, view=view)
        if v is None or v.type not in (REG_DWORD, REG_QWORD) or not isinstance(v.data, int):
            return None
        return v.data

    def _expand(self, s: str) -> str:
        return ntpath.expandvars(s)


class WinregReader(RegistryReader):
    """Read-only reader over ``winreg`` (or an injected module with the same API).

    On a host without ``winreg`` every read returns None.
    """

    def __init__(self, module: Any = None):
        if module is None:
            try:
                import winreg as module  # type: ignore[no-redef]
            except ImportError:
                module = None
        self._wr = module

    @property
    def available(self) -> bool:
        return self._wr is not None

    def _const(self, name: str, default: int) -> int:
        return getattr(self._wr, name, default)

    def access_mask(self, view: str) -> int:
        """KEY_READ plus the view flag; never any write right."""
        mask = self._const("KEY_READ", KEY_READ)
        if view == VIEW_32:
            mask |= self._const("KEY_WOW64_32KEY", KEY_WOW64_32KEY)
        elif view == VIEW_64:
            mask |= self._const("KEY_WOW64_64KEY", KEY_WOW64_64KEY)
        elif view != VIEW_DEFAULT:
            raise ValueError(f"unknown registry view {view!r}")
        return mask

    def read_value(self, hive: str, subkey: str, name: str, *, view: str = VIEW_DEFAULT) -> RegValue | None:
        if self._wr is None:
            return None
        root = getattr(self._wr, _HIVE_ATTRS.get(hive, ""), None)
        if root is None:
            raise ValueError(f"unsupported hive {hive!r}")
        mask = self.access_mask(view)
        try:
            key = self._wr.OpenKey(root, subkey, 0, mask)
        except OSError:  # FileNotFoundError, PermissionError, ...
            return None
        try:
            data, typ = self._wr.QueryValueEx(key, name)
        except OSError:
            return None
        finally:
            try:
                self._wr.CloseKey(key)
            except OSError:
                pass
        return RegValue(data, typ)

    def _expand(self, s: str) -> str:
        expand = getattr(self._wr, "ExpandEnvironmentStrings", None)
        if expand is not None:
            try:
                return expand(s)
            except OSError:
                pass
        return ntpath.expandvars(s)


class MappingRegistry(RegistryReader):
    """Dict-backed reader. Keys and value names match case-insensitively, as in the registry.

    ``values`` maps ``(hive, subkey, name)`` or ``(hive, subkey, name, view)`` to
    either a `RegValue` or a plain str (REG_SZ) / int (REG_DWORD).
    """

    def __init__(self, values: Mapping[tuple, Any] | None = None):
        self._values: dict[tuple, RegValue] = {}
        for k, v in (values or {}).items():
            hive, subkey, name, *rest = k
            self.set(hive, subkey, name, v, view=rest[0] if rest else VIEW_DEFAULT)

    @staticmethod
    def _key(hive: str, subkey: str, name: str, view: str) -> tuple:
        return hive, subkey.strip("\\").lower(), name.lower(), view

    def set(self, hive: str, subkey: str, name: str, value: Any, *, view: str = VIEW_DEFAULT) -> None:
        if not isinstance(value, RegValue):
            value = RegValue(value, REG_DWORD if isinstance(value, int) else REG_SZ)
        self._values[self._key(hive, subkey, name, view)] = value

    def read_value(self, hive: str, subkey: str, name: str, *, view: str = VIEW_DEFAULT) -> RegValue | None:
        return self._values.get(self._key(hive, subkey, name, view))


def default_reader() -> RegistryReader:
    return WinregReader()
