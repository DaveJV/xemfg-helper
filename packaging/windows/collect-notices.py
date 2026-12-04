#!/usr/bin/env python3
"""Collect third-party licence notices for the Windows payload.

The build runs this after PyInstaller has produced the onedir tree. Inputs:

* ``build-info.json`` written by ``xemfg.spec``: the top-level modules and binary
  directories that actually went into the frozen payload, not the whole venv.
* the build interpreter's site-packages, used only to locate distribution
  metadata and licence files.
* ``packaging/windows/licenses``: static texts for components that ship no
  licence file in their wheel (Qt/PySide6, the PyInstaller bootloader, Inno
  Setup, the VC++ runtime) plus ``mappings.toml``, which records a human
  decision for each such distribution.

Every distribution found in the payload must have either a licence file in its
``.dist-info`` or an explicit entry in ``mappings.toml``. Anything else makes the
build fail, so a new dependency cannot slip into a release without a review.

Nothing here copies an absolute build path into the output.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tomllib
from importlib import metadata
from pathlib import Path

LICENCE_MARKERS = ("license", "licence", "copying", "notice", "copyright")
# Files that are never licence texts even when their name matches a marker.
IGNORED_NAMES = {"licenses.py", "license.py", "notice.py"}


def normalise(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(".", "-")


def top_level_names(dist: metadata.Distribution) -> set[str]:
    names: set[str] = set()
    text = dist.read_text("top_level.txt")
    if text:
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                names.add(line.split(".")[0])
    for entry in dist.files or []:
        parts = entry.parts
        if not parts:
            continue
        first = parts[0]
        if first.endswith((".dist-info", ".data")):
            continue
        if first.endswith(".py"):
            names.add(first[:-3])
        else:
            names.add(first)
    # Some wheels have no useful top_level.txt; fall back to the project name.
    names.add(dist.metadata["Name"])
    names.add(normalise(dist.metadata["Name"]).replace("-", "_"))
    return {name for name in names if name}


def licence_files(dist: metadata.Distribution) -> list:
    found = []
    for entry in dist.files or []:
        name = entry.name.lower()
        if name in IGNORED_NAMES:
            continue
        if any(marker in name for marker in LICENCE_MARKERS):
            candidate = dist.locate_file(entry)
            if candidate.is_file():
                found.append(entry)
    return sorted(found, key=lambda item: str(item))


def copy_licence_files(dist: metadata.Distribution, entries: list, destination: Path) -> list[str]:
    copied = []
    for entry in entries:
        source = dist.locate_file(entry)
        # Keep only the part below the distribution directory so no user path
        # can leak into the notice index.
        relative = Path(*entry.parts)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        copied.append(str(relative).replace("\\", "/"))
    return copied


def copy_static(static_dir: Path, filename: str, destination: Path) -> str:
    source = static_dir / filename
    if not source.is_file():
        raise FileNotFoundError(f"static licence text missing: {filename}")
    target = destination / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return filename


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-info", required=True, type=Path)
    parser.add_argument("--site-packages", required=True, type=Path)
    parser.add_argument("--static-licenses", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--project-license", required=True, type=Path)
    parser.add_argument("--project-name", default="xemfg-helper")
    parser.add_argument("--project-version", required=True)
    parser.add_argument("--python-license", required=True, type=Path)
    parser.add_argument("--inno-license", required=True, type=Path)
    parser.add_argument("--app-dir", type=Path, default=None)
    parser.add_argument("--mode", choices=("production", "fixture"), required=True)
    args = parser.parse_args(argv)

    problems: list[str] = []
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    build_info = json.loads(args.build_info.read_text(encoding="utf-8"))
    collected = {
        name.split(".")[0]
        for name in (
            list(build_info.get("modules", []))
            + list(build_info.get("binaries", []))
            + [entry.replace("\\", "/").split("/")[0] for entry in build_info.get("datas", [])]
        )
        if name
    }
    collected_lower = {name.lower() for name in collected}

    mappings: dict = {}
    mapping_path = args.static_licenses / "mappings.toml"
    if mapping_path.is_file():
        mappings = tomllib.loads(mapping_path.read_text(encoding="utf-8")).get("distributions", {})

    distributions = []
    for dist in metadata.distributions(path=[str(args.site_packages)]):
        try:
            name = dist.metadata["Name"]
            version = dist.version
        except KeyError:
            continue
        top = {name_item.lower() for name_item in top_level_names(dist)}
        if not (top & collected_lower):
            continue
        distributions.append((name, version, dist))
    distributions.sort(key=lambda item: (item[0].lower(), item[1] or ""))

    rows: list[dict] = []
    used_static: set[str] = set()
    for name, version, dist in distributions:
        key = normalise(name)
        mapping = mappings.get(key)
        files = licence_files(dist)
        expression = (
            dist.metadata.get("License-Expression")
            or dist.metadata.get("License")
            or (mapping or {}).get("spdx")
            or ""
        )
        expression = " ".join(str(expression).replace("\t", " ").split())
        copied: list[str] = []
        if files:
            package_dir = out / "python-packages" / f"{name}-{version}"
            copied = copy_licence_files(dist, files, package_dir)
            prefix = f"python-packages/{name}-{version}"
            copied = [f"{prefix}/{item}" for item in copied]
        if mapping and mapping.get("texts"):
            for filename in mapping["texts"]:
                try:
                    used_static.add(copy_static(args.static_licenses, filename, out))
                except FileNotFoundError as exc:
                    problems.append(str(exc))
        if not files and not (mapping and mapping.get("texts")):
            problems.append(
                f"{name} {version} is in the payload but ships no licence file and has no "
                f"entry in licenses/mappings.toml"
            )
        if not expression:
            expression = "see licence files" if copied else "unknown"
        rows.append(
            {
                "name": name,
                "version": version or "unknown",
                "license": expression,
                "files": copied,
                "mapping_note": (mapping or {}).get("note", ""),
            }
        )

    # Components that are part of the payload but not Python distributions.
    fixed = [
        (
            "XeMFG Helper",
            args.project_version,
            "MIT",
            [copy_static(args.project_license.parent, args.project_license.name, out)],
            "",
        ),
        (
            "CPython",
            build_info.get("python", "see payload"),
            "PSF-2.0",
            [copy_static(args.python_license.parent, args.python_license.name, out)
             if args.python_license.name == "Python-LICENSE.txt"
             else _copy_as(args.python_license, out / "Python-LICENSE.txt")],
            "Bundled Python runtime and standard library.",
        ),
        (
            "PyInstaller bootloader",
            "6.x",
            "GPL-2.0-or-later WITH Bootloader-exception",
            [
                copy_static(args.static_licenses, "GPL-2.0.txt", out),
                copy_static(args.static_licenses, "PyInstaller-BOOTLOADER-EXCEPTION.txt", out),
            ],
            "Only the bootloader is embedded; PyInstaller is not shipped as a package.",
        ),
        (
            "Inno Setup",
            "6.x",
            "Inno Setup Licence",
            [copy_static(args.inno_license.parent, args.inno_license.name, out)
             if args.inno_license.name == "Inno-Setup-LICENSE.txt"
             else _copy_as(args.inno_license, out / "Inno-Setup-LICENSE.txt")],
            "Used to build Setup.exe; the compiler itself is not shipped.",
        ),
        (
            "Microsoft Visual C++ Runtime",
            "see notice",
            "Microsoft redistributable terms",
            [copy_static(args.static_licenses, "VC-RUNTIME-NOTICE.txt", out)],
            "The VC++ runtime DLLs are redistributed as part of the Python runtime.",
        ),
        (
            "Qt for Python (PySide6) source offer",
            "see payload",
            "LGPL-3.0-only (selected)",
            [
                copy_static(args.static_licenses, "LGPL-3.0.txt", out),
                copy_static(args.static_licenses, "GPL-3.0.txt", out),
                copy_static(args.static_licenses, "GPL-2.0.txt", out),
                copy_static(args.static_licenses, "Qt-SOURCE-OFFER.txt", out),
            ],
            "Qt DLLs remain separate and replaceable in _internal.",
        ),
    ]

    static_texts = sorted(used_static)
    fixed_rows = []
    for name, version, licence, files, note in fixed:
        fixed_rows.append({"name": name, "version": version, "license": licence,
                           "files": files, "mapping_note": note})

    index_lines = ["name\tversion\tlicense_files\tlicense_expression"]
    for row in rows + fixed_rows:
        index_lines.append(
            "\t".join(
                [
                    row["name"],
                    str(row["version"]),
                    str(len(row["files"])),
                    row["license"],
                ]
            )
        )
    write_text(out / "index.tsv", "\n".join(index_lines) + "\n")

    notice_lines = [
        "XeMFG Helper - third-party notices",
        "==================================",
        "",
        "This file was generated from the frozen payload by",
        "packaging/windows/collect-notices.py during the packaging build.",
        "It lists the software actually bundled in this build, not the whole",
        "build environment. A person must review it before a public release.",
        "",
        "XeMFG Helper itself is MIT-licensed; see LICENSE.",
        "Qt for Python / Qt are used under the LGPL-3.0 option; the DLLs remain",
        "replaceable in _internal. See Qt-SOURCE-OFFER.txt for the matching",
        "source locations.",
        "",
        "Bundled Python distributions",
        "----------------------------",
    ]
    if rows:
        for row in rows:
            notice_lines.append(f"* {row['name']} {row['version']} - {row['license']}")
            if row["files"]:
                notice_lines.append("  licence files: " + ", ".join(row["files"]))
            elif row["mapping_note"]:
                notice_lines.append("  " + row["mapping_note"])
    else:
        notice_lines.append("(none besides the fixed components below)")

    notice_lines += ["", "Fixed components", "----------------"]
    for row in fixed_rows:
        notice_lines.append(f"* {row['name']} {row['version']} - {row['license']}")
        if row["files"]:
            notice_lines.append("  licence files: " + ", ".join(row["files"]))
        if row["mapping_note"]:
            notice_lines.append("  " + row["mapping_note"])

    if static_texts:
        notice_lines += ["", "Static texts copied from packaging/windows/licenses:", ""]
        notice_lines += [f"* {text}" for text in static_texts]

    write_text(out / "THIRD_PARTY_NOTICES.txt", "\n".join(notice_lines) + "\n")

    manifest_hash = None
    if args.app_dir:
        candidates = [
            args.app_dir / "_internal" / "xemfg" / "data" / "manifest.toml",
            args.app_dir / "xemfg" / "data" / "manifest.toml",
        ]
        manifest = next((path for path in candidates if path.is_file()), None)
        if manifest is None:
            problems.append("xemfg/data/manifest.toml is missing from the payload")
        else:
            import hashlib

            manifest_hash = hashlib.sha256(manifest.read_bytes()).hexdigest()
            write_text(out / "manifest.sha256", manifest_hash + "  xemfg/data/manifest.toml\n")

    info = {
        "mode": args.mode,
        "project": args.project_name,
        "version": args.project_version,
        "python": build_info.get("python"),
        "collected_modules": len(build_info.get("modules", [])),
        "distributions": len(rows),
        "manifest_sha256": manifest_hash,
    }
    write_text(out / "build-info.json", json.dumps(info, indent=2, sort_keys=True) + "\n")

    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        print(f"licence collection failed with {len(problems)} problem(s)", file=sys.stderr)
        return 2

    print(f"licence notices: {len(rows)} distributions, {len(fixed_rows)} fixed components")
    return 0


def _copy_as(source: Path, target: Path) -> str:
    if not source.is_file():
        raise FileNotFoundError(f"licence file missing: {source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target.name


if __name__ == "__main__":
    sys.exit(main())
