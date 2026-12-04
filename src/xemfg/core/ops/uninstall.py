"""Exact removal from state: only files xemfg added or replaced are touched."""
from __future__ import annotations

import copy

from .. import ini as ini_mod
from .. import iniownership
from .. import launchopts as lo
from ..context import Context
from ..models import Game
from ..plan import Plan, TextChange
from ..state import STATE_DIR, GameState, now
from .common import OpError

INI = "OptiScaler.ini"


def build_uninstall(ctx: Context, game: Game, mark_registry: bool = True, *,
                    include_launch: bool = True, metadata: bool = True, preview: bool = False) -> Plan:
    exe_dir = game.exe.parent
    st = ctx.state(exe_dir)
    if st is None:
        raise OpError(f"{game.title}: not installed by xemfg (no {STATE_DIR}/state.json)")
    plan = Plan(f"uninstall XeMFG from {game.title}", base=exe_dir)
    dirs = set()
    from .apply import changed_by_someone_else

    for rel, mf in sorted(st.files.items()):
        dest = exe_dir / rel
        if changed_by_someone_else(dest, mf):
            plan.warnings.append(f"{rel} changed since xemfg installed it (another mod or a game update?); "
                                 "left as it is")
            dirs.update(p for p in dest.parents if exe_dir in p.parents)
            continue
        if mf.action == "added":
            if dest.exists():
                plan.delete(dest)
            dirs.update(p for p in dest.parents if exe_dir in p.parents)
        elif mf.action == "replaced" and mf.backup:
            bk = exe_dir / mf.backup
            if bk.exists():
                plan.copy(bk, dest, note="restore original")
            else:
                plan.warnings.append(f"backup of {rel} is missing; leaving the current file")
    # ini: created -> delete; otherwise put back only the keys xemfg changed
    ip = exe_dir / INI
    if ip.exists():
        if st.ini.created:
            from ..fsutil import sha256_or_none
            if st.ini.generated_sha256 and sha256_or_none(ip) == st.ini.generated_sha256:
                plan.delete(ip)
            else:
                plan.warnings.append(f"{INI} has user changes or no verifiable generated ownership; left as it is")
        else:
            text = ini_mod.read_text(ip)
            ini = ini_mod.Ini(text)
            records = [iniownership.OwnedKey(**r) for r in st.ini.spoof_ownership
                       if set(r) == {"section", "key", "original", "last_write"}]
            scoped = {(r.section.casefold(), r.key.casefold()) for r in records}
            for sec, kv in st.ini.original.items():
                for k, v in kv.items():
                    if v is not None and (sec.casefold(), k.casefold()) not in scoped:
                        ini.set(sec, k, v)
            if records:
                result = iniownership.restore_spoof_keys(ini.text(), records)
                for conflict in result.conflicts:
                    plan.warnings.append(f"spoof key {conflict}")
                for label in result.released:
                    plan.notes.append(f"spoof key {label} released")
                new_text = result.text
            else:
                new_text = ini.text()
            if new_text != text:
                plan.write(ip, new_text.encode("utf-8", errors="surrogateescape"), note="restore xemfg keys")
                plan.texts.append(TextChange(INI, ini_mod.unified_diff(text, new_text, INI)))
    # our state dir (state, backups, journals)
    sd = exe_dir / STATE_DIR
    for p in sorted(sd.rglob("*"), reverse=True) if sd.exists() else []:
        if p.is_file():
            plan.delete(p)
        else:
            dirs.add(p)
    dirs.add(sd)
    for d in sorted(dirs, key=lambda p: -len(p.parts)):
        plan.rmdir(d)

    handled = _launch_removal(ctx, plan, game, st) if include_launch else False
    if metadata and not handled and game.appid and ctx.registry.steam_queue.get(game.appid):
        plan.warnings.append("legacy queued Steam launch options are kept for review; "
                             "close Steam and run `xemfg launch-opts --apply-queued`")

    if metadata and mark_registry:
        # Journal the registry (including the legacy queue) with the removed files. A copy keeps
        # the in-memory registry unchanged if execution or rollback fails.
        snapshot = ctx.registry_snapshot_for(ctx.registry, read_only=True) if preview else ctx.registry_snapshot_for(ctx.registry)
        registry = copy.deepcopy(ctx.registry)
        e = registry.get(game.key)
        if e:
            e.status, e.removed_at = "removed", now()
        if handled and game.appid:
            # only after this plan's verified launch write
            registry.steam_queue.pop(game.appid, None)
        elif game.appid and registry.steam_queue.get(game.appid):
            plan.notes.append("kept the legacy queued Steam launch options for review")
        staged = plan.stage_registry(registry, snapshot=snapshot)
        staged.publish = lambda: ctx.publish_registry(registry, staged.data)
    ctx.bind_native_gate(plan, game, "uninstall")
    return plan


def _launch_removal(ctx: Context, plan: Plan, game: Game, st: GameState) -> bool:
    from .apply import current_launch_text
    from ..launchers.session import LauncherError, LauncherSession, LaunchChange, target_for

    ls = st.launch
    if not ls.target:
        return False
    if not getattr(ctx.host, "writes_launch_options", True):
        raise OpError(f"{game.title}: xemfg recorded {ls.target} launch options for this install on another "
                      "host (Proton/Wine); uninstall it there. Nothing was removed.")
    try:
        target = target_for(ctx, game, ls)
    except LauncherError as e:
        # A recorded launch change cannot be removed safely when its target is gone or changed:
        # fail before deleting state/files instead of claiming a clean uninstall.
        raise OpError(f"{game.title}: cannot resolve the recorded {ls.target} launch target: {e}") from None
    if target is None:
        raise OpError(f"{game.title}: cannot resolve the recorded {ls.target} launch target; "
                      "nothing was removed. Refresh the game library or restore the launcher entry, then retry.")
    cur = current_launch_text(ctx, game, ls) or ""
    env = {k: None for k in lo.xemfg_added_env(ls.env, ls.original)}
    apply_fn = lo.faugus_apply if target.launcher == "faugus" else lo.steam_apply
    from .apply import changed_by_someone_else

    proxy = st.options.get("proxy", "")
    taken_over = proxy in st.files and changed_by_someone_else(game.exe.parent / proxy, st.files[proxy])
    if taken_over:
        plan.notes.append(f"{proxy} now belongs to another mod, which needs its {ls.dll} launch override; "
                          "leaving it")
    try:
        if ls.had_override or taken_over:
            # the override was there before xemfg: leave it exactly as it is
            plan.notes.append(f"{ls.dll} was already overridden before xemfg; leaving that override")
            mode = lo.override_mode(cur, ls.dll)
            new = apply_fn(cur, ls.dll, mode, env) if mode else apply_fn(cur, ls.dll, None, env)
        else:
            new = apply_fn(cur, ls.dll, None, env)
    except lo.LaunchOptsError as e:
        raise OpError(f"{game.title}: {e}") from None
    if new == cur:
        return True
    plan.texts.append(TextChange(f"{ls.target.capitalize()} launch options", f"- {cur!r}\n+ {new!r}"))
    plan.notes.append(
        f"{target.display}: launch options are written only while it is closed; it is closed gracefully "
        "and reopened once only if it was running. No game is started.")

    def recompute(text: str) -> str:
        if ls.had_override or taken_over:
            mode = lo.override_mode(text, ls.dll)
            return apply_fn(text, ls.dll, mode, env) if mode else apply_fn(text, ls.dll, None, env)
        return apply_fn(text, ls.dll, None, env)

    change = LaunchChange(
        target=target, label=f"{ls.target.capitalize()} launch options", observed=cur, proposed=new,
        apply_fn=recompute, watch_dll=ls.dll, watch_env=tuple(env))
    plan.launch_changes = [change]
    plan.launcher_session = LauncherSession(ctx, [change])
    return True


def uninstall(ctx: Context, game: Game, dry_run=False, yes=False) -> bool:
    from .run import run_plan

    return run_plan(ctx, build_uninstall(ctx, game), dry_run, yes)
