from types import SimpleNamespace

import pytest

from xemfg.core.host import WindowsHost, GameWritesBlocked
from xemfg.core.windows import readiness, processes
from xemfg.core.windows.deploy import NativePlanGate


def test_real_host_readiness_uses_conservative_adapters(tmp_path, monkeypatch):
    source = SimpleNamespace(snapshot=lambda: processes.ProcessSnapshot((), complete=True))
    monkeypatch.setattr(processes, "default_source", lambda: source)
    game = SimpleNamespace(install_dir=tmp_path, source="epic", exe=None)
    result = WindowsHost().readiness(game)
    assert result.process.allows_deployment
    assert not result.launcher.allows_deployment
    assert not result.allowed
    assert WindowsHost().write_preflight([tmp_path])[0].reason == "native-windows-disabled"


@pytest.mark.parametrize("reader_fails", [False, True])
def test_gate_real_readiness_cannot_authorize_writes(tmp_path, reader_fails):
    calls = []
    def read(game):
        calls.append(game)
        if reader_fails:
            raise OSError("unreadable")
        return SimpleNamespace(allowed=True)
    gate = NativePlanGate.__new__(NativePlanGate)
    gate.game = object()
    gate.plan = SimpleNamespace(preview_only=False)
    gate.ctx = SimpleNamespace(host=SimpleNamespace(readiness=read))
    gate._deployment = lambda: None
    gate.targets = lambda staged, journal: [tmp_path / "game.dll"]
    with pytest.raises(GameWritesBlocked) as error:
        gate.before_mutation([], None)
    assert calls == [gate.game]
    assert all(b.reason == "native-windows-disabled" for b in error.value.blocks)
    assert not (tmp_path / "game.dll").exists()
