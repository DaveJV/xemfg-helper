"""Worker-only GUI actions using the existing corrected core plans and runner."""
from contextlib import nullcontext

from ..core.context import Context
from ..core.host import WindowsHost, native_game_writes_blocked
from ..core.windows.deploy import NativeTestDeployment
from ..core.windows.beta import WindowsProductionAdapter
from .contracts import ApplyResult


def write_available(ctx):
    """Preview/apply is available on a supported host; execution still needs explicit confirmation.

    Windows production plans are activated only inside ``execute`` after the exact-plan
    confirmation; a scan never gains write access.
    """
    if not isinstance(ctx, Context):
        return False
    if ctx.host.name != "windows":
        return ctx.host.name == "linux" and not native_game_writes_blocked()
    return ctx.host.deployment is None or isinstance(
        ctx.host.deployment, (NativeTestDeployment, WindowsProductionAdapter))


def execute_update(ctx, ui, checkpoint, request):
    """Update one component explicitly, preserving the game's recorded configuration.

    The selected release must be known (or resolvable from upstream). Pins stay
    authoritative, an unmanaged install is refused, and the existing plan
    confirmation and native gate still decide the write.
    """
    from ..core.gpu import GpuChoice
    from ..core.host import GameWritesBlocked
    from ..core.manifest import FILE_COMPONENTS
    from ..core.ops import apply
    from ..core.ops.check import refresh
    from ..core.ops.components import current_versions
    from ..core.ops.run import execute_plans
    from .bridge import WritesBlocked
    from .production import COMPONENT_LABELS
    from .reviews import update_review

    if not write_available(ctx):
        raise WritesBlocked("Game writes are locked on this system.")
    key = str(getattr(request, "key", "") or "")
    component = str(getattr(request, "component", "") or "")
    version = str(getattr(request, "version", "") or "")
    if component not in (*FILE_COMPONENTS, "cyboman"):
        raise WritesBlocked("Choose a component this window can update.")
    if not version:
        raise WritesBlocked("No component release was chosen; refresh the Updates list.")
    game = ctx.library(refresh=True, snapshot=False).by_key(key)
    if game is None or game.exe is None:
        raise WritesBlocked("The game or its executable is no longer available; rescan.")
    state = ctx.state(game.exe.parent)
    if state is None or not state.components:
        raise WritesBlocked("This game is not managed by XeMFG Helper; nothing was changed.")
    pin_key = "fsr4" if component == "cyboman" else component
    if state.pinned(pin_key):
        raise WritesBlocked(f"{COMPONENT_LABELS.get(component, component)} is pinned; unpin it first.")
    if component == "cyboman" and state.components.get("fsr4", {}).get("kind") != "cyboman":
        raise WritesBlocked("The FSR4 slot does not hold a cyboman DLL; nothing was changed.")
    if version not in ctx.manifest.components.get(component, {}):
        try:
            refresh(ctx, ui.log)
        except Exception as exc:
            raise WritesBlocked(f"Could not read {version} from upstream: {exc}") from None
        ctx.reload_manifest()
    if version not in ctx.manifest.components.get(component, {}):
        raise WritesBlocked("That release is no longer the resolved upstream version; "
                            "Refresh the Updates list and choose again.")
    current = current_versions(ctx, state).get(component, "?")
    if current == version:
        return ApplyResult(False, f"{COMPONENT_LABELS.get(component, component)} is already {version}.")

    dep = ctx.host.deployment if isinstance(ctx.host, WindowsHost) else None
    if isinstance(ctx.host, WindowsHost):
        if dep is None:
            dep = WindowsProductionAdapter(ctx, game=game)
            ctx.host.deployment = dep
        elif isinstance(dep, WindowsProductionAdapter):
            dep.game = game

    checkpoint()
    req = apply.Request(mode="update", versions={component: version},
                        gpu_choice=GpuChoice(ctx.config.gpu))
    if isinstance(dep, WindowsProductionAdapter):
        try:
            plan, review = dep.prepare(game, req, preview=False)
        except GameWritesBlocked as exc:
            raise WritesBlocked(str(exc)) from None
        if review.blockers:
            raise WritesBlocked("; ".join(review.blockers))
    else:
        plan = apply.build(ctx, game, req).plan
    if plan.empty:
        return ApplyResult(False, "No component files needed changing.")
    for op in plan.ops:
        if op.kind in ("copy", "write", "delete"):
            plan.expect_current(op.dest)
        if op.kind == "copy" and op.src is not None:
            plan.expect_current(op.src)
    if dep is not None:
        plan.notes.append("Confirmation also means you have closed this game and its launcher.")
        plan.notes.append(
            "Windows fixture capability: injected safety evidence only. Static proxy name references "
            "estimate compatibility, not runtime proof." if getattr(dep, "test_only", False) else
            "Running-game, launcher, anti-cheat, loader and file checks run again while updating.")

    label = COMPONENT_LABELS.get(component, component)
    preview = plan.render()
    message = (f"Update {label} for {game.title} from {current} to {version}?\n\n{preview}\n\n"
               "Your recorded frame-generation, target and FSR4 settings are preserved.")
    summary = update_review(ctx, game, plan, label=label, current=current, target=version,
                            message=message)
    if not ui.confirm_review(summary, message):
        return ApplyResult(False, "Cancelled; no files changed.")
    checkpoint()
    ui.committing = True
    try:
        ui.progress(f"Updating {label}", 1, 2)
        with (dep.activated() if dep is not None else nullcontext()):
            done = execute_plans(ctx, [plan], approved=False, log=False)
        written = bool(done and done[0])
        ui.progress("Finished; rescanning", 2, 2)
        return ApplyResult(written, f"{label} updated to {version}" if written else "No changes applied",
                           written)
    finally:
        ctx._compat.clear()


def execute(ctx, ui, checkpoint, request, *, restore=False, adopt=False):
    from ..core.host import GameWritesBlocked
    from ..core.ops import apply
    from ..core.ops.uninstall import build_uninstall
    from ..core.ops.run import execute_plans
    from .bridge import WritesBlocked
    from .production import (frame_generation_options, default_target, input_options,
                             probe_gpu, fsr4_options, game_fsr4_options)
    from .reviews import game_review

    if not write_available(ctx):
        raise WritesBlocked("Game writes are locked on this system.")
    game = ctx.library(refresh=True, snapshot=False).by_key(getattr(request, "key", ""))
    if game is None or game.exe is None:
        raise WritesBlocked("The game or its executable is no longer available; rescan.")
    dep = ctx.host.deployment if isinstance(ctx.host, WindowsHost) else None
    if isinstance(ctx.host, WindowsHost):
        if dep is None:
            dep = WindowsProductionAdapter(ctx, game=game)
            ctx.host.deployment = dep
        elif isinstance(dep, WindowsProductionAdapter):
            dep.game = game

    checkpoint()
    if adopt:
        if restore:
            raise WritesBlocked("Choose one action at a time.")
        if ctx.state(game.exe.parent) is not None:
            raise WritesBlocked("This game is already managed by XeMFG Helper; rescan.")
        from ..core.ops.adopt import build_adopt
        from ..core.ops.common import OpError
        from ..core.ops.health import inspect_unmanaged
        found = inspect_unmanaged(ctx, game)
        if found is None or not found.matches_set:
            raise WritesBlocked("No known XeMFG setup was recognized here; nothing was changed.")
        try:
            plan = build_adopt(ctx, game)
        except OpError as exc:
            raise WritesBlocked(str(exc)) from None
    elif restore:
        if ctx.state(game.exe.parent) is None:
            raise WritesBlocked("This game has no managed install to restore.")
        from ..core.windows.beta import restore_conflicts
        conflicts = restore_conflicts(ctx, game)
        if conflicts:
            raise WritesBlocked("Restore refused; install record and backups retained: " + "; ".join(conflicts))
        if isinstance(dep, WindowsProductionAdapter) or isinstance(ctx.host, WindowsHost):
            # Capture the registry bytes read-only while building the preview; the bound native
            # gate checks the actual write during execution, after confirmation.
            plan = build_uninstall(ctx, game, preview=True)
        else:
            plan = build_uninstall(ctx, game)
    else:
        report = ctx.compat(game)
        if report.tier.value not in ("native-fg", "upscaler"):
            raise WritesBlocked("Unknown or unsafe game compatibility; nothing was changed.")
        selection = getattr(request, "selection", None)
        gpu, _ = probe_gpu(ctx)
        fsr4, _ = fsr4_options(ctx, gpu)
        fsr4 = game_fsr4_options(ctx, game, fsr4)
        target_options = frame_generation_options(default_target(ctx))
        from ..core.ops.adopt import live_target
        if selection is not None and selection.frame_generation.startswith("dmfg:"):
            custom = live_target(selection.frame_generation.split(":", 1)[1])
            if custom is not None:
                from .contracts import ChoiceOption
                target_options += (ChoiceOption(f"dmfg:{custom}", f"{custom} FPS"),)
        choices = (target_options, input_options(report, True), fsr4)
        if selection is None:
            raise WritesBlocked("Choose a supported configuration first.")
        for value, options in zip((selection.frame_generation, selection.fg_input, selection.fsr4), choices):
            if value is None and not options:
                continue
            if value not in {o.value for o in options if o.enabled}:
                raise WritesBlocked(f"Unsupported choice: {value}; rescan and choose again.")
        from ..core.gpu import GpuChoice
        # Only the explicit Settings slot is carried into the operation; an automatic or
        # stale-recovery selection stays operation-local and is never persisted as a pin.
        req = apply.Request(fg_input=selection.fg_input,
                            dmfg_target=None if selection.frame_generation == "dmfg:auto" else int(selection.frame_generation.split(":")[1]),
                            dmfg_auto=selection.frame_generation == "dmfg:auto",
                            gpu_spoof=(selection.gpu_spoof == "true") if gpu.vendor == "AMD" and selection.gpu_spoof in ("true", "false") else None,
                            fsr4=selection.fsr4, fsr4_explicit=selection.fsr4 is not None,
                            gpu_choice=GpuChoice(ctx.config.gpu))
        ui.progress("Preparing verified files and plan", 0, 2)
        if isinstance(dep, WindowsProductionAdapter):
            try:
                plan, review = dep.prepare(game, req, preview=False)
            except GameWritesBlocked as exc:
                raise WritesBlocked(str(exc)) from None
            if review.blockers:
                raise WritesBlocked("; ".join(review.blockers))
        else:
            plan = apply.build(ctx, game, req).plan
    # Existing Plan expectations reject ordinary edits between preview and execution,
    # including Linux GUI actions; no new transaction machinery is introduced.
    for op in plan.ops:
        if op.kind in ("copy", "write", "delete"):
            plan.expect_current(op.dest)
        if op.kind == "copy" and op.src is not None:
            plan.expect_current(op.src)
    if dep is not None:
        plan.notes.append("Confirmation also means you have closed this game and its launcher.")
        plan.notes.append(
            "Windows fixture capability: injected safety evidence only. Static proxy name references "
            "estimate compatibility, not runtime proof." if getattr(dep, "test_only", False) else
            "Running-game, launcher, anti-cheat, loader and file checks run again while adopting.")
    checkpoint()
    preview = plan.render()
    action = ("Adopt existing setup" if adopt else
              "Restore original files" if restore else "Apply configuration")
    message = f"{action} for {game.title}?\n\n{preview}\n\nOnly approve if this matches your intended changes."
    summary = game_review(ctx, game, plan, action="adopt" if adopt else "restore" if restore else "apply",
                          message=message)
    if not ui.confirm_review(summary, message):
        return ApplyResult(False, "Cancelled; no game changes applied.")
    checkpoint()
    # Core execution/rollback owns this short critical section. Closing waits;
    # cancellation cannot interrupt callbacks after a successful filesystem commit.
    # Activation happens only now, after the exact-plan confirmation.
    ui.committing = True
    try:
        ui.progress(action, 1, 2)
        with (dep.activated() if dep is not None else nullcontext()):
            done = execute_plans(ctx, [plan], approved=False, log=False)
        written = bool(done and done[0])
        ui.progress("Finished; rescanning", 2, 2)
        message = ("Existing setup adopted" if adopt and written else
                   "Restored" if restore and written else
                   "Configuration applied" if written else "No changes applied")
        return ApplyResult(written or plan.empty, message, written)
    finally:
        ctx._compat.clear()
