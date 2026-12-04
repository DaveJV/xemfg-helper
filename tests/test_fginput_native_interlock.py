"""The INI-only FG input switch also refuses native-Windows writes before staging anything.

`test_fg_switch.py::test_ini_only_change_does_not_touch_state_or_registry` proves a switch can
mutate just OptiScaler.ini. This file repeats that exact scenario while modelling a native
Windows process, and checks every staged target (including the registry) is gated. Temporary
folders, fakes and a Linux-modelled process only: no real game files are touched.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xemfg.core import host as host_mod
from xemfg.core import ini
from xemfg.core.host import GameWritesBlocked, WindowsHost
from xemfg.core.ops import apply, install as ops
from xemfg.core.ops import fginput as sw

from fakes import TIER_FILES
from fakeset import make_ctx, setup_sets


@pytest.fixture(autouse=True)
def linux_process(monkeypatch):
    """Build the fixture as Linux would. Individual tests switch the seam to win32."""
    monkeypatch.setattr(host_mod, "native_platform", lambda: "linux")


def _unzip(archive: Path, dest: Path) -> None:
    import shutil

    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(dest)


def _add_windows_safe_gpu(world) -> None:
    """One AMD card without PCI-address folders (':', which Windows cannot create)."""
    dev = world.sysfs / "class/drm/card0/device"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "device").write_text("0x7480\n")
    (dev / "boot_vga").write_text("1\n")
    gc = dev / "ip_discovery/die/0/GC/0"
    gc.mkdir(parents=True)
    for name, value in (("major", 11), ("minor", 0), ("revision", 2)):
        (gc / name).write_text(f"{value}\n")


def _files_under(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def installed(world, tmp_path, monkeypatch):
    from xemfg.core import cache as cache_mod

    monkeypatch.setattr(cache_mod, "extract", _unzip)
    _add_windows_safe_gpu(world)
    _, fetcher = setup_sets(world)
    root = world.faugus_game("switch", "Switch Game", tmp_path / "Switch", TIER_FILES["native"],
                             launch_arguments="PROTON_DISABLE_NVAPI=1")
    ctx = make_ctx(world, fetcher)
    game = ctx.resolve("switch")
    assert ops.install(ctx, game, apply.Request(), yes=True).ok
    return world, ctx, game, root


def _snapshot(world, root: Path):
    return (_files_under(world.home) | _files_under(root), world.paths.registry_file.read_bytes())


def test_native_windows_blocks_the_existing_ini_only_switch(installed, monkeypatch):
    world, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=FSRFG30"))
    before = _snapshot(world, root)

    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    with pytest.raises(GameWritesBlocked) as e:
        sw.build_switch(ctx, game, "FSRFG")
    assert [block.path for block in e.value.blocks] == [path]
    with pytest.raises(GameWritesBlocked):
        sw.switch(ctx, game, "FSRFG", yes=True)

    assert _snapshot(world, root) == before
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "FSRFG30"


def test_native_windows_blocks_ini_state_and_registry_before_staging(installed, monkeypatch):
    world, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    state_path = root / ".xemfg/state.json"
    before = _snapshot(world, root)
    old_state = state_path.read_bytes()
    old_registry = world.paths.registry_file.read_bytes()

    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    with pytest.raises(GameWritesBlocked) as e:
        sw.build_switch(ctx, game, "FSRFG30")
    assert [block.path for block in e.value.blocks] == [
        path, state_path, world.paths.registry_file]
    with pytest.raises(GameWritesBlocked):
        sw.switch(ctx, game, "FSRFG30", yes=True)

    assert _snapshot(world, root) == before
    assert state_path.read_bytes() == old_state
    assert world.paths.registry_file.read_bytes() == old_registry
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "FSRFG"


def test_a_blocked_host_also_blocks_the_ini_only_switch(installed):
    world, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=FSRFG30"))
    before = _snapshot(world, root)
    ctx.host = WindowsHost()  # the native seam still models Linux

    with pytest.raises(GameWritesBlocked) as e:
        sw.build_switch(ctx, game, "FSRFG")
    assert [block.path for block in e.value.blocks] == [path]
    assert _snapshot(world, root) == before


def test_registry_pin_and_publish_refuse_native_windows_with_an_injected_host(installed, monkeypatch):
    world, ctx, game, root = installed
    registry = ctx.registry
    before = world.paths.registry_file.read_bytes()

    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    with pytest.raises(GameWritesBlocked):
        ctx.registry_snapshot_for(registry)
    with pytest.raises(GameWritesBlocked):
        ctx.publish_registry(registry, b"{}")

    assert world.paths.registry_file.read_bytes() == before
    assert ctx._registry is registry


def test_native_windows_keeps_a_noop_switch_read_only(installed, monkeypatch):
    world, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=fsrfg"))
    before = _snapshot(world, root)

    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    plan = sw.build_switch(ctx, game, "FSRFG")
    assert plan.empty
    assert sw.switch(ctx, game, "FSRFG", yes=True) is True

    assert _snapshot(world, root) == before
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == "fsrfg"
