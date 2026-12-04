"""GUI prototype: the Qt-free state and fixtures, plus a Qt smoke test when PySide6 is installed."""
from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from xemfg.gui import fixtures
from xemfg.gui.contracts import ConfigSelection
from xemfg.gui.state import API, COMPATIBILITY, TITLE, GamesState, fsr4_visible, project_version

GUI_DIR = Path(fixtures.__file__).parent
QT_FREE = ("__init__.py", "contracts.py", "state.py", "fixtures.py", "app.py")


def state(gpu: str = "amd") -> GamesState:
    return GamesState(fixtures.FixtureBackend(gpu).scan())


def test_fixtures_are_marked_synthetic():
    assert fixtures.SYNTHETIC is True
    snap = fixtures.FixtureBackend().scan()
    assert snap.synthetic
    assert "SYNTHETIC" in (fixtures.__doc__ or "")
    assert all(g.key.startswith("synthetic-") for g in snap.games)
    assert "Synthetic" in snap.gpu.label


def test_fixture_backend_writes_nothing():
    game = fixtures.GAMES[0]
    result = fixtures.FixtureBackend().apply(game, ConfigSelection("dmfg:120", "Upscaler", "nightly"))
    assert result.ok and not result.written
    assert "nothing was written" in result.message


def test_prototype_modules_import_no_core_and_no_side_effect_modules():
    banned = {"xemfg.core", "xemfg.tui", "xemfg.cli", "subprocess", "shutil", "httpx", "winreg", "socket"}
    for path in [*GUI_DIR.glob("*.py"), *GUI_DIR.glob("*.pyw")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{path.name} imports {n}"
                if path.name in QT_FREE and n.startswith("PySide6"):
                    assert path.name == "app.py" and isinstance(node, ast.ImportFrom), f"{path.name} imports Qt"


def test_default_sort_is_by_compatibility_then_title():
    ranks = [(g.compatibility.rank, g.title.casefold()) for g in state().visible()]
    assert ranks == sorted(ranks)


def test_sort_toggles_on_the_same_column_and_resets_on_a_new_one():
    s = state()
    s.sort_by(TITLE)
    titles = [g.title for g in s.visible()]
    assert titles == sorted(titles, key=str.casefold)
    s.sort_by(TITLE)
    assert s.sort_descending and [g.title for g in s.visible()] == titles[::-1]
    s.sort_by(API)
    assert s.sort_column == API and not s.sort_descending


def test_search_matches_every_term_across_columns_and_keeps_a_visible_selection():
    s = state()
    s.select("synthetic-ironvale")
    s.set_query("vulkan ironvale")
    assert [g.key for g in s.visible()] == ["synthetic-ironvale"]
    s.set_query("definitive anniversary")
    assert [g.key for g in s.visible()] == ["synthetic-hollow-meridian"]
    assert s.selected_key == "synthetic-hollow-meridian"
    s.set_query("no such game")
    assert s.visible() == [] and s.selected_key is None
    assert s.status_text().startswith("0 of 10 games shown")


def test_drafts_apply_and_restore_without_touching_the_fixture():
    s = state()
    key = "synthetic-aurora-drift"
    before = s.applied(key)
    s.set_draft(key, "fsr4", "nightly")
    assert s.is_dirty(key) and s.draft(key).fsr4 == "nightly"
    s.set_draft(key, "fsr4", before.fsr4)  # back to the applied value: clean again
    assert not s.is_dirty(key)
    s.set_draft(key, "frame_generation", "dmfg:120")
    s.restore(key)
    assert not s.is_dirty(key) and s.draft(key) == before
    s.set_draft(key, "fg_input", "Upscaler")
    s.mark_applied(key)
    assert not s.is_dirty(key) and s.applied(key).fg_input == "Upscaler"
    assert fixtures.GAMES[0].current == before  # the fixture itself is unchanged
    with pytest.raises(ValueError):
        s.set_draft(key, "proxy", "dxgi.dll")


def test_not_configurable_games_have_no_draft():
    s = state()
    for key in ("synthetic-saltmarsh", "synthetic-static-bloom", "synthetic-quiet-orbit",
                "synthetic-neon-cartographer"):
        assert s.draft(key) is None and not s.game(key).configurable
        s.set_draft(key, "fg_input", "FSRFG")
        assert not s.is_dirty(key)


def test_status_counts_ready_games():
    total, shown, ready = state().counts()
    assert (total, shown) == (10, 10)
    assert ready == sum(1 for g in fixtures.GAMES if g.compatibility.tier in ("native-fg", "upscaler"))


def test_fsr4_choices_only_for_an_eligible_amd_gpu():
    amd, nvidia = state("amd"), state("nvidia")
    aurora, ironvale = amd.game("synthetic-aurora-drift"), amd.game("synthetic-ironvale")
    assert fsr4_visible(amd.gpu, aurora)
    assert not fsr4_visible(nvidia.gpu, aurora)
    assert not fsr4_visible(amd.gpu, ironvale)  # Vulkan fixture: no FSR4 choice offered
    assert not fsr4_visible(amd.gpu, None)


def test_fsr4_labels_are_human_readable_and_files_stay_in_tooltips():
    for game in fixtures.GAMES:
        for o in game.fsr4_options:
            assert ".dll" not in o.label.lower() and "fidelityfx" not in o.label.lower()
            assert "Choice: " + o.value in o.tooltip
        assert sum(o.default for o in game.fsr4_options) <= 1


def test_fsr4_fixture_values_are_real_core_choices():
    fsr4choice = pytest.importorskip("xemfg.core.fsr4choice")
    for game in fixtures.GAMES:
        for o in game.fsr4_options:
            assert str(fsr4choice.parse(o.value)) == o.value


def test_fg_input_values_are_the_core_tokens():
    fginput = pytest.importorskip("xemfg.core.fginput")
    for game in fixtures.GAMES:
        assert {o.value for o in game.input_options} <= set(fginput.FG_INPUTS)
        if game.current:
            assert game.current.fg_input in {o.value for o in game.input_options if o.enabled}


def test_selections_point_at_offered_options():
    for game in fixtures.GAMES:
        if game.current is None:
            continue
        assert game.current.frame_generation in {o.value for o in game.frame_generation_options}
        if game.fsr4_options:
            assert game.current.fsr4 in {o.value for o in game.fsr4_options}


def test_project_version_matches_pyproject():
    import tomllib

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    assert project_version() == expected


def test_app_reports_missing_pyside6(monkeypatch, capsys):
    import builtins

    from xemfg.gui import app

    real = builtins.__import__

    def no_qt(name, *args, **kwargs):
        if name.startswith("PySide6"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_qt)
    assert app.main([]) == 2
    assert "PySide6" in capsys.readouterr().err


def _windowed(monkeypatch):
    """A pythonw / frozen GUI process: no console streams. Message boxes are recorded, not shown."""
    import sys

    from xemfg.gui import app

    shown = []
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(app, "alert", lambda text, error=True: shown.append((text, error)))
    return app, shown


def test_windowed_help_and_bad_arguments_go_to_a_message_box(monkeypatch):
    app, shown = _windowed(monkeypatch)
    assert app.main(["--help"]) == 0
    assert shown[-1][1] is False and "--system-frame" in shown[-1][0]
    assert app.main(["--gpu", "matrox"]) == 2
    assert shown[-1][1] is True and "invalid choice" in shown[-1][0]


def test_windowed_missing_pyside6_goes_to_a_message_box(monkeypatch):
    import builtins

    app, shown = _windowed(monkeypatch)
    real = builtins.__import__

    def no_qt(name, *args, **kwargs):
        if name.startswith("PySide6"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_qt)
    assert app.main([]) == 2
    assert shown and "PySide6" in shown[0][0]


def test_entry_scripts_use_absolute_imports_only():
    """A freezer runs its entry script as __main__ outside the package; relative imports would fail."""
    for name in ("__main__.py", "XeMFG.pyw"):
        tree = ast.parse((GUI_DIR / name).read_text(encoding="utf-8"))
        assert not any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)), name
        assert any(isinstance(n, ast.ImportFrom) and n.module == "xemfg.gui.app" for n in ast.walk(tree)), name


def test_windowed_entry_script_runs_from_its_own_folder(tmp_path):
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    out = subprocess.run([sys.executable, str(GUI_DIR / "XeMFG.pyw"), "--help"], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "usage: XeMFG" in out.stdout


# ------------------------------------------------------------------ Qt smoke test (skipped without PySide6)

@pytest.fixture
def qapp(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication

    from xemfg.gui import theme

    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def test_main_window_layout_and_interaction(qapp):
    from PySide6.QtCore import Qt

    from xemfg.gui.games_table import compat_tooltip_html
    from xemfg.gui.main_window import MainWindow

    w = MainWindow(fixtures.FixtureBackend("amd"), native_frame=False)
    w.resize(1534, 960)
    w.show()
    qapp.processEvents()
    tabs = [b.text() for b in w.title_bar.tabs.buttons()]
    assert tabs == ["Games", "Settings"]
    assert w.splitter.orientation() == Qt.Orientation.Vertical
    assert w.table.model().rowCount() == 10
    assert "10 games" in w.status_left.text() and project_version() in w.status_right.text()
    assert "Synthetic" in w.status_right.text()

    w.state.select("synthetic-aurora-drift")
    w.table.select_key("synthetic-aurora-drift")
    qapp.processEvents()
    assert w.details.name.text() == "Aurora Drift"
    assert w.config.advanced.isHidden()  # Advanced starts collapsed
    assert not w.config.fsr4.isHidden()
    assert all(".dll" not in w.config.fsr4.itemText(i) for i in range(w.config.fsr4.count()))
    assert not w.config.apply.isEnabled()
    w.config.fsr4.setCurrentIndex(w.config.fsr4.findData("nightly"))
    assert w.config.apply.isEnabled() and w.config.restore.isEnabled()
    w.config.restore.click()
    assert w.config.fsr4.currentData() == "cyboman:exact" and not w.config.apply.isEnabled()
    w.config.fsr4.setCurrentIndex(w.config.fsr4.findData("nightly"))
    w.config.apply.click()
    assert "nothing was written" in w.status_left.text() and not w.config.apply.isEnabled()

    w.search.setText("saltmarsh")
    assert w.table.model().rowCount() == 1 and not w.config.fg_input.isEnabled()
    w.table.sort_requested.emit(COMPATIBILITY)
    assert "Compatibility estimate: Native FG" in compat_tooltip_html(fixtures.GAMES[0])
    assert "guarantee" not in compat_tooltip_html(fixtures.GAMES[0])  # said once, in the details dialog
    w.close()


def test_narrow_window_stacks_panels_without_clipping_and_footer_has_room(qapp):
    from PySide6.QtWidgets import QBoxLayout

    from xemfg.gui.main_window import MainWindow

    w = MainWindow(fixtures.FixtureBackend("amd"), native_frame=False)
    w.resize(1000, 700)
    w.show()
    qapp.processEvents()
    assert w.lower_row.direction() == QBoxLayout.Direction.TopToBottom
    assert not w.lower_scroll.horizontalScrollBar().isVisible()
    assert w.config.width() >= w.config.minimumSizeHint().width()
    assert w.status.height() >= 30 and w.status_left.height() >= 14
    left = w.status_left.mapTo(w, w.status_left.rect().topLeft())
    assert left.x() >= 16 and w.height() - (left.y() + w.status_left.height()) >= 8
    w.resize(1240, 760)
    qapp.processEvents()
    assert w.lower_row.direction() == QBoxLayout.Direction.LeftToRight
    assert w.config.apply.visibleRegion().boundingRect().height() >= w.config.apply.height() - 1
    assert not w.lower_scroll.horizontalScrollBar().isVisible()
    w.close()


def test_fsr4_hidden_for_nvidia(qapp):
    from xemfg.gui.main_window import MainWindow

    w = MainWindow(fixtures.FixtureBackend("nvidia"), native_frame=False)
    w.state.select("synthetic-aurora-drift")
    w._refresh_selected()
    assert w.config.fsr4.isHidden()
    assert "AMD" in w.config.fsr4_note.text()
    w.close()
