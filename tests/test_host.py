"""The injectable Host: LinuxHost keeps 0.3.2 behavior, WindowsHost fails closed, Context routes through it.

Everything here uses fakes and temporary folders only and runs on Linux and Windows alike.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from xemfg.core import host as host_mod
from xemfg.core import platform as platform_mod
from xemfg.core.context import Context, ScriptedUI
from xemfg.core.host import (GameWritesBlocked, HostUnsupported, LinuxHost, ProxyLoadEvidence, WindowsHost,
                             WriteBlock, current_host)
from xemfg.core.plan import PlanError
from xemfg.core.platform import LauncherLocations, Paths

from fakes import FakeProcessTable


@pytest.fixture(autouse=True)
def isolated_windows_readers(monkeypatch):
    from xemfg.core.windows import steam_locate, nonsteam_discover, processes
    def locate(**kwargs):
        from xemfg.core.discovery.steam import find_steam
        install = find_steam(kwargs.get("extra", []))
        return SimpleNamespace(install=install, warnings=()) if install else None
    monkeypatch.setattr(steam_locate, "locate_steam", locate)
    monkeypatch.setattr(nonsteam_discover, "Win32Registry", nonsteam_discover.MemoryRegistry)
    monkeypatch.setattr(processes, "default_source", lambda: processes.StaticProcessSource(processes.ProcessSnapshot()))


def on(monkeypatch, platform: str) -> None:
    """Model `platform` as the process's OS (only xemfg's own seam is patched, never sys.platform)."""
    monkeypatch.setattr(host_mod, "native_platform", lambda: platform)


def fake_home(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
    return home


class RecordingHost:
    """A Host double that records calls; `name` decides Linux-only paths in Context."""

    writes_launch_options = True

    def __init__(self, tmp: Path, name: str = "linux", blocks: bool = False):
        self.name = name
        self.tmp = tmp
        self.blocks = blocks
        self.calls: list[tuple] = []

    def paths(self):
        self.calls.append(("paths",))
        return Paths(self.tmp / "cfg", self.tmp / "data", self.tmp / "cache")

    def launcher_locations(self):
        self.calls.append(("launcher_locations",))
        return LauncherLocations([self.tmp / "steam"])

    def detect_gpus(self):
        self.calls.append(("detect_gpus",))
        return ["gpu"]

    def driver_fsr(self, game):
        return None

    def game_processes(self, roots):
        return []

    def process_running(self, names):
        return False

    def write_preflight(self, targets):
        self.calls.append(("write_preflight", tuple(targets)))
        return [WriteBlock(t, "game-running", "a game runs") for t in targets] if self.blocks else []

    def proxy_load(self, exe, proxy, extra_modules):
        return ProxyLoadEvidence(proxy, False)


def ctx_for(world, **kw) -> Context:
    return Context(world.paths, world.locations(), ScriptedUI(), lambda: None, **kw)


# ------------------------------------------------------------------ selection


def test_current_host_follows_the_process_platform(monkeypatch):
    assert isinstance(current_host("win32"), WindowsHost)
    assert isinstance(current_host("linux"), LinuxHost)
    assert isinstance(current_host("darwin"), LinuxHost)  # 0.3.2 treated every non-Windows OS as Linux
    on(monkeypatch, "win32")
    assert current_host().name == "windows"
    on(monkeypatch, "linux")
    h = current_host(sysfs=Path("fake-sys"))
    assert h.name == "linux" and h.sysfs == Path("fake-sys")


def test_hosts_declare_name_and_launch_option_policy():
    assert (LinuxHost().name, LinuxHost().writes_launch_options) == ("linux", True)
    assert (WindowsHost().name, WindowsHost().writes_launch_options) == ("windows", False)
    assert LinuxHost().sysfs == Path("/sys")


# ------------------------------------------------------------------ LinuxHost == 0.3.2


def test_linux_paths_are_the_xdg_paths(monkeypatch, tmp_path):
    home = fake_home(monkeypatch, tmp_path)
    on(monkeypatch, "linux")
    want = Paths(home / ".config/xemfg", home / ".local/share/xemfg", home / ".cache/xemfg")
    assert LinuxHost().paths() == want == Paths.default()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "k"))
    assert Paths.default() == Paths(tmp_path / "c/xemfg", tmp_path / "d/xemfg", tmp_path / "k/xemfg")


def test_linux_launcher_locations_are_unchanged(monkeypatch, tmp_path):
    home = fake_home(monkeypatch, tmp_path)
    on(monkeypatch, "linux")
    data, conf = home / ".local/share", home / ".config"
    fs, ff = home / ".var/app/com.valvesoftware.Steam", home / ".var/app/io.github.Faugus.faugus-launcher"
    want = LauncherLocations(
        steam_roots=[data / "Steam", home / ".steam/steam", home / ".steam/root", fs / ".local/share/Steam"],
        faugus_data=[data / "faugus-launcher", ff / "data/faugus-launcher"],
        faugus_config=[conf / "faugus-launcher", ff / "config/faugus-launcher"],
    )
    assert LinuxHost().launcher_locations() == want == LauncherLocations.default()


def test_linux_gpu_detection_reads_the_given_sysfs(monkeypatch, tmp_path):
    from xemfg.core import gpu

    seen = []
    monkeypatch.setattr(gpu, "detect", lambda sysfs: seen.append(sysfs) or ["g"])
    assert LinuxHost(sysfs=tmp_path / "sys").detect_gpus() == ["g"]
    assert seen == [tmp_path / "sys"]


def test_linux_gpu_detection_on_a_plain_fake_sysfs(tmp_path):
    # no symlinks, so this also runs on Windows without symlink rights
    dev = tmp_path / "sys/class/drm/card0/device"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "device").write_text("0x7480\n")
    (dev / "boot_vga").write_text("1\n")
    [g] = LinuxHost(sysfs=tmp_path / "sys").detect_gpus()
    assert (g.vendor_id, g.device_id, g.card, g.boot_vga) == (0x1002, 0x7480, "card0", True)


def test_linux_process_running_reads_proc(tmp_path):
    proc = tmp_path / "proc"
    for pid, comm, cmd in (("12", "bash", b"/bin/bash\0"), ("34", "steamwebhelper", b"/x/steamwebhelper\0-a\0")):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "comm").write_text(comm + "\n")
        (proc / pid / "cmdline").write_bytes(cmd)
    (proc / "self").mkdir()
    assert platform_mod.linux_process_running(("steamwebhelper",), proc)
    assert not platform_mod.linux_process_running(("faugus",), proc)


def test_process_running_delegates_to_the_current_host(monkeypatch):
    seen = []
    monkeypatch.setattr(host_mod, "linux_process_running", lambda names: seen.append(names) or True)
    on(monkeypatch, "linux")
    assert platform_mod.process_running(("steam",)) is True and seen == [("steam",)]
    on(monkeypatch, "win32")
    assert platform_mod.process_running(("steam",)) is False


def test_linux_game_processes_use_the_injected_table(tmp_path):
    game_dir = tmp_path / "Game"
    game_dir.mkdir()
    procs = FakeProcessTable(tmp_path)
    inside = procs.add(["Game.exe"], exe=game_dir / "Game.exe")
    procs.add(["other"], exe=tmp_path / "elsewhere/other")
    procs.add(["foreign"], exe=game_dir / "x.exe", uid=1)  # another user's process is never ours
    assert LinuxHost(processes=procs).game_processes([game_dir]) == [inside]


def test_linux_driver_fsr_uses_the_game_prefix(monkeypatch, tmp_path):
    from xemfg.core import fsr4

    seen = []
    monkeypatch.setattr(fsr4, "driver_fsr", lambda prefix: seen.append(prefix) or None)
    LinuxHost().driver_fsr(SimpleNamespace(prefix=tmp_path / "pfx", library=None, appid=None))
    lib = tmp_path / "lib"
    (lib / "steamapps/compatdata/42/pfx").mkdir(parents=True)
    LinuxHost().driver_fsr(SimpleNamespace(prefix=None, library=lib, appid="42"))
    assert seen == [tmp_path / "pfx", lib / "steamapps/compatdata/42/pfx"]


def test_linux_host_never_blocks_writes_and_claims_no_load_evidence(tmp_path):
    assert LinuxHost().write_preflight([tmp_path / "dxgi.dll"]) == []
    ev = LinuxHost().proxy_load(tmp_path / "Game.exe", "dxgi.dll", [])
    assert ev.verdict == "unknown" and not ev.known_dll and ev.imported_by == ()


# ------------------------------------------------------------------ WindowsHost fails closed


def test_windows_paths_live_under_localappdata(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    on(monkeypatch, "win32")
    base = tmp_path / "LocalAppData/xemfg"
    assert WindowsHost().paths() == Paths(base / "config", base / "data", base / "cache") == Paths.default()


def test_windows_restrictive_queries_are_empty(monkeypatch):
    monkeypatch.setattr("xemfg.core.windows.steam_locate.locate_steam", lambda: None)
    on(monkeypatch, "win32")
    assert WindowsHost().launcher_locations() == LauncherLocations() == LauncherLocations.default()
    assert WindowsHost().detect_gpus() == []


@pytest.mark.parametrize("call", [
    lambda h, p: h.driver_fsr(SimpleNamespace(prefix=None, library=None, appid=None)),
])
def test_windows_permissive_queries_refuse(call, tmp_path):
    with pytest.raises(HostUnsupported, match="not available on Windows yet"):
        call(WindowsHost(), tmp_path)


def test_windows_write_preflight_blocks_every_target(tmp_path):
    targets = [tmp_path / "dxgi.dll", tmp_path / "OptiScaler.ini"]
    blocks = WindowsHost().write_preflight(targets)
    assert [b.path for b in blocks] == targets
    assert {b.reason for b in blocks} == {"native-windows-disabled"}
    assert WindowsHost().write_preflight([])  # nothing named still does not mean "allowed"


# ------------------------------------------------------------------ Context injection


def test_context_sysfs_hook_still_means_a_linux_host(world):
    procs = FakeProcessTable(world.tmp)
    ctx = ctx_for(world, sysfs=world.sysfs, processes=procs)
    assert isinstance(ctx.host, LinuxHost)
    assert ctx.host.sysfs == world.sysfs and ctx.host.processes is procs


def test_context_without_hooks_uses_the_process_host(world, monkeypatch):
    on(monkeypatch, "win32")
    assert isinstance(ctx_for(world).host, WindowsHost)
    on(monkeypatch, "linux")
    assert isinstance(ctx_for(world).host, LinuxHost)


def test_context_routes_gpus_through_the_host_once(world):
    h = RecordingHost(world.tmp)
    ctx = ctx_for(world, host=h, sysfs=world.sysfs)  # an explicit host wins over the sysfs hook
    assert ctx.host is h
    assert ctx.gpus() == ["gpu"] and ctx.gpus() == ["gpu"]
    assert h.calls.count(("detect_gpus",)) == 1


def test_context_default_builds_from_the_host(tmp_path):
    h = RecordingHost(tmp_path)
    ctx = Context.default(ScriptedUI(), host=h)
    assert ctx.host is h
    assert ctx.paths == Paths(tmp_path / "cfg", tmp_path / "data", tmp_path / "cache")
    assert ctx.locations == LauncherLocations([tmp_path / "steam"])
    assert not (tmp_path / "cfg").exists()  # building a context writes nothing


def test_running_hooks_keep_priority_and_windows_refuses_without_them(world):
    ctx = ctx_for(world, host=WindowsHost(), steam_running_fn=lambda: True, faugus_running_fn=lambda: True)
    assert ctx.steam_running() and ctx.faugus_running()
    bare = ctx_for(world, host=WindowsHost())
    with pytest.raises(HostUnsupported):
        bare.steam_running()
    with pytest.raises(HostUnsupported):
        bare.faugus_running()


def test_linux_context_keeps_the_running_checks(world, monkeypatch):
    from xemfg.core import context as context_mod

    monkeypatch.setattr(context_mod, "faugus_running", lambda: True)
    monkeypatch.setattr(context_mod, "steam_running", lambda steam: steam is not None)
    ctx = ctx_for(world, host=LinuxHost(sysfs=world.sysfs))
    assert ctx.faugus_running() is True
    assert ctx.steam_running() is True  # the world's Steam install was discovered and passed on


# ------------------------------------------------------------------ write gates


def test_require_game_writes(world, tmp_path):
    ok = ctx_for(world, host=RecordingHost(world.tmp))
    ok.require_game_writes([tmp_path / "dxgi.dll"])
    assert ok.game_write_blocks([tmp_path / "dxgi.dll"]) == []
    with pytest.raises(ValueError):
        ok.require_game_writes([])
    blocked = ctx_for(world, host=RecordingHost(world.tmp, blocks=True))
    with pytest.raises(GameWritesBlocked) as e:
        blocked.require_game_writes([tmp_path / "dxgi.dll"])
    assert isinstance(e.value, PlanError) and isinstance(e.value, HostUnsupported)
    assert [b.reason for b in e.value.blocks] == ["game-running"]


def test_windows_context_refuses_registry_pins_before_writing(world):
    import copy

    ctx = ctx_for(world, host=WindowsHost())
    loaded = ctx.registry  # reading stays allowed
    with pytest.raises(GameWritesBlocked, match="not available on Windows yet"):
        ctx.registry_snapshot_for()
    with pytest.raises(GameWritesBlocked):
        ctx.publish_registry(copy.deepcopy(loaded), b"{}")
    assert ctx.registry is loaded
    assert not world.paths.registry_file.exists()


def _unzip(archive: Path, dest: Path) -> None:
    import zipfile

    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(dest)


def _game_files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_windows_context_refuses_an_install_before_touching_the_game(world, monkeypatch):
    from fakes import TIER_FILES
    from fakeset import setup_sets
    from xemfg.core import cache as cache_mod
    from xemfg.core.ops import apply, install

    on(monkeypatch, "linux")  # prove the Context gate alone refuses, without the native interlock
    monkeypatch.setattr(cache_mod, "extract", _unzip)  # the fake sets are zips; no bsdtar/7z needed
    _, fetcher = setup_sets(world)
    root = world.steam_game("620", "Some Game", TIER_FILES["native"])
    before = _game_files(root)
    ctx = Context(world.paths, world.locations(), ScriptedUI(), lambda: fetcher, host=WindowsHost(),
                  steam_running_fn=lambda: False, faugus_running_fn=lambda: False,
                  processes=FakeProcessTable(world.tmp))
    game = ctx.resolve("620")
    preview = apply.build(ctx, game, apply.Request(), dry_run=True)
    assert preview.plan.staged  # pure preview is available even while writes are locked
    with pytest.raises(GameWritesBlocked):
        preview.plan.execute()
    with pytest.raises(GameWritesBlocked):
        install.install(ctx, game, apply.Request(), yes=True)
    assert _game_files(root) == before
    assert not (root / ".xemfg").exists()
    assert not world.paths.registry_file.exists()


def test_native_interlock_follows_the_real_platform(monkeypatch, tmp_path):
    on(monkeypatch, "linux")
    host_mod.ensure_native_game_writes(tmp_path / "x")
    on(monkeypatch, "win32")
    assert host_mod.native_game_writes_blocked()
    with pytest.raises(GameWritesBlocked) as e:
        host_mod.ensure_native_game_writes(tmp_path / "x")
    assert e.value.blocks == [WriteBlock(tmp_path / "x", "native-windows-disabled", host_mod.NATIVE_WINDOWS_DISABLED)]
    monkeypatch.setattr(host_mod, "NATIVE_WINDOWS_GAME_WRITES", True)  # the lever the safety gates will flip
    host_mod.ensure_native_game_writes(tmp_path / "x")


def test_the_native_interlock_ships_closed():
    assert host_mod.NATIVE_WINDOWS_GAME_WRITES is False


def test_core_modules_import_without_cycles():
    import subprocess
    import sys

    src = str(Path(host_mod.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src}
    for mod in ("xemfg.core.platform", "xemfg.core.host", "xemfg.core.state", "xemfg.core.context"):
        r = subprocess.run([sys.executable, "-c", f"import {mod}"], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


# ------------------------------------------------------------------ launcher-neutral: custom folders and standalone games


def test_windows_custom_folders_and_standalone_games_need_no_launcher(world, tmp_path, monkeypatch):
    from fakes import TIER_FILES, make_pe
    from xemfg.core.ops import apply
    from xemfg.core.models import Source

    on(monkeypatch, "win32")  # the real interlock too: nothing may reach a game folder
    library = tmp_path / "Games"
    world._files(library / "Solo", {"solo.exe": make_pe(size=4096), **TIER_FILES["native"]})
    standalone = tmp_path / "Elsewhere/Standalone"
    world._files(standalone, {"Standalone.exe": make_pe(size=4096), **TIER_FILES["native"]})
    before = {d: _game_files(d) for d in (library, standalone)}

    ctx = Context(world.paths, WindowsHost().launcher_locations(), ScriptedUI(), lambda: None, host=WindowsHost())
    assert ctx.locations == LauncherLocations()  # no Steam, Faugus or other launcher is required
    assert ctx.add_root(library)  # xemfg's own config is not a game write
    lib = ctx.library(refresh=True)
    assert lib.steam is None
    [solo] = lib.games
    assert solo.source == Source.ROOT and solo.exe == library / "Solo/solo.exe"
    assert solo.launch_target is None
    assert ctx.compat(solo).tier is not None  # read-only analysis works
    picked = ctx.resolve(str(standalone / "Standalone.exe"))  # a game outside every library
    assert picked.exe == standalone / "Standalone.exe" and picked.launch_target is None

    for game in (solo, picked):
        preview = apply.build(ctx, game, apply.Request(), dry_run=True)
        with pytest.raises(GameWritesBlocked):
            preview.plan.execute()
    assert {d: _game_files(d) for d in (library, standalone)} == before
    assert not world.paths.registry_file.exists()


def test_write_block_reasons_name_no_launcher():
    import typing

    reasons = typing.get_args(host_mod.WriteBlockReason)
    assert "launcher-updating" in reasons
    assert not [r for r in reasons if any(n in r for n in ("steam", "faugus", "epic", "gog", "ubisoft"))]


@pytest.fixture(autouse=True)
def deterministic_windows_gpus(monkeypatch):
    # Host safety tests must not depend on this machine's physical adapters.
    # Native adapter integration and partial diagnostics have dedicated tests.
    from xemfg.core.windows import gpu_win
    monkeypatch.setattr(gpu_win, "snapshot", lambda: SimpleNamespace(gpus=[], complete=True, error=None))
