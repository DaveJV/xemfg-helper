"""Focused tests for the conservative real-Windows readiness adapters.

Everything is synthetic (fake registry, snapshots, manifests and PE files) except
the opt-in, read-only Windows smoke tests at the end.  No process is modified,
no launcher/game/registry value is written and no setting is changed.
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

import pytest

from xemfg.core.discovery.steam import SteamInstall
from xemfg.core.windows import readiness as R
from xemfg.core.windows.dll_loading import KnownDlls, read_known_dlls
from xemfg.core.windows.processes import (
    PathStatus,
    ProcessInfo,
    ProcessSnapshot,
    RunState,
    StaticProcessSource,
)

BASE = 0x1000


# --------------------------------------------------------------------------- fixtures/helpers

def make_pe(imports=(), delays=(), *, bits=64, machine=None) -> bytes:
    """A minimal valid PE with one section holding the import/delay tables."""
    is64 = bits == 64
    machine = machine or (0x8664 if is64 else 0x14C)
    section = bytearray()
    imp_off = 0
    section += b"\0" * (20 * (len(imports) + 1))
    del_off = len(section)
    section += b"\0" * (32 * (len(delays) + 1)) if delays else b""
    names: dict[str, int] = {}
    for name in (*imports, *delays):
        if name not in names:
            names[name] = BASE + len(section)
            section += name.encode("latin-1") + b"\0"
    for i, name in enumerate(imports):
        struct.pack_into("<IIIII", section, imp_off + 20 * i, BASE, 0, 0, names[name], BASE)
    image_base = 0x140000000 if is64 else 0x400000
    for i, name in enumerate(delays):
        struct.pack_into("<8I", section, del_off + 32 * i, 1, names[name], 0, 0, 0, 0, 0, 0)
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
            13: (BASE + del_off, 32 * (len(delays) + 1)) if delays else (0, 0)}
    for i, (rva, size) in dirs.items():
        struct.pack_into("<II", opt, fixed + 8 * i, rva, size)
    dos = bytearray(0x40)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, len(opt), 0x2022)
    sect = struct.pack("<8sIIIIIIHHI", b".data", len(section), BASE, len(section), 0x400, 0, 0, 0, 0, 0xC0000040)
    head = bytes(dos) + coff + bytes(opt) + sect
    return head + b"\0" * (0x400 - len(head)) + bytes(section)


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def info(pid: int, name: str, path: str | None = None, status: PathStatus = PathStatus.OK) -> ProcessInfo:
    return ProcessInfo(pid, name, 0, path, status)


def snap(*procs: ProcessInfo, complete: bool = True, error: str = "") -> ProcessSnapshot:
    return ProcessSnapshot(list(procs), complete, error)


def game_dir(tmp_path: Path, exe: bytes | None = None) -> Path:
    root = tmp_path / "Game"
    write(root / "Game.exe", exe if exe is not None else make_pe(["winmm.dll"]))
    return root


# --------------------------------------------------------------------------- process identity

def test_unrelated_unreadable_process_is_ignored_when_scan_is_complete(tmp_path):
    game = game_dir(tmp_path)
    denied = info(10, "svchost.exe", None, PathStatus.ACCESS_DENIED)
    result = R.assess_game_processes(StaticProcessSource(snap(denied)), [game])
    assert result.state is RunState.NOT_RUNNING and result.allows_deployment
    assert result.suspect_names == ("game.exe",)
    assert result.ignored_unreadable == (denied,)


def test_matching_unreadable_process_is_unknown_not_absent(tmp_path):
    game = game_dir(tmp_path)
    denied = info(11, "GAME.EXE", None, PathStatus.ACCESS_DENIED)
    result = R.assess_game_processes(StaticProcessSource(snap(denied)), [game])
    assert result.state is RunState.UNKNOWN and not result.allows_deployment
    assert result.unresolved == (denied,)


def test_known_name_outside_the_folder_is_not_running(tmp_path):
    game = game_dir(tmp_path)
    outside = info(12, "Game.exe", str(tmp_path / "Elsewhere" / "Game.exe"))
    denied = info(13, "svchost.exe", None, PathStatus.ACCESS_DENIED)
    result = R.assess_game_processes(StaticProcessSource(snap(outside, denied)), [game])
    assert result.state is RunState.NOT_RUNNING


def test_incomplete_snapshot_is_unknown(tmp_path):
    game = game_dir(tmp_path)
    result = R.assess_game_processes(StaticProcessSource(snap(complete=False, error="cut short")), [game])
    assert result.state is RunState.UNKNOWN and not result.allows_deployment


def test_snapshot_failure_is_unknown(tmp_path):
    class Broken:
        def snapshot(self):
            raise OSError("Toolhelp failed")

    result = R.assess_game_processes(Broken(), [game_dir(tmp_path)])
    assert result.state is RunState.UNKNOWN and "failed" in result.reason


def test_incomplete_exe_scan_makes_unrelated_unreadable_processes_suspects(tmp_path, monkeypatch):
    game = game_dir(tmp_path)
    monkeypatch.setattr(R, "exe_names_under", lambda _dir: None)
    denied = info(14, "svchost.exe", None, PathStatus.ACCESS_DENIED)
    result = R.assess_game_processes(StaticProcessSource(snap(denied)), [game])
    assert result.state is RunState.UNKNOWN
    assert result.suspect_names is None and result.ignored_unreadable == ()


SHORT_ROOT = r"C:\PROGRA~1\Games\Foo"
LONG_ROOT = r"C:\Program Files\Games\Foo"
SHORT_EXE = SHORT_ROOT + r"\Foo.exe"
LONG_EXE = LONG_ROOT + r"\Foo.exe"


def alias_canon(path):
    key = R.normalize_path(path)
    for short, long in ((R.normalize_path(SHORT_EXE), R.normalize_path(LONG_EXE)),
                        (R.normalize_path(SHORT_ROOT), R.normalize_path(LONG_ROOT))):
        if key == short:
            return long
        if key.startswith(short + "\\"):
            return long + key[len(short):]
    return key


def test_8_3_alias_root_matches_long_process_path(tmp_path):
    proc = info(20, "Foo.exe", LONG_EXE)
    result = R.assess_game_processes(StaticProcessSource(snap(proc)), [SHORT_ROOT], canonicalize=alias_canon)
    assert result.state is RunState.RUNNING and result.matches == (proc,)


def test_unresolvable_alias_is_unknown_never_not_running():
    proc = info(21, "Foo.exe", LONG_EXE)
    result = R.assess_game_processes(StaticProcessSource(snap(proc)), [SHORT_ROOT],
                                      canonicalize=lambda _p: None)
    assert result.state is RunState.UNKNOWN and result.ambiguous == (proc,)


def test_no_install_folder_is_unknown():
    assert R.assess_game_processes(StaticProcessSource(snap()), []).state is RunState.UNKNOWN


# --------------------------------------------------------------------------- Steam app state

def steam_install(tmp_path: Path, *extra_libs: Path) -> SteamInstall:
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    libs = [root]
    for lib in extra_libs:
        (lib / "steamapps").mkdir(parents=True)
        libs.append(lib)
    return SteamInstall(root, libs)


def write_manifest(lib: Path, appid: str, **fields) -> None:
    body = "".join(f'\t\t"{key}"\t\t"{value}"\n' for key, value in {"appid": appid, **fields}.items())
    (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(
        '"AppState"\n{\n' + body + "}\n", encoding="utf-8")


def test_steam_fully_installed_idle_is_stable(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "100", StateFlags=4)
    result = R.assess_steam_app(install, "100")
    assert result.state is R.SteamState.STABLE and result.allows_deployment


def test_steam_app_running_bit_overrides_files_stable(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "101", StateFlags=4 | 64)
    result = R.assess_steam_app(install, "101")
    assert result.app is not None and result.app.files_stable  # the old reader called this stable
    assert result.state is R.SteamState.RUNNING and not result.allows_deployment


def test_steam_unknown_flag_bits_are_unknown(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "102", StateFlags=4 | 8192)
    assert R.assess_steam_app(install, "102").state is R.SteamState.UNKNOWN


def test_steam_pending_update_is_updating(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "103", StateFlags=4 | 2)
    assert R.assess_steam_app(install, "103").state is R.SteamState.UPDATING


def test_steam_damaged_install_is_damaged(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "104", StateFlags=4 | 32)
    assert R.assess_steam_app(install, "104").state is R.SteamState.DAMAGED


def test_steam_incomplete_counter_pair_is_unknown(tmp_path):
    install = steam_install(tmp_path)
    write_manifest(install.root, "105", StateFlags=4, BytesToDownload=100)
    assert R.assess_steam_app(install, "105").state is R.SteamState.UNKNOWN


def test_steam_missing_manifest_is_unknown(tmp_path):
    install = steam_install(tmp_path)
    assert R.assess_steam_app(install, "106").state is R.SteamState.UNKNOWN


def test_steam_duplicate_manifests_are_unknown(tmp_path):
    lib2 = tmp_path / "Library2"
    install = steam_install(tmp_path, lib2)
    write_manifest(install.root, "107", StateFlags=4)
    write_manifest(lib2, "107", StateFlags=4)
    result = R.assess_steam_app(install, "107")
    assert result.state is R.SteamState.UNKNOWN and "2 appmanifests" in result.reason


def test_steam_invalid_appid_and_missing_install_are_unknown(tmp_path):
    install = steam_install(tmp_path)
    assert R.assess_steam_app(install, "..\\x").state is R.SteamState.UNKNOWN
    assert R.assess_steam_app(None, "100").state is R.SteamState.UNKNOWN


# --------------------------------------------------------------------------- KnownDLLs

class FakeKey:
    def __init__(self, values=(), exclude=None):
        self.values = list(values)
        self.exclude = exclude


class FakeWinreg:
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 0x20019
    KEY_WOW64_32KEY = 0x0200
    KEY_WOW64_64KEY = 0x0100

    def __init__(self, keys=None, denied=()):
        self.keys = keys or {}
        self.denied = set(denied)
        self.opened: list[tuple] = []
        self.closed = 0

    def OpenKey(self, hive, path, reserved, access):
        self.opened.append((hive, path, access))
        if path in self.denied:
            raise PermissionError("denied")
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self.keys[path]

    def EnumValue(self, key, index):
        if index >= len(key.values):
            raise OSError(259, "no more items")
        return key.values[index]

    def QueryValueEx(self, key, name):
        if key.exclude is None:
            raise FileNotFoundError(name)
        return key.exclude

    def CloseKey(self, key):
        self.closed += 1


def fake_registry(*, base=None, exclude=None, known32=None, deny32=False, deny_exclude=False):
    base = base if base is not None else [("kernel32", "kernel32.dll", 1),
                                          ("DXGI", "DXGI.dll", 1)]
    keys = {
        R.KNOWN_DLLS_KEY: FakeKey(base),
        R.SESSION_MANAGER_KEY: FakeKey((), exclude),
    }
    if known32 is not None:
        keys[R.KNOWN_DLLS32_KEY] = FakeKey(known32)
    denied = {R.KNOWN_DLLS32_KEY} if deny32 else set()
    if deny_exclude:
        denied.add(R.SESSION_MANAGER_KEY)
    return FakeWinreg(keys, denied)


def test_known_dlls_64_reads_the_64_view_read_only():
    reg = fake_registry()
    view = R.read_known_dlls_view(64, winreg=reg)
    assert view.usable and view.registry_view == "64"
    assert view.names == frozenset({"kernel32.dll", "dxgi.dll"})
    assert R.KNOWN_DLLS32_KEY not in [path for _hive, path, _access in reg.opened]
    for _hive, _path, access in reg.opened:
        assert access & R.KEY_WOW64_64KEY and not access & R.KEY_WOW64_32KEY
        assert access & 0x2 == 0 and access & 0x4 == 0  # no SET_VALUE / CREATE_SUB_KEY


def test_known_dlls_32_reads_the_32_view_and_unions_known_dlls32():
    reg = fake_registry(known32=[("extra", "extra.dll", 1)])
    view = R.read_known_dlls_view(32, winreg=reg)
    assert view.usable and view.registry_view == "32"
    assert view.names == frozenset({"kernel32.dll", "dxgi.dll", "extra.dll"})
    assert R.KNOWN_DLLS32_KEY in view.source_keys
    for _hive, path, access in reg.opened:
        if path in (R.KNOWN_DLLS_KEY, R.KNOWN_DLLS32_KEY):
            assert access & R.KEY_WOW64_32KEY and not access & R.KEY_WOW64_64KEY


def test_known_dlls_32_without_known_dlls32_is_still_usable():
    reg = fake_registry()
    view = R.read_known_dlls_view(32, winreg=reg)
    assert view.usable and R.KNOWN_DLLS32_KEY not in view.source_keys


def test_known_dlls_32_unreadable_known_dlls32_is_unusable():
    reg = fake_registry(deny32=True)
    view = R.read_known_dlls_view(32, winreg=reg)
    assert not view.usable and not view.known.complete


def test_unexpected_value_type_fails_closed_but_keeps_read_names():
    reg = fake_registry(base=[("kernel32", "kernel32.dll", 1), ("odd", "odd.dll", 3)])
    view = R.read_known_dlls_view(64, winreg=reg)
    assert not view.usable and view.is_known("kernel32.dll")


def test_unreadable_exclusions_keep_names_but_make_the_view_unusable():
    reg = fake_registry(deny_exclude=True)
    view = R.read_known_dlls_view(64, winreg=reg)
    assert not view.usable and view.is_known("kernel32.dll")


def test_exclusions_are_applied():
    reg = fake_registry(exclude=("DXGI.dll", 7))
    view = R.read_known_dlls_view(64, winreg=reg)
    assert view.usable and not view.is_known("dxgi.dll") and view.is_known("kernel32.dll")


def test_view_matches_existing_reader_for_the_default_64_view():
    reg = fake_registry(exclude=("dxgi.dll", 7))
    ours = R.read_known_dlls_view(64, winreg=reg).known
    existing = read_known_dlls(reg)
    assert (ours.names, ours.excluded, ours.complete) == (
        existing.names, existing.excluded, existing.complete)


def test_unsupported_bitness_is_unusable():
    view = R.read_known_dlls_view(16)
    assert not view.usable and view.names is None


# --------------------------------------------------------------------------- proxy loading

KD = KnownDlls(frozenset({"kernel32.dll", "dxgi.dll"}), frozenset(), True, "")


def test_known_dll_is_blocked_before_reading_the_executable(tmp_path):
    result = R.assess_proxy(tmp_path / "missing.exe", "KERNEL32", known_dlls=KD)
    assert result.state is R.ProxyState.BLOCKED and result.known_dll
    assert not result.runtime_load and not result.allows_deployment
    assert result.code == "known-dll" and result.conflict and not result.advisory


def test_static_import_is_name_reference_only_and_never_runtime_proof(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["winmm.dll"]))
    result = R.assess_proxy(exe, "winmm", known_dlls=KD)
    assert result.state is R.ProxyState.NAME_REFERENCE_ONLY
    assert result.static_name_reference and not result.runtime_load
    # A direct import is diagnostic detail, not an eligibility gate: the name can still be
    # loaded dynamically or by a dependency, so the absence or presence of the import never
    # decides whether the install may proceed.
    assert result.allows_deployment and not result.conflict


def test_delay_import_is_reported_as_name_reference(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe([], ["d3d11.dll"]))
    result = R.assess_proxy(exe, "d3d11", known_dlls=KD)
    assert result.state is R.ProxyState.NAME_REFERENCE_ONLY
    assert result.delay_imported_by == ("g.exe",) and not result.imported_by


def test_not_imported_is_unknown_never_safe(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["kernel32.dll"]))
    result = R.assess_proxy(exe, "winmm", known_dlls=KD)
    assert result.state is R.ProxyState.UNKNOWN and not result.allows_deployment
    # Missing direct-import evidence is advisory, not a positive conflict: a dynamic LoadLibrary or
    # a dependency of another module can still load the name.
    assert result.advisory and result.code == "no-name-reference" and not result.conflict


def test_advisory_evidence_does_not_block_deployment_policy():
    advisory = R.ProxyReadiness("winmm.dll", R.ProxyState.UNKNOWN, "not imported directly", advisory=True)
    summary = R.deployment_ready(_not_running(), _stable(), [advisory])
    assert summary.allowed and summary.blocks == ()
    assert summary.advisory_notes and "not imported directly" in summary.advisory_notes[0]


def test_proxy_bitness_mismatch_is_blocked(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["winmm.dll"], bits=64))
    proxy = write(tmp_path / "p.dll", make_pe(bits=32))
    result = R.assess_proxy(exe, "winmm", proxy_file=proxy, known_dlls=KD)
    assert result.state is R.ProxyState.BLOCKED and "32-bit" in result.reason


def test_redirection_evidence_is_unknown(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["winmm.dll"]))
    (tmp_path / "g.exe.local").mkdir()
    result = R.assess_proxy(exe, "winmm", known_dlls=KD)
    assert result.state is R.ProxyState.UNKNOWN and result.redirection
    assert result.advisory and result.code == "redirection" and not result.conflict


def test_runtime_probe_inside_the_game_folder_is_affirmative(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["kernel32.dll"]))
    result = R.assess_proxy(exe, "winmm", known_dlls=KD, root=tmp_path,
                            runtime_probe=lambda _e, _n: str(tmp_path / "winmm.dll"))
    assert result.state is R.ProxyState.RUNTIME_LOADED and result.runtime_load
    assert result.allows_deployment


def test_runtime_probe_outside_the_game_folder_is_not_a_runtime_load(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["kernel32.dll"]))
    result = R.assess_proxy(exe, "winmm", known_dlls=KD, root=tmp_path,
                            runtime_probe=lambda _e, _n: r"C:\Windows\System32\winmm.dll")
    assert not result.runtime_load and result.state is R.ProxyState.UNKNOWN


def test_runtime_probe_exception_is_unknown(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["kernel32.dll"]))

    def broken(_exe, _name):
        raise RuntimeError("observer failed")

    result = R.assess_proxy(exe, "winmm", known_dlls=KD, root=tmp_path, runtime_probe=broken)
    assert result.state is R.ProxyState.UNKNOWN and any("probe failed" in i for i in result.issues)


def test_runtime_evidence_conflicting_with_knowndll_is_unknown(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["kernel32.dll"]))
    result = R.assess_proxy(exe, "kernel32", known_dlls=KD, root=tmp_path,
                            runtime_probe=lambda _e, _n: str(tmp_path / "kernel32.dll"))
    assert result.state is R.ProxyState.UNKNOWN and not result.runtime_load


def test_32bit_executable_uses_the_32bit_registry_view(tmp_path):
    exe = write(tmp_path / "g32.exe", make_pe(["winmm.dll"], bits=32))
    reg = fake_registry()
    result = R.assess_proxy(exe, "winmm", winreg=reg)
    assert result.state is R.ProxyState.NAME_REFERENCE_ONLY and result.exe_bits == 32
    base_access = [access for _hive, path, access in reg.opened if path == R.KNOWN_DLLS_KEY]
    assert base_access and all(a & R.KEY_WOW64_32KEY for a in base_access)


def test_unreadable_knowndlls_turns_a_static_import_into_unknown(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["winmm.dll"]))
    reg = FakeWinreg({}, denied={R.KNOWN_DLLS_KEY})
    result = R.assess_proxy(exe, "winmm", winreg=reg)
    assert result.state is R.ProxyState.UNKNOWN and not result.known_dlls_usable
    assert result.advisory and result.code == "known-dlls-unreadable"


def test_unreadable_executable_evidence_stays_a_conflict(tmp_path):
    result = R.assess_proxy(tmp_path / "missing.exe", "winmm", known_dlls=KD)
    assert result.state is R.ProxyState.UNKNOWN
    assert result.code == "unreadable-executable" and result.conflict and not result.advisory


def test_knowndlls_view_for_the_wrong_bitness_is_refused(tmp_path):
    exe = write(tmp_path / "g.exe", make_pe(["winmm.dll"], bits=64))
    wrong = R.read_known_dlls_view(32, winreg=fake_registry())
    result = R.assess_proxy(exe, "winmm", known_dlls=wrong)
    assert result.state is R.ProxyState.UNKNOWN and "64-bit" in result.reason


# --------------------------------------------------------------------------- non-Steam launchers

def test_store_client_absence_is_not_stable_evidence():
    result = R.assess_launcher("epic", snapshot=snap())
    assert result.state is R.LauncherState.UNKNOWN and not result.allows_deployment
    assert "does not prove" in result.reason


def test_running_store_client_is_updating():
    proc = info(30, "EpicGamesLauncher.exe", r"C:\Epic\EpicGamesLauncher.exe")
    result = R.assess_launcher("epic", snapshot=snap(proc))
    assert result.state is R.LauncherState.UPDATING and result.client_running


def test_incomplete_process_list_is_unknown():
    result = R.assess_launcher("gog", snapshot=snap(complete=False, error="cut short"))
    assert result.state is R.LauncherState.UNKNOWN


def test_explicit_updater_evidence_can_affirm_idle():
    result = R.assess_launcher("ea", snapshot=snap(),
                               updater_probe=lambda _src: R.UpdaterEvidence(True, "test-observer"))
    assert result.state is R.LauncherState.STABLE and result.allows_deployment
    assert result.evidence_source == "test-observer"


def test_updater_probe_failure_is_unknown():
    def broken(_src):
        raise OSError("probe failed")

    result = R.assess_launcher("battlenet", snapshot=snap(), updater_probe=broken)
    assert result.state is R.LauncherState.UNKNOWN


def test_standalone_folder_needs_no_launcher():
    for source in ("root", "path"):
        result = R.assess_launcher(source, snapshot=snap())
        assert result.state is R.LauncherState.NOT_APPLICABLE and result.allows_deployment


def test_unknown_source_and_steam_are_unknown():
    assert R.assess_launcher("mystery", snapshot=snap()).state is R.LauncherState.UNKNOWN
    steam = R.assess_launcher("steam", snapshot=snap())
    assert steam.state is R.LauncherState.UNKNOWN and "assess_steam_app" in steam.reason


def test_launcher_client_table_covers_the_reviewed_store_sources():
    assert set(R.LAUNCHER_CLIENTS) == {"epic", "gog", "ubisoft", "battlenet", "ea"}
    assert "epicgameslauncher.exe" in R.LAUNCHER_CLIENTS["epic"]
    assert "galaxyclient helper.exe" in R.LAUNCHER_CLIENTS["gog"]
    deploy = Path(__file__).resolve().parents[1] / "src/xemfg/core/windows/deploy.py"
    if deploy.exists():
        import ast

        tree = ast.parse(deploy.read_text(encoding="utf-8"))
        literal = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(getattr(target, "id", "") == "LAUNCHER_CLIENTS" for target in node.targets)
        )
        assert {key: frozenset(value) for key, value in literal.items()} == R.LAUNCHER_CLIENTS


# --------------------------------------------------------------------------- aggregate policy

def _not_running() -> R.ProcessReadiness:
    return R.ProcessReadiness(RunState.NOT_RUNNING, "no process runs from the install folder")


def _stable() -> R.LauncherReadiness:
    return R.LauncherReadiness(R.LauncherState.STABLE, "epic", "idle affirmed")


def _proxy(state: R.ProxyState) -> R.ProxyReadiness:
    return R.ProxyReadiness("winmm.dll", state, "test")


def test_summary_allows_only_when_every_domain_affirms():
    ready = R.deployment_ready(_not_running(), _stable(), [_proxy(R.ProxyState.RUNTIME_LOADED)])
    assert ready.allowed and ready.blocks == ()


def test_summary_ignores_static_name_reference_and_blocks_missing_evidence():
    reference = R.deployment_ready(_not_running(), _stable(), [_proxy(R.ProxyState.NAME_REFERENCE_ONLY)])
    assert reference.allowed and reference.blocks == ()
    missing = R.deployment_ready(None, None)
    assert not missing.allowed and len(missing.blocks) == 2


# --------------------------------------------------------------------------- optional real smoke

win32_only = pytest.mark.skipif(sys.platform != "win32", reason="real Win32 evidence needs Windows")


@win32_only
def test_smoke_real_process_snapshot_is_complete_and_usable(tmp_path):
    from xemfg.core.windows.processes import Win32ProcessSource

    snapshot = Win32ProcessSource().snapshot()
    assert snapshot.complete and snapshot.processes
    result = R.assess_game_processes(StaticProcessSource(snapshot), [tmp_path],
                                     names={"__xemfg_readiness_smoke__.exe"})
    assert result.state in (RunState.NOT_RUNNING, RunState.RUNNING)


@win32_only
def test_smoke_real_knowndlls_view_is_usable():
    view = R.read_known_dlls_view(64)
    assert view.usable and view.names
    assert "kernel32.dll" in view.names


@win32_only
def test_smoke_real_steam_locate_is_read_only():
    from xemfg.core.windows.steam_locate import locate_steam

    located = locate_steam()
    if located is not None:
        assert (located.root / "steamapps").is_dir()
        assert all(lib.is_dir() for lib in located.libraries if lib.exists())
