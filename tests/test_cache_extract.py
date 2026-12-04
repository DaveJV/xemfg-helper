"""Archive extraction without asking Windows users to install or configure tar/7-Zip."""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

from xemfg.core import cache


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.mark.skipif(sys.platform != "win32", reason="needs the tar.exe shipped with Windows")
def test_windows_builtin_tar_extracts_without_path_and_with_a_poisoned_cwd(tmp_path, monkeypatch):
    archive = _zip(tmp_path / "payload.zip", {"OptiScaler/OptiScaler.dll": b"real payload",
                                              "OptiScaler.ini": b"[FrameGen]\n"})
    work = tmp_path / "cwd"
    work.mkdir()
    (work / "7z.exe").write_bytes(b"not a real extractor")
    monkeypatch.chdir(work)
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    commands = cache._extractors(archive, tmp_path / "out")
    assert commands and commands[0][0] == "Windows tar"
    exe = Path(commands[0][1][0])
    assert exe.is_absolute() and exe.name.lower() == "tar.exe"
    assert exe.parent == Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"

    dest = tmp_path / "extracted"
    real_run = cache.subprocess.run

    def run(*args, **kwargs):
        assert kwargs["creationflags"] & cache.subprocess.CREATE_NO_WINDOW
        assert kwargs["stdin"] == cache.subprocess.DEVNULL
        return real_run(*args, **kwargs)

    monkeypatch.setattr(cache.subprocess, "run", run)
    monkeypatch.setattr(cache, "_extractors", lambda archive, tmp: [
        ("missing extractor", [str(work / "missing.exe")]),
        ("Windows tar", [str(exe), "-xf", str(archive), "-C", str(tmp)]),
    ])
    cache.extract(archive, dest)
    assert (dest / "OptiScaler/OptiScaler.dll").read_bytes() == b"real payload"
    assert (dest / "OptiScaler.ini").read_bytes() == b"[FrameGen]\n"
    assert not list(tmp_path.glob(".extracted.*"))


def test_linux_keeps_bsdtar_then_7z_order_and_their_fallbacks(tmp_path, monkeypatch):
    monkeypatch.setattr(cache.sys, "platform", "linux")
    found = {"bsdtar": "/usr/bin/bsdtar", "7z": "/usr/bin/7z"}
    monkeypatch.setattr(cache.shutil, "which", lambda name: found.get(name))
    commands = cache._extractors(tmp_path / "a.7z", tmp_path / "out")
    assert [label for label, _ in commands] == ["bsdtar", "7z"]
    assert commands[0][1][0] == "/usr/bin/bsdtar"
    assert commands[1][1][0] == "/usr/bin/7z"

    monkeypatch.setattr(cache.shutil, "which", lambda name: found.get(name) if name == "7z" else None)
    commands = cache._extractors(tmp_path / "a.7z", tmp_path / "out")
    assert [label for label, _ in commands] == ["7z"]


def test_missing_every_extractor_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "_extractors", lambda archive, tmp: [])
    with pytest.raises(cache.ExtractError, match="no archive extractor found"):
        cache.extract(tmp_path / "a.7z", tmp_path / "out")
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".out.*"))


def test_failed_extraction_leaves_the_existing_destination_alone(tmp_path, monkeypatch):
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "keep.txt").write_bytes(b"previous verified extraction")
    archive = _zip(tmp_path / "bad.zip", {"junk.txt": b"x"})
    monkeypatch.setattr(cache, "_extractors", lambda archive, tmp: [
        ("broken", [sys.executable, "-c", "import sys; sys.exit(3)"])])
    with pytest.raises(cache.ExtractError, match="broken"):
        cache.extract(archive, dest)
    assert (dest / "keep.txt").read_bytes() == b"previous verified extraction"
    assert not list(tmp_path.glob(".out.*"))


def test_symlinks_are_refused(tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    (root / "ok.txt").write_bytes(b"x")
    try:
        (root / "link").symlink_to(root / "ok.txt")
    except OSError as e:
        pytest.skip(f"symlinks need a Windows privilege this process lacks: {e}")
    with pytest.raises(cache.ExtractError, match="symlink"):
        cache._check_tree(root)
