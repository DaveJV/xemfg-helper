"""PE import parsing, KnownDLLs and proxy verdicts, from synthetic PE files and a fake winreg."""
from __future__ import annotations

import io
import random
import struct
from pathlib import Path
from types import SimpleNamespace

from xemfg.core.windows import dll_loading as dl
from xemfg.core.windows.dll_loading import (KnownDlls, PeError, assess_proxy_load, normalize_dll_name, parse_pe,
                                            parse_pe_stream, read_known_dlls)

BASE = 0x1000  # RVA of the single section; its raw data starts at file offset 0x400


def make_pe(imports=(), delays=(), *, bits=64, machine=None, manifest=None, com=False, delay_va=False) -> bytes:
    """A minimal PE with one section holding every table, laid out as: imports, delays, strings, resources."""
    is64 = bits == 64
    machine = machine or (0x8664 if is64 else 0x14C)
    sec = bytearray()
    imp_off = 0
    sec += b"\0" * (20 * (len(imports) + 1))
    del_off = len(sec)
    sec += b"\0" * (32 * (len(delays) + 1)) if delays else b""
    names: dict[str, int] = {}
    for n in (*imports, *delays):
        if n not in names:
            names[n] = BASE + len(sec)
            sec += n.encode("latin-1") + b"\0"
    for i, n in enumerate(imports):
        struct.pack_into("<IIIII", sec, imp_off + 20 * i, BASE, 0, 0, names[n], BASE)
    image_base = 0x140000000 if is64 else 0x400000
    for i, n in enumerate(delays):
        name = names[n] + (image_base if delay_va else 0)
        struct.pack_into("<8I", sec, del_off + 32 * i, 0 if delay_va else 1, name, 0, 0, 0, 0, 0, 0)
    rsrc_off = 0
    if manifest is not None:
        while len(sec) % 4:
            sec += b"\0"
        rsrc_off = len(sec)
        data = manifest.encode("utf-8")
        hdr = lambda nid: b"\0" * 12 + struct.pack("<HH", 0, nid)  # noqa: E731
        sec += (hdr(1) + struct.pack("<II", 24, 0x80000000 | 24) + hdr(1) + struct.pack("<II", 1, 0x80000000 | 48)
                + hdr(1) + struct.pack("<II", 0x409, 72) + struct.pack("<IIII", BASE + rsrc_off + 88, len(data), 0, 0) + data)
    fixed = 112 if is64 else 96
    opt = bytearray(fixed + 16 * 8)
    struct.pack_into("<H", opt, 0, 0x20B if is64 else 0x10B)
    if is64:
        struct.pack_into("<Q", opt, 24, image_base)
    else:
        struct.pack_into("<I", opt, 28, image_base)
    struct.pack_into("<I", opt, 60, 0x400)
    struct.pack_into("<I", opt, fixed - 4, 16)
    dirs = {1: (BASE + imp_off, 20 * (len(imports) + 1)) if imports else (0, 0),
            13: (BASE + del_off, 32 * (len(delays) + 1)) if delays else (0, 0),
            2: (BASE + rsrc_off, len(sec) - rsrc_off) if manifest is not None else (0, 0),
            14: (BASE, 72) if com else (0, 0)}
    for i, (rva, size) in dirs.items():
        struct.pack_into("<II", opt, fixed + 8 * i, rva, size)
    dos = bytearray(0x40)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, len(opt), 0x2022)
    section = struct.pack("<8sIIIIIIHHI", b".data", len(sec), BASE, len(sec), 0x400, 0, 0, 0, 0, 0xC0000040)
    head = bytes(dos) + coff + bytes(opt) + section
    return head + b"\0" * (0x400 - len(head)) + bytes(sec)


def write(tmp: Path, name: str, data: bytes) -> Path:
    p = tmp / name
    p.write_bytes(data)
    return p


def known(*names: str, excluded=(), complete=True) -> KnownDlls:
    return KnownDlls(frozenset(names), frozenset(excluded), complete, "" if complete else "partial")


KD = known("kernel32.dll", "dxgi.dll")


# --- names -----------------------------------------------------------------------------------------

def test_dll_name_normalization_rejects_path_like_names():
    assert normalize_dll_name("DXGI.DLL") == "dxgi.dll"
    assert normalize_dll_name("version") == "version.dll"
    assert normalize_dll_name("foo.") == "foo"
    for bad in ("", " ", "..", ".", "a\\b.dll", "a/b.dll", "..\\x.dll", "c:x.dll", "a*.dll", "x\x00.dll", "x\x01",
                "a" * 300):
        assert normalize_dll_name(bad) is None, bad
    assert normalize_dll_name(None) is None  # type: ignore[arg-type]


# --- PE parsing ------------------------------------------------------------------------------------

def test_imports_and_delay_imports_for_both_bitnesses(tmp_path):
    for bits, machine in ((64, "x64"), (32, "x86")):
        for va in ((False, True) if bits == 32 else (False,)):  # VA-style delay descriptors only exist in 32-bit images
            info = parse_pe(write(tmp_path, f"g{bits}{va}.exe", make_pe(["KERNEL32.dll", "d3d12", "Version.DLL"],
                                                                         ["winmm.dll", "KERNEL32.dll"], bits=bits, delay_va=va)))
            assert (info.bits, info.machine_name) == (bits, machine)
            assert info.imports == ("kernel32.dll", "d3d12.dll", "version.dll")
            assert info.delay_imports == ("winmm.dll", "kernel32.dll")
            assert info.complete and not info.issues and not info.managed and info.manifest is None


def test_arm64_and_manifest_and_managed_flag(tmp_path):
    xml = '<assembly><file name="Dxgi.dll"/></assembly>'
    info = parse_pe(write(tmp_path, "a.exe", make_pe(["a.dll"], machine=0xAA64, manifest=xml, com=True)))
    assert (info.bits, info.machine_name, info.managed, info.manifest) == (64, "arm64", True, xml)


def test_pe_without_import_tables_is_valid_and_empty(tmp_path):
    info = parse_pe(write(tmp_path, "e.exe", make_pe()))
    assert info.imports == () and info.delay_imports == () and info.complete


def test_malformed_headers_raise_pe_error_only(tmp_path):
    good = make_pe(["a.dll"])

    def patched(off, fmt, val):
        b = bytearray(good)
        struct.pack_into(fmt, b, off, val)
        return bytes(b)

    cases = {"empty": b"", "tiny": b"MZ", "text": b"hello world" * 20, "no PE sig": patched(0x40, "<I", 0),
             "lfanew past end": patched(0x3C, "<I", 0x7FFFFFFF), "lfanew too small": patched(0x3C, "<I", 4),
             "truncated": good[:0x60], "truncated sections": good[:0x150],
             "magic/machine mismatch": patched(0x40 + 24, "<H", 0x10B), "bad magic": patched(0x40 + 24, "<H", 0x1234),
             "unknown machine": patched(0x44, "<H", 0x1234), "too many sections": patched(0x46, "<H", 5000),
             "small optional header": patched(0x40 + 20, "<H", 40),
             "dirs exceed optional header": patched(0x40 + 24 + 108, "<I", 16) and patched(0x40 + 20, "<H", 120)}
    for label, data in cases.items():
        try:
            parse_pe_stream(io.BytesIO(data), len(data))
        except PeError:
            continue
        raise AssertionError(f"{label}: expected PeError")
    try:
        parse_pe(tmp_path / "missing.exe")
    except PeError:
        pass
    else:
        raise AssertionError("missing file must be a PeError")


def test_bad_tables_give_partial_incomplete_results_not_crashes():
    good = make_pe(["a.dll", "b.dll"])
    sec = 0x400
    # import descriptor of b.dll points its name outside any section
    bad_rva = bytearray(good)
    struct.pack_into("<I", bad_rva, sec + 20 + 12, 0x900000)
    info = parse_pe_stream(io.BytesIO(bytes(bad_rva)), len(bad_rva))
    assert info.imports == ("a.dll",) and not info.complete and info.issues
    # non-ASCII / control-character / unterminated names replace the first string ("a.dll\0", 6 bytes)
    for raw, expect in ((b"\xff.dll\0", ("b.dll",)), (b"\x01\x02\0\0\0\0", ("b.dll",)), (b"x" * 400, ())):
        data = bytearray(good)
        data[0x400 + 60:0x400 + 60 + len(raw)] = raw
        info = parse_pe_stream(io.BytesIO(bytes(data)), len(data))
        assert not info.complete and info.imports == expect, raw    # import table whose RVA is not mapped
    nodir = bytearray(good)
    struct.pack_into("<I", nodir, 0x40 + 24 + 112 + 8, 0x700000)
    info = parse_pe_stream(io.BytesIO(bytes(nodir)), len(nodir))
    assert info.imports == () and not info.complete
    # never-terminated import table (no zero descriptor) stops at the limit and says so
    n = dl.MAX_IMPORT_DESCRIPTORS + 10
    table = struct.pack("<IIIII", 1, 0, 0, BASE + 20 * n, 1) * n + b"a.dll\0"
    endless = bytearray(good[:0x400]) + table
    opt_dirs = 0x40 + 24 + 112
    struct.pack_into("<II", endless, opt_dirs + 8, BASE, 20 * n)
    sect = 0x40 + 24 + 240
    struct.pack_into("<I", endless, sect + 8, len(table))
    struct.pack_into("<I", endless, sect + 16, len(table))
    info = parse_pe_stream(io.BytesIO(bytes(endless)), len(endless))
    assert info.imports == ("a.dll",) and not info.complete
    assert any("no terminator" in i for i in info.issues) and len(info.issues) < 100

def test_oversized_manifest_and_uninitialized_data_are_rejected():
    xml = "<a/>"
    good = bytearray(make_pe(["a.dll"], manifest=xml))
    idx = bytes(good).find(struct.pack("<I", len(xml)) + b"\0" * 8, 0x400)  # the manifest data entry
    struct.pack_into("<I", good, idx, 1 << 30)
    info = parse_pe_stream(io.BytesIO(bytes(good)), len(good))
    assert info.manifest is None and not info.complete
    # section claims raw size 0: every RVA in it is "uninitialized"
    z = bytearray(make_pe(["a.dll"]))
    struct.pack_into("<I", z, 0x40 + 24 + 240 + 16, 0)
    info = parse_pe_stream(io.BytesIO(bytes(z)), len(z))
    assert info.imports == () and not info.complete


def test_fuzzed_pe_never_raises_anything_but_pe_error():
    rnd = random.Random(1234)
    base = make_pe(["kernel32.dll", "dxgi.dll"], ["winmm.dll"], manifest="<assembly/>")
    for _ in range(600):
        b = bytearray(base)
        for _ in range(rnd.randint(1, 12)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        if rnd.random() < 0.3:
            b = b[: rnd.randrange(len(b))]
        try:
            parse_pe_stream(io.BytesIO(bytes(b)), len(b))
        except PeError:
            pass


# --- KnownDLLs -------------------------------------------------------------------------------------

class FakeWinreg:
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, values=None, exclude=None, fail_known=False, fail_exclude=False, enum_error=False):
        self.values = list(values if values is not None else [])
        self.exclude, self.fail_known, self.fail_exclude, self.enum_error = exclude, fail_known, fail_exclude, enum_error
        self.opened: list[tuple] = []
        self.closed = 0

    def OpenKey(self, hive, path, reserved, access):
        self.opened.append((hive, path, access))
        if (self.fail_known and path.endswith("KnownDLLs")) or (self.fail_exclude and not path.endswith("KnownDLLs")):
            raise PermissionError("denied")
        return object()

    def EnumValue(self, key, i):
        if self.enum_error and i == 1:
            raise RuntimeError("registry exploded")
        if i >= len(self.values):
            raise OSError(259, "no more items")
        return self.values[i]

    def QueryValueEx(self, key, name):
        if self.exclude is None:
            raise FileNotFoundError(name)
        return self.exclude, 7

    def CloseKey(self, key):
        self.closed += 1


def test_known_dlls_read_only_registry_evidence():
    reg = FakeWinreg([("kernel32", "kernel32.dll", 1), ("DXGI", "DXGI.dll", 1), ("DllDirectory", "%SystemRoot%\\system32", 2),
                      ("DllDirectory32", "C:\\x", 1), ("odd", b"\x00", 3)], exclude=["dxgi.dll", "ghost"])
    kd = read_known_dlls(reg)
    assert kd.complete and kd.usable and kd.names == frozenset({"kernel32.dll", "dxgi.dll"})
    assert kd.excluded == frozenset({"dxgi.dll", "ghost.dll"})
    assert kd.is_known("kernel32.dll") and not kd.is_known("dxgi.dll")  # excluded entries are not "known"
    for _hive, _path, access in reg.opened:
        assert access & 0x20019 == 0x20019 and not access & 0x2 and not access & 0x4  # KEY_READ (+WOW64_64KEY); no write bits
    assert reg.closed == 2


def test_known_dlls_failures_are_unusable_not_empty():
    assert read_known_dlls(FakeWinreg(fail_known=True)).names is None
    assert not read_known_dlls(FakeWinreg(fail_known=True)).usable
    kd = read_known_dlls(FakeWinreg([("a", "a.dll", 1)], fail_exclude=True))
    assert kd.names == frozenset({"a.dll"}) and not kd.complete and not kd.usable
    kd = read_known_dlls(FakeWinreg([("a", "a.dll", 1), ("b", "b.dll", 1)], enum_error=True))
    assert not kd.complete and not kd.usable
    kd = read_known_dlls(FakeWinreg([("a", "a.dll", 1)], exclude="solo.dll"))  # REG_SZ instead of multi-sz
    assert kd.excluded == frozenset({"solo.dll"})


def test_known_dlls_without_winreg_module_is_unusable():
    import sys

    if sys.platform != "win32":
        kd = read_known_dlls()
        assert kd.names is None and not kd.usable


def test_real_known_dlls_on_windows_contains_kernel32():
    import sys

    if sys.platform != "win32":
        return
    kd = read_known_dlls()
    assert kd.usable and "kernel32.dll" in kd.names


# --- proxy verdicts --------------------------------------------------------------------------------

def test_known_dll_proxy_is_blocked_before_anything_is_read(tmp_path):
    ev = assess_proxy_load(tmp_path / "does-not-exist.exe", "KERNEL32", known_dlls=KD)
    assert (ev.verdict, ev.known_dll, ev.proxy) == ("blocked", True, "kernel32.dll")
    assert assess_proxy_load(tmp_path / "x.exe", "dxgi.dll", known_dlls=lambda: KD).known_dll


def test_invalid_and_apiset_names_are_blocked(tmp_path):
    for bad in ("..\\evil.dll", "a/b.dll", "c:x.dll", "", "x\x00", None, "api-ms-win-core-file-l1-1-0.dll", "ext-ms-win-x.dll"):
        ev = assess_proxy_load(tmp_path / "x.exe", bad, known_dlls=KD)  # type: ignore[arg-type]
        assert ev.verdict == "blocked" and not ev.known_dll, bad


def test_static_import_is_loaded_by_name_but_never_loads(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["KERNEL32.dll", "winmm.dll"]))
    ev = assess_proxy_load(exe, "WINMM", known_dlls=KD)
    assert ev.verdict == "loaded-by-name" and ev.imported_by == ("g.exe",) and not ev.known_dll
    assert "static" in ev.detail.lower() and "not an observed load" in ev.detail
    assert ev.exe_bits == 64


def test_delay_import_is_reported_separately(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["kernel32.dll"], ["d3d11.dll"], bits=32))
    ev = assess_proxy_load(exe, "d3d11.dll", known_dlls=KD)
    assert (ev.verdict, ev.imported_by, ev.delay_imported_by, ev.exe_bits) == ("loaded-by-name", (), ("g.exe",), 32)


def test_not_imported_is_unknown_never_safe(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["kernel32.dll"]))
    ev = assess_proxy_load(exe, "winmm.dll", known_dlls=KD)
    assert ev.verdict == "unknown" and "LoadLibrary" in ev.detail


def test_unreadable_known_dlls_or_exe_downgrade_to_unknown(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["winmm.dll"]))
    for kd in (KnownDlls(None, complete=False, error="no registry"), known("a.dll", complete=False)):
        ev = assess_proxy_load(exe, "winmm.dll", known_dlls=kd)
        assert ev.verdict == "unknown" and ev.issues
    for data in (b"", b"MZ" + b"\0" * 100, b"not a pe"):
        ev = assess_proxy_load(write(tmp_path, "bad.exe", data), "winmm.dll", known_dlls=KD)
        assert ev.verdict == "unknown" and "cannot read" in ev.detail
    assert assess_proxy_load(tmp_path / "gone.exe", "winmm.dll", known_dlls=KD).verdict == "unknown"


def test_redirection_evidence_makes_the_answer_unknown(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["winmm.dll"]))
    assert assess_proxy_load(exe, "winmm.dll", known_dlls=KD).verdict == "loaded-by-name"
    (tmp_path / "g.exe.local").mkdir()
    ev = assess_proxy_load(exe, "winmm.dll", known_dlls=KD)
    assert ev.verdict == "unknown" and ev.redirection == ("g.exe.local",)
    exe2 = write(tmp_path, "h.exe", make_pe(["winmm.dll"], manifest='<assembly><file name="WINMM.dll" /></assembly>'))
    ev2 = assess_proxy_load(exe2, "winmm.dll", known_dlls=KD)
    assert ev2.verdict == "unknown" and ev2.redirection == ("embedded manifest lists the file",)
    write(tmp_path, "i.exe.manifest", b"<assembly/>")
    assert assess_proxy_load(write(tmp_path, "i.exe", make_pe(["winmm.dll"])), "winmm.dll", known_dlls=KD).redirection == ("i.exe.manifest",)


def test_excluded_known_dll_is_treated_as_normal_search(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["dxgi.dll"]))
    kd = known("dxgi.dll", excluded=["dxgi.dll"])
    ev = assess_proxy_load(exe, "dxgi", known_dlls=kd)
    assert ev.verdict == "loaded-by-name" and not ev.known_dll and any("ExcludeFromKnownDlls" in i for i in ev.issues)


def test_proxy_bitness_must_match_the_executable(tmp_path):
    exe64 = write(tmp_path, "g.exe", make_pe(["winmm.dll"], bits=64))
    p32 = write(tmp_path, "p32.dll", make_pe(bits=32))
    p64 = write(tmp_path, "p64.dll", make_pe(bits=64))
    parm = write(tmp_path, "parm.dll", make_pe(bits=64, machine=0xAA64))
    ev = assess_proxy_load(exe64, "winmm.dll", known_dlls=KD, proxy_file=p32)
    assert ev.verdict == "blocked" and "32-bit" in ev.detail and ev.exe_bits == 64
    assert assess_proxy_load(exe64, "winmm.dll", known_dlls=KD, proxy_file=p64).verdict == "loaded-by-name"
    assert assess_proxy_load(exe64, "winmm.dll", known_dlls=KD, proxy_file=parm).verdict == "unknown"
    assert assess_proxy_load(exe64, "winmm.dll", known_dlls=KD, proxy_file=tmp_path / "nope.dll").verdict == "unknown"
    exe32 = write(tmp_path, "g32.exe", make_pe(["winmm.dll"], bits=32))
    assert assess_proxy_load(exe32, "winmm.dll", known_dlls=KD, proxy_file=p64).verdict == "blocked"


def test_extra_modules_count_only_when_inside_root_and_matching_bitness(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    exe = write(game, "g.exe", make_pe(["kernel32.dll"]))
    plugin = write(game, "engine.dll", make_pe(["winmm.dll"]))
    other_bits = write(game, "x86.dll", make_pe(["winmm.dll"], bits=32))
    outside = write(tmp_path, "evil.dll", make_pe(["winmm.dll"]))
    broken = write(game, "broken.dll", b"junk")
    ev = assess_proxy_load(exe, "winmm.dll", [plugin], known_dlls=KD, root=game)
    assert ev.verdict == "loaded-by-name" and ev.imported_by == ("engine.dll",)
    ev = assess_proxy_load(exe, "winmm.dll", [other_bits, outside, broken, game / ".." / "evil.dll"], known_dlls=KD, root=game)
    assert ev.verdict == "unknown" and ev.imported_by == ()
    text = " | ".join(ev.issues)
    assert "x86.dll" in text and "outside the game folder" in text and "broken.dll" in text


def test_managed_executable_is_noted(tmp_path):
    ev = assess_proxy_load(write(tmp_path, "m.exe", make_pe(["mscoree.dll"], com=True)), "winmm.dll", known_dlls=KD)
    assert ev.verdict == "unknown" and any("managed" in i for i in ev.issues)


def test_verdict_vocabulary_and_host_conversion(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["winmm.dll"], ["foo.dll"]))
    seen = {assess_proxy_load(exe, p, known_dlls=KD).verdict for p in ("winmm", "foo", "bar", "kernel32", "..\\x")}
    assert seen == {"loaded-by-name", "unknown", "blocked"} and "loads" not in seen
    ev = assess_proxy_load(exe, "foo", known_dlls=KD)
    made = ev.to_host(lambda *a: SimpleNamespace(args=a))
    assert made.args == ("foo.dll", False, ("g.exe",), (), "loaded-by-name", ev.detail)


def test_known_dll_enumeration_errors_preserve_partial_evidence_but_are_unusable(tmp_path):
    exe = write(tmp_path, "g.exe", make_pe(["dxgi.dll"]))
    for partial in (False, True):
        for error in (PermissionError(13, "denied"), OSError(5, "access denied"), OSError("unknown")):
            reg = FakeWinreg()
            def enum(key, i):
                if partial and i == 0:
                    return ("kernel32", "kernel32.dll", 1)
                raise error
            reg.EnumValue = enum
            kd = read_known_dlls(reg)
            assert kd.names == frozenset({"kernel32.dll"} if partial else ())
            assert not kd.complete and not kd.usable and kd.error
            assert reg.closed == 2
            assert assess_proxy_load(exe, "dxgi.dll", known_dlls=kd).verdict == "unknown"


def test_known_dll_enum_uses_native_winerror_over_errno():
    reg = FakeWinreg()
    error = OSError(259, "not an end marker")
    error.winerror = 5
    def enum(key, i):
        raise error
    reg.EnumValue = enum
    assert not read_known_dlls(reg).usable
    error.winerror = 259
    assert read_known_dlls(reg).usable
