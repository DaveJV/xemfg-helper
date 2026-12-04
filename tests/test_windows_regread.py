import sys
from types import SimpleNamespace

import pytest

from xemfg.core.windows import regread
from xemfg.core.windows.regread import (
    HKCU, HKLM, KEY_READ, KEY_WOW64_32KEY, KEY_WOW64_64KEY, REG_DWORD, REG_EXPAND_SZ, REG_SZ,
    VIEW_32, VIEW_64, VIEW_DEFAULT, MappingRegistry, RegValue, WinregReader,
)


def fake_winreg(values, denied=()):
    """Minimal winreg stand-in. It has no write functions, so any write attempt would fail loudly."""
    calls = []

    class Key:
        def __init__(self, path):
            self.path = path
            self.closed = False

    keys = []

    def OpenKey(root, subkey, reserved, access):
        calls.append((root, subkey, reserved, access))
        if (root, subkey) in denied:
            raise PermissionError(5, "Access is denied")
        if not any(k[0] == root and k[1] == subkey and k[2] == access & 0x300 for k in values):
            raise FileNotFoundError(2, "not found")
        k = Key((root, subkey, access & 0x300))
        keys.append(k)
        return k

    def QueryValueEx(key, name):
        try:
            return values[key.path + (name,)]
        except KeyError:
            raise FileNotFoundError(2, "no value") from None

    def CloseKey(key):
        key.closed = True

    mod = SimpleNamespace(
        HKEY_CURRENT_USER="HKCU-root", HKEY_LOCAL_MACHINE="HKLM-root",
        KEY_READ=KEY_READ, KEY_WOW64_32KEY=KEY_WOW64_32KEY, KEY_WOW64_64KEY=KEY_WOW64_64KEY,
        OpenKey=OpenKey, QueryValueEx=QueryValueEx, CloseKey=CloseKey,
        ExpandEnvironmentStrings=lambda s: s.replace("%X%", "expanded"),
    )
    return mod, calls, keys


def test_winreg_reader_reads_strings_and_ints_read_only():
    mod, calls, keys = fake_winreg({
        ("HKCU-root", r"Software\Valve\Steam", 0, "SteamPath"): ("c:/program files (x86)/steam", REG_SZ),
        ("HKCU-root", r"Software\Valve\Steam", 0, "Path"): ("%X%\\dir", REG_EXPAND_SZ),
        ("HKCU-root", r"Software\Valve\Steam", 0, "pid"): (1234, REG_DWORD),
        ("HKLM-root", r"SOFTWARE\Valve\Steam", KEY_WOW64_32KEY, "InstallPath"): ("C:\\Steam", REG_SZ),
    })
    r = WinregReader(mod)
    assert r.available
    assert r.read_str(HKCU, r"Software\Valve\Steam", "SteamPath") == "c:/program files (x86)/steam"
    assert r.read_str(HKCU, r"Software\Valve\Steam", "Path") == "expanded\\dir"
    assert r.read_int(HKCU, r"Software\Valve\Steam", "pid") == 1234
    assert r.read_str(HKCU, r"Software\Valve\Steam", "pid") is None  # wrong type
    assert r.read_int(HKCU, r"Software\Valve\Steam", "SteamPath") is None
    assert r.read_str(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath", view=VIEW_32) == "C:\\Steam"
    # the 32-bit-view value is not visible through the default view
    assert r.read_str(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath") is None
    write_bits = ~(KEY_READ | KEY_WOW64_32KEY | KEY_WOW64_64KEY)
    assert calls and all(c[3] & write_bits == 0 and c[3] & KEY_READ == KEY_READ for c in calls)
    assert all(k.closed for k in keys)


def test_winreg_reader_never_raises_for_missing_or_denied():
    mod, _, keys = fake_winreg(
        {("HKCU-root", r"Software\A", 0, "x"): ("1", REG_SZ)},
        denied={("HKLM-root", r"SOFTWARE\Secret")},
    )
    r = WinregReader(mod)
    assert r.read_str(HKCU, r"Software\Missing", "x") is None
    assert r.read_str(HKCU, r"Software\A", "missing") is None
    assert r.read_str(HKLM, r"SOFTWARE\Secret", "x") is None
    assert all(k.closed for k in keys)  # key closed even when the value lookup failed


def test_access_mask_per_view():
    r = WinregReader(SimpleNamespace(KEY_READ=KEY_READ))
    assert r.access_mask(VIEW_DEFAULT) == KEY_READ
    assert r.access_mask(VIEW_32) == KEY_READ | KEY_WOW64_32KEY
    assert r.access_mask(VIEW_64) == KEY_READ | KEY_WOW64_64KEY
    with pytest.raises(ValueError):
        r.access_mask("128")


def test_reader_without_winreg_returns_none(monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", None)  # import winreg -> ImportError, as on Linux
    r = WinregReader()
    assert not r.available
    assert r.read_str(HKCU, r"Software\Valve\Steam", "SteamPath") is None
    assert isinstance(regread.default_reader(), WinregReader)


def test_mapping_registry_case_insensitive_and_view_aware():
    reg = MappingRegistry({
        (HKCU, r"Software\Valve\Steam", "SteamPath"): "c:/steam",
        (HKLM, r"SOFTWARE\Valve\Steam", "InstallPath", VIEW_32): "C:\\Steam32",
        (HKCU, r"Software\X", "n"): 7,
        (HKCU, r"Software\X", "e"): RegValue("%NOPE_UNSET_VAR%", REG_EXPAND_SZ),
        (HKCU, r"Software\X", "empty"): "",
    })
    assert reg.read_str(HKCU, r"software\valve\STEAM", "steampath") == "c:/steam"
    assert reg.read_str(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath", view=VIEW_32) == "C:\\Steam32"
    assert reg.read_str(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath") is None
    assert reg.read_int(HKCU, r"Software\X", "n") == 7
    assert reg.read_str(HKCU, r"Software\X", "e") == "%NOPE_UNSET_VAR%"
    assert reg.read_str(HKCU, r"Software\X", "empty") is None


@pytest.mark.skipif(sys.platform != "win32", reason="real registry")
def test_real_registry_read():
    r = WinregReader()
    v = r.read_str(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName")
    assert isinstance(v, str) and v
    assert r.read_str(HKCU, r"Software\xemfg-test-does-not-exist", "x") is None
