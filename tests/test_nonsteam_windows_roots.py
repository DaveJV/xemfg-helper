from __future__ import annotations

import os
from pathlib import Path

import pytest

from xemfg.core.windows import nonsteam_fs
from xemfg.core.windows.nonsteam_env import WindowsEnv
from xemfg.core.windows.nonsteam_model import Limits, NonSteamSource, RecordKind
from xemfg.core.windows.nonsteam_roots import scan_roots


def make_env(tmp_path: Path) -> WindowsEnv:
    return WindowsEnv(
        program_data=tmp_path / "ProgramData",
        local_app_data=tmp_path / "LocalAppData",
        app_data=tmp_path / "AppData",
        user_profile=tmp_path / "User",
        system_drive=tmp_path / "C",
        system_root=tmp_path / "C/Windows",
        program_files=(tmp_path / "C/Program Files",),
    )


def write(path: Path, data: bytes | str = b"x" * 1000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def test_cod_style_campaign_component_folds_into_parent_but_distinct_nested_games_stay(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    install = root / "Call of Duty Modern Warfare 4"
    write_sparse(install / "cod.exe", 70_000_000)
    write_sparse(install / "sp26/sp26-cod.exe", 69_990_000)
    write_sparse(install / "dlc/OtherGame.exe", 70_000_000)  # same size, unrelated name
    write(install / "Bundle/Demo/demo-cod.exe", b"x" * 1_000)  # too small for a build component

    result = scan_roots([root], Limits(), env)

    assert {(c.title, c.install_dir) for c in result.candidates} == {
        ("Call of Duty Modern Warfare 4", install),
        ("dlc", install / "dlc"),
        ("Demo", install / "Bundle/Demo"),
    }

    preserved = scan_roots([root], Limits(), env,
                           preserve_keys={f"root:{install / 'sp26'}"})
    assert "sp26" in {c.title for c in preserved.candidates}


def write_sparse(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def test_roots_find_games_and_skip_utilities_system_folders_and_engine_tools(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "Alpha/bin/x64/Alpha.exe")
    write(root / "Alpha/bin/uplay_loader.exe")
    write(root / "Beta/Beta.exe")
    write(root / "Utilities/tool.exe")
    write(root / "_CommonRedist/vc.exe")
    write(root / "WindowsApps/hidden.exe")
    write(root / "Engine/Binaries/Win64/EngineTool.exe")
    write(root / "Media/ffmpeg/ffmpeg.exe")
    write(root / "utility.exe")
    write(root / "steamapps/common/Proton 9.0/files/bin/wine64.exe")

    result = scan_roots([root], Limits(), env)

    assert result.errors == []
    assert {(candidate.title, candidate.install_dir) for candidate in result.candidates} == {
        ("Alpha", root / "Alpha"),
        ("Beta", root / "Beta"),
    }
    assert all(candidate.source is NonSteamSource.ROOT for candidate in result.candidates)
    assert all(candidate.record is RecordKind.FOLDER for candidate in result.candidates)
    assert result.candidates[0].exe is not None


def test_repack_helper_folder_and_nested_unreal_project_are_consolidated(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    resonance = root / "FINAL FANTASY RESONANCE"
    write(resonance / "FFRS.exe", b"x" * 1_000)
    write(resonance / "Engine/Binaries/Win64/CrashReportClient.exe", b"x" * 900_000)
    write(resonance / "FFRS/Binaries/Win64/FFRS-Win64-Shipping.exe", b"x" * 80_000)
    write(resonance / "_Redist/QuickSFV.EXE", b"x" * 200)
    write(resonance / "_Redist/dxwebsetup.exe", b"x" * 200)
    queen = root / "Queen's Domain"
    write(queen / "QueensDomain.exe", b"x" * 1_000)
    write(queen / "QueensDomain/Binaries/Win64/QueensDomain-Win64-Shipping.exe", b"x" * 90_000)
    write(queen / "Engine/Binaries/Win64/UnrealEditor.exe", b"x" * 900_000)
    write(queen / "_Redist/QuickSFV.EXE", b"x" * 200)
    separate = root / "Peripeteia"
    write(separate / "Peripeteia.exe", b"x" * 50_000)

    result = scan_roots([root], Limits(), env)

    assert result.errors == []
    assert {(c.title, c.install_dir, c.exe) for c in result.candidates} == {
        ("FINAL FANTASY RESONANCE", resonance,
         resonance / "FFRS/Binaries/Win64/FFRS-Win64-Shipping.exe"),
        ("Queen's Domain", queen,
         queen / "QueensDomain/Binaries/Win64/QueensDomain-Win64-Shipping.exe"),
        ("Peripeteia", separate, separate / "Peripeteia.exe"),
    }


def test_launcher_and_tool_folders_and_mod_loader_are_not_games(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "Playnite/Playnite.FullscreenApp.exe", b"x" * 200)
    write(root / "OpenMW-Setup/OpenMW-0.51.0-Windows-x64.exe", b"x" * 200)
    write(root / "MOMW-Tools-1.60/umo/bin/markdown-it.exe", b"x" * 200)
    stardew = root / "Stardew Valley"
    write(stardew / "Stardew Valley.exe", b"x" * 100)
    write(stardew / "StardewModdingAPI.exe", b"x" * 200)

    result = scan_roots([root], Limits(), env)

    assert [(c.title, c.exe) for c in result.candidates] == [
        ("Stardew Valley", stardew / "Stardew Valley.exe")]


def test_helper_checksum_executable_alone_is_not_a_game(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "Checksums/QuickSFV.EXE", b"x" * 200)
    write(root / "Checksums/QuickPar.EXE", b"x" * 200)

    result = scan_roots([root], Limits(), env)

    assert result.candidates == []


def test_single_game_folder_root_is_one_candidate(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Solo Game"
    write(root / "bin/Solo.exe")

    result = scan_roots([root], Limits(), env)

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.install_dir == root
    assert candidate.title == "Solo Game"
    assert candidate.exe == root / "bin/Solo.exe"


def test_executable_ambiguity_is_returned_for_explicit_user_choice(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Ambiguous"
    write(root / "dx11/game.exe", b"x" * 1000)
    write(root / "dx12/game.exe", b"x" * 990)

    result = scan_roots([root], Limits(), env)

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.exe is None
    assert {path.name for path in candidate.exe_candidates} == {"game.exe"}
    assert len(candidate.exe_candidates) == 2


def test_reparse_points_are_not_followed(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "Real/Real.exe")
    loop = root / "Loop"
    write(loop / "Deep/Deep.exe")

    original = nonsteam_fs.is_reparse_point
    monkeypatch.setattr(
        nonsteam_fs,
        "is_reparse_point",
        lambda path: str(path).casefold() == str(loop).casefold() or original(path),
    )

    result = scan_roots([root], Limits(), env)

    assert [candidate.title for candidate in result.candidates] == ["Real"]


def test_duplicate_canonical_roots_are_scanned_once(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "One/One.exe")

    result = scan_roots([root, root / ".", root], Limits(), env)

    assert len(result.candidates) == 1


def test_inaccessible_subfolder_is_reported_and_scan_continues(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "Good/Good.exe")
    protected = root / "Protected"
    protected.mkdir(parents=True)
    original = nonsteam_fs.os.scandir

    def broken(path):
        if Path(path) == protected:
            raise PermissionError(13, "Permission denied", str(path))
        return original(path)

    monkeypatch.setattr(nonsteam_fs.os, "scandir", broken)

    result = scan_roots([root], Limits(), env)

    assert [candidate.title for candidate in result.candidates] == ["Good"]
    assert any("Protected" in error and "Permission denied" in error for error in result.errors)


def test_overlapping_roots_do_not_duplicate_the_same_game(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    game = root / "One"
    write(game / "One.exe")

    result = scan_roots([root, game], Limits(), env)

    assert len(result.candidates) == 1
    assert result.candidates[0].install_dir == game


@pytest.mark.skipif(os.name != "nt", reason="Windows paths are case-insensitive")
def test_case_variant_roots_are_the_same_root(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Games"
    write(root / "One/One.exe")

    result = scan_roots([root, Path(str(root).upper())], Limits(), env)

    assert len(result.candidates) == 1


def test_depth_limit_stops_before_a_deep_executable(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "Deep"
    write(root / "a/b/c/d/e/f/Game.exe")

    result = scan_roots([root], Limits(max_depth=3), env)

    assert result.candidates == []


def test_volume_root_is_rejected_before_scanning(tmp_path):
    env = make_env(tmp_path)
    volume = Path("C:/") if os.name == "nt" else Path("/")

    result = scan_roots([volume], Limits(), env)

    assert result.candidates == []
    assert any("volume roots" in error for error in result.errors)


def test_windowsapps_root_is_rejected_without_bypassing_acls(tmp_path):
    env = make_env(tmp_path)
    root = tmp_path / "WindowsApps"
    write(root / "Packaged.exe")

    result = scan_roots([root], Limits(), env)

    assert result.candidates == []
    assert any("WindowsApps" in error for error in result.errors)


def test_system_root_is_rejected(tmp_path):
    env = make_env(tmp_path)
    env.system_root.mkdir(parents=True)

    result = scan_roots([env.system_root], Limits(), env)

    assert result.candidates == []
    assert any("system location" in error for error in result.errors)


def test_missing_root_is_reported_once(tmp_path):
    env = make_env(tmp_path)
    missing = tmp_path / "Missing"

    result = scan_roots([missing, missing], Limits(), env)

    assert result.candidates == []
    assert len(result.errors) == 1
    assert "folder missing" in result.errors[0]
