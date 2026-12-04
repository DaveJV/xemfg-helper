"""View state of the Games page: search, sort, selection, configuration drafts. No Qt here."""
from __future__ import annotations

import sys
import tomllib
from dataclasses import replace
from importlib import metadata
from pathlib import Path

from .contracts import BLOCKED, ConfigSelection, GameEntry, RenderGpu, Snapshot

# table columns, left to right
TITLE, COMPATIBILITY, SETUP, API, EXECUTABLE, INSTALL_DIR, INSTALLED = range(7)
COLUMNS = ("Game", "Compatibility", "Setup", "API", "Executable", "Install folder", "XeMFG")

def installation_label(game):
    status = game.optiscaler
    if status.installed:
        return "Managed"
    if status.manual_xemfg:
        return "Existing setup"
    if "installed manually" in status.summary:
        return "Manual loader"
    if status.summary == "Management status not checked":
        return "Not checked"
    return "Not installed"


CONFIG_FIELDS = ("frame_generation", "fg_input", "fsr4", "gpu_spoof")


def _sort_key(game: GameEntry, column: int):
    title = game.title.casefold()
    if column == COMPATIBILITY:
        return (game.compatibility.rank, title)
    if column == SETUP:
        return (game.setup.rank, game.compatibility.rank, title)
    if column == INSTALLED:
        return (installation_label(game), title)
    if column == API:
        return (game.api_text.casefold(), title)
    if column == EXECUTABLE:
        return (game.executable.casefold(), title)
    if column == INSTALL_DIR:
        return (game.install_dir.casefold(), title)
    return (title,)


def fsr4_visible(gpu: RenderGpu, game: GameEntry | None) -> bool:
    """FSR4 DLL choices only for an AMD render GPU an FSR4 model fits, on a game that has choices.

    Mirrors the TUI rule (`xemfg.tui.app.fsr4_choices_available`): the physical vendor counts, and an
    unknown vendor is not assumed to be AMD.
    """
    return gpu.vendor == "AMD" and gpu.fsr4_eligible and game is not None and bool(game.fsr4_options)


class GamesState:
    """Everything the Games page shows, independent of the widgets that show it."""

    def __init__(self, snapshot: Snapshot) -> None:
        self.query = ""
        self.sort_column = COMPATIBILITY
        self.sort_descending = False
        self.selected_key: str | None = None
        self._applied: dict[str, ConfigSelection] = {}  # what Apply last accepted, per game
        self._drafts: dict[str, ConfigSelection] = {}
        self.load(snapshot)

    # ---------------------------------------------------------------- data

    def load(self, snapshot: Snapshot) -> None:
        """Take a new scan. Unapplied drafts of games that are still there survive a rescan."""
        self.snapshot = snapshot
        self._by_key = {g.key: g for g in snapshot.games}
        self._applied = {g.key: g.current for g in snapshot.games if g.current is not None}
        self._drafts = {k: v for k, v in self._drafts.items() if k in self._applied}
        self._keep_selection_visible()

    @property
    def gpu(self) -> RenderGpu:
        return self.snapshot.gpu

    def game(self, key: str | None) -> GameEntry | None:
        return self._by_key.get(key) if key else None

    # ---------------------------------------------------------------- search and sort

    def set_query(self, query: str) -> None:
        self.query = query
        self._keep_selection_visible()

    def _keep_selection_visible(self) -> None:
        visible = self.visible()
        if self.selected_key not in {g.key for g in visible}:
            self.selected_key = visible[0].key if visible else None

    def matches(self, game: GameEntry) -> bool:
        terms = self.query.casefold().split()
        hay = " ".join((game.title, installation_label(game), game.compatibility.label, game.setup.label, game.setup_label, game.api_text, game.executable,
                        game.install_dir, game.optiscaler.summary)).casefold()
        return all(t in hay for t in terms)

    def sort_by(self, column: int, descending: bool | None = None) -> None:
        """Sort by a column; without `descending`, the same column flips and a new one starts ascending."""
        if descending is None:
            descending = not self.sort_descending if column == self.sort_column else False
        self.sort_column, self.sort_descending = column, descending

    def visible(self) -> list[GameEntry]:
        rows = [g for g in self.snapshot.games if self.matches(g)]
        return sorted(rows, key=lambda g: _sort_key(g, self.sort_column), reverse=self.sort_descending)

    # ---------------------------------------------------------------- selection

    def select(self, key: str | None) -> None:
        self.selected_key = key if key in self._by_key else None

    @property
    def selected(self) -> GameEntry | None:
        return self.game(self.selected_key)

    # ---------------------------------------------------------------- configuration drafts

    def applied(self, key: str) -> ConfigSelection | None:
        return self._applied.get(key)

    def draft(self, key: str) -> ConfigSelection | None:
        return self._drafts.get(key, self._applied.get(key))

    def set_draft(self, key: str, field: str, value: str | None) -> None:
        if field not in CONFIG_FIELDS:
            raise ValueError(f"unknown configuration field {field!r}")
        base = self.draft(key)
        if base is None:
            return  # this game is not configurable
        new = replace(base, **{field: value})
        if new == self._applied.get(key):
            self._drafts.pop(key, None)
        else:
            self._drafts[key] = new

    def is_dirty(self, key: str | None) -> bool:
        return key is not None and key in self._drafts

    def mark_applied(self, key: str) -> None:
        """Accept the draft as the new baseline (after the backend reports success)."""
        if key in self._drafts:
            self._applied[key] = self._drafts.pop(key)

    def restore(self, key: str) -> None:
        """Drop unapplied changes; the selectors go back to the last applied configuration."""
        self._drafts.pop(key, None)

    # ---------------------------------------------------------------- status line

    def counts(self) -> tuple[int, int, int]:
        """(games, shown, compatible): compatible is an estimated tier, not installation readiness."""
        games = self.snapshot.games
        return len(games), len(self.visible()), sum(1 for g in games if g.compatibility.ready)

    def status_text(self) -> str:
        total, shown, compatible = self.counts()
        games = f"{total} game" + ("" if total == 1 else "s")
        if shown != total:
            games = f"{shown} of {games} shown"
        blocked = sum(1 for g in self.snapshot.games if g.compatibility.ready and g.setup.state == BLOCKED)
        return f"{games}  ·  {compatible} compatible" + (f"  ·  {blocked} of those blocked now" if blocked else "")


def _executable_version(path: str) -> str:
    """The ProductVersion string in an executable's version resource; "" when it cannot be read."""
    try:
        import pefile

        with pefile.PE(path, fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
            for info in getattr(pe, "FileInfo", ()):
                for entry in info:
                    for table in getattr(entry, "StringTable", ()):
                        value = table.entries.get(b"ProductVersion")
                        if value:
                            return value.decode("utf-8", "replace")
    except Exception:  # a version label must never stop the window
        pass
    return ""


def project_version() -> str:
    """The packaged executable's version, else the installed distribution or source tree version."""
    if getattr(sys, "frozen", False) and (packaged := _executable_version(sys.executable)):
        return packaged
    try:
        return metadata.version("xemfg-helper")
    except metadata.PackageNotFoundError:
        pass
    pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
    try:
        return tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "unknown"
