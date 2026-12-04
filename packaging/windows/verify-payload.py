#!/usr/bin/env python3
"""Validate a built XeMFG payload and, optionally, Setup.exe.

Checks are structural and offline:

* x64 PE machine for both executables, windowed subsystem for XeMFG.exe and
  console subsystem for xemfg-cli.exe;
* the version resource carries the project version;
* the embedded manifest is asInvoker with longPathAware and PerMonitorV2;
* the payload contains the bundled manifest, licence notices and no test,
  archive or game-mod files;
* no absolute user-profile path leaked into shipped text or bytecode;
* Setup.exe is x64, has a version resource, and its Authenticode state is
  reported (unsigned is expected until a certificate is chosen; this script
  makes no signing claim).

Exit status is 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

try:
    import pefile
except ImportError:  # pragma: no cover - the build environment always has it
    print("error: pefile is required to inspect Windows executables", file=sys.stderr)
    raise SystemExit(2)

TEXT_SUFFIXES = {
    ".py",
    ".pyc",
    ".txt",
    ".json",
    ".toml",
    ".iss",
    ".md",
    ".cfg",
    ".ini",
    ".csv",
    ".tsv",
    ".dat",
}
FORBIDDEN_DIR_NAMES = {"tests", "test", "pytest", ".pytest_cache", "__pycache__"}
FORBIDDEN_PATTERNS = ("*.7z", "*.tar.gz", "OptiScaler*", "MFG-Unlocker*", "*.pdb")
REQUIRED_LICENCES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.txt",
    "index.tsv",
    "LGPL-3.0.txt",
    "GPL-3.0.txt",
    "GPL-2.0.txt",
    "PyInstaller-BOOTLOADER-EXCEPTION.txt",
    "Inno-Setup-LICENSE.txt",
    "Qt-SOURCE-OFFER.txt",
    "VC-RUNTIME-NOTICE.txt",
    "Python-LICENSE.txt",
)
USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\r\n\"']*", re.IGNORECASE)


class Report:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.notes: list[str] = []

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            self.problems.append(message)

    def note(self, message: str) -> None:
        self.notes.append(message)


def read_manifest(pe: pefile.PE) -> str:
    chunks = []
    for entry in getattr(pe, "DIRECTORY_ENTRY_RESOURCE", []).entries:
        if entry.id != 24:  # RT_MANIFEST
            continue
        for language in entry.directory.entries:
            for item in language.directory.entries:
                data = item.data.struct
                chunks.append(pe.get_data(data.OffsetToData, data.Size))
    return b"\n".join(chunks).decode("utf-8", "replace")


def string_values(pe: pefile.PE) -> dict[str, str]:
    values: dict[str, str] = {}
    for info in getattr(pe, "FileInfo", []) or []:
        for entry in info:
            if entry.Key != b"StringFileInfo":
                continue
            for table in entry.StringTable:
                for key, value in table.entries.items():
                    values[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace").strip()
    return values


def check_executable(report: Report, path: Path, *, windowed: bool, version: str) -> None:
    if not path.is_file():
        report.check(False, f"missing executable: {path.name}")
        return
    pe = pefile.PE(str(path))
    report.check(pe.FILE_HEADER.Machine == 0x8664, f"{path.name}: not an x64 PE (machine {pe.FILE_HEADER.Machine:#x})")
    expected_subsystem = 2 if windowed else 3
    report.check(
        pe.OPTIONAL_HEADER.Subsystem == expected_subsystem,
        f"{path.name}: subsystem {pe.OPTIONAL_HEADER.Subsystem}, expected {expected_subsystem}",
    )
    strings = string_values(pe)
    report.check(
        strings.get("ProductVersion") == version,
        f"{path.name}: ProductVersion {strings.get('ProductVersion')!r} != {version!r}",
    )
    report.check(
        strings.get("FileVersion") == version,
        f"{path.name}: FileVersion {strings.get('FileVersion')!r} != {version!r}",
    )
    report.check(strings.get("ProductName") == "XeMFG Helper", f"{path.name}: unexpected ProductName")
    manifest = read_manifest(pe)
    report.check("asInvoker" in manifest, f"{path.name}: manifest does not request asInvoker")
    report.check("requireAdministrator" not in manifest, f"{path.name}: manifest requests elevation")
    report.check("longPathAware" in manifest, f"{path.name}: manifest lacks longPathAware")
    if windowed:
        report.check("PerMonitorV2" in manifest, f"{path.name}: manifest lacks PerMonitorV2")
    signature = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
    signed = bool(signature.VirtualAddress and signature.Size)
    report.note(f"{path.name}: Authenticode {'present' if signed else 'absent (expected until signing is decided)'}")


def check_setup(report: Report, path: Path, version: str, numeric: str, fixture: bool) -> None:
    if not path.is_file():
        report.check(False, f"missing installer: {path.name}")
        return
    pe = pefile.PE(str(path))
    # Inno Setup 6's bootstrap is a 32-bit executable even when it installs an
    # x64 payload; Inno Setup 7 may be 64-bit. Both are acceptable here, and the
    # installer's x64-only contract is enforced by ArchitecturesAllowed=x64os.
    report.check(
        pe.FILE_HEADER.Machine in (0x14C, 0x8664),
        f"{path.name}: installer machine {pe.FILE_HEADER.Machine:#x} is neither x86 nor x64",
    )
    report.note(f"{path.name}: installer bootstrap machine {hex(pe.FILE_HEADER.Machine)}")
    report.check(pe.OPTIONAL_HEADER.Subsystem == 2, f"{path.name}: installer is not a windowed executable")
    strings = string_values(pe)
    report.check(
        strings.get("ProductVersion") == version,
        f"{path.name}: installer ProductVersion {strings.get('ProductVersion')!r} != {version!r}",
    )
    report.check(
        strings.get("FileVersion") == numeric,
        f"{path.name}: installer FileVersion {strings.get('FileVersion')!r} != {numeric!r}",
    )
    if fixture:
        report.check("fixture" in path.name.lower(), "fixture installer name lacks 'fixture'")
        report.check(
            (path.parent / "FIXTURE-NOT-RELEASE.txt").is_file(),
            "fixture output lacks FIXTURE-NOT-RELEASE.txt",
        )
    else:
        report.check("fixture" not in path.name.lower(), "production installer name contains 'fixture'")
    signature = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
    signed = bool(signature.VirtualAddress and signature.Size)
    report.note(f"{path.name}: Authenticode {'present' if signed else 'absent (expected until signing is decided)'}")


def scan_payload(report: Report, app_dir: Path, repo_manifest: Path, extra_forbidden: list[str]) -> None:
    for required in ("XeMFG.exe", "xemfg-cli.exe", "_internal"):
        report.check((app_dir / required).exists(), f"payload is missing {required}")
    for name in REQUIRED_LICENCES:
        report.check((app_dir / "licenses" / name).is_file(), f"payload is missing licenses/{name}")
    candidates = [
        app_dir / "_internal" / "xemfg" / "data" / "manifest.toml",
        app_dir / "xemfg" / "data" / "manifest.toml",
    ]
    manifest = next((path for path in candidates if path.is_file()), None)
    if manifest is None:
        report.check(False, "payload is missing xemfg/data/manifest.toml")
    elif repo_manifest.is_file():
        expected = hashlib.sha256(repo_manifest.read_bytes()).hexdigest()
        actual = hashlib.sha256(manifest.read_bytes()).hexdigest()
        report.check(actual == expected, "bundled manifest.toml differs from the repository copy")

    forbidden_names = set(FORBIDDEN_DIR_NAMES)
    for path in app_dir.rglob("*"):
        relative = path.relative_to(app_dir)
        if path.is_dir():
            report.check(path.name.lower() not in forbidden_names, f"payload contains directory {relative}")
            continue
        if path.name.lower() in forbidden_names:
            report.check(False, f"payload contains test artifact {relative}")
        for pattern in FORBIDDEN_PATTERNS:
            if path.match(pattern):
                report.check(False, f"payload contains forbidden file {relative}")
                break

    for path in app_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if USER_PATH_RE.search(text):
            report.check(False, f"absolute user-profile path leaked into {path.relative_to(app_dir)}")
        for needle in extra_forbidden:
            if needle and needle in text:
                report.check(False, f"forbidden build path leaked into {path.relative_to(app_dir)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path)
    parser.add_argument("--setup", type=Path)
    parser.add_argument("--repo-manifest", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--numeric-version")
    parser.add_argument("--mode", choices=("production", "fixture"), required=True)
    parser.add_argument("--forbidden-path", action="append", default=[])
    args = parser.parse_args(argv)

    fixture = args.mode == "fixture"
    report = Report()
    if args.app_dir:
        scan_payload(report, args.app_dir, args.repo_manifest or Path("__missing__"), args.forbidden_path)
        check_executable(report, args.app_dir / "XeMFG.exe", windowed=True, version=args.version)
        check_executable(report, args.app_dir / "xemfg-cli.exe", windowed=False, version=args.version)
        marker = args.app_dir / "FIXTURE-NOT-RELEASE.txt"
        if fixture:
            report.check(marker.is_file(), "fixture payload lacks FIXTURE-NOT-RELEASE.txt")
        else:
            report.check(not marker.exists(), "production payload contains a fixture marker")
    if args.setup:
        numeric = args.numeric_version or args.version
        check_setup(report, args.setup, args.version, numeric, fixture)
    if not args.app_dir and not args.setup:
        parser.error("nothing to check: pass --app-dir and/or --setup")

    for note in report.notes:
        print(f"note: {note}")
    if report.problems:
        for problem in report.problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        print(f"payload validation failed with {len(report.problems)} problem(s)", file=sys.stderr)
        return 1
    print("payload validation passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
