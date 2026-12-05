import pytest

from xemfg.core.config import Config
from xemfg.core.discovery import exefinder, library, match, roots
from xemfg.core.models import Source
from xemfg.core.ops import apply, install
from xemfg.core.registry import Entry

from fakes import FakeFetcher, TIER_FILES, make_pe, symlink_or_skip
from fakeset import make_ctx, setup_sets


def scan(world, **cfg):
    return library.discover_all(world.locations(), Config(**cfg))


def test_steam_two_libraries_and_tools_filtered(world, tmp_path):
    lib2 = world.add_library(tmp_path / "lib2")
    world.steam_game("100", "Alpha Game", TIER_FILES["native"])
    world.steam_game("200", "Beta Game", TIER_FILES["upscaler"], library=lib2, runner="proton-cachyos-slr")
    world.steam_game("1493710", "Proton Experimental", {}, exe="files/bin/wine64.exe")
    lib = scan(world)
    keys = {g.key: g for g in lib.games}
    assert set(keys) == {"steam:100", "steam:200"}
    b = keys["steam:200"]
    assert b.library == lib2.resolve()
    assert b.runner == "proton-cachyos-slr"
    assert keys["steam:100"].runner == "proton_experimental"
    assert b.prefix == lib2.resolve() / "steamapps/compatdata/200" or b.prefix.name == "200"


def test_steam_launch_options_read(world):
    world.steam_game("100", "Alpha", {}, launch_options="gamemoderun %command%")
    g = scan(world).games[0]
    assert g.launch_options == "gamemoderun %command%"


def test_faugus_entries_runner_and_launch_args(world, tmp_path):
    world.faugus_game("ff16", "FINAL FANTASY XVI", tmp_path / "Games/FFXVI", TIER_FILES["native"], exe="ffxvi.exe",
                      launch_arguments='PROTON_DISABLE_NVAPI=1\nWINEDLLOVERRIDES="dinput8=n,b"')
    g = scan(world).games[0]
    assert g.source == Source.FAUGUS and g.gameid == "ff16"
    assert g.runner == "proton-cachyos"  # "Default" resolved from config.json
    assert g.exe.name == "ffxvi.exe"
    assert "dinput8" in g.launch_options


def test_faugus_launcher_entry_resolves_real_exe(world, tmp_path):
    root = tmp_path / "Games/NIKKE"
    world.faugus_game("nikke", "NIKKE", root / "Launcher", {}, exe="nikke_launcher.exe")
    world._files(root / "NIKKE/game", {"nikke.exe": make_pe(size=1000), "UnityPlayer.dll": b"u"})
    g = scan(world).games[0]
    assert g.exe == root / "NIKKE/game/nikke.exe"


def test_faugus_prefix_walk_finds_games_and_skips_system(world, tmp_path):
    world.faugus_game("battlenet", "Battle.net", world.faugus_prefixes / "battlenet/drive_c/Program Files (x86)/Battle.net",
                      {}, exe="Battle.net.exe")
    dc = world.faugus_prefixes / "battlenet/drive_c"
    world._files(dc / "Program Files (x86)/Diablo IV", {"Diablo IV.exe": make_pe(size=5000), **TIER_FILES["upscaler"]})
    world._files(dc / "Program Files/Common Files/thing", {"thing.exe": make_pe()})
    world._files(dc / "windows/system32", {"notepad.exe": make_pe()})
    world._files(dc / "users/me/AppData", {"x.exe": make_pe()})
    games = scan(world).games
    titles = {g.title: g for g in games}
    assert "Diablo IV" in titles
    d4 = titles["Diablo IV"]
    assert d4.source == Source.FAUGUS_PREFIX and d4.gameid == "battlenet"
    assert not {"thing", "system32", "AppData"} & set(titles)


def test_exefinder_unreal_unity_largest_and_tie(tmp_path):
    ue = tmp_path / "ue"
    for rel, size in [("Game.exe", 100), ("Proj/Binaries/Win64/Proj-Win64-Shipping.exe", 50),
                      ("Engine/Binaries/Win64/CrashReportClient.exe", 900)]:
        (ue / rel).parent.mkdir(parents=True, exist_ok=True)
        (ue / rel).write_bytes(b"x" * size)
    assert exefinder.find_exe(ue).exe.name == "Proj-Win64-Shipping.exe"

    big = tmp_path / "big"
    big.mkdir()
    (big / "game.exe").write_bytes(b"x" * 1000)
    (big / "UnityCrashHandler64.exe").write_bytes(b"x" * 5000)
    (big / "launcher.exe").write_bytes(b"x" * 9000)
    (big / "_CommonRedist").mkdir()
    (big / "_CommonRedist/vc.exe").write_bytes(b"x" * 99999)
    assert exefinder.find_exe(big).exe.name == "game.exe"

    tie = tmp_path / "tie"
    (tie / "dx11").mkdir(parents=True)
    (tie / "dx12").mkdir()
    (tie / "dx11/game.exe").write_bytes(b"x" * 1000)
    (tie / "dx12/game.exe").write_bytes(b"x" * 990)
    r = exefinder.find_exe(tie)
    assert r.tie and r.exe is None and len(r.candidates) == 2


def test_exe_override_resolves_tie(world, tmp_path):
    root = world.steam_game("300", "Tie Game", {"dx11/a.exe": b"x" * 1000, "dx12/b.exe": b"x" * 990}, exe="dx11/a.exe",
                            exe_bytes=b"x" * 1000)
    g = scan(world).games[0]
    assert g.exe is None and len(g.exe_candidates) == 2
    g = scan(world, exe_overrides={"steam:300": str(root / "dx12/b.exe")}).games[0]
    assert g.exe.name == "b.exe"


def test_add_root_and_dedupe(world, tmp_path):
    roots = tmp_path / "Other"
    world._files(roots / "Solo", {"solo.exe": make_pe(size=100)})
    ff = world.faugus_game("ff16", "FINAL FANTASY XVI", tmp_path / "Other/FF", {}, exe="ffxvi.exe")
    lib = scan(world, roots=[str(roots)])
    titles = sorted(g.title for g in lib.games)
    assert titles == ["FINAL FANTASY XVI", "Solo"]  # FF found by root walk too, but dedupes to the Faugus entry
    assert ff


def test_custom_library_discovers_multiple_games_at_five_levels(world, tmp_path):
    root = tmp_path / "Games"
    nested = root / "Publisher/Collection/Edition/Windows"
    cyberpunk = nested / "Cyberpunk 2077"
    deep = nested / "Deep Game"
    outside = nested / "Another Library/Too Deep"
    world._files(root, {"setup.exe": b"installer", "launcher.exe": b"launcher"})
    world._files(cyberpunk, {"bin/x64/Cyberpunk2077.exe": make_pe()})
    world._files(deep, {"bin/a/b/c/d/e/program.exe": make_pe(),
                        "bin/a/b/c/d/e/f/other.exe": make_pe(size=5000)})
    world._files(outside, {"bin/x64/TooDeep.exe": make_pe()})
    world._files(root / "Second Collection/Alpha", {"program.exe": make_pe()})

    games = {g.install_dir: g for g in scan(world, roots=[str(root)]).games}
    assert set(games) == {cyberpunk, deep, root / "Second Collection/Alpha"}
    assert games[cyberpunk].key == f"root:{cyberpunk}"
    assert games[cyberpunk].exe == cyberpunk / "bin/x64/Cyberpunk2077.exe"
    assert games[deep].exe == deep / "bin/a/b/c/d/e/program.exe"


def test_custom_game_root_uses_existing_exe_ranking_and_choices(world, tmp_path):
    root = tmp_path / " standalone game"
    world._files(root, {"dx11/foo.exe": b"x" * 1000, "dx12/bar.exe": b"x" * 990,
                        "tools/Utility.exe": b"x" * 4000})
    first = scan(world, roots=[str(root)]).games
    assert len(first) == 1 and first[0].exe is None
    assert first[0].exe_candidates == [root / "dx11/foo.exe", root / "dx12/bar.exe"]
    chosen = scan(world, roots=[str(root)], exe_overrides={first[0].key: str(root / "dx12/bar.exe")}).games
    assert len(chosen) == 1 and chosen[0].exe == root / "dx12/bar.exe"
    stale = scan(world, roots=[str(root)], exe_overrides={first[0].key: str(root / "missing.exe")}).games
    assert [(g.key, g.exe_candidates) for g in stale] == [(first[0].key, first[0].exe_candidates)]


def test_custom_roots_keep_launcher_and_prefix_games_and_deduplicate_aliases(world, tmp_path):
    steam_dir = world.steam_game("998", "Steam Game", {}, exe="bin/x64/SteamGame.exe")
    root = tmp_path / "Games"
    faugus_dir = root / "Library/Faugus Game"
    world.faugus_game("fg", "Faugus Game", faugus_dir, {}, exe="bin/x64/variant.exe")
    world._files(faugus_dir, {"bin/x64/main.exe": make_pe(size=8000)})
    dc = world.faugus_prefixes / "fg/drive_c"
    world._files(dc / "Games/Prefix Game", {"PrefixGame.exe": make_pe()})
    custom_dir = root / "Library/Custom Game"
    world._files(custom_dir, {"bin/x64/CustomGame.exe": make_pe()})
    alias = tmp_path / "Alias"
    symlink_or_skip(alias, root, target_is_directory=True)

    lib = scan(world, roots=list(map(str, [custom_dir / "bin", root / "Library", root, alias, steam_dir, dc])))
    assert {g.key for g in lib.games} == {
        "steam:998", "faugus:fg", "faugus-prefix:fg:drive_c/Games/Prefix Game", f"root:{custom_dir}",
    }
    assert len(lib.games) == 4


def test_overlapping_root_can_extend_discovery_depth(world, tmp_path):
    root = tmp_path / "Games"
    nested = root / "A/B/C/D/E/F/G"
    world._files(nested, {"TheGame.exe": make_pe()})
    world._files(root / "A/B/Sibling", {"Other.exe": make_pe()})
    games = scan(world, roots=[str(root), str(root / "A/B")]).games
    assert {g.install_dir for g in games} == {nested, root / "A/B/Sibling"}
    assert len(games) == 2


def test_custom_discovery_skips_wine_and_auxiliaries_and_continues_on_errors(world, tmp_path, monkeypatch):
    root = tmp_path / "Games"
    cyberpunk = root / "Cyberpunk 2077"
    prefix = cyberpunk / "game/prefix/drive_c"
    exe = prefix / "game/bin/x64/Cyberpunk2077.exe"
    world._files(prefix, {"game/bin/x64/Cyberpunk2077.exe": make_pe(), "game/REDprelauncher.exe": make_pe(size=2000),
                          "windows/system32/notepad.exe": make_pe(), "users/User/Spoof.exe": make_pe(),
                          "Program Files/Common Files/wmplayer.exe": make_pe()})
    world._files(cyberpunk, {"game/wine/share/xalia/xalia.exe": make_pe(), "game/Engine/UnrealEditor.exe": make_pe(),
                             "_CommonRedist/child/vc.exe": make_pe(), "utilities/BigTool.exe": make_pe(size=5000)})
    world._files(root / "Protected", {"Invisible.exe": make_pe()})
    symlink_or_skip(root / "Self", root, target_is_directory=True)
    symlink_or_skip(root / "Copy.exe", exe)
    scandir = roots.os.scandir

    def inaccessible(path):
        if str(path) == str(root / "Protected"):
            raise PermissionError(13, "Permission denied", path)
        return scandir(path)

    monkeypatch.setattr(roots.os, "scandir", inaccessible)
    lib = scan(world, roots=[str(root), str(root / "Unavailable")])
    assert [(g.install_dir, g.exe) for g in lib.games] == [(cyberpunk, exe)]
    assert any("Permission denied" in e and "Protected" in e for e in lib.errors)
    assert any("Unavailable" in e for e in lib.errors)


def test_legacy_custom_key_kept_when_boundary_changes(world, tmp_path):
    root = tmp_path / "Library"
    old_key = f"root:{root / 'Collection'}"
    main = root / "Collection/First Game"
    second = root / "Collection/Second Game"
    world._files(main, {"FirstGame.exe": make_pe(), "bin/other.exe": make_pe(size=5000)})
    world._files(second, {"SecondGame.exe": make_pe()})
    saved = {old_key: str(main / "FirstGame.exe")}
    expected = [
        (old_key, main, main / "FirstGame.exe"), (f"root:{second}", second, second / "SecondGame.exe"),
    ]
    by_override = library.discover_all(world.locations(), Config(roots=[str(root)], exe_overrides=saved))
    by_registry = library.discover_all(world.locations(), Config(roots=[str(root)]), installed_exes=saved)
    for lib in (by_override, by_registry):
        assert [(g.key, g.install_dir, g.exe) for g in lib.games] == expected


def test_legacy_custom_key_collision_preserves_registered_executable(world, tmp_path):
    root = tmp_path / "Games"
    collection = root / "Collection"
    collection_exe = collection / "Collection.exe"
    installed_exe = collection / "First Game/FirstGame.exe"
    world._files(collection, {"Collection.exe": make_pe(), "First Game/FirstGame.exe": make_pe()})
    ctx = make_ctx(world, FakeFetcher())
    key = f"root:{collection}"
    ctx.registry.entries[key] = Entry(key, "First Game", "root", str(installed_exe), str(installed_exe.parent),
                                      None, "t1", {}, {})
    ctx.registry.save()
    ctx = make_ctx(world, FakeFetcher())
    ctx.add_root(root)

    lib = ctx.library()
    assert {g.exe for g in lib.games} == {collection_exe, installed_exe}
    assert len({g.key for g in lib.games}) == 2
    assert lib.by_key(key).exe == installed_exe
    assert ctx.installed_game(key).exe == installed_exe
    assert ctx.resolve(key).exe == installed_exe
    other = next(g for g in lib.games if g.exe == collection_exe)
    assert ctx.resolve(other.key).exe == collection_exe


def test_custom_install_keeps_key_when_only_overlapping_root_remains(world, tmp_path):
    _, fetcher = setup_sets(world)
    root = tmp_path / "Games"
    game = root / "Standalone"
    exe = game / "bin/x64/Standalone.exe"
    world._files(exe.parent, {exe.name: make_pe(), **TIER_FILES["native"]})
    ctx = make_ctx(world, fetcher)
    ctx.add_root(root)
    key = f"root:{game}"
    assert install.install(ctx, ctx.resolve(key), apply.Request(), yes=True).ok
    ctx.add_root(game / "bin")
    assert [(g.key, g.exe) for g in ctx.library().games] == [(key, exe)]
    ctx.remove_root(root)
    ctx = make_ctx(world, fetcher)

    assert [(g.key, g.exe) for g in ctx.library().games] == [(key, exe)]
    assert ctx.installed_game(key).exe == exe
    assert ctx.resolve(key).exe == exe


@pytest.mark.parametrize("name", ["Games", "My Collection"])
def test_library_root_executable_does_not_hide_unmarked_nested_games(world, tmp_path, name):
    root = tmp_path / name
    world._files(root, {"manager.exe": make_pe(), "Some Game/program.exe": make_pe(),
                        "Other Game/game.exe": make_pe()})
    lib = scan(world, roots=[str(root)])
    assert {g.key: g.exe for g in lib.games} == {
        f"root:{root / 'Some Game'}": root / "Some Game/program.exe",
        f"root:{root / 'Other Game'}": root / "Other Game/game.exe",
    }


def test_custom_library_keeps_registered_variants_with_distinct_executables(world, tmp_path):
    root = tmp_path / "Games"
    title = root / "Title"
    world._files(title, {"dx11/Title.exe": make_pe(), "dx12/Title.exe": make_pe()})
    ctx = make_ctx(world, FakeFetcher())
    expected = {}
    for engine in ("dx11", "dx12"):
        folder = title / engine
        exe = folder / "Title.exe"
        key = f"root:{folder}"
        expected[key] = exe
        ctx.registry.entries[key] = Entry(key, "Title", "root", str(exe), str(folder), None, "t1", {}, {})
    ctx.registry.save()
    ctx = make_ctx(world, FakeFetcher())
    ctx.add_root(root)
    ctx.add_root(title / "dx11")

    games = ctx.library().games
    assert len(games) == 2
    assert {g.key: g.exe for g in games} == expected
    for key, exe in expected.items():
        assert ctx.installed_game(key).exe == exe
        assert ctx.resolve(key).exe == exe


def test_fuzzy_match(world, tmp_path):
    world.faugus_game("ff16", "FINAL FANTASY XVI", tmp_path / "a", {})
    world.faugus_game("ff7", "FINAL FANTASY VII REBIRTH", tmp_path / "b", {})
    world.steam_game("730", "Counter-Strike 2", {})
    world.steam_game("1245620", "ELDEN RING", {})
    games = scan(world).games
    t = lambda q: [g.title for g in match.resolve(q, games)]  # noqa: E731
    assert t("ff16") == ["FINAL FANTASY XVI"]
    assert t("ffxvi") == ["FINAL FANTASY XVI"]
    assert t("730") == ["Counter-Strike 2"]
    assert t("cs2") == ["Counter-Strike 2"]
    assert t("elden") == ["ELDEN RING"]
    assert t("eldn rng") == ["ELDEN RING"]
    assert len(t("final fantasy")) == 2  # ambiguous -> picker


def test_snapshot_diff_new_games(world, tmp_path):
    world.steam_game("100", "Alpha", {})
    snap = world.paths.library_snapshot
    lib = scan(world)
    library.diff_snapshot(lib, snap)
    assert lib.new_keys == set()  # first scan: nothing is "new"
    world.steam_game("200", "Beta", {})
    lib = scan(world)
    library.diff_snapshot(lib, snap)
    assert lib.new_keys == {"steam:200"}
    lib = scan(world)
    library.diff_snapshot(lib, snap)
    assert lib.new_keys == set()



def test_media_tools_do_not_win_executable_ranking(world, tmp_path):
    root = tmp_path / "MediaGame"
    world._files(root, {"MediaGame.exe": make_pe(), "FFMPEG.EXE": make_pe(size=500000),
                       "ffprobe.exe": make_pe(size=600000)})
    assert exefinder.find_exe(root).exe == root / "MediaGame.exe"
    assert not exefinder.is_non_game_exe("FFmpegAdventure.exe")


def test_media_tools_are_not_discovered_as_custom_games(world, tmp_path):
    root = tmp_path / "Games"
    world._files(root / "FFmpeg", {"bin/ffmpeg.exe": make_pe(), "bin/FFPROBE.EXE": make_pe()})
    world._files(root / "MediaGame", {"MediaGame.exe": make_pe()})
    games = scan(world, roots=[str(root)]).games
    assert [g.exe for g in games] == [root / "MediaGame/MediaGame.exe"]


def test_media_tools_are_not_discovered_in_faugus_prefix(world, tmp_path):
    world.faugus_game("media", "MediaGame", tmp_path / "Games/MediaGame", {})
    dc = world.faugus_prefixes / "media/drive_c"
    world._files(dc / "Program Files/FFmpeg", {"ffmpeg.exe": make_pe(), "ffprobe.exe": make_pe()})
    games = scan(world).games
    assert [g.key for g in games] == ["faugus:media"]


def test_opennr_host_executables_do_not_win_ranking_or_become_games(world, tmp_path):
    root = tmp_path / "Games"
    opennr = root / "Bridgehead"
    world._files(opennr, {"Bridgehead.exe": make_pe(size=2000),
                          "x86/OptiScalerDx9Host.exe": make_pe(size=90000),
                          "OptiScaler64/OptiScalerDx9Host.exe": make_pe(size=90000),
                          "amd-nr-host64.exe": make_pe(size=90000),
                          "OptiScaler64/OptiScaler/OptiScaler.ini": b"[FrameGen]\n"})
    world._files(root / "Hostage", {"Hostage.exe": make_pe()})

    assert exefinder.find_exe(opennr).exe == opennr / "Bridgehead.exe"
    assert exefinder.is_non_game_exe("OptiScalerDx9Host.exe")
    assert exefinder.is_non_game_exe("amd-nr-host64.exe")
    assert not exefinder.is_non_game_exe("Bridgehead.exe")

    games = {g.install_dir: g for g in scan(world, roots=[str(root)]).games}
    assert set(games) == {opennr, root / "Hostage"}
    assert games[opennr].exe == opennr / "Bridgehead.exe"
    assert games[root / "Hostage"].exe == root / "Hostage/Hostage.exe"
