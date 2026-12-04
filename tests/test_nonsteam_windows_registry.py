from __future__ import annotations

from xemfg.core.windows.nonsteam_model import Limits
from xemfg.core.windows.nonsteam_registry import (
    HKLM,
    MemoryRegistry,
    read_uninstall_entries,
)


def test_memory_registry_matches_names_case_insensitively():
    reader = MemoryRegistry()
    reader.add("hklm", r"Software\Example\One", {"DisplayName": "Example", "InstallDir": r"C:\Game"})

    assert reader.value("HKLM", r"SOFTWARE\example\ONE", "displayname") == "Example"
    assert reader.subkeys("HKLM", r"software\example") == [("one", {"displayname": "Example", "installdir": r"C:\Game"})]


def test_uninstall_entries_read_all_three_locations_and_lowercase_values():
    reader = MemoryRegistry()
    reader.add(HKLM, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Machine64", {"DisplayName": "Machine64"})
    reader.add(HKLM, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Machine32",
               {"DisplayName": "Machine32"})
    reader.add("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Uninstall\User", {"DisplayName": "User"})

    entries = read_uninstall_entries(reader, Limits())
    by_name = {entry.name: entry for entry in entries}

    assert set(by_name) == {"machine64", "machine32", "user"}
    assert by_name["machine64"].get("displayname") == "Machine64"
    assert by_name["machine32"].hive == HKLM
    assert by_name["user"].hive == "HKCU"


def test_uninstall_entries_respect_the_registry_bound():
    reader = MemoryRegistry()
    for index in range(12):
        reader.add(HKLM, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\App{index}", {"DisplayName": str(index)})

    entries = read_uninstall_entries(reader, Limits(max_registry_entries=5))

    assert len(entries) == 5
