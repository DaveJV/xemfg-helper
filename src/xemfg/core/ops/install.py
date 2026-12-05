"""install, update, rollback, repair (thin wrappers around apply.build)."""
from __future__ import annotations

from dataclasses import dataclass

from ..context import Context
from ..gpu import GpuChoice
from ..models import Game, Tier
from ..plan import Plan, RollbackError
from . import apply
from .common import OpError, openfg_conflict
from .run import (approval_matches, confirm_launcher_shutdown, execute_plans, launch_approval, run_plan,
                  run_plans)
from .uninstall import build_uninstall


@dataclass
class Result:
    game: Game
    ok: bool
    message: str = ""


def install(ctx: Context, game: Game, req: apply.Request, dry_run=False, yes=False) -> Result:
    prep = apply.build(ctx, game, req, dry_run=dry_run)
    done = run_plan(ctx, prep.plan, dry_run, yes)
    return Result(game, done or dry_run or prep.plan.empty, "installed" if done else "")


def compatible_games(ctx: Context, tiers=(Tier.NATIVE_FG,)) -> list[Game]:
    out = []
    for g in ctx.library().games:
        if g.exe is None:
            continue
        r = ctx.compat(g)
        if r.tier in tiers and ctx.state(g.exe.parent) is None:
            out.append(g)
    return out


def install_batch(ctx: Context, games: list[Game], req: apply.Request, dry_run=False, yes=False,
                  on_progress=None) -> list[Result]:
    """One confirmation for the whole batch, then per-game results (failures don't stop the rest).

    A game whose proxy name another mod holds gets the first free name; the plans shown say so."""
    req = apply.Request(**{**vars(req), "auto_proxy": True})
    preps, results = [], []
    for g in games:
        try:
            preps.append(apply.build(ctx, g, apply.Request(**{**vars(req)}), dry_run=dry_run))
        except OpError as e:
            results.append(Result(g, False, str(e)))
    for p in preps:
        ctx.ui.log(p.plan.render())
    if dry_run or not preps:
        return results + [Result(p.game, True, "dry run") for p in preps]
    if not yes and not ctx.ui.confirm(f"Install XeMFG into {len(preps)} game(s)?"):
        return results + [Result(p.game, False, "cancelled") for p in preps]
    built: list[Plan] = []
    built_games: list[Game] = []
    stale: list[Game] = []
    for i, p in enumerate(preps):
        if on_progress:
            on_progress(i, len(preps), p.game)
        try:
            # rebuild against the now-populated cache so every file is hash-compared (same proxy name)
            prep = apply.build(ctx, p.game, apply.Request(**{**vars(req), "proxy": p.opts.proxy}))
            if not approval_matches(p.plan, prep.plan):
                stale.append(p.game)
                continue
            built.append(prep.plan)
            built_games.append(p.game)
        except Exception as e:  # keep going
            results.append(Result(p.game, False, str(e)))
    if stale:
        # Nothing from this batch runs: the user did not see this launcher change.
        results += [Result(g, False, "launch options changed since the preview; nothing was written")
                    for g in stale]
        results += [Result(g, False, "not run: another game's preview changed") for g in built_games]
        return results
    executed = run_plans(ctx, built, yes=True, generic_confirmed=True, log=False)
    for game, ok in zip(built_games, executed):
        results.append(Result(game, ok, "installed" if ok else "failed"))
    return results


def update(ctx: Context, game: Game, set_id: str | None = None, dry_run=False, yes=False, only=None, to=None,
           allow_unverified=False, gpu_choice: GpuChoice | None = None) -> Result:
    """Move a game's components to the newest versions (pinned ones stay). `set_id`: a whole pairing."""
    from . import components

    if set_id:
        to = {**ctx.manifest.versions_of(set_id), **(to or {})}
    done, up = components.update(ctx, game, only, to, allow_unverified, dry_run, yes, gpu_choice=gpu_choice)
    msg = up.message + ("; " + "; ".join(up.skipped) if up.skipped else "")
    return Result(game, done, msg if done or up.prep is None else "")


def update_batch(ctx: Context, games: list[Game], only=None, to=None, allow_unverified=False,
                 dry_run=False, yes=False, gpu_choice: GpuChoice | None = None) -> list[Result]:
    """Update several games with one plan review, one confirmation and one launcher session."""
    from . import components

    picked = gpu_choice if gpu_choice is not None else GpuChoice()
    ups: list[tuple[int, components.UpdatePlan]] = []
    out: dict[int, Result] = {}
    for i, game in enumerate(games):
        conflict = openfg_conflict(game)
        if conflict:
            # The record and Restore stay; a component update is not offered or counted while
            # another frame-generation runtime occupies the folder.
            out[i] = Result(game, True, f"OpenFG is installed ({', '.join(conflict)}); "
                                        "component update not offered while it is present")
            continue
        try:
            ups.append((i, components.plan_update(ctx, game, only, to, allow_unverified, dry_run,
                                                  gpu_choice=picked)))
        except OpError as e:
            out[i] = Result(game, False, str(e))
    for _, up in ups:
        if up.skipped:
            ctx.ui.log(f"{up.game.title}: " + "; ".join(up.skipped))
        if up.prep is not None:
            ctx.ui.log(up.prep.plan.render())

    # A game with nothing to update still gets its result, even when another game in the
    # same batch does update.
    for i, up in ups:
        if up.prep is None:
            msg = up.message + ("; " + "; ".join(up.skipped) if up.skipped else "")
            out[i] = Result(up.game, True, msg)

    planned = [(i, up) for i, up in ups if up.prep is not None]
    if dry_run or not planned:
        for i, up in ups:
            msg = up.message + ("; " + "; ".join(up.skipped) if up.skipped else "")
            out[i] = Result(up.game, True, "dry run" if dry_run else msg)

    if not dry_run and planned:
        if yes and not allow_unverified:
            bad = [(up, up.prep.unverified) for _, up in planned if up.prep.unverified]
            if bad:
                up, reasons = bad[0]
                raise OpError(f"{up.game.title}: {'; '.join(reasons)}. This combination is not one upstream "
                              "documents; pass --allow-unverified to install it without being asked")
        if not yes and not ctx.ui.confirm(f"Update {len(planned)} install(s)?"):
            for i, up in planned:
                out[i] = Result(up.game, False, "cancelled")
        else:
            fresh: list[tuple[int, components.UpdatePlan]] = []
            stale: list[tuple[int, components.UpdatePlan]] = []
            for i, up in planned:
                try:
                    new = components.plan_update(ctx, up.game, only, to, allow_unverified, False,
                                                 gpu_choice=picked)
                except Exception as e:
                    out[i] = Result(up.game, False, str(e))
                    continue
                if new.prep is None:
                    if launch_approval(up.prep.plan):
                        stale.append((i, up))
                    else:
                        out[i] = Result(up.game, True, "up to date")
                    continue
                if not approval_matches(up.prep.plan, new.prep.plan):
                    stale.append((i, up))
                    continue
                fresh.append((i, new))
            if stale:
                for i, up in stale:
                    out[i] = Result(up.game, False, "launch options changed since the preview; nothing was written")
                for i, up in fresh:
                    out[i] = Result(up.game, False, "not run: another game's preview changed")
            else:
                executed = run_plans(ctx, [up.prep.plan for _, up in fresh], yes=True,
                                     generic_confirmed=True, log=False)
                for (i, up), ok in zip(fresh, executed):
                    msg = up.message + ("; " + "; ".join(up.skipped) if up.skipped else "")
                    out[i] = Result(up.game, ok, msg if ok else "failed")
    return [out[i] for i in range(len(games))]


def rollback(ctx: Context, game: Game, to: str | None = None, dry_run=False, yes=False, component=None,
             allow_unverified=False, gpu_choice: GpuChoice | None = None) -> Result:
    """Back to the previous combination, a set (`to`), or one component's previous (or `to`) version."""
    from . import components

    done, up = components.rollback(ctx, game, component, to, allow_unverified, dry_run, yes, gpu_choice=gpu_choice)
    return Result(game, done, up.message if done else "")


@dataclass
class _CleanRepair:
    game: Game
    req: apply.Request
    uninstall: Plan
    preview: apply.Prepared
    old_launch: object
    display: Plan


def _prepare_clean_repair(ctx: Context, game: Game, picked: GpuChoice, *,
                          fg_input: str | None, dry_run: bool) -> _CleanRepair:
    st = ctx.state(game.exe.parent) if game.exe else None
    if st is None:
        raise OpError(f"{game.title}: not installed by xemfg")
    req = apply.Request(mode="install", fg_input=fg_input, proxy=st.options["proxy"],
                        fsr4=st.options["fsr4"], dmfg_target=st.options["dmfg_target"],
                        allow_anticheat=st.options.get("allow_anticheat", False),
                        fsr4_explicit=True, gpu_choice=picked)
    req = apply.preflight_clean_repair(ctx, game, req)  # validates input + target pairing first
    old_launch = st.launch
    un = build_uninstall(ctx, game, mark_registry=False, include_launch=False, metadata=False)
    # Net launch change shown below; a dry run must stay read-only and never download.
    preview = apply.build(ctx, game, req, launch_pin=old_launch, dry_run=dry_run)
    preview_launch = [t for t in preview.plan.texts if t.label.endswith("launch options")]
    display = Plan(f"clean repair {game.title}", base=game.exe.parent)
    display.ops, display.warnings = list(un.ops), list(un.warnings)
    display.notes = list(un.notes) + ["then a fresh install with the recorded options; "
                                     "the original install is restored if that fails"]
    display.texts = list(un.texts) + preview_launch
    return _CleanRepair(game, req, un, preview, old_launch, display)


def _clean_repair_session(ctx: Context, items: list[_CleanRepair]):
    from ..launchers.session import LauncherSession

    changes = [c for item in items for c in item.preview.plan.launch_changes]
    if not changes:
        return None
    session = LauncherSession(ctx, changes)
    session.auto_finish = False  # reopen only after the file rollback outcome is known
    session.hold_open = True
    for item in items:
        if item.preview.plan.launch_changes:
            item.preview.plan.launcher_session = session
    return session


def _clean_repair_apply(ctx: Context, item: _CleanRepair, session) -> None:
    """Run one game's uninstall and verified reinstall; the caller owns the shared session."""
    from ..launchers.session import LauncherChanged

    game, req, un, preview, old_launch = item.game, item.req, item.uninstall, item.preview, item.old_launch
    if session is not None:
        session.verify_ready()
        session.verify_preview(item.preview.plan.launch_changes)
    undo = un.execute(keep_undo=True)
    try:
        ctx._compat.pop(game.key, None)
        prep = apply.build(ctx, game, req, launch_pin=old_launch)  # against the restored files
        if not approval_matches(preview.plan, prep.plan):
            raise LauncherChanged("launch options or the pinned launcher entry changed during clean repair; "
                                  "the original install was restored")
        if prep.plan.launch_changes:
            if session is None:
                raise LauncherChanged("clean repair prepared a launch change that was not in the preview; "
                                      "the original install was restored")
            prep.plan.launcher_session = session
            session.hold_open = True
        executed = execute_plans(ctx, [prep.plan], approved=True, log=True)
        if not executed or not executed[0]:
            raise OpError("clean reinstall did not run; the original install was restored")
    except BaseException:
        undo.rollback()
        raise
    undo.cleanup()


def _clean_repair_finish(ctx: Context, session, incomplete: bool) -> None:
    if session is None:
        return
    if incomplete:
        ctx.ui.warn("the launcher was left closed because rollback was incomplete; "
                    "open it yourself after checking the kept journal")
    else:
        session.finish(True)


def repair(ctx: Context, game: Game, reset_ini=False, clean=False, dry_run=False, yes=False,
           proxy: str | None = None, gpu_choice: GpuChoice | None = None,
           fg_input: str | None = None) -> Result:
    picked = gpu_choice if gpu_choice is not None else GpuChoice()
    st = ctx.state(game.exe.parent) if game.exe else None
    if st is None:
        raise OpError(f"{game.title}: not installed by xemfg")
    if clean:
        item = _prepare_clean_repair(ctx, game, picked, fg_input=fg_input, dry_run=dry_run)
        ctx.ui.log(item.display.render())
        if dry_run:
            return Result(game, True, "dry run")
        if not yes and not ctx.ui.confirm("Clean repair: roll back, reinstall and apply these changes?"):
            return Result(game, False, "cancelled")

        session = _clean_repair_session(ctx, [item])
        if session is not None:
            closing = session.needs_close()
            try:
                if closing:
                    if not confirm_launcher_shutdown(ctx, session):
                        return Result(game, False, "cancelled: the launcher was left open")
                    session.approve()
                # The approved net edit is checked even when the launcher is already closed, so a
                # stale preview fails before the uninstall touches any game file.
                session.verify_preview()
                if closing:
                    session.close()  # consent and closure precede every game-file mutation
            except BaseException:
                if session._closed:
                    session.finish(False)
                raise

        try:
            _clean_repair_apply(ctx, item, session)
        except BaseException as exc:
            if session is not None and not isinstance(exc, RollbackError):
                session.finish(False)
            raise
        if session is not None:
            session.finish(True)
        ctx.ui.log("reinstalled")
        return Result(game, True, "clean reinstall")
    prep = apply.build(ctx, game, apply.Request(mode="repair", reset_ini=reset_ini, proxy=proxy,
                                               gpu_choice=picked, fg_input=fg_input), dry_run=dry_run)
    done = run_plan(ctx, prep.plan, dry_run, yes)
    return Result(game, done or prep.plan.empty, "repaired" if done else ("nothing to repair" if prep.plan.empty else ""))


def repair_clean_batch(ctx: Context, games: list[Game], dry_run=False, yes=False,
                       proxy: str | None = None, gpu_choice: GpuChoice | None = None,
                       fg_input: str | None = None) -> list[Result]:
    """Clean repair for several games with one launcher close/reopen for the whole batch."""
    from ..launchers.session import LauncherError

    picked = gpu_choice if gpu_choice is not None else GpuChoice()
    items: list[tuple[int, _CleanRepair]] = []
    out: dict[int, Result] = {}
    for i, game in enumerate(games):
        try:
            items.append((i, _prepare_clean_repair(ctx, game, picked, fg_input=fg_input, dry_run=dry_run)))
        except OpError as e:
            out[i] = Result(game, False, str(e))
    for _, item in items:
        ctx.ui.log(item.display.render())
    if dry_run or not items:
        for i, item in items:
            out[i] = Result(item.game, True, "dry run")
        return [out[i] for i in range(len(games))]
    if not yes and not ctx.ui.confirm(
            f"Clean repair {len(items)} install(s): roll back, reinstall and apply these changes?"):
        for i, item in items:
            out[i] = Result(item.game, False, "cancelled")
        return [out[i] for i in range(len(games))]

    session = _clean_repair_session(ctx, [item for _, item in items])
    if session is not None:
        closing = session.needs_close()
        try:
            if closing:
                if not confirm_launcher_shutdown(ctx, session):
                    for i, item in items:
                        out[i] = Result(item.game, False, "cancelled: the launcher was left open")
                    return [out[i] for i in range(len(games))]
                session.approve()
            session.verify_preview()  # every approved net edit, before any game file changes
            if closing:
                session.close()
        except BaseException:
            if session._closed:
                session.finish(False)
            raise

    stopped = False
    incomplete = False
    try:
        for i, item in items:
            if stopped:
                out[i] = Result(item.game, False, "not run: an earlier clean repair stopped the batch")
                continue
            try:
                _clean_repair_apply(ctx, item, session)
            except RollbackError:
                out[i] = Result(item.game, False, "failed; rollback was incomplete")
                incomplete = True
                stopped = True
                continue
            except LauncherError as e:
                out[i] = Result(item.game, False, str(e))
                stopped = True
                continue
            except Exception as e:
                out[i] = Result(item.game, False, str(e))
                continue
            ctx.ui.log(f"{item.game.title}: reinstalled")
            out[i] = Result(item.game, True, "clean reinstall")
    finally:
        _clean_repair_finish(ctx, session, incomplete)
    return [out[i] for i in range(len(games))]


def repair_batch(ctx: Context, games: list[Game], reset_ini=False, dry_run=False, yes=False,
                 proxy: str | None = None, gpu_choice: GpuChoice | None = None) -> list[Result]:
    """One plan review and one launcher session for an ordinary repair of several games."""
    picked = gpu_choice if gpu_choice is not None else GpuChoice()
    preps: list[tuple[int, apply.Prepared]] = []
    out: dict[int, Result] = {}
    for i, g in enumerate(games):
        try:
            preps.append((i, apply.build(ctx, g, apply.Request(mode="repair", reset_ini=reset_ini,
                                                                proxy=proxy, gpu_choice=picked),
                                         dry_run=dry_run)))
        except OpError as e:
            out[i] = Result(g, False, str(e))
    for _, p in preps:
        ctx.ui.log(p.plan.render())
    if dry_run or not preps:
        for i, p in preps:
            out[i] = Result(p.game, True, "dry run")
        return [out[i] for i in range(len(games))]
    if not yes and not ctx.ui.confirm(f"Repair {len(preps)} install(s)?"):
        for i, p in preps:
            out[i] = Result(p.game, False, "cancelled")
        return [out[i] for i in range(len(games))]
    executed = run_plans(ctx, [p.plan for _, p in preps], yes=True, generic_confirmed=True, log=False)
    for (i, p), ok in zip(preps, executed):
        if p.plan.empty:
            out[i] = Result(p.game, True, "nothing to repair")
        else:
            out[i] = Result(p.game, ok, "repaired" if ok else "not changed")
    return [out[i] for i in range(len(games))]
