"""WriteGuard with a fake Win32 file API: no real files are written or even touched."""
from __future__ import annotations

import ntpath
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from xemfg.core.windows import write_guard as wg
from xemfg.core.windows.write_guard import (Block, LauncherState, PathRejected, WriteGuard, Win32FileApi,
                                            parse_local_path)

DIR = wg.FILE_ATTRIBUTE_DIRECTORY
ROOT = "C:\\Games\\Foo"
EXE = ROOT + "\\foo.exe"
NOT_RUNNING = SimpleNamespace(state="not_running", reason="none", unresolved=[])


class FakeApi:
    """A tiny file system keyed by case-folded path. Records every call it receives."""

    def __init__(self):
        self.entries: dict[str, int] = {}
        self.probe_errors: dict[str, int] = {}
        self.attr_errors: dict[str, int] = {}
        self.final: dict[str, str] = {}
        self.calls: list[tuple] = []
        for d in ("C:\\", "C:\\Games", ROOT):
            self.add(d, DIR)
        self.add(EXE, 0x80)

    @staticmethod
    def k(p: str) -> str:
        return ntpath.normcase(p).rstrip("\\") or "c:\\"

    def add(self, path: str, attrs: int) -> None:
        self.entries[self.k(path)] = attrs

    def attributes(self, path):
        self.calls.append(("attributes", path))
        if self.k(path) in self.attr_errors:
            return None, self.attr_errors[self.k(path)]
        a = self.entries.get(self.k(path))
        return (a, 0) if a is not None else (None, wg.ERROR_FILE_NOT_FOUND)

    def probe_open(self, path, access, *, directory):
        self.calls.append(("probe_open", path, access, directory))
        return self.probe_errors.get(self.k(path), 0)

    def link_count(self, path):
        self.calls.append(("link_count", path))
        return 1

    def final_path(self, path):
        self.calls.append(("final_path", path))
        return "\\\\?\\" + self.final.get(self.k(path), path), 0


def guard(api=None, **kw):
    api = api or FakeApi()
    kw.setdefault("protected", ["C:\\Windows", "C:\\Program Files\\WindowsApps"])
    return api, WriteGuard(api, **kw)


def run(g, targets, root=ROOT, ev=NOT_RUNNING, **kw):
    return g.preflight(root, targets, process_evidence=ev, **kw)


def reasons(rep):
    return sorted(b.reason for b in rep.blocks)


# --- happy paths ------------------------------------------------------------------------------

def test_existing_file_and_new_file_pass_with_non_destructive_probes():
    api, g = guard()
    rep = run(g, [EXE, ROOT + "\\dxgi.dll"])
    assert rep.ok and rep.blocks == [] and len(rep.checked) == 2
    probes = [c for c in api.calls if c[0] == "probe_open"]
    assert {c[0] for c in api.calls} <= {"attributes", "probe_open", "final_path", "link_count"}  # the whole API surface
    assert probes[0][2] == wg.FILE_PROBE_ACCESS and probes[0][3] is False  # existing file: write+delete access, no creation
    assert probes[1][1] == ROOT and probes[1][3] is True  # new file: only the folder is opened


def test_new_file_in_missing_subfolder_probes_nearest_existing_folder():
    api, g = guard()
    rep = run(g, [ROOT + "\\plugins\\a\\x.dll"])
    assert rep.ok
    probe = [c for c in api.calls if c[0] == "probe_open"][-1]
    assert probe[1] == ROOT and probe[2] & wg.FILE_ADD_SUBDIRECTORY


def test_forward_slashes_extended_prefix_and_case_are_accepted():
    _, g = guard()
    assert run(g, ["c:/games/FOO/Foo.exe"], root="\\\\?\\C:\\GAMES\\foo").ok


# --- process / launcher evidence -----------------------------------------------------------------

def test_uncertain_process_evidence_blocks_and_skips_file_probes():
    for ev in (None, SimpleNamespace(state="running", reason="2 processes", unresolved=[]),
               SimpleNamespace(state="unknown", reason="access denied", unresolved=[]),
               SimpleNamespace(state="not_running", reason="", unresolved=[object()]),
               SimpleNamespace(state="bogus"), "garbage", lambda: 1 / 0):
        api, g = guard()
        rep = run(g, [EXE], ev=ev)
        assert reasons(rep) == ["game-running"], ev
        assert api.calls == []  # nothing on disk is touched while the game state is uncertain


def test_enum_state_value_and_callable_evidence_are_understood():
    import enum

    class S(enum.Enum):
        NOT_RUNNING = "not_running"

    _, g = guard()
    assert run(g, [EXE], ev=SimpleNamespace(state=S.NOT_RUNNING)).ok
    assert run(g, [EXE], ev=lambda: SimpleNamespace(state="not_running")).ok


def test_launcher_state_must_be_definitely_stable_when_given():
    _, g = guard()
    for st in (LauncherState.STABLE, "stable", LauncherState.NOT_APPLICABLE):
        assert run(g, [EXE], launcher_state=st).ok
    for st in (LauncherState.UPDATING, LauncherState.UNKNOWN, "weird", None, 5):
        assert reasons(run(g, [EXE], launcher_state=st)) == ["launcher-updating"], st


# --- lexical rejection ---------------------------------------------------------------------------

def test_bad_paths_are_rejected_without_touching_the_disk():
    bad = {
        ROOT + "\\..\\Other\\x.dll": "invalid-path",
        ROOT + "\\sub\\..\\x.dll": "invalid-path",
        "foo.exe": "invalid-path", "\\Games\\Foo\\x.dll": "invalid-path", "C:Games\\x": "invalid-path",
        "\\\\server\\share\\Foo\\x.dll": "invalid-path", "\\\\?\\UNC\\server\\share\\x": "invalid-path",
        "\\\\.\\C:\\Games\\Foo\\x": "invalid-path",
        ROOT + "\\x.dll:evil": "invalid-path", ROOT + "\\NUL": "invalid-path", ROOT + "\\com1.txt": "invalid-path",
        ROOT + "\\x.dll.": "invalid-path", ROOT + "\\x ": "invalid-path", ROOT + "\\a?b": "invalid-path",
        "": "invalid-path", ROOT + "\\a\x00b": "invalid-path",
        "C:\\Games\\Foo2\\x.dll": "outside-root",  # prefix of the name is not containment
        "C:\\Games\\x.dll": "outside-root", "D:\\Games\\Foo\\x.dll": "outside-root",
    }
    for path, reason in bad.items():
        api, g = guard()
        rep = run(g, [path])
        assert reasons(rep) == [reason], (path, rep.blocks)
        assert api.calls == []


def test_non_path_targets_and_empty_target_list_block():
    _, g = guard()
    assert reasons(run(g, [None])) == ["invalid-path"]
    assert reasons(run(g, [])) == ["unverifiable"]


def test_bad_or_broad_roots_block_everything():
    _, g = guard()
    assert reasons(run(g, [EXE], root="C:\\")) == ["protected-location"]
    assert reasons(run(g, [EXE], root="relative\\dir")) == ["invalid-path"]
    assert reasons(run(g, ["C:\\Windows\\System32\\x.dll"], root="C:\\Windows\\System32")) == ["protected-location"]


def test_protected_locations_block_even_if_inside_the_root():
    api, g = guard()
    api.add("C:\\Games\\Foo\\WindowsApps", DIR)
    g2 = WriteGuard(api, protected=[ROOT + "\\WindowsApps", "C:\\Windows"])
    assert reasons(run(g2, [ROOT + "\\WindowsApps\\a.dll"])) == ["protected-location"]
    assert reasons(run(g, [EXE], root="C:\\Program Files\\WindowsApps\\Foo")) == ["protected-location"]


def test_default_protected_follows_environment_and_survives_bad_entries():
    env = {"SystemRoot": "D:\\WinNT", "SystemDrive": "D:", "ProgramFiles": "D:\\PF"}
    paths = wg.default_protected(env)
    assert "D:\\WinNT" in paths and "D:\\PF\\WindowsApps" in paths and "D:\\$Recycle.Bin" in paths
    g = WriteGuard(FakeApi(), protected=["not a path", "C:\\Windows"])
    assert [p.text() for p in g.protected] == ["C:\\Windows"]
    assert wg.default_protected({})  # literal fallbacks when the environment is empty


# --- reparse points ------------------------------------------------------------------------------

def test_reparse_point_on_target_ancestor_root_or_above_root_blocks():
    cases = {ROOT + "\\foo.exe": EXE, ROOT + "\\data\\x.dll": ROOT + "\\data", ROOT + "\\x.dll": ROOT,
             ROOT + "\\y.dll": "C:\\Games"}
    for target, link in cases.items():
        api, g = guard()
        api.add(ROOT + "\\data", DIR)
        api.add(link, DIR | wg.FILE_ATTRIBUTE_REPARSE_POINT)
        rep = run(g, [target])
        assert reasons(rep) == ["reparse-point"], (target, rep.blocks)


def test_ancestor_above_root_can_be_opted_out_but_inside_root_still_checked():
    api, g = guard(check_above_root=False)
    api.add("C:\\Games", DIR | wg.FILE_ATTRIBUTE_REPARSE_POINT)
    assert run(g, [EXE]).ok
    api.add(ROOT + "\\data", DIR | wg.FILE_ATTRIBUTE_REPARSE_POINT)
    assert reasons(run(g, [ROOT + "\\data\\x.dll"])) == ["reparse-point"]


def test_final_path_mismatch_blocks_even_without_a_reparse_attribute():
    api, g = guard()
    api.final[api.k(EXE)] = "D:\\Elsewhere\\foo.exe"
    assert reasons(run(g, [EXE])) == ["reparse-point"]
    api2, g2 = guard()
    api2.final[api2.k(ROOT)] = "\\\\server\\share\\Foo"
    assert reasons(run(g2, [ROOT + "\\new.dll"])) == ["reparse-point"]


def test_final_path_matching_only_by_case_or_prefix_is_fine():
    api, g = guard()
    api.final[api.k(EXE)] = "c:\\GAMES\\foo\\FOO.EXE"
    assert run(g, [EXE]).ok


# --- file state -----------------------------------------------------------------------------------

def test_readonly_and_system_files_block_and_attributes_are_not_touched():
    api, g = guard()
    api.add(EXE, wg.FILE_ATTRIBUTE_READONLY)
    assert reasons(run(g, [EXE])) == ["read-only"]
    api.add(EXE, wg.FILE_ATTRIBUTE_SYSTEM)
    assert reasons(run(g, [EXE])) == ["protected-location"]
    assert not [c for c in api.calls if c[0] == "probe_open"]


def test_probe_errors_map_to_reasons():
    cases = {wg.ERROR_SHARING_VIOLATION: "in-use", wg.ERROR_LOCK_VIOLATION: "in-use",
             wg.ERROR_ACCESS_DENIED: "no-write-access", wg.ERROR_WRITE_PROTECT: "read-only",
             1920: "no-write-access", -1: "no-write-access", wg.ERROR_FILE_NOT_FOUND: "no-write-access"}
    for err, reason in cases.items():
        api, g = guard()
        api.probe_errors[api.k(EXE)] = err
        assert reasons(run(g, [EXE])) == [reason], err
    api, g = guard()
    api.probe_errors[api.k(ROOT)] = wg.ERROR_ACCESS_DENIED  # cannot add files to the folder
    assert reasons(run(g, [ROOT + "\\new.dll"])) == ["no-write-access"]


def test_inaccessible_or_missing_pieces_fail_closed():
    api, g = guard()
    api.attr_errors[api.k(ROOT)] = wg.ERROR_ACCESS_DENIED
    assert reasons(run(g, [EXE])) == ["no-write-access"]
    api, g = guard()
    del api.entries[api.k(ROOT)], api.entries[api.k(EXE)]
    assert reasons(run(g, [EXE])) == ["no-write-access"]  # install folder is gone
    api, g = guard()
    api.add(ROOT + "\\data", 0x80)  # a file where a folder is needed
    assert reasons(run(g, [ROOT + "\\data\\x.dll"])) == ["invalid-path"]


def test_mixed_targets_report_each_failure_separately():
    api, g = guard()
    api.probe_errors[api.k(EXE)] = wg.ERROR_SHARING_VIOLATION
    rep = run(g, [EXE, ROOT + "\\ok.dll", "C:\\Other\\x.dll"])
    assert [(b.path.name, b.reason) for b in rep.blocks] == [("foo.exe", "in-use"), ("x.dll", "outside-root")]
    assert not rep.ok


def test_host_shape_adapter_refetches_evidence_and_survives_failures():
    api, g = guard()
    state = {"ev": NOT_RUNNING}
    fn = g.as_host_preflight(ROOT, lambda: state["ev"])
    assert fn([EXE]) == []
    state["ev"] = SimpleNamespace(state="running", reason="up")
    assert [b.reason for b in fn([EXE])] == ["game-running"]
    boom = g.as_host_preflight(ROOT, lambda: 1 / 0)
    assert [b.reason for b in boom([EXE])] == ["game-running"]
    bad_launcher = g.as_host_preflight(ROOT, lambda: NOT_RUNNING, lambda: 1 / 0)
    assert [b.reason for b in bad_launcher([EXE])] == ["launcher-updating"]


def test_extra_reasons_map_to_host_vocabulary():
    assert Block(Path("x"), "invalid-path", "").host_reason == "protected-location"
    assert Block(Path("x"), "outside-root", "").host_reason == "protected-location"
    assert Block(Path("x"), "unverifiable", "").host_reason == "no-write-access"
    assert Block(Path("x"), "in-use", "").host_reason == "in-use"


def test_parse_local_path_normalizes_without_resolving():
    p = parse_local_path("c:/Games//Foo/")
    assert p.drive == "c:" and p.parts == ("Games", "Foo")
    try:
        parse_local_path("C:\\a\\..")
    except PathRejected as e:
        assert e.reason == "invalid-path"
    else:
        raise AssertionError("expected rejection")


# --- Win32FileApi against a fake kernel32 -----------------------------------------------------------

class FakeK32:
    def __init__(self):
        self.closed: list[int] = []
        self.opened: list[tuple] = []
        self.attrs = 0x10
        self.fail_open = False
        self.final = "\\\\?\\C:\\Games\\Foo"
        for n in ("GetFileAttributesW", "CreateFileW", "GetFinalPathNameByHandleW", "CloseHandle"):
            # plain callables, like ctypes functions, accept .argtypes / .restype
            setattr(self, n, (lambda m: lambda *a: m(*a))(getattr(type(self), n).__get__(self)))

    def GetFileAttributesW(self, p):
        return 0xFFFFFFFF if p.endswith("missing") else self.attrs

    def CreateFileW(self, path, access, share, sec, disp, flags, tmpl):
        self.opened.append((path, access, share, disp, flags))
        return wg.INVALID_HANDLE_VALUE if self.fail_open else 42

    def GetFinalPathNameByHandleW(self, h, buf, size, flags):
        if len(self.final) >= size:
            return len(self.final) + 1
        buf.value = self.final
        return len(self.final)

    def CloseHandle(self, h):
        self.closed.append(h)
        return 1


def test_win32_api_binds_prefixes_paths_shares_fully_and_closes_handles():
    k = FakeK32()
    api = Win32FileApi(k, get_last_error=lambda: 32)
    assert api.attributes("C:\\x") == (0x10, 0)
    assert api.attributes("C:\\missing") == (None, 32)
    assert api.probe_open("C:\\Games\\f.dll", wg.FILE_PROBE_ACCESS, directory=False) == 0
    path, access, share, disp, flags = k.opened[-1]
    assert path == "\\\\?\\C:\\Games\\f.dll" and share == 7 and disp == wg.OPEN_EXISTING
    assert flags == wg.FILE_FLAG_OPEN_REPARSE_POINT and access == wg.FILE_PROBE_ACCESS
    assert access & 0x40000000 == 0 and access & 0x10000000 == 0  # never GENERIC_WRITE/ALL; no create disposition
    api.probe_open("C:\\Games", wg.FILE_WRITE_DATA, directory=True)
    assert k.opened[-1][4] & wg.FILE_FLAG_BACKUP_SEMANTICS
    assert k.closed == [42, 42]
    assert api.final_path("C:\\Games\\Foo") == ("\\\\?\\C:\\Games\\Foo", 0)
    k.final = "\\\\?\\C:\\" + "d" * 1500  # needs the retry with a larger buffer
    assert api.final_path("C:\\Games")[0] == k.final
    k.fail_open = True
    assert api.probe_open("C:\\x", 1, directory=False) == 32
    assert api.final_path("C:\\x") == (None, 32)
    assert k.CreateFileW.restype is not None  # signatures were bound


def test_win32_api_without_windows_fails_closed():
    if hasattr(__import__("ctypes"), "WinDLL"):
        return
    api = Win32FileApi()
    assert api.attributes("C:\\x")[0] is None
    assert api.probe_open("C:\\x", 1, directory=False) != 0
    assert api.final_path("C:\\x")[0] is None
    assert reasons(WriteGuard(api, protected=[]).preflight(ROOT, [EXE], process_evidence=NOT_RUNNING)) == ["no-write-access"]


def test_real_windows_files_pass_probe_without_modification(tmp_path):
    if sys.platform != "win32":
        return
    root = Path(os.path.realpath(tmp_path)) / "game"
    root.mkdir()
    f = root / "a.dll"
    f.write_bytes(b"data")
    before = (f.read_bytes(), f.stat().st_mtime_ns, sorted(os.listdir(root)))
    g = WriteGuard(protected=[])
    rep = g.preflight(root, [f, root / "new.dll"], process_evidence=NOT_RUNNING)
    assert rep.ok, rep.blocks
    held = open(f, "rb")  # Python opens without delete sharing: our probe must see "in use"
    try:
        assert [b.reason for b in g.preflight(root, [f], process_evidence=NOT_RUNNING).blocks] == ["in-use"]
    finally:
        held.close()
    f.chmod(0o444)
    try:
        assert [b.reason for b in g.preflight(root, [f], process_evidence=NOT_RUNNING).blocks] == ["read-only"]
    finally:
        f.chmod(0o666)
    assert (f.read_bytes(), f.stat().st_mtime_ns, sorted(os.listdir(root))) == before


def test_hardlink_count_missing_or_uncertain_fails_closed():
    for count in (None, 0, -1, True, "1", 2):
        api, g = guard()
        api.link_count = lambda path: count
        rep = run(g, [EXE])
        assert not rep.ok
        assert not any(c[0] == "probe_open" for c in api.calls)
    api, g = guard()
    api.link_count = None
    assert reasons(run(g, [EXE])) == ["unverifiable"]


def test_real_windows_hardlink_target_is_rejected_without_modification(tmp_path):
    if sys.platform != "win32":
        return
    root = Path(os.path.realpath(tmp_path)) / "game"
    root.mkdir()
    outside = root.parent / "outside.dll"
    outside.write_bytes(b"outside sentinel")
    target = root / "dxgi.dll"
    os.link(outside, target)
    assert target.stat().st_nlink == 2
    before = (outside.read_bytes(), outside.stat().st_mtime_ns)
    g = WriteGuard(protected=[])
    rep = g.preflight(root, [target], process_evidence=NOT_RUNNING)
    assert reasons(rep) == ["protected-location"]
    assert "hard links" in rep.blocks[0].detail
    assert (outside.read_bytes(), outside.stat().st_mtime_ns) == before
    assert target.read_bytes() == before[0]
    target.unlink()
    assert g.preflight(root, [outside], process_evidence=NOT_RUNNING).blocks
    single = root / "single.dll"
    single.write_bytes(b"single")
    assert g.preflight(root, [single], process_evidence=NOT_RUNNING).ok


def test_native_link_count_unavailable_fails_closed(monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("stat denied")
    monkeypatch.setattr(wg.os, "stat", denied)
    assert Win32FileApi().link_count(EXE) is None


def test_link_count_adapter_exception_fails_closed():
    api, g = guard()
    def failed(path):
        raise OSError("link count unavailable")
    api.link_count = failed
    assert reasons(run(g, [EXE])) == ["unverifiable"]
