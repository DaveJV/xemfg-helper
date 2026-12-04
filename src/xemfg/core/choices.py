"""Shared operation choices; no frontend or host adapter dependencies.

Visibility reads manifest/state metadata only. GPU resolution uses the existing
operation picker and retains its request-local choice and cancellation semantics.
"""
from __future__ import annotations

from .context import Context
from .gpu import GpuChoice
from .models import Game
from .ops import apply
from .ops.common import OpError


def fsr4_choices_available(ctx: Context, gpu_choice: GpuChoice | None = None, *, game: Game | None = None,
                           for_install: bool = False) -> bool:
    """True when the selected render adapter is physically AMD and this operation has an FSR4 DLL.

    The PCI vendor is what counts: a profile override changes the FSR4 class, not the card. Unknown,
    stale and unresolved selections are not assumed to be AMD. cyboman's archive is resolved against the
    same target versions as the picker: the game's recorded release for a swap, the newest for an install.
    Only manifest metadata is read here, so deciding whether to show the picker never downloads a DLL.
    """
    from . import fsr4

    try:
        sel = ctx.gpu_selection(gpu_choice.slot if gpu_choice is not None else "")
        g = sel.gpu
        if g is None or not g.amd or g.profile.model is None:
            return False
        if not for_install:  # a swap follows the installed game's recorded release
            if game is None:
                return False
            st = ctx.state(apply.require_exe(game))
        else:
            st = None  # install always targets the newest release, whatever the game has recorded
        versions = apply.target_versions(ctx, st, apply.Request(mode="install" if for_install else "swap"))
        # The picker composes its target even when a compatible official DLL exists.
        target = ctx.manifest.compose(versions)
        if fsr4.newest_official(g.profile, manifest=ctx.manifest) is not None:
            return True
        fam = target.families.get(g.profile.cyboman or "")
        return bool(fam and fam.dlls)
    except Exception:  # a missing game, stale state or broken manifest hides the action, never crashes the TUI
        return False


def resolve_operation_gpu(ctx: Context, game: Game, req: apply.Request) -> bool:
    """Resolve a hybrid's render adapter once, through the core picker, before FSR4 visibility.

    The answer stays in the operation's request (and its GpuChoice) for planning and execution.
    False means the picker was cancelled; nothing is persisted.
    """
    try:
        apply._resolve_gpu_hint(ctx, req, game, [])
    except OpError:
        return False
    return True

