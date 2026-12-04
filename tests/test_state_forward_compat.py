"""state.json loads keys a newer xemfg added, keeps required fields required, and never grows new top-level keys.

Also covers the native-Windows interlock on state writes. Temporary folders only.
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields

import pytest

from xemfg.core import host as host_mod
from xemfg.core.host import GameWritesBlocked
from xemfg.core.plan import FileSnapshot
from xemfg.core.state import GameState, IniState, LaunchState, ManagedFile

# The top-level keys xemfg 0.3.2 writes. A new one would crash 0.3.2 (it loads with cls(**d)) on a
# state file shared between versions, so this list may only change together with a schema plan.
TOP_LEVEL_0_3_2 = ["game_key", "title", "set", "options", "files", "ini", "launch", "backend", "installed_at",
                   "updated_at", "history", "adopted", "schema", "components", "gpu"]


@pytest.fixture(autouse=True)
def linux_process(monkeypatch):
    """Model a Linux process so state writes are allowed on any test runner (the interlock has its own tests)."""
    monkeypatch.setattr(host_mod, "native_platform", lambda: "linux")


def v032_state() -> dict:
    return {
        "game_key": "steam:620", "title": "Some Game", "set": "t1", "options": {"proxy": "dxgi.dll"},
        "files": {"dxgi.dll": {"action": "added", "sha256": "aa", "backup": None, "original_sha256": None,
                               "component": "optiscaler"}},
        "ini": {"path": "OptiScaler.ini", "created": True, "backup": None,
                "keys": {"FrameGen": {"FGInput": "FSRFG"}}, "original": {}, "spoof_ownership": []},
        "launch": {"target": "steam", "dll": "dxgi", "env": {}, "had_override": False, "original": "",
                   "written": "WINEDLLOVERRIDES=\"dxgi=n,b\" %command%", "queued": False, "account": "12345",
                   "entry_path": "", "entry_prefix": "", "variant": "native"},
        "backend": "xemfg", "installed_at": "2026-11-01T10:00:00", "updated_at": "2026-11-01T10:00:00",
        "history": [{"set": "t1", "at": "2026-11-01T10:00:00", "action": "install"}],
        "adopted": False, "schema": 2, "components": {"optiscaler": {"version": "1", "pinned": False}}, "gpu": {},
    }


def with_future_keys(d: dict) -> dict:
    d = json.loads(json.dumps(d))
    d["future_top"] = {"anything": 1}
    d["files"]["dxgi.dll"]["load_evidence"] = "imported by Game.exe"
    d["ini"]["future_ini"] = ["x"]
    d["launch"]["host"] = "windows"
    d["history"][0]["host"] = "windows"  # free-form history entries keep extra keys as data
    return d


def write(exe_dir, d) -> None:
    (exe_dir / ".xemfg").mkdir(parents=True, exist_ok=True)
    # the exact bytes fsutil.write_json produces
    GameState.path(exe_dir).write_bytes((json.dumps(d, indent=2, ensure_ascii=False) + "\n").encode())


def test_top_level_keys_are_exactly_the_0_3_2_keys():
    assert [f.name for f in fields(GameState)] == TOP_LEVEL_0_3_2
    st = GameState("k", "t", "s", {})
    assert list(asdict(st)) == TOP_LEVEL_0_3_2


def test_a_0_3_2_state_round_trips_byte_for_byte(tmp_path):
    write(tmp_path, v032_state())
    before = GameState.path(tmp_path).read_bytes()
    st = GameState.load(tmp_path)
    st.save(tmp_path)
    assert GameState.path(tmp_path).read_bytes() == before


def test_unknown_keys_load_and_are_not_written_back(tmp_path):
    plain = tmp_path / "plain"
    newer = tmp_path / "newer"
    write(plain, v032_state())
    write(newer, with_future_keys(v032_state()))
    st = GameState.load(newer)
    old = GameState.load(plain)
    assert st.history != old.history  # only the free-form history entry differs ...
    old.history = st.history
    assert st == old  # ... every declared field loads exactly as from a 0.3.2 file
    assert st.files["dxgi.dll"] == ManagedFile("added", "aa", None, None, "optiscaler")
    assert st.ini.keys == {"FrameGen": {"FGInput": "FSRFG"}} and st.launch.account == "12345"
    assert st.history[0]["host"] == "windows"
    st.save(newer)
    saved = json.loads(GameState.path(newer).read_text())
    assert list(saved) == TOP_LEVEL_0_3_2
    assert "load_evidence" not in saved["files"]["dxgi.dll"]
    assert "future_ini" not in saved["ini"] and "host" not in saved["launch"]
    assert set(saved["launch"]) == {f.name for f in fields(LaunchState)}
    assert set(saved["ini"]) == {f.name for f in fields(IniState)}


def test_snapshot_loading_is_tolerant_too(tmp_path):
    write(tmp_path, with_future_keys(v032_state()))
    snap = FileSnapshot.capture(GameState.path(tmp_path))
    assert GameState.load(tmp_path, snapshot=snap) == GameState.load(tmp_path)


def test_staged_save_drops_unknown_keys_like_save(tmp_path):
    write(tmp_path, with_future_keys(v032_state()))
    snap = FileSnapshot.capture(GameState.path(tmp_path))
    st = GameState.load(tmp_path, snapshot=snap)
    staged = json.loads(st.staged_save(tmp_path, snapshot=snap).data)
    assert list(staged) == TOP_LEVEL_0_3_2 and "host" not in staged["launch"]


def test_missing_sections_still_default(tmp_path):
    d = v032_state()
    for k in ("files", "ini", "launch"):
        d.pop(k)
    write(tmp_path, d)
    st = GameState.load(tmp_path)
    assert st.files == {} and st.ini == IniState() and st.launch == LaunchState()


@pytest.mark.parametrize("drop", ["game_key", "title", "set", "options"])
def test_required_top_level_fields_stay_required(tmp_path, drop):
    d = with_future_keys(v032_state())
    d.pop(drop)
    write(tmp_path, d)
    with pytest.raises(TypeError, match=drop):
        GameState.load(tmp_path)


@pytest.mark.parametrize("drop", ["action", "sha256"])
def test_required_managed_file_fields_stay_required(tmp_path, drop):
    d = with_future_keys(v032_state())
    d["files"]["dxgi.dll"].pop(drop)
    write(tmp_path, d)
    with pytest.raises(TypeError, match=drop):
        GameState.load(tmp_path)


@pytest.mark.parametrize("where,value", [
    ("files", ["dxgi.dll"]), ("ini", "OptiScaler.ini"), ("launch", ["steam"]), ("files", {"dxgi.dll": "aa"}),
])
def test_malformed_sections_are_rejected(tmp_path, where, value):
    d = v032_state()
    d[where] = value
    write(tmp_path, d)
    with pytest.raises(TypeError, match="must be an object"):
        GameState.load(tmp_path)


def test_a_non_object_state_file_is_rejected(tmp_path):
    write(tmp_path, ["not", "a", "state"])
    with pytest.raises(TypeError):
        GameState.load(tmp_path)


def test_empty_or_missing_state_is_still_none(tmp_path):
    assert GameState.load(tmp_path) is None
    write(tmp_path, {})
    assert GameState.load(tmp_path) is None


# ------------------------------------------------------------------ native Windows interlock


def test_native_windows_refuses_state_writes_before_touching_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    st = GameState("steam:620", "Some Game", "t1", {})
    with pytest.raises(GameWritesBlocked):
        st.save(tmp_path)
    staged = st.staged_save(tmp_path)  # pure preview serialization is permitted
    assert staged.data and st.schema == 1
    from xemfg.core.plan import Plan
    plan = Plan("unapproved state write", base=tmp_path)
    plan.staged.append(staged)
    with pytest.raises(GameWritesBlocked):
        plan.execute()
    assert not (tmp_path / ".xemfg").exists()


def test_native_windows_still_reads_state(tmp_path, monkeypatch):
    write(tmp_path, v032_state())
    monkeypatch.setattr(host_mod, "native_platform", lambda: "win32")
    assert GameState.load(tmp_path).game_key == "steam:620"
