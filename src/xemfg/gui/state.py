"""View state of the Games page: search, sort, selection, configuration drafts. No Qt here."""
from __future__ import annotations

from dataclasses import replace

from ..version import project_version
from .contracts import ConfigSelection, GameEntry, LocalStatus, RenderGpu, Snapshot

# table columns, left to right
TITLE, COMPATIBILITY, SETUP, API, EXECUTABLE, INSTALL_DIR, INSTALLED = range(7)
COLUMNS = ("Game", "Compatibility", "Setup", "API", "Executable", "Install folder", "XeMFG")

def installation_label(game):
    status = game.optiscaler
    if status.openfg:
        return "OpenFG setup"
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


def eligible_update_count(status: LocalStatus | None) -> int:
    """Available component updates a user could apply now: live, actionable, one per game row.

    Pinned, informational and OpenFG-conflicted rows are not offered by the Updates section, so
    they never count. Repeated identical rows are counted once.
    """
    if status is None or not status.live:
        return 0
    seen: set[tuple[str, str, str]] = set()
    for item in status.games:
        if item.status != "update" or not item.game_key or not item.version:
            continue
        seen.add((item.game_key, item.component, item.version))
    return len(seen)


def _offers_updates(game) -> bool:
    """Whether the Updates section would offer this game an actionable update now.

    Unknown management state (a locked or non-production context) keeps the known row; a scan that
    proved the game is no longer managed, blocked or OpenFG-conflicted drops it.
    """
    if game is None or getattr(game, "setup_blocked", False):
        return False
    optiscaler = getattr(game, "optiscaler", None)
    if getattr(optiscaler, "openfg", False):
        return False
    if optiscaler is not None and not getattr(optiscaler, "installed", False):
        return installation_label(game) == "Not checked"
    return True


def _recount_summary(status: LocalStatus) -> str:
    """The summary adjusted to the rows that remain after applying or dropping an update."""
    if not status.live:
        return status.summary
    available = eligible_update_count(status)
    if available:
        return (f"Upstream checked. {available} component update"
                f"{'s' if available != 1 else ''} available.")
    if "OpenFG" in status.summary:
        return status.summary
    if status.games or status.upstream:
        return "Upstream checked. Installed components match the latest releases."
    return "Upstream checked. No managed game is recorded yet."


def without_applied_update(status: LocalStatus | None, request) -> LocalStatus | None:
    """The last known live status after one confirmed component update succeeded."""
    if status is None:
        return None
    games = tuple(item for item in status.games
                  if not (item.game_key == request.key and item.component == request.component
                          and item.version == request.version))
    remaining = replace(status, games=games)
    return replace(remaining, summary=_recount_summary(remaining))


def reconcile_updates(status: LocalStatus | None, games) -> LocalStatus | None:
    """Drop known update rows for games that are gone, blocked or OpenFG-conflicted."""
    if status is None or not status.live:
        return status
    by_key = {game.key: game for game in games}
    kept = tuple(item for item in status.games
                 if not item.game_key or _offers_updates(by_key.get(item.game_key)))
    if kept == status.games:
        return status
    remaining = replace(status, games=kept)
    return replace(remaining, summary=_recount_summary(remaining))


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
        blocked = sum(1 for g in self.snapshot.games if g.compatibility.ready and g.setup_blocked)
        return f"{games}  ·  {compatible} compatible" + (f"  ·  {blocked} of those blocked now" if blocked else "")
