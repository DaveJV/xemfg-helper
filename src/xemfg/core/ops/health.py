"""Read-only health checks: list, status, doctor. Nothing here writes."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import ini as ini_mod
from .. import launchopts as lo
from ..compat import openfg_evidence
from ..context import Context
from ..fginput import normalize_input
from ..fsutil import sha256_or_none
from ..models import Game
from ..mods import KIND_LABELS, cyboman_build, optiscaler_version
from ..registry import Entry
from ..state import GameState
from .common import proxy_owner

ORDER = ["ok", "outdated", "drifted", "broken", "missing", "removed"]


@dataclass
class Finding:
    level: str  # missing | broken | drifted | outdated | info
    message: str
    fix: str = ""


@dataclass
class Health:
    key: str
    title: str
    status: str
    findings: list[Finding] = field(default_factory=list)
    entry: Entry | None = None
    state: GameState | None = None
    game: Game | None = None

    def add(self, level: str, message: str, fix: str = "") -> None:
        self.findings.append(Finding(level, message, fix))
        if level in ORDER and ORDER.index(level) > ORDER.index(self.status):
            self.status = level


def check_entry(ctx: Context, e: Entry) -> Health:
    h = Health(e.key, e.title, "ok", entry=e)
    if e.status == "removed":
        h.status = "removed"
        return h
    exe_dir = Path(e.exe_dir)
    if not exe_dir.is_dir():
        h.add("missing", f"game folder is gone: {exe_dir}", "xemfg prune (finds moved games)")
        return h
    st = ctx.state(exe_dir)
    h.state = st
    if st is None:
        h.add("broken", "state file .xemfg/state.json is missing", "xemfg repair --clean")
        return h
    if st.schema < 2:
        if st.components:
            h.add("info", "state.json uses the old format; it is upgraded on the next change "
                          "(the old file is kept as .xemfg/state.v1.json)")
        else:
            h.add("info", f"set {st.set} is not in the manifest, so xemfg cannot tell the component versions")
    game = ctx.library().by_key(e.key)
    h.game = game
    osh = ctx.manifest.optiscaler_hashes()
    # A separate OpenFG setup added after installation blocks every component write, so it
    # must not be reported as an update offer either.
    openfg = openfg_evidence(exe_dir)

    # files
    for rel, mf in sorted(st.files.items()):
        cur = sha256_or_none(exe_dir / rel)
        if mf.action == "kept" and mf.component == "fsr4":
            if cur != mf.sha256:
                h.add("info", f"{rel}: your own FSR4 DLL changed")
            continue
        if cur is None:
            h.add("broken", f"missing: {rel} (game update or Steam verify?)", f"xemfg repair {_q(e)}")
        elif cur != mf.sha256:
            h.add("broken", f"changed: {rel}", f"xemfg repair {_q(e)}")
    proxy = st.options.get("proxy", "")
    owner = proxy_owner(exe_dir, proxy, osh)
    if owner not in (None, "optiscaler"):
        from .common import free_proxies

        free = free_proxies(exe_dir, osh, skip=proxy)
        h.add("broken", f"{proxy} now belongs to {KIND_LABELS.get(owner, owner)}",
              f"xemfg repair {_q(e)} --proxy {free[0]}" if free else "every proxy name is taken by another mod")

    # ini
    ip = exe_dir / "OptiScaler.ini"
    if not ip.is_file():
        h.add("broken", "OptiScaler.ini is missing", f"xemfg repair {_q(e)}")
    else:
        i = ini_mod.Ini(ini_mod.read_text(ip))
        for sec, kv in st.ini.keys.items():
            for k, v in kv.items():
                if (sec.lower(), k.lower()) in ini_mod.USER_PREFERENCES:
                    continue
                if sec.casefold() == "framegen" and k.casefold() == "fginput":
                    continue  # handled below: a recognized overlay rewrite is not drift
                cur = i.get(sec, k)
                if not ini_mod.values_equal(cur, v):
                    h.add("drifted", f"ini [{sec}] {k} = {cur} (xemfg set {v})", f"xemfg repair {_q(e)}")
        recorded_fg = _recorded_ini(st.ini.keys, "FrameGen", "FGInput")
        if recorded_fg is not None:
            live_fg = i.get("FrameGen", "FGInput")
            if live_fg is None:
                h.add("drifted", f"ini [FrameGen] FGInput is missing (xemfg set {recorded_fg})",
                      f"xemfg repair {_q(e)}")
            elif normalize_input(live_fg) is None:
                h.add("info", f"ini [FrameGen] FGInput = {live_fg!r} is not a supported input; "
                              "left unchanged as unmanaged")
            elif not ini_mod.values_equal(live_fg, recorded_fg):
                h.add("info", f"ini [FrameGen] FGInput = {live_fg} (xemfg recorded {recorded_fg}); "
                              "recognized change kept, not drift")

    # launch options, runner
    if game is not None:
        from .apply import current_launch_text

        if st.launch.target:
            checked = True
            try:
                cur = current_launch_text(ctx, game) or ""
            except Exception as e:
                h.add("info", f"launch options were not checked: {e}")
                cur, checked = "", False
            queued = ctx.registry.steam_queue.get(game.appid or "")
            if checked and lo.override_mode(cur, st.launch.dll) is None:
                if queued:
                    h.add("drifted", "Steam launch options are queued (Steam was running)",
                          "close Steam, then xemfg launch-opts --apply-queued")
                else:
                    h.add("drifted", f"launch option {st.launch.dll}=n,b is missing", f"xemfg repair {_q(e)}")
            if checked:
                for var in lo.xemfg_added_env(st.launch.env, st.launch.original):
                    if lo.env_value(cur, var) is not None:
                        h.add("drifted", f"{var} was added by an older xemfg and is no longer needed",
                              f"xemfg repair {_q(e)}")
                for var in lo.forbidden_vars(cur):
                    h.add("drifted", f"{var} is set: Proton's built-in OptiScaler replaces xemfg's files on every launch",
                          f"xemfg repair {_q(e)}")
        if e.runner and game.runner and game.runner != e.runner:
            h.add("info", f"runner changed: {e.runner} -> {game.runner}")
        if game.exe and e.exe_sha256 and sha256_or_none(game.exe) != e.exe_sha256:
            h.add("info", "game exe changed since install (game update)")
    else:
        h.add("info", "no longer listed by Steam/Faugus (launch options not checked)")

    if st.components:
        from .components import rows

        r, unverified = rows(ctx, st)
        stale = [f"{x.component} {x.installed} -> {x.newest}" for x in r if x.status == "update"]
        if stale and not openfg:
            h.add("outdated", "newer: " + "; ".join(stale), f"xemfg update {_q(e)}")
        elif stale:
            h.add("info", "OpenFG is installed (" + ", ".join(openfg) + "); component updates are "
                          "not offered while it is present (newer: " + "; ".join(stale) + ")",
                  "remove or rename OpenFG, then xemfg check")
        for why in unverified:
            h.add("info", f"unverified combination: {why}")
    elif e.set != ctx.manifest.current:
        if openfg:
            h.add("info", f"on {e.set}, current is {ctx.manifest.current}; OpenFG is installed "
                          f"({', '.join(openfg)}), so a component update is not offered while it is present",
                  "remove or rename OpenFG, then xemfg check")
        else:
            h.add("outdated", f"on {e.set}, current is {ctx.manifest.current}", f"xemfg update {_q(e)}")
    return h


def _q(e: Entry) -> str:
    return e.appid or (e.gameid if e.key.startswith("faugus:") else f'"{e.title}"')


def _recorded_ini(keys: dict[str, dict[str, str]], section: str, key: str) -> str | None:
    """The recorded value for a section/key regardless of its spelling; None when not recorded."""
    for sec, values in keys.items():
        if sec.casefold() != section.casefold():
            continue
        for k, v in values.items():
            if k.casefold() == key.casefold():
                return v
    return None


def list_health(ctx: Context, include_removed: bool = False) -> list[Health]:
    out = [check_entry(ctx, e) for e in ctx.registry.entries.values()
           if include_removed or e.status == "installed"]
    return sorted(out, key=lambda h: h.title.lower())


@dataclass
class Unmanaged:
    """An OptiScaler setup xemfg did not install (e.g. made with xemfg-linux.sh)."""

    proxy: str | None
    optiscaler_version: str | None
    set_match: str | None  # set whose dashdogy OptiScaler.dll matches
    plugin_set: str | None
    fsr4: str | None
    fsr4_variant: tuple[str, str, str] | None  # (set, family, dir)
    notes: list[str] = field(default_factory=list)
    plugin_sets: tuple[str, ...] = ()  # every set whose MFGUnlocker.asi hash matches
    # The exact bytes this inspection hashed and matched. Adoption pins these instead of
    # reading the files again after recognition.
    proxy_sha256: str | None = None
    plugin_sha256: str | None = None
    upscaler_sha256: str | None = None

    @property
    def matches_set(self) -> str | None:
        """The set both the OptiScaler build and the plugin belong to, never a guess.

        A plugin digest can be shared by several manifest sets; that is not ambiguous when the
        OptiScaler build pins exactly one of them.
        """
        return self.set_match if self.set_match and self.set_match in (
            self.plugin_sets or ((self.plugin_set,) if self.plugin_set else ())) else None


def inspect_unmanaged(ctx: Context, game: Game) -> Unmanaged | None:
    r = ctx.compat(game)
    exe_dir = game.exe.parent
    if not r.optiscaler_proxy:
        return None
    m = ctx.manifest
    proxy_sha = sha256_or_none(exe_dir / r.optiscaler_proxy)
    set_match = m.optiscaler_set_by_hash().get(proxy_sha or "")
    plugin = exe_dir / "OptiScaler/plugins/MFGUnlocker.asi"
    psha = sha256_or_none(plugin)
    plugin_sets = tuple(sid for sid, s in m.sets.items()
                        if psha is not None and s.mfgu.inner_sha256.get("MFGUnlocker.dll") == psha)
    plugin_set = (plugin_sets[0] if len(plugin_sets) == 1 else
                  set_match if set_match in plugin_sets else
                  plugin_sets[0] if plugin_sets else None)
    up = exe_dir / "OptiScaler/amd_fidelityfx_upscaler_dx12.dll"
    usha = sha256_or_none(up)
    variant = None
    for sid in m.ordered_ids():
        for fam in m.sets[sid].families.values():
            for d, hh in fam.dlls.items():
                if hh == usha:
                    variant = (sid, fam.name, d)
    u = Unmanaged(r.optiscaler_proxy, r.optiscaler_version or optiscaler_version(exe_dir / r.optiscaler_proxy),
                  set_match, plugin_set, cyboman_build(up) if up.exists() else None, variant,
                  plugin_sets=plugin_sets, proxy_sha256=proxy_sha, plugin_sha256=psha,
                  upscaler_sha256=usha)
    if not plugin.exists():
        u.notes.append("no MFGUnlocker.asi plugin")
    elif not plugin_sets:
        u.notes.append("MFGUnlocker.asi is not from any known set")
    elif len(plugin_sets) > 1:
        if set_match in plugin_sets:
            u.notes.append(f"MFGUnlocker.asi is shared by sets {', '.join(plugin_sets)}; "
                           f"the OptiScaler build pins {set_match}")
        else:
            u.notes.append(f"MFGUnlocker.asi matches several sets ({', '.join(plugin_sets)}); "
                           "the OptiScaler build pins none of them")
    if set_match is None:
        u.notes.append(f"{r.optiscaler_proxy} is not a known dashdogy OptiScaler build (stock OptiScaler?)")
    elif not plugin_sets:
        u.notes.append(f"{r.optiscaler_proxy} matches set {set_match}, but MFGUnlocker.asi is not "
                       "from a known set; they are not a known pair")
    elif set_match not in plugin_sets:
        u.notes.append(f"{r.optiscaler_proxy} matches set {set_match}, but MFGUnlocker.asi matches "
                       f"{plugin_set}; they are not a known pair")
    return u
