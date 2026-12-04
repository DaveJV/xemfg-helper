from types import SimpleNamespace
from xemfg.core.host import WindowsHost
from xemfg.core.windows import gpu_win
from xemfg.gui.production import probe_gpu


def test_partial_gpu_diagnostic_survives_host_and_gui(monkeypatch):
    partial = SimpleNamespace(gpus=[], complete=False, error="enumeration interrupted")
    monkeypatch.setattr(gpu_win, "snapshot", lambda: partial)
    host = WindowsHost()
    def selection():
        assert host.detect_gpus() == []
        return SimpleNamespace(gpu=None, reason="none")
    gpu, error = probe_gpu(SimpleNamespace(host=host, gpu_selection=selection))
    assert not gpu.fsr4_eligible
    assert "enumeration interrupted" in error
    assert host.gpu_diagnostics is partial
    assert host.write_preflight([])[0].reason == "native-windows-disabled"


def test_inspection_never_grants_consent():
    import pytest
    from xemfg.gui.smoke import InspectionUI
    with pytest.raises(RuntimeError, match="Unexpected consent"):
        InspectionUI().confirm("write?")
    assert InspectionUI().pick("choose", ["one"]) is None


def test_frozen_candidate_ignores_fixture_capability(monkeypatch):
    import sys
    from xemfg.core import host
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    token = host._ACTIVE_NATIVE_DEPLOYMENT.set(object())
    try:
        assert host.active_native_deployment() is None
    finally:
        host._ACTIVE_NATIVE_DEPLOYMENT.reset(token)
