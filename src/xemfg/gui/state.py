"""View state of the Games page: search, sort, selection, configuration drafts. No Qt here."""
from __future__ import annotations

from dataclasses import replace

from ..version import project_version
from .contracts import ConfigSelection, GameEntry, LocalStatus, RenderGpu, Snapshot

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


def offers_updates(game) -> bool:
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


def without_game_updates(status: LocalStatus | None, key: str) -> LocalStatus | None:
    """The last known live status after every component update of one game succeeded."""
    if status is None:
        return None
    remaining = replace(status, games=tuple(item for item in status.games if item.game_key != key))
    return replace(remaining, summary=_recount_summary(remaining))


def reconcile_updates(status: LocalStatus | None, games) -> LocalStatus | None:
    """Drop known update rows for games that are gone, blocked or OpenFG-conflicted."""
    if status is None or not status.live:
        return status
    by_key = {game.key: game for game in games}
    kept = tuple(item for item in status.games
                 if not item.game_key or offers_updates(by_key.get(item.game_key)))
    if kept == status.games:
        return status
    remaining = replace(status, games=kept)
    return replace(remaining, summary=_recount_summary(remaining))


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
        self.filter = "all"
        self.hide_unsupported = False
        self.selected_key: str | None = None
        self.resolver = None  # game -> lifecycle.View, installed by the window (it knows busy/dirty/stale)
        self._applied: dict[str, ConfigSelection] = {}  # what the last confirmed change left on disk
        self._drafts: dict[str, ConfigSelection] = {}
        self.load(snapshot)

    # ---------------------------------------------------------------- data

    def load(self, snapshot: Snapshot) -> None:
        """Take a new scan. Unsaved drafts of games that are still there survive a rescan."""
        self.snapshot = snapshot
        self._by_key = {g.key: g for g in snapshot.games}
        self._applied = {g.key: g.current for g in snapshot.games if g.current is not None}
        self._drafts = {k: v for k, v in self._drafts.items() if k in self._applied}
        if self.selected_key not in self._by_key:
            self.selected_key = None

    @property
    def gpu(self) -> RenderGpu:
        return self.snapshot.gpu

    def game(self, key: str | None) -> GameEntry | None:
        return self._by_key.get(key) if key else None

    # ---------------------------------------------------------------- lifecycle views, filters, search

    def view(self, game: GameEntry):
        from . import lifecycle
        if self.resolver is not None:
            return self.resolver(game)
        return lifecycle.view_of(game, self.snapshot.gpu, lifecycle.Ctx())

    def base_of(self, game: GameEntry) -> str:
        return self.view(game).base

    def universe(self) -> list[GameEntry]:
        """The games the filter counts describe: everything, minus hidden Unsupported when asked."""
        from . import lifecycle
        return [g for g in self.snapshot.games
                if not (self.hide_unsupported and self.base_of(g) == lifecycle.UNSUPPORTED)]

    def counts(self) -> dict[str, int]:
        from . import lifecycle
        out = {key: 0 for key, _ in lifecycle.FILTERS}
        universe = self.universe()
        out["all"] = len(universe)
        for game in universe:
            out[lifecycle.FILTER_OF[self.base_of(game)]] += 1
        return out

    def set_query(self, query: str) -> None:
        self.query = query

    def matches(self, game: GameEntry) -> bool:
        from . import lifecycle
        base = self.base_of(game)
        if self.hide_unsupported and base == lifecycle.UNSUPPORTED:
            return False
        if self.filter != "all" and lifecycle.FILTER_OF[base] != self.filter:
            return False
        terms = self.query.casefold().split()
        status = " ".join(text for text, _ in self.view(game).badges)
        hay = f"{game.title} {game.source} {game.install_dir} {game.executable} {status}".casefold()
        return all(t in hay for t in terms)

    def visible(self) -> list[GameEntry]:
        return sorted((g for g in self.snapshot.games if self.matches(g)), key=lambda g: g.title.casefold())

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
        """Drop unsaved changes; the selectors go back to the last saved configuration."""
        self._drafts.pop(key, None)

    # ---------------------------------------------------------------- status line

    def summary_text(self) -> str:
        games = self.snapshot.games
        installed = sum(1 for g in games if self.base_of(g) in ("on", "update", "repair"))
        ready = sum(1 for g in games if self.base_of(g) in ("ready", "ready_warn"))
        return f"{len(games)} {'game' if len(games) == 1 else 'games'}  ·  {installed} installed  ·  {ready} ready"
