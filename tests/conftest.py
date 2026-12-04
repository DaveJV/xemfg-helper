from pathlib import Path
import pytest

from fakes import World


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setenv("HOME", str(w.home))
    # Path.home() ignores HOME on Windows, and Paths.default() reads LOCALAPPDATA there.
    monkeypatch.setenv("USERPROFILE", str(w.home))
    localappdata = w.home / "AppData/Local"
    localappdata.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))
    return w

@pytest.fixture(autouse=True)
def legacy_linux_host(request, monkeypatch, tmp_path):
    """Legacy Linux scenarios use their host seam; native safety tests keep the real OS."""
    from xemfg.core import host, platform
    name = request.path.name
    if name in {"test_host.py", "test_fginput_native_interlock.py", "test_state_forward_compat.py"} or name.startswith(("test_windows", "test_nonsteam")):
        return
    monkeypatch.setattr(host, "native_platform", lambda: "linux")
    home = tmp_path / "profile"
    # Environment paths need not exist; leave tmp_path untouched for write assertions.
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for var in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(var, str(home / var))
