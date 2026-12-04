import hashlib
from pathlib import Path

import pytest

from xemfg.core.discovery.steam import SteamInstall
from xemfg.core.windows import steam_locate as sl
from xemfg.core.windows.regread import HKCU, HKLM, VIEW_32, MappingRegistry


def reg(hkcu=None, hklm32=None, hklm_default=None):
    values = {}
    if hkcu is not None:
        values[(HKCU, r"Software\Valve\Steam", "SteamPath")] = str(hkcu)
    if hklm32 is not None:
        values[(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath", VIEW_32)] = str(hklm32)
    if hklm_default is not None:
        values[(HKLM, r"SOFTWARE\Valve\Steam", "InstallPath")] = str(hklm_default)
    return MappingRegistry(values)


def make_root(path: Path) -> Path:
    (path / "steamapps").mkdir(parents=True)
    return path


def vdf_path(p: Path) -> str:
    return str(p).replace("\\", "\\\\")


def write_libraryfolders(root: Path, *libs: Path):
    body = "".join(f'\t"{i}"\n\t{{\n\t\t"path"\t\t"{vdf_path(p)}"\n\t}}\n' for i, p in enumerate(libs))
    (root / "steamapps/libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n{body}}}\n', encoding="utf-8")


def tree_digest(root: Path) -> dict:
    return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_candidate_order_hkcu_hklm32_programfiles(tmp_path):
    cands = sl.steam_root_candidates(
        reg(hkcu=tmp_path / "a", hklm32=tmp_path / "b", hklm_default=tmp_path / "wrong-view"),
        env={"ProgramFiles(x86)": str(tmp_path / "pf")},
    )
    assert [c.path for c in cands] == [tmp_path / "a", tmp_path / "b", tmp_path / "pf" / "Steam"]
    assert [c.origin for c in cands] == [sl.ORIGIN_HKCU, sl.ORIGIN_HKLM, sl.ORIGIN_PROGRAM_FILES]


def test_candidates_dedupe_case_and_separators_and_env_name_case():
    cands = sl.steam_root_candidates(
        reg(hkcu="c:/program files (x86)/steam", hklm32=r"C:\Program Files (x86)\Steam"),
        env={"PROGRAMFILES(X86)": r"C:\Program Files (x86)"},
    )
    assert len(cands) == 1 and cands[0].origin == sl.ORIGIN_HKCU


def test_candidates_skip_missing_values():
    assert sl.steam_root_candidates(reg(), env={}) == []


def test_locate_falls_through_to_first_root_with_steamapps(tmp_path):
    (tmp_path / "stale").mkdir()  # HKCU points at a folder without steamapps
    root = make_root(tmp_path / "Steam32")
    loc = sl.locate_steam(reg(hkcu=tmp_path / "stale", hklm32=root), env={})
    assert loc is not None
    assert loc.origin == sl.ORIGIN_HKLM
    assert loc.root == root.resolve()
    assert loc.libraries == [root.resolve()]
    assert isinstance(loc.install, SteamInstall)
    assert [c.origin for c in loc.candidates] == [sl.ORIGIN_HKCU, sl.ORIGIN_HKLM]


def test_locate_program_files_fallback_and_none(tmp_path):
    make_root(tmp_path / "pf" / "Steam")
    loc = sl.locate_steam(reg(), env={"ProgramFiles(x86)": str(tmp_path / "pf")})
    assert loc and loc.origin == sl.ORIGIN_PROGRAM_FILES
    assert sl.locate_steam(reg(), env={}) is None


def test_explicit_root_wins(tmp_path):
    a = make_root(tmp_path / "a")
    b = make_root(tmp_path / "b")
    loc = sl.locate_steam(reg(hkcu=a), env={}, extra=[b])
    assert loc.root == b.resolve() and loc.origin == sl.ORIGIN_EXPLICIT


def test_libraries_from_vdf_utf8_deduped(tmp_path):
    root = make_root(tmp_path / "Steam")
    lib2 = tmp_path / "Bibliothèque Jeux"
    lib2.mkdir()
    write_libraryfolders(root, root, lib2, lib2)
    loc = sl.locate_steam(reg(hkcu=root), env={})
    assert loc.libraries == [root.resolve(), lib2.resolve()]
    assert loc.warnings == ()


def test_malformed_libraryfolders_is_a_warning_not_a_crash(tmp_path):
    root = make_root(tmp_path / "Steam")
    (root / "steamapps/libraryfolders.vdf").write_text('"libraryfolders" { "0" { "path" "x" ', encoding="utf-8")
    loc = sl.locate_steam(reg(hkcu=root), env={})
    assert loc.libraries == [root.resolve()]
    assert loc.warnings and "could not parse" in loc.warnings[0]


def write_manifest(lib: Path, appid: str, flags: int | None, **extra):
    fields = {"appid": appid, "name": "Game", "installdir": "Game"}
    if flags is not None:
        fields["StateFlags"] = str(flags)
    fields.update({k: str(v) for k, v in extra.items()})
    body = "".join(f'\t"{k}"\t\t"{v}"\n' for k, v in fields.items())
    (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(f'"AppState"\n{{\n{body}}}\n', encoding="utf-8")


@pytest.fixture
def two_libs(tmp_path):
    root = make_root(tmp_path / "Steam")
    lib2 = make_root(tmp_path / "Lib2")
    return SteamInstall(root, [root, lib2])


def test_app_state_fully_installed_is_stable(two_libs):
    write_manifest(two_libs.libraries[1], "100", 4, BytesToDownload=10, BytesDownloaded=10)
    st = sl.read_app_state(two_libs, "100")
    assert st.known and st.fully_installed and st.files_stable
    assert st.manifest == two_libs.libraries[1] / "steamapps/appmanifest_100.acf"


@pytest.mark.parametrize("flags,extra,busy,pending", [
    (4 | 2, {}, False, True),  # update queued
    (4 | 512, {}, False, True),  # update paused
    (4 | 1024, {}, True, False),  # update started
    (4 | 1048576, {}, True, False),  # downloading
    (4 | 131072, {}, True, False),  # validating
    (4, {"BytesToDownload": 100, "BytesDownloaded": 40}, False, True),
    (4, {"BytesToStage": 100, "BytesStaged": 0}, False, True),
])
def test_app_state_not_stable_while_updating(two_libs, flags, extra, busy, pending):
    write_manifest(two_libs.root, "200", flags, **extra)
    st = sl.read_app_state(two_libs, "200")
    assert st.busy is busy and st.update_required is pending
    assert not st.files_stable


@pytest.mark.parametrize("flags", [4 | 32, 4 | 128, 1, 0])
def test_app_state_damaged_or_not_installed(two_libs, flags):
    write_manifest(two_libs.root, "300", flags)
    assert not sl.read_app_state(two_libs, "300").files_stable


def test_app_state_unknown_when_manifest_missing_or_bad(two_libs):
    st = sl.read_app_state(two_libs, "999")
    assert not st.known and not st.files_stable and "no appmanifest" in st.error
    (two_libs.root / "steamapps/appmanifest_998.acf").write_text('"AppState" { "StateFlags" ', encoding="utf-8")
    st = sl.read_app_state(two_libs, "998")
    assert not st.known and not st.files_stable and "unreadable" in st.error
    write_manifest(two_libs.root, "997", None)
    st = sl.read_app_state(two_libs, "997")
    assert not st.known and not st.files_stable


def test_app_state_rejects_non_numeric_appid(two_libs):
    with pytest.raises(ValueError):
        sl.read_app_state(two_libs, "..\\..\\x")


# --- fail closed on flags/counters this module does not understand --------------

UNKNOWN_STATE_BIT = 8192  # not an EAppState bit known to this module


def test_unknown_state_flags_fail_closed(two_libs):
    write_manifest(two_libs.root, "400", 4 | UNKNOWN_STATE_BIT)
    st = sl.read_app_state(two_libs, "400")
    assert st.state_flags == 4 | UNKNOWN_STATE_BIT  # raw value preserved for evidence
    assert not st.known and not st.flags_trusted
    assert st.unknown_flags == UNKNOWN_STATE_BIT and st.indeterminate
    assert st.update_required and not st.files_stable
    assert "unknown StateFlags" in st.error


def test_negative_state_flags_fail_closed(two_libs):
    write_manifest(two_libs.root, "401", -1)
    st = sl.read_app_state(two_libs, "401")
    assert not st.known and not st.flags_trusted and st.indeterminate
    assert not st.files_stable and "invalid StateFlags" in st.error


@pytest.mark.parametrize("extra", [
    {"BytesToDownload": -1, "BytesDownloaded": 0},
    {"BytesToDownload": 100, "BytesDownloaded": -2},
    {"BytesToDownload": "not-a-number", "BytesDownloaded": 0},
    {"BytesToStage": -5, "BytesStaged": 0},
    {"BytesToDownload": 10, "BytesDownloaded": 20},
    {"BytesToDownload": 10},  # half of a pair is unusable
    {"BytesToStage": 0},  # half of the other pair is unusable
])
def test_invalid_or_negative_counters_fail_closed(two_libs, extra):
    write_manifest(two_libs.root, "402", 4, **extra)
    st = sl.read_app_state(two_libs, "402")
    assert st.invalid_counters and st.indeterminate
    assert st.update_required and not st.files_stable
    assert "invalid or inconsistent counters" in st.error


def test_zero_counters_are_valid_and_stable(two_libs):
    write_manifest(two_libs.root, "403", 4,
                   BytesToDownload=0, BytesDownloaded=0, BytesToStage=0, BytesStaged=0)
    st = sl.read_app_state(two_libs, "403")
    assert st.invalid_counters == () and st.files_stable and not st.update_required


def test_directly_built_state_also_fails_closed_on_bad_values():
    assert sl.SteamAppState("1", state_flags=4).files_stable
    assert not sl.SteamAppState("1", state_flags=4 | UNKNOWN_STATE_BIT).files_stable
    assert not sl.SteamAppState("1", state_flags=-1).files_stable
    assert not sl.SteamAppState("1", state_flags=4, bytes_to_download=-1,
                                bytes_downloaded=0).files_stable
    assert not sl.SteamAppState("1", state_flags=4, bytes_to_download=10,
                                bytes_downloaded=11).files_stable


def test_locate_and_state_do_not_modify_steam(tmp_path):
    root = make_root(tmp_path / "Steam")
    lib2 = make_root(tmp_path / "Lib2")
    write_libraryfolders(root, root, lib2)
    write_manifest(lib2, "100", 4 | 1024)
    before = tree_digest(tmp_path)
    loc = sl.locate_steam(reg(hkcu=root), env={})
    sl.read_app_state(loc.install, "100")
    sl.read_app_state(loc.install, "555")
    assert tree_digest(tmp_path) == before
    assert sorted(p.name for p in tmp_path.rglob("*")) == sorted(
        ["Steam", "Lib2", "steamapps", "steamapps", "libraryfolders.vdf", "appmanifest_100.acf"])
