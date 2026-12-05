"""Static and unit contracts for the Windows packaging scaffold.

These tests do not build or run the product installer. They read the packaging
files, parse the icon and manifest, and exercise the notice collector against
fabricated site-packages on every platform. On a host with Inno Setup, the
version-comparison contract compiles a no-files probe installer whose
InitializeSetup aborts before any install action. The end-to-end fixture build
is a Windows-only command documented in packaging/windows/README.md.

Run: pytest tests/test_windows_packaging_contracts.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGING = REPO_ROOT / "packaging" / "windows"
LICENSES = PACKAGING / "licenses"


def read(name: str) -> str:
    return (PACKAGING / name).read_text(encoding="utf-8")


def section(text: str, name: str) -> str:
    match = re.search(rf"(?ms)^\[{re.escape(name)}\]\s*\n(.*?)(?=^\[|\Z)", text)
    assert match, f"section [{name}] is missing"
    return match.group(1)


def load_version_utils():
    path = PACKAGING / "version_utils.py"
    spec = importlib.util.spec_from_file_location("xemfg_windows_version_utils", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_iscc() -> str | None:
    candidates = [os.environ.get("XEMFG_ISCC", "")]
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Inno Setup 6", "ISCC.exe"))
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Inno Setup 7", "ISCC.exe"))
    if os.environ.get("ProgramFiles(x86)"):
        candidates.append(os.path.join(os.environ["ProgramFiles(x86)"], "Inno Setup 6", "ISCC.exe"))
    if os.environ.get("ProgramFiles"):
        candidates.append(os.path.join(os.environ["ProgramFiles"], "Inno Setup 6", "ISCC.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return shutil.which("ISCC")


def make_site_packages(root: Path) -> Path:
    site = root / "site-packages"
    alpha = site / "alpha-1.0.dist-info"
    alpha.mkdir(parents=True)
    (alpha / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: alpha\nVersion: 1.0\nLicense-Expression: MIT\n",
        encoding="utf-8",
    )
    (alpha / "top_level.txt").write_text("alpha\n", encoding="utf-8")
    (alpha / "LICENSE.txt").write_text("alpha licence text\n", encoding="utf-8")
    (alpha / "RECORD").write_text(
        "alpha-1.0.dist-info/METADATA,,\n"
        "alpha-1.0.dist-info/top_level.txt,,\n"
        "alpha-1.0.dist-info/LICENSE.txt,,\n",
        encoding="utf-8",
    )
    beta = site / "beta-2.0.dist-info"
    beta.mkdir(parents=True)
    (beta / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: beta\nVersion: 2.0\n", encoding="utf-8"
    )
    (beta / "top_level.txt").write_text("beta\n", encoding="utf-8")
    (beta / "RECORD").write_text(
        "beta-2.0.dist-info/METADATA,,\nbeta-2.0.dist-info/top_level.txt,,\n",
        encoding="utf-8",
    )
    return site


def run_collector(tmp_path: Path, *, map_beta: bool):
    site = make_site_packages(tmp_path)
    static = tmp_path / "static"
    static.mkdir()
    for item in LICENSES.iterdir():
        if item.is_file() and item.suffix in {".txt", ".toml", ".md"}:
            (static / item.name).write_bytes(item.read_bytes())
    (static / "BETA-NOTICE.txt").write_text("beta static notice\n", encoding="utf-8")
    mapping = "[distributions.beta]\nspdx = \"MIT\"\ntexts = [\"BETA-NOTICE.txt\"]\nnote = \"reviewed\"\n" if map_beta else ""
    (static / "mappings.toml").write_text(mapping, encoding="utf-8")

    build_info = tmp_path / "build-info.json"
    build_info.write_text(
        json.dumps({"modules": ["alpha", "beta", "xemfg"], "binaries": [], "python": "3.13.0"}),
        encoding="utf-8",
    )
    python_license = tmp_path / "PYTHON-LICENSE.txt"
    python_license.write_text("python licence text\n", encoding="utf-8")
    inno_license = tmp_path / "inno-license.txt"
    inno_license.write_text("inno licence text\n", encoding="utf-8")
    app_dir = tmp_path / "app"
    manifest = app_dir / "_internal" / "xemfg" / "data" / "manifest.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("schema = 2\n", encoding="utf-8")

    out = tmp_path / "out"
    command = [
        sys.executable,
        str(PACKAGING / "collect-notices.py"),
        "--build-info",
        str(build_info),
        "--site-packages",
        str(site),
        "--static-licenses",
        str(static),
        "--out",
        str(out),
        "--project-license",
        str(REPO_ROOT / "LICENSE"),
        "--project-version",
        "0.3.2",
        "--python-license",
        str(python_license),
        "--inno-license",
        str(inno_license),
        "--app-dir",
        str(app_dir),
        "--mode",
        "fixture",
    ]
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(command, capture_output=True, text=True, env=env, cwd=REPO_ROOT)
    return result, out


def test_packaging_files_exist():
    expected = [
        "README.md",
        ".gitignore",
        "build.ps1",
        "xemfg.spec",
        "app.manifest",
        "xemfg.ico",
        "make-icon.py",
        "version_utils.py",
        "XeMFG.iss",
        "verify-payload.py",
        "collect-notices.py",
        "requirements-build.txt",
        "smoke-test.ps1",
        "fixture/fixture_gui.py",
        "fixture/fixture_cli.py",
        "fixture/README.md",
        "entry/gui.py",
        "entry/cli.py",
        "sandbox/New-SmokeSandbox.ps1",
        "licenses/LGPL-3.0.txt",
        "licenses/GPL-3.0.txt",
        "licenses/GPL-2.0.txt",
        "licenses/Inno-Setup-LICENSE.txt",
        "licenses/PyInstaller-BOOTLOADER-EXCEPTION.txt",
        "licenses/Qt-SOURCE-OFFER.txt",
        "licenses/VC-RUNTIME-NOTICE.txt",
        "licenses/mappings.toml",
    ]
    missing = [name for name in expected if not (PACKAGING / name).is_file()]
    assert not missing, f"missing packaging files: {missing}"


def test_spec_is_onedir_two_executables_and_refuses_missing_gui():
    spec = read("xemfg.spec")
    assert 'name="XeMFG"' in spec
    assert 'name="xemfg-cli"' in spec
    assert "console=False" in spec
    assert "console=True" in spec
    assert "exclude_binaries=True" in spec
    assert "COLLECT(" in spec
    assert "onefile" not in spec
    assert "manifest=str(SPEC_DIR / \"app.manifest\")" in spec
    assert "icon=str(SPEC_DIR / \"xemfg.ico\")" in spec
    assert "version=version_resource(" in spec
    assert 'collect_data_files("xemfg"' in spec
    assert "src" in spec and "xemfg" in spec and "gui" in spec
    assert 'GUI_ENTRY = SPEC_DIR / "entry" / "gui.py"' in spec
    assert 'CLI_ENTRY = SPEC_DIR / "entry" / "cli.py"' in spec
    assert "XEMFG_PACKAGING_FIXTURE" in spec
    assert "raise SystemExit" in spec
    assert "fixture" in spec
    # A production build must never silently use the fixture entry points.
    assert "real_gui = SRC_DIR" in spec
    assert "do not ship a fixture build" in spec


def test_manifest_is_asinvoker_long_path_per_monitor_and_win10_only():
    text = read("app.manifest")
    root = ET.fromstring(text)
    tags = {element.tag.rsplit("}", 1)[-1]: element for element in root.iter()}
    level = tags["requestedExecutionLevel"].attrib["level"]
    assert level == "asInvoker"
    assert "requireAdministrator" not in text
    assert tags["longPathAware"].text.strip() == "true"
    assert "PerMonitorV2" in tags["dpiAwareness"].text
    supported = [element.attrib["Id"] for element in root.iter() if element.tag.endswith("supportedOS")]
    assert supported == ["{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"]
    assert "processorArchitecture=\"amd64\"" in text


def test_icon_is_a_multi_size_windows_icon():
    data = (PACKAGING / "xemfg.ico").read_bytes()
    assert data[:4] == b"\x00\x00\x01\x00"
    count = struct.unpack_from("<H", data, 4)[0]
    assert count >= 4
    sizes = set()
    for index in range(count):
        width, height, _colors, _reserved, _planes, _bpp, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + index * 16
        )
        sizes.add(width or 256)
        assert height == width
        assert offset + size <= len(data)
    assert {16, 24, 32, 48, 64, 128, 256} <= sizes
    # The 256-pixel entry is PNG-compressed, as Windows expects for that size.
    widths = []
    for index in range(count):
        width, _h, _c, _r, _p, _b, _size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + index * 16
        )
        widths.append((width or 256, offset))
    position = dict(widths)[256]
    assert data[position : position + 8] == b"\x89PNG\r\n\x1a\n"


def test_inno_script_is_per_user_non_admin_and_preserves_data():
    iss = read("XeMFG.iss")
    assert "PrivilegesRequired=lowest" in iss
    assert "PrivilegesRequired=admin" not in iss
    assert "PrivilegesRequiredOverridesAllowed" not in iss
    assert "ArchitecturesAllowed=x64os" in iss
    assert r"DefaultDirName={localappdata}\Programs\XeMFG" in iss
    assert "AppId={{#AppIdValue}" in iss
    assert re.search(r'#define AppIdValue "\{[0-9A-F-]{36}\}"', iss)
    assert "{autoprograms}\\XeMFG\\XeMFG" in iss
    assert "AppMutex=Local\\XeMFG-Helper.SingleInstance" in iss
    assert "SetupMutex=Local\\XeMFG-Helper.Setup" in iss
    assert "CloseApplications=no" in iss
    assert "UninstallDisplayIcon={app}\\XeMFG.exe" in iss
    assert "UninstallDisplayName=XeMFG Helper" in iss
    assert "CreateUninstallRegKey=no" not in iss
    assert "InfoBeforeFile={#SourceDir}\\licenses\\THIRD_PARTY_NOTICES.txt" in iss
    assert "VersionInfoVersion={#VersionInfoVersion}" in iss

    tasks = section(iss, "Tasks")
    assert "desktopicon" in tasks
    assert "Flags: unchecked" in tasks
    icons = section(iss, "Icons")
    assert "Tasks: desktopicon" in icons

    # Upgrade and uninstall may only delete below {app}; user data and game
    # folders are not named anywhere in the script.
    for name in ("InstallDelete", "UninstallDelete"):
        lines = [
            line for line in section(iss, name).splitlines() if line.strip() and not line.strip().startswith(";")
        ]
        assert lines
        for line in lines:
            match = re.search(r'Name:\s*"([^"]+)"', line)
            assert match, f"unexpected {name} line: {line}"
            assert match.group(1).startswith("{app}"), f"{name} touches {match.group(1)}"
    assert "{localappdata}\\xemfg" not in iss
    assert "[UninstallRun]" not in iss
    assert "/ALLUSERS" not in iss
    assert "CurUninstallStepChanged" in iss
    assert "were not changed" in iss
    assert "ALLOWDOWNGRADE" in iss
    assert "WizardSilent" in iss
    assert "{7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63}" in iss
    assert "{7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63}" in read("README.md")


def test_installer_keeps_binary_and_text_versions_separate():
    iss = read("XeMFG.iss")
    # VersionInfoProductVersion is the binary PE field: up to four numbers only.
    # The PEP 440 label (for example 0.4.0-beta.1) belongs in the text field.
    assert "VersionInfoProductVersion={#VersionInfoVersion}" in iss
    assert "VersionInfoProductTextVersion={#AppVersion}" in iss
    assert "VersionInfoProductVersion={#AppVersion}" not in iss


def test_installer_version_compare_orders_prereleases(tmp_path):
    iscc = find_iscc()
    if not iscc:
        pytest.skip("Inno Setup is not installed")
    iss = read("XeMFG.iss")
    start = iss.index("function NextNumber")
    end = iss.index("function HasDowngradeFlag")
    functions = iss[start:end]

    cases = [
        ("final-vs-beta", "0.4.0", "0.4.0-beta.1", 1),
        ("beta-vs-final", "0.4.0-beta.1", "0.4.0", -1),
        ("beta1-vs-beta2", "0.4.0-beta.1", "0.4.0-beta.2", -1),
        ("beta2-vs-beta10", "0.4.0-beta.2", "0.4.0-beta.10", -1),
        ("rc-vs-beta", "0.4.0rc1", "0.4.0-beta.9", 1),
        ("dev-vs-alpha", "0.4.0.dev1", "0.4.0a1", -1),
        ("post-vs-final", "0.4.0.post1", "0.4.0", 1),
        ("same", "0.4.0", "0.4.0", 0),
        ("new-core", "0.4.1-beta.1", "0.4.0", 1),
        ("old-release-vs-beta", "0.3.2", "0.4.0-beta.1", -1),
        ("same-beta", "0.4.0-beta.1", "0.4.0-beta.1", 0),
    ]
    statements = "\n".join(
        f"  Lines := Lines + IntToStr(CompareVersions('{a}', '{b}')) + "
        f"' {name} {expected}' + #13#10;"
        for name, a, b, expected in cases
    )
    out_dir = str(tmp_path / "out").replace("\\", "\\\\")
    probe = f"""[Setup]
AppId={{{{9A1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D}}}}
AppName=XeMFG version compare probe
AppVersion=1.0
DefaultDirName={{tmp}}\\xemfg-version-probe
Uninstallable=no
PrivilegesRequired=lowest
CreateUninstallRegKey=no
OutputDir={out_dir}
OutputBaseFilename=probe

[Code]
{functions}
function InitializeSetup(): Boolean;
var
  Target, Lines: String;
begin
  Target := ExpandConstant('{{param:RESULT|}}');
  Lines := '';
{statements}
  if Target <> '' then
    SaveStringToFile(Target, Lines, False);
  Result := False;  // abort before any install action
end;
"""
    probe_path = tmp_path / "probe.iss"
    probe_path.write_text(probe, encoding="utf-8")
    compiled = subprocess.run(
        [iscc, "/Qp", str(probe_path)],
        capture_output=True,
        text=True,
        timeout=180,
        cwd=REPO_ROOT,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr

    result = tmp_path / "result.txt"
    ran = subprocess.run(
        [str(tmp_path / "out" / "probe.exe"), "/VERYSILENT", "/NORESTART", f"/RESULT={result}"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    # InitializeSetup returns False, so Setup aborts (nonzero) without installing.
    assert ran.returncode != 0
    assert result.is_file(), ran.stdout + ran.stderr
    actual = [line.strip() for line in result.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    # Each line is the actual CompareVersions result, the case label, and the
    # expected value, so a mismatch is visible in the assertion.
    assert actual == [f"{wanted} {name} {wanted}" for name, _a, _b, wanted in cases]


def test_build_script_uses_pyproject_version_and_is_hash_checked():
    script = read("build.ps1")
    assert "pyproject.toml" in script
    assert "tomllib" in script
    assert "version_utils.py" in script
    assert "requirements-build.txt" in script
    assert "--hash=sha256" in script
    assert "Get-FileHash" in script
    assert "SHA256SUMS" in script
    assert "/DSourceDir=" in script
    assert "/DOutputDir=" in script
    assert "/DFixtureMode=1" in script
    assert "& $Iscc @isccArgs" in script
    assert "Assert-UnderDist" in script
    assert "outside the repository dist directory" in script
    assert "Not published" in script
    assert "XEMFG_BUILD_PYTHON" in script
    assert "XEMFG_ISCC" in script
    assert "local.build.psd1" in script
    assert "PrivilegesRequired=lowest" in script  # static check of the .iss
    assert "fixture\\windows" in script
    assert "release\\windows" in script
    assert "FIXTURE-NOT-RELEASE.txt" in script
    assert "-Version is only allowed with -Fixture" in script
    assert "production packaging requires src/xemfg/gui/app.py" in script


def test_build_script_does_not_install_publish_or_download():
    script = read("build.ps1")
    forbidden = [
        "Invoke-WebRequest",
        "Invoke-RestMethod",
        "curl ",
        "gh release",
        "git push",
        "msiexec",
        "/VERYSILENT",
        "Start-Process",
    ]
    for needle in forbidden:
        assert needle not in script, f"build.ps1 must not contain {needle!r}"


def test_smoke_test_is_guarded_and_does_not_install_by_default():
    script = read("smoke-test.ps1")
    assert "-AllowHostInstall" in script
    assert "WDAGUtilityAccount" in script
    assert "IUnderstandThisInstallsOnThisMachine" in script
    assert "refusing to install on this machine" in script
    assert "Install/upgrade/uninstall assertions were not run" in script
    assert not re.search(r"ArgumentList[^\n]*ALLUSERS", script)
    assert "CURRENTUSER" in script
    assert "Get-FileHash" in script
    # The guard must appear before the install flow, not only in the parameter.
    assert script.index("refusing to install on this machine") < script.index("try {\n    Step 'install'")

    sandbox = read("sandbox/New-SmokeSandbox.ps1")
    assert "MappedFolder" in sandbox or "MappedFolders" in sandbox
    assert "ReadOnly" in sandbox
    assert "WindowsSandbox.exe" in sandbox
    assert "AllowHostInstall" in sandbox
    assert "GetRelativePath" not in sandbox  # Windows PowerShell 5.1 compatible


def test_no_absolute_user_paths_in_shipped_packaging_files():
    patterns = [
        re.compile(r"[A-Za-z]:\\Users\\(?!WDAGUtilityAccount)", re.IGNORECASE),
        re.compile(r"XeMFG-Dev", re.IGNORECASE),
        re.compile(r"/home/"),
        re.compile(r"AppData\\Local\\Temp", re.IGNORECASE),
    ]
    offenders = []
    for path in PACKAGING.rglob("*"):
        if not path.is_file():
            continue
        if path.name == "local.build.psd1":  # untracked private config
            continue
        if path.suffix.lower() in {".ico", ".pyc"} or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in patterns:
            if pattern.search(text):
                offenders.append(f"{path.relative_to(REPO_ROOT)}: {pattern.pattern}")
                break
    assert not offenders, "machine-specific paths in shipped files: " + ", ".join(offenders)


def test_local_build_config_is_gitignored():
    ignore = read(".gitignore")
    assert "local.build.psd1" in ignore


def test_requirements_build_is_hash_pinned():
    text = read("requirements-build.txt")
    pins = dict(re.findall(r"(?m)^([A-Za-z0-9_.-]+)==([^\s\\]+)", text))
    assert pins["pyinstaller"] == "6.22.3"
    assert pins["pyinstaller-hooks-contrib"] == "2026.10"
    assert pins["pillow"] == "13.0.0"
    blocks = re.split(r"(?m)^(?=[A-Za-z0-9_.-]+==)", text)
    checked = 0
    for block in blocks:
        if not re.match(r"(?m)^[A-Za-z0-9_.-]+==", block):
            continue
        assert "--hash=sha256:" in block, f"unhashed requirement: {block.splitlines()[0]}"
        checked += 1
    assert checked == len(pins) >= 3
    assert "https://" not in text and "http://" not in text


def test_version_utils_maps_pep440_to_four_numbers():
    module = load_version_utils()
    assert module.numeric_version("0.3.2") == "0.3.2.0"
    assert module.numeric_version("0.4.0rc1") == "0.4.0.0"
    assert module.numeric_version("0.4.0-beta.1") == "0.4.0.0"
    assert module.numeric_version("1") == "1.0.0.0"
    assert module.numeric_version("2026.12.1.4") == "2026.12.1.4"
    assert module.numeric_version("1.2.3.4.5") == "1.2.3.4"


def test_lock_uses_normalized_project_version():
    import tomllib
    from packaging.version import Version

    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        version = tomllib.load(fh)["project"]["version"]
    with (REPO_ROOT / "uv.lock").open("rb") as fh:
        packages = tomllib.load(fh)["package"]
    locked = next(p["version"] for p in packages if p["name"] == "xemfg-helper")
    assert locked == str(Version(version))


def test_notice_collector_copies_licenses_and_requires_review_for_unmapped(tmp_path):
    result, out = run_collector(tmp_path, map_beta=True)
    assert result.returncode == 0, result.stderr
    notices = (out / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    assert "alpha 1.0" in notices
    assert "beta 2.0" in notices
    assert "PyInstaller bootloader" in notices
    assert "Inno Setup" in notices
    assert "Qt for Python" in notices
    assert (out / "python-packages" / "alpha-1.0" / "alpha-1.0.dist-info" / "LICENSE.txt").is_file()
    assert (out / "BETA-NOTICE.txt").is_file()
    assert (out / "index.tsv").is_file()
    index = (out / "index.tsv").read_text(encoding="utf-8").splitlines()
    assert index[0] == "name\tversion\tlicense_files\tlicense_expression"
    assert len(index) >= 8
    assert (out / "manifest.sha256").is_file()
    info = json.loads((out / "build-info.json").read_text(encoding="utf-8"))
    assert info["mode"] == "fixture"
    assert info["manifest_sha256"]
    for path in out.rglob("*"):
        if path.is_file():
            assert str(tmp_path) not in path.read_text(encoding="utf-8", errors="ignore")

    unmapped, _ = run_collector(tmp_path / "unmapped", map_beta=False)
    assert unmapped.returncode == 2
    assert "beta" in unmapped.stderr
    assert "mappings.toml" in unmapped.stderr


def test_verify_payload_rejects_missing_artifacts(tmp_path):
    if importlib.util.find_spec("pefile") is None:
        pytest.skip("pefile is not installed in this test environment")
    empty = tmp_path / "empty"
    empty.mkdir()
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            str(PACKAGING / "verify-payload.py"),
            "--app-dir",
            str(empty),
            "--version",
            "0.0.0",
            "--mode",
            "production",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 1
    assert "missing executable" in result.stderr
    assert "licenses/LICENSE" in result.stderr


def test_verify_payload_accepts_an_existing_fixture_build():
    app_dir = REPO_ROOT / "dist" / "windows" / "build-fixture" / "dist" / "XeMFG"
    if not (app_dir / "XeMFG.exe").is_file():
        pytest.skip("no fixture build present; run build.ps1 -Fixture on Windows")
    info_path = app_dir.parents[1] / "build-info.json"
    version = json.loads(info_path.read_text(encoding="utf-8"))["version"] if info_path.is_file() else "0.3.2"
    result = subprocess.run(
        [
            sys.executable,
            str(PACKAGING / "verify-payload.py"),
            "--app-dir",
            str(app_dir),
            "--repo-manifest",
            str(REPO_ROOT / "src" / "xemfg" / "data" / "manifest.toml"),
            "--version",
            version,
            "--mode",
            "fixture",
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr


def test_inno_license_is_current_and_uncertainty_is_recorded():
    licence = read("licenses/Inno-Setup-LICENSE.txt")
    assert "Permission is granted to anyone to use this software for any purpose" in licence
    assert "including commercial" in licence
    assert "Jordan Russell" in licence
    assert "1997-2026" in licence

    readme = read("README.md")
    assert "verified 2026-12-01" in readme.lower()
    assert "uncertainty" in readme.lower()
    assert "not legal advice" in readme.lower()
    assert "NSIS" in readme
    assert "Nothing is signed" in readme
    assert "Inno Setup" in readme


def test_fixture_is_marked_as_non_production():
    spec = read("xemfg.spec")
    build = read("build.ps1")
    iss = read("XeMFG.iss")
    fixture_readme = read("fixture/README.md")
    assert "XEMFG_PACKAGING_FIXTURE" in spec
    assert "packaging fixture" in fixture_readme.lower()
    assert "never release candidates" in " ".join(fixture_readme.lower().split())
    assert "fixture\\windows" in build
    assert "release\\windows" in build
    fixture_guids = set(re.findall(r'"\{([0-9A-F-]{36})\}"', iss))
    assert len(fixture_guids) == 2
    assert "FIXTURE-NOT-RELEASE" in spec or "FIXTURE-NOT-RELEASE" in build
