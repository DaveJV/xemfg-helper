"""Launch options: show them, and recover legacy queued Steam writes once Steam is closed.

New operations never queue: a confirmed operation closes Steam gracefully, writes and
reopens it. This module only keeps the 0.3.0/0.3.1 recovery path working.
"""
from __future__ import annotations

import copy
from pathlib import Path

from .. import launchopts as lo
from ..backends import get_backend
from ..backends.base import Options
from ..context import Context
from ..fsutil import atomic_write_bytes
from ..launchers import steam_writer
from ..models import Game
from ..plan import FileSnapshot, StalePlanError
from ..platform import dll_override_name
from ..registry import Registry
from .common import OpError


def show(ctx: Context, game: Game) -> tuple[list[str], str]:
    st = ctx.state(game.exe.parent) if game.exe else None
    if st:
        opts = Options.from_dict(st.options)
    else:
        c = ctx.config
        opts = Options(c.default_proxy, "FSRFG", c.fsr4, c.gpu_family, c.dmfg_target)
    return lo.display_lines(dll_override_name(opts.proxy), get_backend().launch_env(opts))


def _account_config(cfgs, appid: str, item: dict, pinned: str = ""):
    account = pinned or str(item.get("account") or "")
    if account:
        hit = next((c for c in cfgs if steam_writer.account_id(c) == account), None)
        if hit is None:
            return None, f"Steam account {account} no longer has a userdata config"
        return hit, None
    hits = [c for c in cfgs if steam_writer.has_app(c, appid)]
    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        return None, "several Steam accounts have this game; sign in to the account you use and retry"
    return None, "no Steam account config has this game; the entry was left for review"


def _steam_now(ctx: Context) -> bool:
    from ..launchers.control import LiveProcessTable, foreign_launcher_processes, steam_instances

    processes = getattr(ctx, "processes", None) or LiveProcessTable()
    return (bool(steam_instances(processes))
            or bool(foreign_launcher_processes(processes, "steam"))
            or bool(ctx.steam_running()))


def _reconstruct(state, appid: str, current: str):
    """The managed change recorded in valid installed state, applied to fresh launch text."""
    ls = state.launch
    if ls.target != "steam" or not ls.dll:
        return None, "the installed state has no managed Steam launch change"
    env = dict(ls.env)
    remove_env = {k: None for k in lo.xemfg_added_env(ls.env, ls.original) if k not in env}
    remove_env["PROTON_USE_OPTISCALER"] = None
    try:
        desired = lo.steam_apply(current, ls.dll, "n,b", {**env, **remove_env})
    except lo.LaunchOptsError as e:
        return None, f"the recorded launch change cannot be rebuilt: {e}"
    if lo.override_mode(desired, ls.dll) != "n,b":
        return None, "the recorded launch change no longer resolves to a managed override"
    for key, value in env.items():
        if lo.env_value(desired, key) != value:
            return None, f"the recorded environment variable {key} could not be rebuilt"
    return desired, None


def _verified_write(ctx: Context, cfg: Path, appid: str, desired: str, backups_dir: Path) -> str:
    """Write one legacy value through the existing writer and restore it if the result differs.

    The restore is refused when a launcher appeared or the file changed after our write, so a
    newer Steam/config edit is never overwritten.
    """
    before = cfg.read_bytes()
    steam_writer.write_launch_options(cfg, appid, desired, backups_dir)
    written = cfg.read_bytes()

    def restore() -> None:
        if not _steam_now(ctx) and cfg.read_bytes() == written:
            atomic_write_bytes(cfg, before)

    try:
        actual = steam_writer.parse_launch_options(
            written.decode("utf-8", errors="surrogateescape"), appid)
    except Exception:
        restore()
        raise
    if actual != desired:
        restore()
    return actual


def _persist_queue_removal(ctx: Context, base: Registry, appid: str) -> tuple[Registry | None, str]:
    """Persist a queue removal on a copy, publishing only after the guarded save succeeds."""
    candidate = copy.deepcopy(base)
    candidate.steam_queue.pop(appid, None)
    try:
        snapshot = ctx.registry_snapshot_for(base)
        data = candidate.staged_save(snapshot=snapshot).data
        current = FileSnapshot.capture(candidate.path)
        if (current.present, current.content) != (snapshot.present, snapshot.content):
            raise StalePlanError(f"{candidate.path} changed while the queue was being recovered")
        candidate.save()
    except Exception as e:
        return None, str(e) or type(e).__name__
    ctx.publish_registry(candidate, data)
    return candidate, ""


def apply_queued(ctx: Context, yes: bool = False) -> list[str]:
    if not getattr(ctx.host, "writes_launch_options", True):
        raise OpError(f"launch options are not written on {ctx.host.name}; the legacy queue is a Linux feature")
    if _steam_now(ctx):
        raise OpError("Steam is still running; close it first (it rewrites localconfig.vdf on exit)")
    work = ctx.registry
    if not work.steam_queue:
        return []
    steam = ctx.library().steam
    cfgs = steam.userdata_configs() if steam else []
    if not cfgs:
        raise OpError("no Steam user config found")
    done: list[str] = []
    for appid, item in list(work.steam_queue.items()):
        title = item.get("title", appid)
        if _steam_now(ctx):
            done.append(f"{title}: kept for review - Steam started while the queue was being recovered")
            continue
        key = str(item.get("key") or "")
        entry = work.get(key) if key else None
        if entry is None:
            done.append(f"{title}: kept for review - no registered install matches this legacy entry")
            continue
        if entry.status != "installed":
            done.append(f"{title}: kept for review - the game is marked removed")
            continue
        if (entry.appid or "") != appid:
            done.append(f"{title}: kept for review - the entry's appid does not match its install")
            continue
        state = ctx.state(Path(entry.exe_dir))
        if state is None:
            done.append(f"{title}: kept for review - the install state is missing")
            continue
        cfg, problem = _account_config(cfgs, appid, item, state.launch.account)
        if cfg is None:
            done.append(f"{title}: kept for review - {problem}")
            continue
        try:
            cur = steam_writer.read_launch_options(cfg, appid)
        except Exception:
            done.append(f"{title}: kept for review - localconfig.vdf is unreadable")
            continue
        desired, problem = _reconstruct(state, appid, cur)
        if desired is None:
            done.append(f"{title}: kept for review - {problem}")
            continue
        if desired == cur:
            updated, problem = _persist_queue_removal(ctx, work, appid)
            if updated is None:
                done.append(f"{title}: kept for review - could not update the queue ({problem})")
                continue
            work = updated
            done.append(f"{title}: already applied")
            continue
        account = steam_writer.account_id(cfg)
        preview = (f"{title} (Steam account {account})\n"
                   f"  now: {cur!r}\n"
                   f"  reconstructed from installed state: {desired!r}")
        if item.get("options", "") != desired:
            preview += "\n  the queued text is stale; it is not replayed"
        ctx.ui.log(preview)
        if not yes and not ctx.ui.confirm("Write this reconstructed legacy Steam launch option?"):
            done.append(f"{title}: kept (not confirmed)")
            continue
        if _steam_now(ctx):
            done.append(f"{title}: kept for review - Steam started before the write")
            continue
        try:
            if steam_writer.read_launch_options(cfg, appid) != cur:
                done.append(f"{title}: kept for review - the launch options changed during confirmation")
                continue
        except Exception:
            done.append(f"{title}: kept for review - localconfig.vdf is unreadable")
            continue
        if _steam_now(ctx):
            done.append(f"{title}: kept for review - Steam started before the write")
            continue
        try:
            actual = _verified_write(ctx, cfg, appid, desired, ctx.paths.backups_dir)
        except Exception as e:
            done.append(f"{title}: kept for review - {e}")
            continue
        if actual != desired:
            done.append(f"{title}: kept for review - written value did not verify")
            continue
        updated, problem = _persist_queue_removal(ctx, work, appid)
        if updated is None:
            done.append(f"{title}: kept for review - the launch option was written, but the queue "
                        f"could not be updated ({problem})")
            continue
        work = updated
        done.append(f"{title}: {desired}")
    return done
