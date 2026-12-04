"""Contracts for the additive release-validation docs and scripts.

These tests do not install anything, enable a feature or start a sandbox. On
Windows they parse/execute only the safe plan/generation modes; elsewhere the
PowerShell checks skip and the shell script is syntax-checked.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WIN_VALIDATION = REPO_ROOT / "packaging" / "windows" / "validation"
LINUX_VALIDATION = REPO_ROOT / "packaging" / "linux" / "validation"
WIN_DOC = REPO_ROOT / "docs" / "windows-release-validation.md"
LINUX_DOC = REPO_ROOT / "docs" / "linux-cachyos-validation.md"

READINESS = WIN_VALIDATION / "Test-WindowsValidationReadiness.ps1"
SANDBOX = WIN_VALIDATION / "New-DisposableSandbox.ps1"
LIFECYCLE = WIN_VALIDATION / "Invoke-ValidationLifecycle.ps1"
LINUX_SCRIPT = LINUX_VALIDATION / "run-cachyos-regression.sh"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def powershell() -> str | None:
    found = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    return found


def bash() -> str | None:
    found = shutil.which("bash")
    if found:
        return found
    for candidate in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
        if Path(candidate).is_file():
            return candidate
    return None


def run_powershell(script: Path, arguments: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    shell = powershell()
    if not shell:
        pytest.skip("PowerShell is unavailable")
    return subprocess.run(
        [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *arguments],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )


def test_validation_files_are_unique_and_present():
    for path in (READINESS, SANDBOX, LIFECYCLE, LINUX_SCRIPT, WIN_DOC, LINUX_DOC):
        assert path.is_file(), f"missing validation artifact: {path}"
    # These names must not collide with the existing packaging scripts.
    assert READINESS.name not in {"smoke-test.ps1", "build.ps1"}
    assert SANDBOX.name not in {"New-SmokeSandbox.ps1"}
    assert LIFECYCLE.name not in {"smoke-test.ps1"}


def test_windows_scripts_are_read_only_and_do_not_enable_features():
    forbidden = (
        "Enable-WindowsOptionalFeature",
        "Disable-WindowsOptionalFeature",
        "Restart-Computer",
        "wsl.exe --install",
        "wsl --install",
        "Invoke-WebRequest",
        "curl ",
        "msiexec",
        "winget ",
        "choco ",
    )
    for path in (READINESS, SANDBOX, LIFECYCLE):
        text = read(path)
        for token in forbidden:
            assert token not in text, f"{path.name} contains mutating token {token!r}"


def test_readiness_uses_cim_and_records_elevation_without_elevating():
    text = read(READINESS)
    assert "Get-CimInstance Win32_OptionalFeature" in text
    assert "InstallState" in text
    assert "exit 740" in text
    assert "elevation required; no change attempted" in text
    assert "Get-WindowsOptionalFeature" not in text  # avoid a known elevation trap
    assert "-RequireSandbox" in text and "-RequireArtifacts" in text


def test_sandbox_generator_is_isolated_and_hardened():
    text = read(SANDBOX)
    assert "<Networking>Disable</Networking>" in text
    assert "<ClipboardRedirection>Disable</ClipboardRedirection>" in text
    assert "<PrinterRedirection>Disable</PrinterRedirection>" in text
    assert "<AudioInput>Disable</AudioInput>" in text
    assert "<VideoInput>Disable</VideoInput>" in text
    assert "<ProtectedClient>Enable</ProtectedClient>" in text
    assert "<ReadOnly>true</ReadOnly>" in text
    assert "WDAGUtilityAccount" in text
    assert "Invoke-ValidationLifecycle.ps1" in text
    assert "-AllowHostInstall" in text
    assert "-IUnderstandThisInstallsOnThisMachine" in text
    assert "Get-CimInstance Win32_OptionalFeature" in text
    # The generator must not install on the host or default into the candidate's dist.
    assert "Start-Process -FilePath $Setup" not in text
    assert "Join-Path $CandidateRoot 'dist'" not in text


def test_lifecycle_guard_precedes_install_and_uses_sentinels():
    text = read(LIFECYCLE)
    guard = text.index("refusing to install on this machine")
    install = text.index("run existing smoke-test lifecycle")
    assert guard < install
    assert "-PlanOnly" in text
    assert "WDAGUtilityAccount" in text
    assert "-AllowHostInstall" in text
    assert "-IUnderstandThisInstallsOnThisMachine" in text
    assert "smoke-test.ps1" in text
    assert "Get-FileHash" in text
    assert "release-validation" in text
    assert ".xemfg" in text
    assert "SentinelGame" in text
    assert "HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall" in text
    assert "WOW6432Node" in text
    assert "summary.json" in text and "summary.md" in text
    # It composes smoke-test.ps1; it must not invoke Setup.exe directly.
    assert "Start-Process -FilePath $Setup" not in text
    assert "/VERYSILENT" not in text


def test_linux_script_isolates_profile_and_refuses_flatpak():
    text = read(LINUX_SCRIPT)
    assert "/.flatpak-info" in text
    assert "FLATPAK_ID" in text
    assert "pacman -Q" in text
    assert "pacman -Qo" in text
    assert 'PYTHONPATH="$REPO_ROOT/src"' in text
    assert "XDG_CONFIG_HOME" in text and "XDG_CACHE_HOME" in text
    assert "mktemp -d" in text
    assert "QT_QPA_PLATFORM" in text
    assert "offscreen" in text
    assert "native-kde-wayland" in text
    assert "wslg" in text
    assert "detect()" in text
    assert "--interactive" in text and "--interactive-wslg" in text
    assert "--skip-qt" in text
    assert "no:cacheprovider" in text and "PYTHONDONTWRITEBYTECODE=1" in text
    for token in ("flatpak install", "pip install PySide6", "wsl --install"):
        assert token not in text, f"Linux validation script must not install or mutate: {token!r}"
    assert re.search(r"(?m)^\s*sudo\s+pacman", text) is None, "Linux validation script must not install packages"


def test_docs_cover_required_validation_distinctions():
    windows = read(WIN_DOC)
    for needle in (
        "Windows 11 IoT Enterprise LTSC",
        "InstallState=2",
        "Windows Sandbox",
        "WSL",
        "upgrade",
        "uninstall",
        "sentinel",
        "read-only",
        "not a release approval",
        "Enable-WindowsOptionalFeature",
        "reboot",
        "SHA-256",
    ):
        assert needle in windows, f"Windows validation doc lacks {needle!r}"

    linux = read(LINUX_DOC)
    for needle in (
        "CachyOS",
        "WSLg",
        "KDE",
        "Wayland",
        "Flatpak",
        "official",
        "venv",
        "offscreen",
        "GPU",
        "disposable",
    ):
        assert needle in linux, f"Linux validation doc lacks {needle!r}"


def test_new_files_do_not_embed_absolute_user_paths():
    pattern = re.compile(r"[A-Za-z]:\\Users\\(?!WDAGUtilityAccount)", re.IGNORECASE)
    artifacts = (READINESS, SANDBOX, LIFECYCLE, LINUX_SCRIPT, WIN_DOC, LINUX_DOC)
    for path in artifacts:
        text = read(path)
        match = pattern.search(text)
        assert match is None, f"{path.name} embeds an absolute user path: {match.group(0) if match else ''}"
        assert "windows-release-validat-08cd67d6" not in text


def test_powershell_scripts_parse():
    shell = powershell()
    if not shell:
        pytest.skip("PowerShell is unavailable")
    for path in (READINESS, SANDBOX, LIFECYCLE):
        escaped = str(path).replace("'", "''")
        command = (
            "$errors=$null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped}',[ref]$null,[ref]$errors) | Out-Null; "
            "if ($errors.Count) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
        )
        result = subprocess.run(
            [shell, "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, f"{path.name} did not parse:\n{result.stdout}\n{result.stderr}"


def test_linux_script_has_valid_shell_syntax():
    shell = bash()
    if not shell:
        pytest.skip("bash is unavailable")
    result = subprocess.run([shell, "-n", str(LINUX_SCRIPT)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(powershell() is None, reason="PowerShell is unavailable")
def test_sandbox_generation_writes_hardened_xml(tmp_path):
    candidate = tmp_path / "candidate"
    (candidate / "packaging" / "windows").mkdir(parents=True)
    (candidate / "packaging" / "windows" / "smoke-test.ps1").write_text("# placeholder\n", encoding="utf-8")
    setup = candidate / "dist" / "release" / "windows" / "XeMFG-0.3.2-x64-Setup.exe"
    setup.parent.mkdir(parents=True)
    setup.write_bytes(b"MZ dummy installer\n")
    upgrade = setup.parent / "XeMFG-0.3.1-x64-Setup.exe"
    upgrade.write_bytes(b"MZ dummy upgrade installer\n")
    workspace = tmp_path / "workspace"

    result = run_powershell(
        SANDBOX,
        [
            "-CandidateRoot", str(candidate),
            "-Setup", str(setup),
            "-UpgradeSetup", str(upgrade),
            "-Workspace", str(workspace),
        ],
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"

    wsb = workspace / "XeMFG-validation.wsb"
    assert wsb.is_file()
    root = ET.parse(wsb).getroot()
    assert root.tag == "Configuration"
    assert root.findtext("Networking") == "Disable"
    assert root.findtext("ClipboardRedirection") == "Disable"
    assert root.findtext("PrinterRedirection") == "Disable"
    assert root.findtext("ProtectedClient") == "Enable"
    mapped = root.findall("./MappedFolders/MappedFolder")
    assert len(mapped) == 2
    assert {node.findtext("ReadOnly") for node in mapped} == {"true", "false"}
    assert str(candidate) in {node.findtext("HostFolder") for node in mapped}
    command = root.findtext("./LogonCommand/Command") or ""
    assert "Invoke-ValidationLifecycle.ps1" in command
    assert "-Setup" in command
    assert "-UpgradeSetup" in command
    assert "-AllowHostInstall" in command
    assert "-IUnderstandThisInstallsOnThisMachine" in command
    assert "Enable-WindowsOptionalFeature" not in command
    assert (workspace / "guest" / "Invoke-ValidationLifecycle.ps1").is_file()


@pytest.mark.skipif(powershell() is None, reason="PowerShell is unavailable")
def test_lifecycle_plan_only_never_installs_and_cleans_up(tmp_path):
    candidate = tmp_path / "candidate"
    (candidate / "packaging" / "windows").mkdir(parents=True)
    (candidate / "packaging" / "windows" / "smoke-test.ps1").write_text("# placeholder\n", encoding="utf-8")
    setup = candidate / "XeMFG-0.3.2-x64-Setup.exe"
    setup.write_bytes(b"MZ dummy installer\n")
    logs = tmp_path / "logs"
    # Keep TEMP short: Windows PowerShell 5.1 and the canary tree can exceed
    # MAX_PATH under a deep pytest basetemp.
    temp = Path(tempfile.mkdtemp(prefix="xemfg-rv-"))
    env = os.environ.copy()
    env["TEMP"] = str(temp)
    env["TMP"] = str(temp)

    try:
        result = run_powershell(
            LIFECYCLE,
            ["-CandidateRoot", str(candidate), "-Setup", str(setup), "-PlanOnly", "-LogDir", str(logs)],
            env=env,
        )
        assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        summary = json.loads((logs / "summary.json").read_text(encoding="utf-8-sig"))
        assert summary["status"] == "passed"
        assert summary["planOnly"] is True
        assert "canaries hashed" in result.stdout
        assert not list(temp.glob("xemfg-validation-games-*"))
        assert not list(temp.glob("xemfg-validation-plan-*"))
    finally:
        shutil.rmtree(temp, ignore_errors=True)


@pytest.mark.skipif(powershell() is None, reason="PowerShell is unavailable")
def test_readiness_json_is_machine_readable(tmp_path):
    candidate = tmp_path / "empty-candidate"
    candidate.mkdir()
    result = run_powershell(READINESS, ["-CandidateRoot", str(candidate), "-Json"])
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    start = result.stdout.find("{")
    assert start >= 0, result.stdout
    document = json.loads(result.stdout[start:])
    assert document["schema"] == 1
    assert isinstance(document["sandboxReady"], bool)
    assert isinstance(document["artifactsReady"], bool)
    assert any(item["name"] == "Windows" for item in document["results"])
