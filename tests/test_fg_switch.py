"""The dedicated INI-only FG input switch: state/registry/INI transaction, gates and ownership."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from xemfg.core import ini
from xemfg.core import plan as plan_mod
from xemfg.core.fginput import DLSSG, FSRFG, FSRFG30, UPSCALER, PairingEvidence
from xemfg.core.iniownership import OwnedKey
from xemfg.core.ops import apply, install as ops
from xemfg.core.ops import fginput as sw
from xemfg.core.ops.common import OpError
from xemfg.core.plan import PlanError, StalePlanError
from xemfg.core.registry import Registry
from xemfg.core.state import GameState

from fakepe import make_dll
from fakes import RESHADE_DLL, TIER_FILES, symlink_or_skip
from fakeset import make_ctx, setup_sets

FIXED_TIME = "2026-01-01T00:00:00"


def dlss_files() -> dict[str, bytes]:
    return {
        "nvngx_dlssg.dll": make_dll("310.2.0.0", b"dlssg"),
        "sl.interposer.dll": make_dll("2.4.0.0", b"sl"),
        "sl.dlss_g.dll": make_dll("2.4.0.0", b"slg"),
        "sl.reflex.dll": make_dll("2.4.0.0", b"reflex"),
    }


@pytest.fixture
def installed(world, tmp_path):
    m, fetcher = setup_sets(world)
    root = world.faugus_game("switch", "Switch Game", tmp_path / "Switch",
                             {**TIER_FILES["native"], **dlss_files()},
                             launch_arguments="PROTON_DISABLE_NVAPI=1")
    ctx = make_ctx(world, fetcher)
    game = ctx.resolve("switch")
    assert ops.install(ctx, game, apply.Request(), yes=True).ok
    return world, m, fetcher, ctx, game, root


def files_under(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def assert_no_binary_or_launch_changes(world, root: Path, before: dict[str, bytes],
                                       before_launch: str) -> None:
    after = files_under(root)
    ignored = {"OptiScaler.ini", ".xemfg/state.json", ".xemfg/state.v1.json"}
    assert {k: v for k, v in after.items() if k not in ignored and not k.startswith(".xemfg/backups/")} == \
           {k: v for k, v in before.items() if k not in ignored and not k.startswith(".xemfg/backups/")}
    assert world.faugus_entry("switch")["launch_arguments"] == before_launch


def to_v1(world, root: Path) -> tuple[bytes, bytes]:
    """Rewrite the managed metadata the way xemfg 0.1 wrote it."""
    state_path = root / ".xemfg/state.json"
    data = json.loads(state_path.read_text())
    for key in ("components", "gpu"):
        data.pop(key, None)
    data["schema"] = 1
    for item in data.get("history", []):
        item.pop("components", None)
    state_path.write_text(json.dumps(data))

    reg_path = world.paths.registry_file
    registry = json.loads(reg_path.read_text())
    registry["schema"] = 1
    for entry in registry["installs"].values():
        entry.pop("components", None)
    reg_path.write_text(json.dumps(registry))
    return state_path.read_bytes(), reg_path.read_bytes()


def state_of(root: Path) -> GameState:
    state = GameState.load(root)
    assert state is not None
    return state


def registry_of(world) -> Registry:
    return Registry.load(world.paths.registry_file)


def verified_pairing(*_args, **_kwargs) -> PairingEvidence:
    return PairingEvidence(id="v1.7.2", verified=True, mfgu_version="v1.7.2",
                           optiscaler_version="mfgunlocker-v1.7.2",
                           nightly_version="nightly-20261122",
                           digests=(("nightly", "a" * 64), ("optiscaler", "b" * 64), ("mfgu", "c" * 64)))


# ---------------------------------------------------------------- successful switch


def test_switch_changes_only_fginput_and_matching_metadata(installed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    unrelated = "; user note\r\n[Custom]\r\nKeep  =  two spaces\r\n"
    ini.write_text(path, ini.read_text(path).replace("[Spoofing]", unrelated + "\r\n[Spoofing]"))
    before = files_under(root)
    before_launch = world.faugus_entry("switch")["launch_arguments"]
    fsr4 = (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes()
    proxy = (root / "dxgi.dll").read_bytes()
    assert sw.switch(ctx, game, FSRFG30, yes=True) is True

    text = ini.read_text(path)
    settings = ini.Ini(text)
    assert unrelated in text  # unrelated keys and comments stay byte-for-byte
    assert settings.get("FrameGen", "FGInput") == FSRFG30
    assert settings.get("FrameGen", "FGOutput") == "XeFG"
    assert settings.get("FSR", "Fsr4GpuSupport") == "2"  # untouched FSR4 key
    assert (root / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll").read_bytes() == fsr4
    assert (root / "dxgi.dll").read_bytes() == proxy

    state = state_of(root)
    assert state.options["fg_input"] == FSRFG30
    assert state.ini.keys["FrameGen"]["FGInput"] == FSRFG30
    assert state.set == "t1"
    assert registry_of(world).get("faugus:switch").options["fg_input"] == FSRFG30
    assert_no_binary_or_launch_changes(world, root, before, before_launch)


def test_switch_to_dlssg_adopts_scoped_spoof_keys(installed, monkeypatch):
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    assert sw.switch(ctx, game, "dlsSG", yes=True) is True

    settings = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert settings.get("FrameGen", "FGInput") == DLSSG
    assert settings.get("Spoofing", "Dxgi") == "false"
    assert settings.get("Spoofing", "StreamlineSpoofing") == "true"
    assert settings.get("FSR", "Fsr4GpuSupport") == "2"

    state = state_of(root)
    records = [OwnedKey(**r) for r in state.ini.spoof_ownership]
    assert [(r.section, r.key, r.original, r.last_write) for r in records] == [
        ("Spoofing", "StreamlineSpoofing", None, "true")]
    # Dxgi=false was already there before xemfg owned the key, so it is not adopted.
    assert "Dxgi" not in state.ini.keys.get("Spoofing", {})
    assert state.ini.keys["Spoofing"]["StreamlineSpoofing"] == "true"
    assert state.ini.original["Spoofing"]["StreamlineSpoofing"] is None
    assert registry_of(world).get("faugus:switch").options["fg_input"] == DLSSG


def test_route_exit_restores_only_owned_spoof_keys(installed, monkeypatch):
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    assert sw.switch(ctx, game, DLSSG, yes=True)
    assert sw.switch(ctx, game, FSRFG, yes=True)

    settings = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert settings.get("FrameGen", "FGInput") == FSRFG
    assert settings.get("Spoofing", "Dxgi") == "false"  # legacy value, never adopted
    assert settings.get("Spoofing", "StreamlineSpoofing") is None
    state = state_of(root)
    assert state.ini.spoof_ownership == []
    assert "StreamlineSpoofing" not in state.ini.keys.get("Spoofing", {})
    assert "StreamlineSpoofing" not in state.ini.original.get("Spoofing", {})


def test_edit_of_owned_spoof_key_releases_ownership(installed, monkeypatch):
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    assert sw.switch(ctx, game, DLSSG, yes=True)

    path = root / "OptiScaler.ini"
    edited = ini.Ini(ini.read_text(path))
    edited.set("Spoofing", "StreamlineSpoofing", "false")
    ini.write_text(path, edited.text())

    plan = sw.build_switch(ctx, game, FSRFG)
    assert any("ownership released" in w for w in plan.warnings)
    assert sw.switch(ctx, game, FSRFG, yes=True)
    settings = ini.Ini(ini.read_text(path))
    assert settings.get("Spoofing", "StreamlineSpoofing") == "false"  # user's edit kept
    state = state_of(root)
    assert state.ini.spoof_ownership == []
    assert "StreamlineSpoofing" not in state.ini.keys.get("Spoofing", {})


def test_unverified_pairing_allows_manual_dlssg_without_spoofing(installed):
    world, m, f, ctx, game, root = installed
    plan = sw.build_switch(ctx, game, DLSSG)
    assert any("pairing is not verified" in w for w in plan.warnings)
    assert sw.switch(ctx, game, DLSSG, yes=True)
    settings = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert settings.get("FrameGen", "FGInput") == DLSSG
    assert settings.get("Spoofing", "StreamlineSpoofing") is None
    state = state_of(root)
    assert state.ini.spoof_ownership == []


def test_uncertain_vendor_does_not_add_spoof_keys(installed, monkeypatch):
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    ctx._gpus = []  # no render adapter selected/resolved
    plan = sw.build_switch(ctx, game, DLSSG)
    assert any("vendor is not resolved" in w for w in plan.warnings)
    assert sw.switch(ctx, game, DLSSG, yes=True)
    settings = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert settings.get("FrameGen", "FGInput") == DLSSG
    assert settings.get("Spoofing", "StreamlineSpoofing") is None
    assert state_of(root).ini.spoof_ownership == []


# ---------------------------------------------------------------- no-op and metadata


def test_ini_only_change_does_not_touch_state_or_registry(installed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    state_path = root / ".xemfg/state.json"
    registry_path = world.paths.registry_file
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=FSRFG30"))
    old_state, old_registry = state_path.read_bytes(), registry_path.read_bytes()

    plan = sw.build_switch(ctx, game, FSRFG)
    assert [write.path for write in plan.staged] == [path]
    plan.execute(root / ".xemfg")

    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == FSRFG
    assert state_path.read_bytes() == old_state
    assert registry_path.read_bytes() == old_registry


def test_noop_keeps_live_spelling_and_writes_nothing(installed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    text = ini.read_text(path).replace("FGInput=FSRFG", "FGInput=fsrfg")
    ini.write_text(path, text)
    before = files_under(root)

    plan = sw.build_switch(ctx, game, FSRFG)
    assert plan.empty
    assert sw.switch(ctx, game, FSRFG, yes=True) is True
    assert files_under(root) == before
    settings = ini.Ini(ini.read_text(path))
    assert settings.get("FrameGen", "FGInput") == "fsrfg"  # spelling preserved


@pytest.mark.parametrize("changed", ["state", "registry"])
def test_change_to_unwritten_metadata_still_invalidates_preview(installed, changed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    ini.write_text(path, ini.read_text(path).replace("FGInput=FSRFG", "FGInput=FSRFG30"))
    plan = sw.build_switch(ctx, game, FSRFG)
    assert [write.path for write in plan.staged] == [path]  # state/registry are not being written

    target = {"state": root / ".xemfg/state.json", "registry": world.paths.registry_file}[changed]
    target.write_bytes(target.read_bytes().replace(b'"fg_input": "FSRFG"', b'"fg_input": "Upscaler"'))
    changed_bytes = target.read_bytes()

    with pytest.raises(StalePlanError):
        plan.execute(root / ".xemfg")

    assert target.read_bytes() == changed_bytes
    assert ini.Ini(ini.read_text(path)).get("FrameGen", "FGInput") == FSRFG30


def test_registry_overlay_is_not_lost(installed):
    world, m, f, ctx, game, root = installed
    cached = ctx.registry  # prime the stale cache
    assert cached.get("faugus:switch") is not None
    on_disk = json.loads(world.paths.registry_file.read_text())
    on_disk["installs"]["faugus:switch"]["options"]["fg_input"] = UPSCALER
    on_disk["installs"]["faugus:switch"]["previous_sets"] = ["older"]
    on_disk["installs"]["unrelated:game"] = {
        "key": "unrelated:game", "title": "Other", "source": "root", "exe": "/other/game.exe",
        "exe_dir": "/other", "exe_sha256": None, "set": "old", "options": {"fg_input": FSRFG},
        "files": {}, "status": "installed", "previous_sets": ["older2"], "installed_at": FIXED_TIME,
        "updated_at": FIXED_TIME, "components": {},
    }
    world.paths.registry_file.write_text(json.dumps(on_disk, indent=2) + "\n")

    assert sw.switch(ctx, game, FSRFG, yes=True) is True
    reg = registry_of(world)
    target = reg.get("faugus:switch")
    assert target.options["fg_input"] == FSRFG
    assert target.previous_sets == ["older"]
    unrelated = reg.get("unrelated:game")
    assert unrelated is not None and unrelated.options == {"fg_input": FSRFG}
    assert unrelated.previous_sets == ["older2"]
    assert ctx._registry is not None and ctx._registry.get("unrelated:game") is not None


def test_preview_is_read_only_and_has_no_disk_callback(installed):
    world, m, f, ctx, game, root = installed
    before = files_under(world.home) | files_under(root)
    plan = sw.build_switch(ctx, game, FSRFG30)
    assert plan.after == []  # state/registry/INI all go through the journal, not callbacks
    assert any(write.note == "FGInput" for write in plan.staged)
    assert files_under(world.home) | files_under(root) == before


def test_missing_registry_is_rebuilt_from_state(installed):
    world, m, f, ctx, game, root = installed
    world.paths.registry_file.unlink()
    assert sw.switch(ctx, game, FSRFG30, yes=True) is True
    entry = registry_of(world).get("faugus:switch")
    assert entry is not None and entry.options["fg_input"] == FSRFG30
    assert entry.set == "t1" and entry.files
    assert ctx._registry is not None and ctx._registry.get("faugus:switch") is not None


def test_old_schema_state_and_registry_are_upgraded_with_backups(installed):
    world, m, f, ctx, game, root = installed
    old_state, old_registry = to_v1(world, root)

    assert sw.switch(ctx, game, FSRFG30, yes=True) is True
    assert (root / ".xemfg/state.v1.json").read_bytes() == old_state
    assert world.paths.registry_file.with_name("registry.v1.json").read_bytes() == old_registry
    state = state_of(root)
    assert state.schema == 2 and state.components
    assert json.loads(world.paths.registry_file.read_text())["schema"] == 2


def test_dry_run_and_cancel_write_nothing(installed):
    world, m, f, ctx, game, root = installed
    before = files_under(world.home) | files_under(root)
    assert sw.switch(ctx, game, FSRFG30, dry_run=True) is True
    assert files_under(world.home) | files_under(root) == before

    ctx.ui.answer = False
    assert sw.switch(ctx, game, FSRFG30) is False
    assert files_under(world.home) | files_under(root) == before


# ---------------------------------------------------------------- stale previews


def test_stale_ini_state_and_registry_reject_before_mutation(installed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    state_path = root / ".xemfg/state.json"
    registry_path = world.paths.registry_file
    for changed in ("ini", "state", "registry"):
        plan = sw.build_switch(ctx, game, FSRFG30)
        old_ini, old_state, old_registry = path.read_bytes(), state_path.read_bytes(), registry_path.read_bytes()
        expected_ini, expected_state, expected_registry = old_ini, old_state, old_registry
        if changed == "ini":
            path.write_bytes(old_ini + b"Stale=1\r\n")
            expected_ini = path.read_bytes()
        elif changed == "state":
            state_path.write_bytes(old_state.replace(b'"fg_input": "FSRFG"', b'"fg_input": "Upscaler"'))
            expected_state = state_path.read_bytes()
        else:
            registry_path.write_bytes(old_registry.replace(b'"fg_input": "FSRFG"',
                                                           b'"fg_input": "Upscaler"'))
            expected_registry = registry_path.read_bytes()

        with pytest.raises(StalePlanError):
            plan.execute(root / ".xemfg")

        assert path.read_bytes() == expected_ini
        assert state_path.read_bytes() == expected_state
        assert registry_path.read_bytes() == expected_registry
        path.write_bytes(old_ini)
        state_path.write_bytes(old_state)
        registry_path.write_bytes(old_registry)


@pytest.mark.parametrize("changed", ["ini", "state", "registry"])
def test_snapshot_change_between_load_and_staging_rejects(installed, monkeypatch, changed):
    world, m, f, ctx, game, root = installed
    real = sw.pairing_evidence
    targets = {"ini": root / "OptiScaler.ini", "state": root / ".xemfg/state.json",
               "registry": world.paths.registry_file}

    def hooked(*args, **kwargs):
        result = real(*args, **kwargs)
        path = targets[changed]
        if changed == "ini":
            path.write_bytes(path.read_bytes() + b"Late=1\r\n")
        elif changed == "state":
            path.write_bytes(path.read_bytes().replace(b'"fg_input": "FSRFG"',
                                                       b'"fg_input": "Upscaler"'))
        else:
            path.write_bytes(path.read_bytes().replace(b'"fg_input": "FSRFG"',
                                                       b'"fg_input": "Upscaler"'))
        return result

    monkeypatch.setattr(sw, "pairing_evidence", hooked)
    with pytest.raises(StalePlanError):
        sw.build_switch(ctx, game, FSRFG30)


# ---------------------------------------------------------------- injected failures


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4, 5])
def test_failure_at_every_switch_write_rolls_everything_back(installed, monkeypatch, fail_at):
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    to_v1(world, root)  # adds the state/registry schema-1 backups to the write set
    before = files_under(world.home) | files_under(root)
    real_write = plan_mod.atomic_write_bytes
    calls: list[Path] = []

    def flaky(path, data, **kwargs):
        calls.append(Path(path))
        if len(calls) == fail_at:
            raise OSError("injected switch write failure")
        real_write(path, data, **kwargs)

    monkeypatch.setattr(plan_mod, "atomic_write_bytes", flaky)
    with pytest.raises(OSError, match="injected switch write failure"):
        sw.switch(ctx, game, DLSSG, yes=True)

    assert len(calls) == fail_at
    assert files_under(world.home) | files_under(root) == before
    assert ctx._registry is None


# ---------------------------------------------------------------- hard gates


@pytest.mark.parametrize("gate", ["anti-cheat", "api", "32-bit", "proxy"])
def test_dlssg_hard_gates_are_independent(installed, gate):
    world, m, f, ctx, game, root = installed
    if gate == "anti-cheat":
        (root / "EasyAntiCheat").mkdir()
        (root / "EasyAntiCheat/EasyAntiCheat.exe").write_bytes(b"eac")
    elif gate == "api":
        (root / "Game.exe").write_bytes(b"")
        from fakes import make_pe
        (root / "Game.exe").write_bytes(make_pe(strings=(b"d3d11.dll",)))
    elif gate == "32-bit":
        from fakes import make_pe
        (root / "Game.exe").write_bytes(make_pe(machine=0x14C))
    else:
        (root / "dxgi.dll").write_bytes(RESHADE_DLL)
    with pytest.raises(OpError):
        sw.build_switch(ctx, game, DLSSG)


def test_invalid_choice_and_explicit_fsr_still_works(installed):
    world, m, f, ctx, game, root = installed
    with pytest.raises(OpError, match="unsupported FG input"):
        sw.build_switch(ctx, game, "auto")
    assert sw.switch(ctx, game, UPSCALER, yes=True) is True
    settings = ini.Ini(ini.read_text(root / "OptiScaler.ini"))
    assert settings.get("FrameGen", "FGInput") == UPSCALER


# ---------------------------------------------------------------- managed install checks


def test_relevant_key_drift_is_reported_not_repaired(installed):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    text = ini.read_text(path).replace("FGOutput=XeFG", "FGOutput=auto").replace(
        "LoadAsiPlugins=true", "LoadAsiPlugins=false")
    ini.write_text(path, text)

    plan = sw.build_switch(ctx, game, FSRFG30)
    assert any("FGOutput" in w for w in plan.warnings)
    assert any("LoadAsiPlugins" in w for w in plan.warnings)
    assert sw.switch(ctx, game, FSRFG30, yes=True) is True
    text = ini.read_text(path)
    assert "FGOutput=auto" in text and "LoadAsiPlugins=false" in text
    assert ini.Ini(text).get("FrameGen", "FGInput") == FSRFG30


def test_missing_plugin_is_not_silently_repaired(installed):
    world, m, f, ctx, game, root = installed
    plugin = root / "OptiScaler/plugins/MFGUnlocker.asi"
    plugin.unlink()
    with pytest.raises(OpError, match="MFGUnlocker"):
        sw.build_switch(ctx, game, FSRFG30)
    assert not plugin.exists()


def test_missing_state_requires_repair(installed):
    world, m, f, ctx, game, root = installed
    state_path = root / ".xemfg/state.json"
    state_path.unlink()
    with pytest.raises(OpError, match="not installed"):
        sw.build_switch(ctx, game, FSRFG30)
    assert not state_path.exists()


def test_ini_symlink_is_rejected_before_writes(installed, tmp_path):
    world, m, f, ctx, game, root = installed
    path = root / "OptiScaler.ini"
    original = path.read_bytes()
    real = tmp_path / "real.ini"
    real.write_bytes(original)
    path.unlink()
    symlink_or_skip(path, real)
    with pytest.raises(OpError, match="symlink"):
        sw.build_switch(ctx, game, FSRFG30)
    assert path.is_symlink() and real.read_bytes() == original


@pytest.mark.parametrize("changed", ["ini", "state", "registry"])
def test_symlink_appearing_after_preview_is_rejected_before_writes(installed, tmp_path, changed):
    world, m, f, ctx, game, root = installed
    plan = sw.build_switch(ctx, game, FSRFG30)
    target = {"ini": root / "OptiScaler.ini", "state": root / ".xemfg/state.json",
              "registry": world.paths.registry_file}[changed]
    real = tmp_path / f"real-{changed}"
    real.write_bytes(target.read_bytes())
    original = real.read_bytes()
    target.unlink()
    symlink_or_skip(target, real)

    with pytest.raises(PlanError, match="symlink"):
        plan.execute(root / ".xemfg")

    assert target.is_symlink() and target.resolve() == real
    assert real.read_bytes() == original
    assert not (root / ".xemfg/state.v1.json").exists()


def test_direct_switch_plan_publishes_registry(installed):
    world, m, f, ctx, game, root = installed
    assert ctx.registry.get(game.key).options["fg_input"] == FSRFG
    sw.build_switch(ctx, game, FSRFG30).execute()
    assert ctx.registry.get(game.key).options["fg_input"] == FSRFG30


@pytest.mark.parametrize("action", ["repair", "uninstall"])
def test_switch_owned_auto_key_respects_user_edit(installed, monkeypatch, action):
    from xemfg.core.ops import uninstall
    world, m, f, ctx, game, root = installed
    monkeypatch.setattr(sw, "pairing_evidence", verified_pairing)
    path = root / "OptiScaler.ini"
    settings = ini.Ini(ini.read_text(path))
    settings.set("Spoofing", "StreamlineSpoofing", "auto")
    ini.write_text(path, settings.text())
    state = state_of(root)
    state.ini.created = False
    state.save(root)
    assert sw.switch(ctx, game, DLSSG, yes=True)
    settings = ini.Ini(ini.read_text(path))
    settings.set("Spoofing", "StreamlineSpoofing", "false")
    ini.write_text(path, settings.text())
    if action == "repair":
        settings.set("FrameGen", "FGInput", FSRFG)
        ini.write_text(path, settings.text())
        assert ops.repair(ctx, game, yes=True).ok
    else:
        assert uninstall.uninstall(ctx, game, yes=True)
    assert ini.Ini(ini.read_text(path)).get("Spoofing", "StreamlineSpoofing") == "false"
