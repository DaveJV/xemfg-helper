import pytest
from test_windows_native_deployment import nat, native_ctx, standalone
from xemfg.core.plan import Plan, RollbackError, PlanError
from xemfg.core.ops import uninstall
from xemfg.core.state import GameState


def test_rollback_preserves_external_edit(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    target = game.exe.parent / 'user.ini'
    target.write_bytes(b'original')
    plan = Plan('rollback external edit')
    plan.write(target, b'ours')
    ctx.bind_native_gate(plan, game, 'install')
    original = plan.native_gate.after_op
    def fail(op):
        original(op)
        target.write_bytes(b'external newer edit')
        raise RuntimeError('injected failure after external edit')
    plan.native_gate.after_op = fail
    with dep.activated(), pytest.raises(RollbackError) as failed:
        plan.execute()
    assert target.read_bytes() == b'external newer edit'
    assert failed.value.journal.exists()


def test_rollback_refuses_new_hardlink(nat, tmp_path):
    import os
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    target = game.exe.parent / 'user.ini'
    victim = tmp_path / 'unrelated.ini'
    target.write_bytes(b'original')
    victim.write_bytes(b'unrelated user content')
    plan = Plan('rollback hardlink')
    plan.write(target, b'ours')
    ctx.bind_native_gate(plan, game, 'install')
    original = plan.native_gate.after_op
    def fail(op):
        original(op)
        target.unlink()
        os.link(victim, target)
        raise RuntimeError('injected failure after link replacement')
    plan.native_gate.after_op = fail
    with dep.activated(), pytest.raises(RollbackError) as failed:
        plan.execute()
    assert victim.read_bytes() == b'unrelated user content'
    assert failed.value.journal.exists()


def test_legacy_created_ini_user_edits_preserved(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    st = GameState(game.key, game.title, "t1", {})
    st.ini.created = True
    with dep.activated():
        st.save(game.exe.parent)
    ip = game.exe.parent / 'OptiScaler.ini'
    ip.write_bytes(b'[User]\nCustom=keep me\n')
    plan = uninstall.build_uninstall(ctx, game, metadata=False)
    with dep.activated():
        plan.execute()
    assert ip.read_bytes() == b'[User]\nCustom=keep me\n'


def test_native_adoption_requires_staged_metadata(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    st = GameState(game.key, game.title, 't1', {})
    plan = Plan('adoption callback transaction')
    def commit():
        st.save(game.exe.parent)
        raise OSError('registry publication failed')
    plan.after.append(commit)
    plan.after_targets = [GameState.path(game.exe.parent), world.paths.registry_file]
    ctx.bind_native_gate(plan, game, 'adopt')
    with dep.activated(), pytest.raises(PlanError):
        plan.execute()
    assert not GameState.path(game.exe.parent).exists()


def test_staged_adoption_failure_restores_disk_and_memory(nat, tmp_path):
    from xemfg.core.ops import adopt, apply, install
    import shutil
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    with dep.activated():
        assert install.install(ctx, game, apply.Request(), yes=True).ok
        shutil.rmtree(game.exe.parent / '.xemfg')
        ctx._compat.clear()
        before_registry = world.paths.registry_file.read_bytes()
        before_memory = ctx.registry
        plan = adopt.build_adopt(ctx, game)
        original = plan.native_gate.after_staged
        def fail(write):
            original(write)
            if write.path == world.paths.registry_file:
                raise OSError('failure after registry write, before publication')
        plan.native_gate.after_staged = fail
        with pytest.raises(OSError):
            plan.execute()
        assert not GameState.path(game.exe.parent).exists()
        assert world.paths.registry_file.read_bytes() == before_registry
        assert ctx.registry is before_memory


def test_generated_ini_user_edit_preserved(nat, tmp_path):
    from xemfg.core.ops import apply, install
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    with dep.activated():
        assert install.install(ctx, game, apply.Request(), yes=True).ok
        ip = game.exe.parent / 'OptiScaler.ini'
        assert GameState.load(game.exe.parent).ini.generated_sha256
        edited = ip.read_bytes() + b'\n[User]\nCustom=keep\n'
        ip.write_bytes(edited)
        assert uninstall.uninstall(ctx, game, yes=True)
        assert ip.read_bytes() == edited


def test_rollback_refuses_same_content_identity_substitution(nat, tmp_path):
    world, m, fetcher, dep, ev = nat
    game = standalone(tmp_path)
    ctx = native_ctx(world, fetcher, dep, [game])
    target = game.exe.parent / 'user.ini'
    target.write_bytes(b'original')
    replacement = game.exe.parent / 'replacement.ini'
    replacement.write_bytes(b'ours')
    plan = Plan('identity conflict')
    plan.write(target, b'ours')
    ctx.bind_native_gate(plan, game, 'install')
    original = plan.native_gate.after_op
    def fail(op):
        original(op)
        replacement.replace(target)
        raise RuntimeError('external same-content replacement')
    plan.native_gate.after_op = fail
    with dep.activated(), pytest.raises(RollbackError) as failed:
        plan.execute()
    assert target.read_bytes() == b'ours'
    assert failed.value.journal.exists()
