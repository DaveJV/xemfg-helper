"""Show plans, obtain consent and execute them through one launcher-aware path."""
from __future__ import annotations

from ..context import Context
from ..launchers.session import LauncherError, LauncherSession
from ..plan import Plan, PlanError, RollbackError


def _bind_session(ctx: Context, plans: list[Plan]) -> LauncherSession | None:
    changes = [c for p in plans for c in p.launch_changes]
    if not changes:
        return None
    attached = [p.launcher_session for p in plans if p.launcher_session is not None]
    if attached:
        session = attached[0]
        if all(other is session for other in attached):
            for p in plans:
                if p.launch_changes and p.launcher_session is None:
                    p.launcher_session = session
            session.hold_open = session.hold_open or len(plans) > 1
            return session
        if any(s.approved or s._closed or s._prepared for s in attached):
            raise PlanError("plans were prepared for different launcher sessions; run them separately")
    # Ordinary batch plans each carry their own unused session; one batch gets one session.
    session = LauncherSession(ctx, changes)
    session.hold_open = len(plans) > 1
    for p in plans:
        if p.launch_changes:
            p.launcher_session = session
    return session


def launch_consent_text(plans: list[Plan]) -> str:
    """The exact close/reopen prompt for a preview, or '' when no launcher must close."""
    changes = [c for p in plans for c in p.launch_changes]
    if not changes:
        return ""
    # Never inspect processes here: the preview asks only when execution has to close one.
    targets = {c.target.display for c in changes}
    return ("A launcher must be closed to write these launch options: " + ", ".join(sorted(targets))
            + ". It is closed gracefully, reopened once afterwards, and no game is started.")


def launcher_consent_session(ctx: Context, plans: list[Plan]) -> LauncherSession | None:
    """One operation-scoped session bound to the previewed plans and their instances.

    The caller keeps this session for the execution step. The snapshot it takes here, before
    the user confirms, is the only consent execution may close against.
    """
    changes = [c for p in plans for c in p.launch_changes]
    if not changes:
        return None
    session = _bind_session(ctx, plans)
    if session is not None:
        session.needs_close()
    return session


def needs_launcher_close(ctx: Context, plans: list[Plan]) -> bool:
    session = launcher_consent_session(ctx, plans)
    return bool(session is not None and session.needs_close())


def launch_approval(plan: Plan) -> tuple:
    """The exact launcher target and launch-option change a preview showed for one plan.

    A rebuilt plan must match this before it may touch files: the same install/account
    or Faugus entry, the same observed text and the same proposed text.
    """
    return tuple(
        (c.target.launcher, str(c.target.config), c.target.variant, c.target.appid or "",
         c.target.gameid or "", c.target.account, c.target.entry_path, c.target.entry_prefix,
         c.observed, c.proposed)
        for c in plan.launch_changes
    )


def approval_matches(approved: Plan, rebuilt: Plan) -> bool:
    return launch_approval(approved) == launch_approval(rebuilt)


def confirm_launcher_shutdown(ctx: Context, session: LauncherSession) -> bool:
    """Ask separately about closing a launcher; never reuse a game-operation confirmation."""
    return _confirm_launcher(ctx, session)


def _confirm_launcher(ctx: Context, session: LauncherSession) -> bool:
    confirm = getattr(ctx.ui, "confirm_launcher_shutdown", None)
    if confirm is None:
        ctx.ui.log("a launcher must be closed, but this interface cannot ask for consent; "
                   "close it yourself and retry")
        return False
    return bool(confirm(session.consent_text()))


def _launcher_consent(ctx: Context, session: LauncherSession | None, approved: bool) -> bool:
    """Bind consent to the session's preview snapshot; ask again for a launcher that appeared.

    Returns False when the caller must cancel without touching the launcher or its config.
    """
    if session is None:
        return True
    late = session.late_consent_snapshot()
    if not late and not session.needs_close():
        return True
    if not approved or late:
        if not _confirm_launcher(ctx, session):
            ctx.ui.log("cancelled: the launcher was left open")
            return False
    session.approve()
    if late:
        session.bind_late_consent(late)
    return True


def _run(ctx: Context, plans: list[Plan], *, approved: bool, ask: bool, yes: bool,
         generic_confirmed: bool, dry_run: bool, log: bool, failure: str) -> list[bool]:
    """The one batch runner: one session, per-game commits, stable result positions."""
    if log:
        for p in plans:
            ctx.ui.log(p.render())
    active = [(i, p) for i, p in enumerate(plans) if not p.empty]
    if dry_run or not active:
        return [False for _ in plans]
    session = _bind_session(ctx, [p for _, p in active])
    if not _launcher_consent(ctx, session, approved):
        return [False for _ in plans]
    # Preserve input positions, including skipped, cancelled and failed plans.
    results = [False for _ in plans]
    incomplete = False
    stopped = ""
    try:
        for pos, (i, plan) in enumerate(active):
            if ask and not yes and not approved and not generic_confirmed and not ctx.ui.confirm(
                    "Apply these changes?" if plan.destructive else "Install?"):
                ctx.ui.log("cancelled")
                continue
            try:
                journal = plan.base / ".xemfg" if plan.base and (plan.base / ".xemfg").exists() else None
                plan.execute(journal)
                results[i] = True
            except Exception as e:
                if len(plans) == 1:
                    raise
                ctx.ui.log(failure.format(title=plan.title, error=e))
                if isinstance(e, RollbackError):
                    incomplete = True
                    stopped = "rollback was incomplete"
                elif isinstance(e, LauncherError):
                    stopped = "the launcher could not be kept safe"
                if stopped:
                    if pos + 1 < len(active):
                        ctx.ui.log(f"stopped: {stopped}; remaining installs were not changed")
                    break
    finally:
        if session is not None and session.hold_open and session.auto_finish:
            if incomplete:
                ctx.ui.warn("the launcher was left closed because rollback was incomplete; "
                            "open it yourself after checking the kept journal")
            else:
                session.finish(all(results[i] for i, _ in active))
    return results


def execute_plans(ctx: Context, plans: list[Plan], *, approved: bool = True, log: bool = False) -> list[bool]:
    """Execute already-approved plans, sharing one launcher session per batch.

    Used by the TUI after its preview modal and by callers that have already confirmed.
    A launcher is closed at most once and reopened at most once for the whole batch.
    """
    return _run(ctx, plans, approved=approved, ask=False, yes=False, generic_confirmed=False,
                dry_run=False, log=log, failure="{title}: {error}")


def run_plans(ctx: Context, plans: list[Plan], dry_run: bool = False, yes: bool = False,
              confirmed: bool = False, generic_confirmed: bool = False,
              log: bool = True) -> list[bool]:
    return _run(ctx, plans, approved=confirmed, ask=True, yes=yes,
                generic_confirmed=generic_confirmed, dry_run=dry_run, log=log,
                failure="{title}: failed ({error})")


def run_plan(ctx: Context, plan: Plan, dry_run: bool = False, yes: bool = False) -> bool:
    """Returns True if the plan was executed."""
    results = run_plans(ctx, [plan], dry_run, yes)
    return bool(results and results[0])
