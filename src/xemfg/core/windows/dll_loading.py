"""Static, read-only evidence about whether a proxy DLL placed beside a game would be picked up.

Two sources, both read-only:

- the KnownDLLs list from the registry (``HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session
  Manager\\KnownDLLs``, minus ``ExcludeFromKnownDlls``). A name on it is always loaded from
  System32, so a copy in the game folder can never win: verdict ``blocked``;
- the import and delay-import tables of the game executable (and optional extra modules), read
  with a small bounds-checked PE parser that never executes or maps the file.

Verdicts are conservative and never claim a runtime load:

- ``blocked``: a placed proxy would certainly not be used (KnownDLL, API set name, invalid name,
  or the proxy file's 32/64-bit does not match the executable);
- ``loaded-by-name``: a module statically imports that name and nothing seen prevents the normal
  search order from looking in the game folder. This is *static* evidence of a by-name import,
  not proof of loading: ``SetDefaultDllDirectories``/``LoadLibraryEx`` flags, manifests, implicit
  KnownDLLs (dependencies of listed ones, computed at boot) and DLL redirection can still change
  the outcome;
- ``unknown``: everything else, including "not imported" (a dynamic ``LoadLibrary``, plugins,
  another module's dependency or another process may still load it), unreadable or malformed
  files, redirection evidence and an unreadable KnownDLLs list.

A ``blocked`` verdict is positive evidence that a proxy cannot be used. An ``unknown`` verdict is
missing evidence, not a conflict: ``advisory`` marks the cases where nothing seen says the proxy
would fail to load, so deployment policy may proceed and the evidence is kept as diagnostic detail,
never a user-facing warning. Unreadable executable or proxy files stay non-advisory because they
say nothing about the game's own code.

``loads`` is reserved for runtime evidence and is never produced here.

Linux: ``winreg`` is imported lazily and injectable; the PE parser is plain Python.
"""
from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Callable, Sequence

# Parser replacement assessment (pefile 2024.8.26): not a drop-in change.
# On the existing make_pe(["winmm.dll"], ["dxgi.dll"]) fixture, pefile's
# parse_data_directories([1, 13]) returns neither import directory, reporting
# damaged ILT/IAT/THUNK_DATA; this reader intentionally extracts descriptor names
# without requiring valid symbol thunks. Switching would lose existing static
# evidence. A replacement needs an explicit descriptor-vs-symbol policy, warning
# to complete/issues mapping, and equivalent bounded stream/resource reads;
# using pefile alone here has not established those guarantees.

# --- PE parsing -----------------------------------------------------------------------------

MACHINE_NAMES = {0x14C: "x86", 0x1C4: "arm", 0x8664: "x64", 0xAA64: "arm64"}
MACHINE_BITS = {0x14C: 32, 0x1C4: 32, 0x8664: 64, 0xAA64: 64}

MAX_SECTIONS = 96
MAX_IMPORT_DESCRIPTORS = 2048
MAX_DELAY_DESCRIPTORS = 1024
MAX_NAME_LEN = 260
MAX_MANIFEST_BYTES = 1 << 20
MAX_RSRC_ENTRIES = 256

DIR_IMPORT, DIR_RESOURCE, DIR_DELAY_IMPORT, DIR_COM = 1, 2, 13, 14
RT_MANIFEST = 24


class PeError(ValueError):
    """The file is not a PE we can parse safely."""


@dataclass(frozen=True)
class PeInfo:
    machine: int
    bits: int
    imports: tuple[str, ...] = ()  # normalized lower-case names
    delay_imports: tuple[str, ...] = ()
    managed: bool = False  # .NET: native imports say little about what it loads
    manifest: str | None = None
    complete: bool = True  # False: some table was malformed or truncated; absence proves nothing
    issues: tuple[str, ...] = ()

    @property
    def machine_name(self) -> str:
        return MACHINE_NAMES.get(self.machine, hex(self.machine))


class _Reader:
    def __init__(self, f: IO[bytes], size: int):
        self.f, self.size = f, size

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or n < 0 or off + n > self.size:
            raise PeError(f"read of {n} bytes at {off:#x} is outside the file ({self.size:#x} bytes)")
        self.f.seek(off)
        data = self.f.read(n)
        if len(data) != n:
            raise PeError("short read")
        return data

    def u16(self, off: int) -> int:
        return struct.unpack("<H", self.read(off, 2))[0]

    def u32(self, off: int) -> int:
        return struct.unpack("<I", self.read(off, 4))[0]


@dataclass(frozen=True)
class _Section:
    va: int
    vsize: int
    raw: int
    rawsize: int


def normalize_dll_name(name: str) -> str | None:
    """Lower-case file name with ``.dll`` when it has no extension; None for anything path-like."""
    n = (name or "").strip().lower()
    if not n or len(n) > MAX_NAME_LEN or any(c in n for c in '\\/:*?"<>|\x00') or any(ord(c) < 32 for c in n):
        return None
    if n in (".", "..") or n.endswith(" "):
        return None
    if n.endswith("."):  # "foo." means "exactly foo, no extension"
        return n[:-1] or None
    return n if "." in n else n + ".dll"


class _Pe:
    def __init__(self, rd: _Reader):
        self.rd = rd
        self.issues: list[str] = []
        self.complete = True
        self._parse_headers()

    def _parse_headers(self) -> None:
        rd = self.rd
        if rd.size < 0x40 or rd.read(0, 2) != b"MZ":
            raise PeError("not a PE file (no MZ header)")
        lfanew = rd.u32(0x3C)
        if lfanew < 0x40 or lfanew > rd.size - 24 or lfanew > 0x10000000:
            raise PeError("invalid PE header offset")
        if rd.read(lfanew, 4) != b"PE\0\0":
            raise PeError("missing PE signature")
        self.machine, nsec = struct.unpack("<HH", rd.read(lfanew + 4, 4))
        opt_size = rd.u16(lfanew + 20)
        if self.machine not in MACHINE_BITS:
            raise PeError(f"unsupported machine type {self.machine:#x}")
        if nsec > MAX_SECTIONS:
            raise PeError(f"implausible section count {nsec}")
        opt = lfanew + 24
        magic = rd.u16(opt)
        if magic not in (0x10B, 0x20B):
            raise PeError(f"bad optional header magic {magic:#x}")
        bits = 64 if magic == 0x20B else 32
        if bits != MACHINE_BITS[self.machine]:
            raise PeError("optional header format does not match the machine type")
        self.bits = bits
        fixed = 112 if bits == 64 else 96
        if opt_size < fixed:
            raise PeError("optional header too small")
        self.image_base = struct.unpack("<Q", rd.read(opt + 24, 8))[0] if bits == 64 else rd.u32(opt + 28)
        self.size_of_headers = rd.u32(opt + 60)
        count = rd.u32(opt + fixed - 4)
        count = min(count, 16)
        if fixed + 8 * count > opt_size:
            raise PeError("data directories exceed the optional header")
        self.dirs = [struct.unpack("<II", rd.read(opt + fixed + 8 * i, 8)) for i in range(count)]
        sec_off = opt + opt_size
        self.sections: list[_Section] = []
        for i in range(nsec):
            _n, vsize, va, rawsize, raw = struct.unpack("<8sIIII", rd.read(sec_off + 40 * i, 24))
            self.sections.append(_Section(va, vsize, raw, rawsize))

    def directory(self, idx: int) -> tuple[int, int]:
        return self.dirs[idx] if idx < len(self.dirs) else (0, 0)

    def offset(self, rva: int) -> int:
        if 0 <= rva < min(self.size_of_headers, self.rd.size) and not any(s.va <= rva < s.va + max(s.vsize, s.rawsize) for s in self.sections):
            return rva
        for s in self.sections:
            if s.va <= rva < s.va + max(s.vsize, s.rawsize):
                delta = rva - s.va
                if delta >= s.rawsize:
                    raise PeError(f"RVA {rva:#x} is in uninitialized section data")
                off = s.raw + delta
                if off >= self.rd.size:
                    raise PeError(f"RVA {rva:#x} maps past the end of the file")
                return off
        raise PeError(f"RVA {rva:#x} is not inside any section")

    def cstring(self, rva: int) -> str:
        off = self.offset(rva)
        n = min(MAX_NAME_LEN + 1, self.rd.size - off)
        raw = self.rd.read(off, n)
        end = raw.find(b"\0")
        if end < 0:
            raise PeError("unterminated or oversized name")
        try:
            text = raw[:end].decode("ascii")
        except UnicodeDecodeError:
            raise PeError("non-ASCII import name") from None
        if not text or any(ord(c) < 32 for c in text):
            raise PeError("invalid import name")
        return text

    def _issue(self, msg: str) -> None:
        if len(self.issues) < 50:  # hostile tables must not grow the report without bound
            self.issues.append(msg)
        self.complete = False

    def imports(self) -> tuple[str, ...]:
        rva, _size = self.directory(DIR_IMPORT)
        out: list[str] = []
        if not rva:
            return ()
        try:
            base = self.offset(rva)
            for i in range(MAX_IMPORT_DESCRIPTORS + 1):
                if i == MAX_IMPORT_DESCRIPTORS:
                    self._issue("import table has no terminator within the limit")
                    break
                d = self.rd.read(base + 20 * i, 20)
                oft, _ts, _fwd, name_rva, ft = struct.unpack("<IIIII", d)
                if not (oft or name_rva or ft):
                    break
                self._add(out, name_rva, "import")
        except PeError as e:
            self._issue(f"import table: {e}")
        return tuple(out)

    def delay_imports(self) -> tuple[str, ...]:
        rva, _size = self.directory(DIR_DELAY_IMPORT)
        out: list[str] = []
        if not rva:
            return ()
        try:
            base = self.offset(rva)
            for i in range(MAX_DELAY_DESCRIPTORS + 1):
                if i == MAX_DELAY_DESCRIPTORS:
                    self._issue("delay-import table has no terminator within the limit")
                    break
                attrs, name, *_rest = struct.unpack("<8I", self.rd.read(base + 32 * i, 32))
                if not (attrs or name):
                    break
                if not attrs & 1:  # pre-VC7 descriptor: fields are virtual addresses
                    if name < self.image_base:
                        self._issue("delay-import name is not a valid address")
                        continue
                    name -= self.image_base
                self._add(out, name, "delay import")
        except PeError as e:
            self._issue(f"delay-import table: {e}")
        return tuple(out)

    def _add(self, out: list[str], name_rva: int, what: str) -> None:
        try:
            norm = normalize_dll_name(self.cstring(name_rva))
        except PeError as e:
            self._issue(f"{what} name: {e}")
            return
        if norm is None:
            self._issue(f"{what} name is not a plain file name")
        elif norm not in out:
            out.append(norm)

    def manifest(self) -> str | None:
        rva, size = self.directory(DIR_RESOURCE)
        if not rva or not size:
            return None
        try:
            base = self.offset(rva)

            def entries(off: int) -> list[tuple[int, int]]:
                nn, ni = struct.unpack("<HH", self.rd.read(off + 12, 4))
                if nn + ni > MAX_RSRC_ENTRIES:
                    raise PeError("too many resource entries")
                return [struct.unpack("<II", self.rd.read(off + 16 + 8 * i, 8)) for i in range(nn + ni)]

            for ident, target in entries(base):
                if ident != RT_MANIFEST or not target & 0x80000000:
                    continue
                sub = base + (target & 0x7FFFFFFF)
                for _id2, t2 in entries(sub):
                    if not t2 & 0x80000000:
                        continue
                    for _id3, t3 in entries(base + (t2 & 0x7FFFFFFF)):
                        if t3 & 0x80000000:
                            continue
                        data_rva, dsize = struct.unpack("<II", self.rd.read(base + t3, 8))
                        if dsize > MAX_MANIFEST_BYTES:
                            raise PeError("manifest is implausibly large")
                        raw = self.rd.read(self.offset(data_rva), dsize)
                        enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
                        return raw.decode(enc, errors="replace")
        except PeError as e:
            self._issue(f"manifest: {e}")
        return None


def parse_pe(path: str | os.PathLike[str]) -> PeInfo:
    """Read-only parse of a PE file's imports, delay imports and manifest. Raises `PeError`."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            return parse_pe_stream(f, f.tell())
    except OSError as e:
        raise PeError(f"cannot read: {e}") from None


def parse_pe_stream(f: IO[bytes], size: int) -> PeInfo:
    try:
        pe = _Pe(_Reader(f, size))
        imports, delay = pe.imports(), pe.delay_imports()
        managed = bool(pe.directory(DIR_COM)[0])
        manifest = pe.manifest()
    except (struct.error, OverflowError, MemoryError) as e:  # defence in depth: never crash on hostile input
        raise PeError(f"malformed PE: {e}") from None
    return PeInfo(pe.machine, pe.bits, imports, delay, managed, manifest, pe.complete, tuple(pe.issues))


# --- KnownDLLs ------------------------------------------------------------------------------

KNOWN_DLLS_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\KnownDLLs"
SESSION_MANAGER_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager"
_KEY_READ = 0x20019
_KEY_WOW64_64KEY = 0x0100
_REG_SZ = 1
_NOT_A_DLL = frozenset({"dlldirectory", "dlldirectory32"})


@dataclass(frozen=True)
class KnownDlls:
    names: frozenset[str] | None  # None: could not be read at all
    excluded: frozenset[str] = frozenset()
    complete: bool = True
    error: str = ""

    @property
    def usable(self) -> bool:
        return self.names is not None and self.complete

    def is_known(self, name: str) -> bool:
        return self.names is not None and name in self.names and name not in self.excluded


def read_known_dlls(winreg: Any = None) -> KnownDlls:
    """KnownDLLs from the registry using read access only; ``winreg`` is injectable."""
    if winreg is None:
        try:
            import winreg  # type: ignore[no-redef]
        except ImportError:
            return KnownDlls(None, complete=False, error="the registry is only available on Windows")
    access = _KEY_READ | _KEY_WOW64_64KEY
    names: set[str] = set()
    excluded: set[str] = set()
    complete, error = True, ""
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KNOWN_DLLS_KEY, 0, access)
    except OSError as e:
        return KnownDlls(None, complete=False, error=f"cannot open KnownDLLs: {e}")
    try:
        i = 0
        while True:
            try:
                vname, data, vtype = winreg.EnumValue(key, i)
            except OSError as e:
                # Native winreg reports winerror; errno supports injected portable errors.
                code = getattr(e, "winerror", None)
                if code is None:
                    code = e.errno
                if code != 259:  # ERROR_NO_MORE_ITEMS is the only successful terminator
                    complete, error = False, f"reading KnownDLLs failed: {e}"
                break
            i += 1
            if vtype != _REG_SZ or str(vname).lower() in _NOT_A_DLL:
                continue
            for cand in (data, vname):
                n = normalize_dll_name(str(cand))
                if n:
                    names.add(n)
            if i > 4096:
                complete, error = False, "KnownDLLs has implausibly many values"
                break
    except Exception as e:  # noqa: BLE001
        complete, error = False, f"reading KnownDLLs failed: {e}"
    finally:
        _close(winreg, key)
    try:
        skey = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SESSION_MANAGER_KEY, 0, access)
        try:
            try:
                value, vtype = winreg.QueryValueEx(skey, "ExcludeFromKnownDlls")
                items = [value] if isinstance(value, str) else list(value or [])
                excluded = {n for n in (normalize_dll_name(str(x)) for x in items) if n}
            except FileNotFoundError:
                pass
        finally:
            _close(winreg, skey)
    except OSError as e:
        complete, error = False, error or f"cannot read ExcludeFromKnownDlls: {e}"
    return KnownDlls(frozenset(names), frozenset(excluded), complete, error)


def _close(winreg: Any, key: Any) -> None:
    try:
        winreg.CloseKey(key)
    except Exception:  # noqa: BLE001
        pass


# --- verdict --------------------------------------------------------------------------------

@dataclass(frozen=True)
class ProxyEvidence:
    """Same leading fields as ``host.ProxyLoadEvidence`` plus extras; see `to_host`."""

    proxy: str
    known_dll: bool
    imported_by: tuple[str, ...] = ()  # modules with a static import
    redirection: tuple[str, ...] = ()
    verdict: str = "unknown"  # blocked | loaded-by-name | unknown (never "loads")
    detail: str = ""
    delay_imported_by: tuple[str, ...] = ()
    exe_bits: int | None = None
    issues: tuple[str, ...] = ()
    # Machine-readable reason; policy layers must not parse `detail`.
    code: str = ""  # invalid-name | api-set | known-dll | bitness-mismatch | machine-mismatch |
    #                unreadable-executable | unreadable-proxy | no-name-reference | redirection |
    #                known-dlls-unreadable | name-reference
    advisory: bool = False  # missing evidence only; never a positive conflict

    def to_host(self, cls: Callable[..., Any]) -> Any:
        """Build the foundation ``ProxyLoadEvidence`` (passed in so this module need not import it)."""
        return cls(self.proxy, self.known_dll, self.imported_by + self.delay_imported_by, self.redirection,
                   self.verdict, self.detail)


def normalize_proxy_name(proxy: str) -> str | None:
    return normalize_dll_name(proxy) if isinstance(proxy, str) else None


def _within(child: Path, root: Path) -> bool:
    try:
        c = os.path.normcase(os.path.realpath(child))
        r = os.path.normcase(os.path.realpath(root))
        return os.path.commonpath([c, r]) == r
    except (ValueError, OSError):
        return False


def redirection_evidence(exe: Path, proxy_name: str, manifest: str | None) -> tuple[str, ...]:
    found: list[str] = []
    for suffix in (".local", ".manifest"):
        side = exe.with_name(exe.name + suffix)
        try:
            if side.exists():
                found.append(side.name)
        except OSError:
            found.append(side.name + " (unreadable)")
    if manifest and re.search(r"<file\s[^>]*name\s*=\s*[\"']" + re.escape(proxy_name) + r"[\"']", manifest, re.I):
        found.append("embedded manifest lists the file")
    return tuple(found)


def assess_proxy_load(exe: str | os.PathLike[str], proxy: str, extra_modules: Sequence[str | os.PathLike[str]] = (), *,
                      known_dlls: KnownDlls | Callable[[], KnownDlls] | None = None,
                      root: str | os.PathLike[str] | None = None,
                      proxy_file: str | os.PathLike[str] | None = None) -> ProxyEvidence:
    """Conservative static verdict for a proxy named ``proxy`` placed next to ``exe``. Reads only.

    ``extra_modules``: other DLLs of the game whose imports count too (those of a different
    bitness, or outside ``root`` when given, are ignored and reported in ``issues``).
    ``proxy_file``: the proxy DLL we intend to place; its bitness must match the executable.
    """
    name = normalize_proxy_name(proxy)
    if name is None:
        return ProxyEvidence(str(proxy), False, verdict="blocked", code="invalid-name",
                             detail="the proxy name is not a plain DLL file name")
    if name.startswith(("api-ms-win-", "ext-ms-")):
        return ProxyEvidence(name, False, verdict="blocked", code="api-set",
                             detail="API set names are resolved by the OS, never from the game folder")
    kd = known_dlls() if callable(known_dlls) else (known_dlls if known_dlls is not None else read_known_dlls())
    if kd.is_known(name):
        return ProxyEvidence(name, True, verdict="blocked", code="known-dll",
                             detail=f"{name} is a KnownDLL: always loaded from System32, a copy in the game folder is ignored")
    issues: list[str] = []
    if not kd.usable:
        issues.append(f"KnownDLLs unreadable ({kd.error or 'incomplete'})")
    elif name in (kd.names or ()):
        issues.append(f"{name} is listed in KnownDLLs but excluded by ExcludeFromKnownDlls")

    exe_path = Path(os.fspath(exe))
    try:
        exe_pe = parse_pe(exe_path)
    except PeError as e:
        return ProxyEvidence(name, False, verdict="unknown", code="unreadable-executable",
                             detail=f"cannot read the executable's imports: {e}",
                             issues=tuple(issues))
    issues += list(exe_pe.issues)
    if exe_pe.managed:
        issues.append("managed (.NET) executable: native import tables do not show what it loads")

    if proxy_file is not None:
        try:
            pf = parse_pe(proxy_file)
        except PeError as e:
            return ProxyEvidence(name, False, verdict="unknown", exe_bits=exe_pe.bits,
                                 code="unreadable-proxy",
                                 detail=f"cannot read the proxy file: {e}", issues=tuple(issues))
        if pf.bits != exe_pe.bits:
            return ProxyEvidence(name, False, verdict="blocked", exe_bits=exe_pe.bits, issues=tuple(issues),
                                 code="bitness-mismatch",
                                 detail=f"the proxy is {pf.bits}-bit but the game executable is {exe_pe.bits}-bit: Windows would refuse to load it")
        if pf.machine != exe_pe.machine:  # e.g. x64 vs arm64: ARM64EC/emulation rules are not modelled
            return ProxyEvidence(name, False, verdict="unknown", exe_bits=exe_pe.bits, issues=tuple(issues),
                                 code="machine-mismatch",
                                 detail=f"proxy machine {pf.machine_name} differs from executable {exe_pe.machine_name}; "
                                        "cross-architecture loading is not modelled")

    static: list[str] = []
    delayed: list[str] = []
    modules: list[tuple[Path, PeInfo]] = [(exe_path, exe_pe)]
    for m in extra_modules:
        mp = Path(os.fspath(m))
        if ".." in mp.parts or (root is not None and not _within(mp, Path(os.fspath(root)))):
            issues.append(f"ignored module outside the game folder: {mp.name}")
            continue
        try:
            info = parse_pe(mp)
        except PeError as e:
            issues.append(f"cannot read {mp.name}: {e}")
            continue
        if info.bits != exe_pe.bits:
            issues.append(f"ignored {mp.name}: {info.bits}-bit module cannot load into a {exe_pe.bits}-bit process")
            continue
        issues += [f"{mp.name}: {i}" for i in info.issues]
        modules.append((mp, info))
    for mp, info in modules:
        if name in info.imports:
            static.append(mp.name)
        if name in info.delay_imports:
            delayed.append(mp.name)

    redirect = redirection_evidence(exe_path, name, exe_pe.manifest)
    common = dict(known_dll=False, imported_by=tuple(static), delay_imported_by=tuple(delayed),
                  redirection=redirect, exe_bits=exe_pe.bits, issues=tuple(issues))
    if not (static or delayed):
        why = "no static or delay import of it was found"
        if not exe_pe.complete:
            why += " (but the import tables were malformed or incomplete)"
        return ProxyEvidence(name, verdict="unknown", code="no-name-reference", advisory=True,
                             detail=why + "; a dynamic LoadLibrary, a dependency of another module or another "
                                    "process could still load it", **common)
    how = "static import" if static else "delay-load import"
    if redirect:
        return ProxyEvidence(name, verdict="unknown", code="redirection", advisory=True,
                             detail=f"{how} found but DLL redirection evidence exists ({', '.join(redirect)})", **common)
    if not kd.usable:
        return ProxyEvidence(name, verdict="unknown", code="known-dlls-unreadable", advisory=True,
                             detail=f"{how} found but the KnownDLLs list could not be read", **common)
    return ProxyEvidence(name, verdict="loaded-by-name", code="name-reference",
                         detail=f"{how} by name in {', '.join(static + delayed)}: the search order would look in the game "
                                "folder unless the program restricts it or the name is an implicit KnownDLL. "
                                "Static evidence only, not an observed load", **common)
