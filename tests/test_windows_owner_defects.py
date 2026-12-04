"""Focused regressions for owner-visible settings, installation state and live targets."""
from dataclasses import replace
import pytest
from xemfg.core.ops.adopt import live_target
from xemfg.gui import production
from xemfg.gui.contracts import ChoiceOption, SettingsSnapshot
from test_windows_manual_adopt import nat
from test_windows_auto_import import make, ini_with, outside_state
from xemfg.core.ops import autoimport

@pytest.mark.parametrize("value", ["171", "171.000000", "00171.0", "1000.000", "1.0"])
def test_exact_whole_target(value):
    assert live_target(value) == int(value.split(".")[0])

@pytest.mark.parametrize("value", ["171.1", "171.000001", "nan", "inf", "1e2", "-1", "0.0", "1001.0", "auto", "", None, "Ã¯Â¼â€˜Ã¯Â¼â€”Ã¯Â¼â€˜"])
def test_invalid_target(value):
    assert live_target(value) is None

def test_decimal_adoption_keeps_ini_bytes(nat, tmp_path):
    game, ctx = make(nat, tmp_path, ini_bytes=ini_with(**{"FramerateTargetDMFG = 169": "FramerateTargetDMFG = 171.000000"}))
    before = outside_state(game.install_dir)
    result = autoimport.run(ctx, game)
    assert result.status == autoimport.IMPORTED, result.reason
    assert ctx.state(game.exe.parent).options["dmfg_target"] == 171
    assert outside_state(game.install_dir) == before

def test_settings_tokens_roundtrip(qtbot):
    from xemfg.gui.settings_page import SettingsPage
    page = SettingsPage()
    qtbot.addWidget(page)
    choices = (ChoiceOption("official:4.1.1.2740", "Official (4.1.1.2740)"),
               ChoiceOption("cyboman:4.1.2l-exact", "Cyboman Lite exact"),
               ChoiceOption("nightly", "OptiScaler nightly"))
    saved = []
    page.save_requested.connect(saved.append)
    for choice in choices:
        page.show_settings(SettingsSnapshot(fsr4="official", fsr4_options=choices))
        assert not page.fsr4.isEditable() and page.fsr4.lineEdit() is None
        page.fsr4.setCurrentIndex(page.fsr4.findData(choice.value))
        page.save.click()
        assert saved[-1]["fsr4"] == choice.value
        page.show_settings(SettingsSnapshot(fsr4=choice.value, fsr4_options=choices))
        assert page.fsr4.currentData() == choice.value
        assert page.fsr4.currentText() == choice.label

def test_visible_installation_statuses_sort_filter_and_accessibility(qtbot):
    from PySide6.QtCore import Qt
    from xemfg.gui.contracts import GameEntry, Compatibility, OptiScalerStatus, Snapshot, RenderGpu
    from xemfg.gui.games_table import GamesModel
    from xemfg.gui.state import GamesState, INSTALLED
    entries = tuple(GameEntry(str(i), label, (), "Game.exe", "fixture",
        Compatibility("native-fg", "Supported"), status)
        for i, (label, status) in enumerate((
            ("Cyberpunk", OptiScalerStatus(True, "Managed")),
            ("FFXVI", OptiScalerStatus(False, "Import deferred", manual_xemfg=True)),
            ("Plain", OptiScalerStatus(False, "Not installed")))))
    model = GamesModel()
    model.set_games(list(entries))
    for i, expected in enumerate(("Managed", "Existing setup", "Not installed")):
        assert model.data(model.index(i, INSTALLED), Qt.AccessibleTextRole) == expected
    state = GamesState(Snapshot(entries, RenderGpu("GPU", "AMD", True)))
    state.set_query("existing setup")
    assert [g.title for g in state.visible()] == ["FFXVI"]
    state.set_query("")
    state.sort_by(INSTALLED, False)
    assert [g.title for g in state.visible()] == ["FFXVI", "Cyberpunk", "Plain"]
