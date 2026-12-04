import ctypes
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from xemfg.core.windows import processes as P
from xemfg.core.windows.processes import (
    PathStatus, ProcessInfo, ProcessSnapshot, RunState, Win32ProcessSource,
)


# --- fake kernel32 ------------------------------------------------------------

class FakeKernel32:
    """Plain-function attributes (so bind_kernel32 can set argtypes/restype on them)."""

    def __init__(self, procs, *, denied=(), gone=(), errors=(), snapshot_fails=False, next_fails_after=None):
        self.err = 0
        self.open = set()
        self.closed = []
        self.open_access = []
        self.query_sizes = []
        it = {"i": 0}
        paths = {pid: path for pid, _, path in procs}

        def CreateToolhelp32Snapshot(flags, pid):
            assert flags == P.TH32CS_SNAPPROCESS and pid == 0
            if snapshot_fails:
                self.err = 5
                return P.INVALID_HANDLE_VALUE
            self.open.add("snap")
            return "snap"

        def fill(ptr):
            if next_fails_after is not None and it["i"] >= next_fails_after:
                self.err = 31
                return 0
            if it["i"] >= len(procs):
                self.err = P.ERROR_NO_MORE_FILES
                return 0
            pid, name, _ = procs[it["i"]]
            it["i"] += 1
            e = ptr.contents
            assert e.dwSize == ctypes.sizeof(P.PROCESSENTRY32W)
            e.th32ProcessID, e.th32ParentProcessID, e.szExeFile = pid, 1, name
            return 1

        def Process32FirstW(h, ptr):
            assert h == "snap"
            it["i"] = 0
            return fill(ptr)

        def Process32NextW(h, ptr):
            assert h == "snap"
            return fill(ptr)

        def OpenProcess(access, inherit, pid):
            self.open_access.append(access)
            if pid in denied or paths.get(pid) is None:  # e.g. System (pid 4)
                self.err = P.ERROR_ACCESS_DENIED
                return None
            if pid in gone:
                self.err = P.ERROR_INVALID_PARAMETER
                return None
            h = f"proc{pid}"
            self.open.add(h)
            return h

        def QueryFullProcessImageNameW(h, flags, buf, psize):
            assert flags == 0
            pid = int(h[4:])
            if pid in errors:
                self.err = 31
                return 0
            path = paths[pid]
            self.query_sizes.append(psize.contents.value)
            if len(path) + 1 > psize.contents.value:
                self.err = P.ERROR_INSUFFICIENT_BUFFER
                return 0
            buf.value = path
            psize.contents.value = len(path)
            return 1

        def CloseHandle(h):
            self.closed.append(h)
            self.open.discard(h)
            return 1

        for fn in (CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, OpenProcess,
                   QueryFullProcessImageNameW, CloseHandle):
            setattr(self, fn.__name__, fn)

    def source(self):
        return Win32ProcessSource(self, get_last_error=lambda: self.err)


GAME = r"C:\Games\Foo"
PROCS = [
    (0, "[System Process]", None),
    (4, "System", None),
    (100, "svchost.exe", r"C:\Windows\System32\svchost.exe"),
    (200, "Foo.exe", r"C:\Games\Foo\Bin\Foo.exe"),
    (300, "steam.exe", r"C:\Program Files (x86)\Steam\steam.exe"),
]


def test_bind_kernel32_signatures():
    names = ("CreateToolhelp32Snapshot", "Process32FirstW", "Process32NextW", "OpenProcess",
             "QueryFullProcessImageNameW", "CloseHandle")
    k = SimpleNamespace(**{n: (lambda *a: 0) for n in names})  # a distinct function object per name
    P.bind_kernel32(k)
    pe = ctypes.POINTER(P.PROCESSENTRY32W)
    assert k.CreateToolhelp32Snapshot.argtypes == [P.DWORD, P.DWORD]
    assert k.CreateToolhelp32Snapshot.restype is P.HANDLE
    assert k.Process32FirstW.argtypes == [P.HANDLE, pe] and k.Process32FirstW.restype is P.BOOL
    assert k.Process32NextW.argtypes == [P.HANDLE, pe] and k.Process32NextW.restype is P.BOOL
    assert k.OpenProcess.argtypes == [P.DWORD, P.BOOL, P.DWORD] and k.OpenProcess.restype is P.HANDLE
    assert k.QueryFullProcessImageNameW.argtypes == [P.HANDLE, P.DWORD, ctypes.c_wchar_p, ctypes.POINTER(P.DWORD)]
    assert k.QueryFullProcessImageNameW.restype is P.BOOL
    assert k.CloseHandle.argtypes == [P.HANDLE] and k.CloseHandle.restype is P.BOOL
    assert ctypes.sizeof(P.DWORD) == 4 and ctypes.sizeof(P.HANDLE) == ctypes.sizeof(ctypes.c_void_p)


def test_snapshot_with_fake_kernel32():
    k = FakeKernel32(PROCS + [(400, "Anti.exe", "x"), (500, "Exited.exe", "x"), (600, "Odd.exe", "x")],
                     denied={400}, gone={500}, errors={600})
    snap = k.source().snapshot()
    assert snap.complete and snap.error == ""
    by = {p.pid: p for p in snap.processes}
    assert len(by) == 8
    assert by[200].image_path == r"C:\Games\Foo\Bin\Foo.exe" and by[200].resolved
    assert by[200].name == "Foo.exe" and by[200].parent_pid == 1
    assert by[0].status == PathStatus.ERROR and not by[0].resolved
    assert by[400].status == PathStatus.ACCESS_DENIED and by[400].error_code == 5
    assert by[500].status == PathStatus.GONE
    assert by[600].status == PathStatus.ERROR and by[600].error_code == 31
    assert set(k.open_access) == {P.PROCESS_QUERY_LIMITED_INFORMATION}
    assert k.open == set()  # every handle (snapshot + processes) closed


def test_long_image_path_retries_with_bigger_buffer():
    long_path = "C:\\" + "\\".join(["d" * 200] * 8) + "\\game.exe"
    k = FakeKernel32([(10, "game.exe", long_path)])
    snap = k.source().snapshot()
    assert snap.processes[0].image_path == long_path
    assert k.query_sizes[0] == 1024 and k.query_sizes[-1] > len(long_path)


def test_snapshot_failure_is_incomplete():
    k = FakeKernel32(PROCS, snapshot_fails=True)
    snap = k.source().snapshot()
    assert not snap.complete and "CreateToolhelp32Snapshot" in snap.error
    ev = P.assess_running(snap, [GAME])
    assert ev.state == RunState.UNKNOWN and not ev.safe_to_modify


def test_enumeration_cut_short_is_incomplete():
    k = FakeKernel32(PROCS, next_fails_after=2)
    snap = k.source().snapshot()
    assert not snap.complete and "Process32NextW" in snap.error
    assert P.assess_running(snap, [GAME], suspect_names=[]).state == RunState.UNKNOWN
    assert k.open == set()


def test_no_windll_means_unknown(monkeypatch):
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)  # as on Linux
    snap = Win32ProcessSource().snapshot()
    assert not snap.complete and snap.processes == []
    assert P.assess_running(snap, [GAME]).state == RunState.UNKNOWN


# --- path containment -----------------------------------------------------------

@pytest.mark.parametrize("child,root,inside", [
    (r"C:\Games\Foo\Foo.exe", r"C:\Games\Foo", True),
    (r"c:\games\foo\bin\FOO.EXE", r"C:\Games\Foo", True),
    (r"C:\Games\Foo", r"C:\Games\Foo\\", True),
    ("C:/Games/Foo/x.exe", r"C:\Games\Foo", True),
    (r"\\?\C:\Games\Foo\x.exe", r"C:\Games\Foo", True),
    (r"\\?\UNC\nas\share\Foo\x.exe", r"\\nas\share\Foo", True),
    (r"C:\Games\Foo\..\Bar\x.exe", r"C:\Games\Foo", False),
    (r"C:\Games\FooBar\x.exe", r"C:\Games\Foo", False),
    (r"C:\Games\Foo.exe", r"C:\Games\Foo", False),
    (r"D:\Games\Foo\x.exe", r"C:\Games\Foo", False),
    (r"C:\anything.exe", "C:\\", True),
])
def test_path_within(child, root, inside):
    assert P.path_within(child, root) is inside


# --- evidence -------------------------------------------------------------------

def info(pid, name, path=None, status=PathStatus.OK):
    return ProcessInfo(pid, name, 0, path, status)


def snap(*procs, complete=True):
    return ProcessSnapshot(list(procs), complete)


OK_SVCHOST = info(100, "svchost.exe", r"C:\Windows\System32\svchost.exe")
DENIED_SVCHOST = info(101, "svchost.exe", None, PathStatus.ACCESS_DENIED)
PSEUDO = [info(0, "[System Process]", None, PathStatus.ERROR), info(4, "System", None, PathStatus.ACCESS_DENIED),
          info(88, "Registry", None, PathStatus.ACCESS_DENIED)]


def test_running_by_path_case_insensitive():
    ev = P.assess_running(snap(OK_SVCHOST, info(200, "foo.exe", r"c:\GAMES\foo\foo.exe")), [GAME])
    assert ev.state == RunState.RUNNING and [p.pid for p in ev.matches] == [200]
    assert not ev.safe_to_modify


def test_sibling_folder_is_not_a_match():
    ev = P.assess_running(snap(info(200, "foo.exe", r"C:\Games\FooBar\foo.exe")), [GAME], suspect_names=[])
    assert ev.state == RunState.NOT_RUNNING and ev.safe_to_modify


def test_match_beats_incomplete_snapshot():
    ev = P.assess_running(snap(info(200, "foo.exe", r"C:\Games\Foo\foo.exe"), complete=False), [GAME])
    assert ev.state == RunState.RUNNING


def test_access_denied_with_matching_name_is_unknown_not_absent():
    denied_game = info(200, "FOO.exe", None, PathStatus.ACCESS_DENIED)
    ev = P.assess_running(snap(OK_SVCHOST, denied_game), [GAME], suspect_names=["foo.exe"])
    assert ev.state == RunState.UNKNOWN and ev.unresolved == [denied_game] and not ev.safe_to_modify
    # other failures count too
    err_game = info(201, "foo.exe", None, PathStatus.ERROR)
    assert P.assess_running(snap(err_game), [GAME], suspect_names=["foo.exe"]).state == RunState.UNKNOWN


def test_access_denied_unrelated_name_with_suspects_is_not_running():
    ev = P.assess_running(snap(OK_SVCHOST, DENIED_SVCHOST, *PSEUDO), [GAME], suspect_names=["foo.exe"])
    assert ev.state == RunState.NOT_RUNNING


def test_strict_mode_any_unreadable_process_is_unknown():
    assert P.assess_running(snap(OK_SVCHOST, DENIED_SVCHOST), [GAME]).state == RunState.UNKNOWN
    # kernel pseudo processes alone do not block
    assert P.assess_running(snap(OK_SVCHOST, *PSEUDO), [GAME]).state == RunState.NOT_RUNNING


def test_exited_process_is_ignored():
    gone = info(200, "foo.exe", None, PathStatus.GONE)
    assert P.assess_running(snap(gone), [GAME], suspect_names=["foo.exe"]).state == RunState.NOT_RUNNING


def test_any_of_several_roots_matches():
    p = info(200, "foo.exe", r"E:\Real\Foo\foo.exe")
    assert P.assess_running(snap(p), [GAME, r"E:\Real\Foo"]).state == RunState.RUNNING


def test_assess_needs_roots():
    with pytest.raises(ValueError):
        P.assess_running(snap(), [])


def test_steam_client_running():
    root = r"C:\Program Files (x86)\Steam"
    running = info(300, "steam.exe", root + r"\steam.exe")
    assert P.steam_client_running(snap(running), root).state == RunState.RUNNING
    # a game inside the Steam library is not the Steam client
    game = info(301, "game.exe", root + r"\steamapps\common\G\game.exe")
    assert P.steam_client_running(snap(game, DENIED_SVCHOST), root).state == RunState.NOT_RUNNING
    # a steam.exe from elsewhere is ignored
    other = info(302, "steam.exe", r"D:\Other\steam.exe")
    assert P.steam_client_running(snap(other), root).state == RunState.NOT_RUNNING
    denied = info(303, "Steam.exe", None, PathStatus.ACCESS_DENIED)
    assert P.steam_client_running(snap(denied), root).state == RunState.UNKNOWN


def test_game_running_uses_exe_names_from_folder(tmp_path):
    game = tmp_path / "Foo"
    (game / "Bin").mkdir(parents=True)
    (game / "Bin" / "Foo.exe").write_bytes(b"MZ")
    (game / "readme.txt").write_text("x")
    assert P.exe_names_under(game) == {"foo.exe"}
    denied_game = info(200, "foo.EXE", None, PathStatus.ACCESS_DENIED)
    assert P.game_running(snap(DENIED_SVCHOST, denied_game), game).state == RunState.UNKNOWN
    assert P.game_running(snap(DENIED_SVCHOST), game).state == RunState.NOT_RUNNING
    # a process from the folder matches whatever its name
    other = info(201, "helper.exe", str(game / "Bin" / "helper.exe"))
    assert P.game_running(snap(other), game).state == RunState.RUNNING


def test_game_running_falls_back_to_strict_when_scan_incomplete(tmp_path, monkeypatch):
    game = tmp_path / "Foo"
    game.mkdir()
    assert P.exe_names_under(game, limit=0) == set()
    (game / "a.exe").write_bytes(b"MZ")
    assert P.exe_names_under(game, limit=0) is None  # too many files
    assert P.exe_names_under(tmp_path / "missing") is None  # walk error
    monkeypatch.setattr(P, "EXE_SCAN_LIMIT", 0)
    monkeypatch.setattr(P.exe_names_under, "__defaults__", (0,))
    assert P.game_running(snap(DENIED_SVCHOST), game).state == RunState.UNKNOWN


# --- path aliases (8.3, junctions) ----------------------------------------------

SHORT_ROOT = r"C:\PROGRA~1\Games\Foo"
LONG_ROOT = r"C:\Program Files\Games\Foo"
LONG_EXE = LONG_ROOT + r"\Foo.exe"
SHORT_EXE = SHORT_ROOT + r"\Foo.exe"


def alias_canon(p):
    """Stand-in for final-path resolution: 8.3 short root <-> long root."""
    s = P.normalize_path(p)
    for short, long in ((P.normalize_path(SHORT_EXE), P.normalize_path(LONG_EXE)),
                        (P.normalize_path(SHORT_ROOT), P.normalize_path(LONG_ROOT))):
        if s == short:
            return long
        if s.startswith(short + "\\"):
            return long + s[len(short):]
    return s


def test_8_3_alias_root_matches_long_process_path():
    # The raw strings differ, so only canonical resolution can prove the match.
    assert not P.path_within(LONG_EXE, SHORT_ROOT)
    ev = P.assess_running(snap(info(200, "Foo.exe", LONG_EXE)), [SHORT_ROOT],
                          canonicalize=alias_canon)
    assert ev.state == RunState.RUNNING and [p.pid for p in ev.matches] == [200]


def test_8_3_alias_process_path_matches_long_root():
    ev = P.assess_running(snap(info(200, "Foo.exe", SHORT_EXE)), [LONG_ROOT],
                          canonicalize=alias_canon)
    assert ev.state == RunState.RUNNING


def test_install_roots_adds_canonical_form():
    roots = P.install_roots(SHORT_ROOT, canonicalize=alias_canon)
    assert roots[0] == SHORT_ROOT
    assert P.path_within(LONG_EXE, roots[1])


def test_default_canonicalizer_is_resolved_at_call_time(monkeypatch):
    monkeypatch.setattr(P, "default_canonicalize", alias_canon)
    ev = P.assess_running(snap(info(200, "Foo.exe", LONG_EXE)), [SHORT_ROOT])
    assert ev.state == RunState.RUNNING
    assert len(P.install_roots(SHORT_ROOT)) == 2


def test_unresolvable_same_volume_alias_is_unknown_never_not_running():
    proc = info(200, "Foo.exe", LONG_EXE)
    ev = P.assess_running(snap(proc), [SHORT_ROOT], canonicalize=lambda p: None)
    assert ev.state == RunState.UNKNOWN and ev.ambiguous == [proc]
    assert not ev.safe_to_modify
    # a same-named process with no readable path is already UNKNOWN
    gone = info(201, "Foo.exe", None, PathStatus.ACCESS_DENIED)
    assert P.assess_running(snap(gone), [SHORT_ROOT], canonicalize=lambda p: None).state == RunState.UNKNOWN


def test_unresolved_short_name_component_is_ambiguous():
    # A canonicalizer that leaves the 8.3 name in place cannot rule a match in.
    ev = P.assess_running(snap(info(200, "Foo.exe", LONG_EXE)), [SHORT_ROOT],
                          canonicalize=P.normalize_path)
    assert ev.state == RunState.UNKNOWN and [p.pid for p in ev.ambiguous] == [200]


def test_unresolvable_alias_on_another_volume_is_not_running():
    # An alias never changes the volume, so a different drive is decisive.
    ev = P.assess_running(snap(info(200, "Foo.exe", r"D:\Elsewhere\Foo.exe")), [SHORT_ROOT],
                          canonicalize=lambda p: None)
    assert ev.state == RunState.NOT_RUNNING and ev.ambiguous == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 8.3 names")
def test_default_canonicalize_resolves_real_8_3_alias():
    short = r"C:\PROGRA~1"
    if not os.path.isdir(short):
        pytest.skip("this host has no C:\\PROGRA~1 alias")
    long = r"C:\Program Files"
    assert P.default_canonicalize(short) == P.default_canonicalize(long)
    roots = P.install_roots(short)
    assert len(roots) == 2 and P.path_within(roots[1], P.default_canonicalize(long))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 8.3 names")
def test_running_recognizes_real_8_3_alias():
    target = r"C:\Program Files\Common Files"
    if not os.path.isdir(r"C:\PROGRA~1") or not os.path.isdir(target):
        pytest.skip("this host has no usable Program Files 8.3 alias")
    proc = info(211, "anything.exe", target)
    assert P.assess_running(snap(proc), [r"C:\PROGRA~1"]).state == RunState.RUNNING


# --- reparse-point directories in the executable scan ---------------------------

def test_reparse_directory_makes_exe_scan_strict(tmp_path, monkeypatch):
    game = tmp_path / "Foo"
    game.mkdir()
    (game / "Foo.exe").write_bytes(b"MZ")
    (game / "linked").mkdir()
    monkeypatch.setattr(P, "_is_reparse_directory",
                        lambda p: os.path.basename(str(p)) == "linked")
    assert P.exe_names_under(game) is None
    # strict fallback: an unreadable process is a suspect even if not a known exe
    assert P.game_running(snap(DENIED_SVCHOST), game).state == RunState.UNKNOWN


def test_real_symlinked_subdir_is_never_silently_skipped(tmp_path):
    game = tmp_path / "Foo"
    game.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Hidden.exe").write_bytes(b"MZ")
    try:
        (game / "linked").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"cannot create a directory symlink here: {e}")
    assert P._is_reparse_directory(str(game / "linked")) is True
    assert P.exe_names_under(game) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junctions")
def test_real_junction_subdir_is_never_silently_skipped(tmp_path):
    game = tmp_path / "Foo"
    game.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Hidden.exe").write_bytes(b"MZ")
    link = game / "linked"
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        pytest.skip(f"cannot create a directory junction here: {result.stderr or result.stdout}")
    assert P._is_reparse_directory(str(link)) is True
    assert P.exe_names_under(game) is None
    assert P.game_running(snap(DENIED_SVCHOST), game).state == RunState.UNKNOWN


# --- constructor safety off Windows ---------------------------------------------

def test_default_source_constructs_without_ctypes_windows_helpers(monkeypatch):
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    monkeypatch.delattr(ctypes, "get_last_error", raising=False)
    src = P.default_source()  # must not raise on Linux-like ctypes
    assert isinstance(src, Win32ProcessSource)
    snap = src.snapshot()
    assert not snap.complete and snap.processes == []
    assert P.assess_running(snap, [GAME]).state == RunState.UNKNOWN


@pytest.mark.skipif(sys.platform != "win32", reason="real Toolhelp32")
def test_real_snapshot_finds_this_process():
    assert ctypes.sizeof(P.PROCESSENTRY32W) == (568 if ctypes.sizeof(ctypes.c_void_p) == 8 else 556)
    s = P.default_source().snapshot()
    assert s.complete and s.processes
    me = next(p for p in s.processes if p.pid == os.getpid())
    # a venv python.exe is a redirector; this process may be the base interpreter it spawned
    assert me.resolved and os.path.basename(me.image_path).lower() == me.name.lower()
    assert os.path.isfile(me.image_path)
    ev = P.assess_running(s, [os.path.dirname(me.image_path).upper()], names=[me.name])
    assert ev.state == RunState.RUNNING
