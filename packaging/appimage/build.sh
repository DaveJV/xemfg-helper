#!/usr/bin/env bash
# Build the xemfg-helper x86_64 AppImage from pinned, verified inputs.
#
# Run from the repository root (or from anywhere; the script finds the root).
# Output: dist/release/xemfg-helper-<version>-x86_64.AppImage and
#         dist/release/SHA256SUMS (exactly one entry, AppImage basename).
set -Eeuo pipefail
umask 022

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd -P)
cd "$REPO_ROOT"

# Pinned upstream inputs. Every download is compared to these digests before
# it is extracted or executed.
PBS_TAG=20261124
PBS_ASSET='cpython-3.12.16+20261124-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz'
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/cpython-3.12.16%2B20261124-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PBS_SHA=7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff

UV_TAG=0.13.10
UV_URL="https://github.com/astral-sh/uv/releases/download/${UV_TAG}/uv-x86_64-unknown-linux-gnu.tar.gz"
UV_SHA=bf65ac1a0af10f92c522d91ac096c7c0a39657647b155577e7836c2cbbb4526c

APPIMAGETOOL_TAG=1.9.1
APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/${APPIMAGETOOL_TAG}/appimagetool-x86_64.AppImage"
APPIMAGETOOL_SHA=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0

RUNTIME_TAG=20251108
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/${RUNTIME_TAG}/runtime-x86_64"
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

TARGET_PLATFORM=x86_64-manylinux_2_28
TARGET_PYTHON=3.12
SOURCE_DATE_EPOCH=1704067200
export SOURCE_DATE_EPOCH TZ=UTC LC_ALL=C LANG=C

log() { printf '==> %s\n' "$*" >&2; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
require() { command -v "$1" >/dev/null 2>&1 || fail "required command not found: $1"; }

for c in curl tar sha256sum awk sed grep find sort tr cp mv rm mkdir chmod touch install wc head readlink mktemp; do
    require "$c"
done
[ "$(uname -m)" = x86_64 ] || fail "this build targets x86_64; host is $(uname -m)"

DIST="$REPO_ROOT/dist"
RELEASE="$DIST/release"
if [ -L "$DIST" ] || { [ -e "$DIST" ] && [ ! -d "$DIST" ]; }; then
    fail "dist must be a directory, not a symlink or another file type: $DIST"
fi
if [ -e "$RELEASE" ] || [ -L "$RELEASE" ]; then
    fail "release output already exists: $RELEASE (move it aside before rebuilding)"
fi

SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/xemfg-appimage.XXXXXX")
export HOME="$SCRATCH/home"
export XDG_CONFIG_HOME="$SCRATCH/xdg/config"
export XDG_DATA_HOME="$SCRATCH/xdg/data"
export XDG_CACHE_HOME="$SCRATCH/xdg/cache"
export XDG_STATE_HOME="$SCRATCH/xdg/state"
export XDG_RUNTIME_DIR="$SCRATCH/xdg/runtime"
export TMPDIR="$SCRATCH/tmp"
export UV_CACHE_DIR="$SCRATCH/uv-cache"
export UV_LINK_MODE=copy
export UV_PYTHON_DOWNLOADS=never
export UV_NO_PROGRESS=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONHASHSEED=0
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" \
         "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" "$UV_CACHE_DIR" \
         "$SCRATCH/downloads" "$SCRATCH/tools"

RELEASE_TMP=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [ -n "$RELEASE_TMP" ]; then
        rm -rf -- "$RELEASE_TMP"
    fi
    if [ "$status" -ne 0 ] || [ "${XEMFG_BUILD_KEEP_SCRATCH:-0}" = "1" ]; then
        printf 'build scratch kept: %s\n' "$SCRATCH" >&2
    else
        rm -rf -- "$SCRATCH"
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

bash "$SCRIPT_DIR/verify-runtime-source.sh" "$SCRIPT_DIR/runtime-source"

download() {
    local url=$1 dest=$2 expected=$3 label=$4 actual
    log "download $label"
    curl -fsSL --retry 3 --retry-all-errors --proto '=https' --tlsv1.2 -o "$dest" "$url"
    actual=$(sha256sum "$dest" | awk '{print $1}')
    [ "$actual" = "$expected" ] || fail "$label digest mismatch: expected $expected, got $actual"
    printf 'verified %s %s\n' "$label" "$actual" >&2
}

check_tar_members() {
    local archive=$1
    tar -tzf "$archive" | awk '
        /^\// { print "absolute archive member: " $0 > "/dev/stderr"; bad = 1 }
        /(^|\/)\.\.(\/|$)/ { print "parent-directory archive member: " $0 > "/dev/stderr"; bad = 1 }
        END { exit bad }
    ' || fail "archive contains unsafe member paths: $archive"
}

# Reject absolute symlinks and links that resolve outside the staged tree.
validate_links() {
    local root=$1
    VALIDATE_ROOT=$root "$BOOTSTRAP_PY" -I -B - <<'PY'
import os
import sys

root = os.path.realpath(os.environ["VALIDATE_ROOT"])
problems = []
for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
    for name in dirnames + filenames:
        path = os.path.join(dirpath, name)
        if not os.path.islink(path):
            continue
        target = os.readlink(path)
        if os.path.isabs(target):
            problems.append(f"absolute symlink: {path} -> {target}")
            continue
        resolved = os.path.realpath(path)
        if resolved != root and not resolved.startswith(root + os.sep):
            problems.append(f"escaping symlink: {path} -> {target} ({resolved})")
if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
PY
}

# Reject shebangs that point at the build scratch or the build host checkout.
validate_shebangs() {
    local root=$1
    local bad=0 line
    while IFS= read -r -d '' file; do
        [ "$(head -c 2 "$file")" = '#!' ] || continue
        line=$(head -n 1 "$file")
        case $line in
            *"$SCRATCH"*|*"$REPO_ROOT"*|*"/install/"*)
                printf 'absolute build shebang: %s: %s\n' "$file" "$line" >&2
                bad=1
                ;;
        esac
    done < <(find "$root/usr/python/bin" "$root/usr/share" -type f -size -2M -print0 2>/dev/null)
    [ "$bad" -eq 0 ]
}

extract_python() {
    local prefix=$1
    log "extract CPython $(printf '%s' "$PBS_ASSET")"
    mkdir -p "$prefix"
    tar -xzf "$SCRATCH/downloads/pbs.tar.gz" -C "$prefix" \
        --strip-components=1 --no-same-owner --no-same-permissions
    [ -x "$prefix/bin/python3" ] || fail "bundled Python was not extracted correctly"
    local reported
    reported=$("$prefix/bin/python3" -I -B -c 'import sys; print(sys.prefix)')
    [ "$(readlink -f "$reported")" = "$(readlink -f "$prefix")" ] || \
        fail "bundled Python prefix is not relocatable: $reported (expected $prefix)"
}

download "$PBS_URL" "$SCRATCH/downloads/pbs.tar.gz" "$PBS_SHA" "python-build-standalone $PBS_TAG"
download "$UV_URL" "$SCRATCH/downloads/uv.tar.gz" "$UV_SHA" "uv $UV_TAG"
download "$APPIMAGETOOL_URL" "$SCRATCH/downloads/appimagetool.AppImage" "$APPIMAGETOOL_SHA" \
    "appimagetool $APPIMAGETOOL_TAG"
download "$RUNTIME_URL" "$SCRATCH/downloads/runtime-x86_64" "$RUNTIME_SHA" "type2-runtime $RUNTIME_TAG"

check_tar_members "$SCRATCH/downloads/pbs.tar.gz"
check_tar_members "$SCRATCH/downloads/uv.tar.gz"

# Bootstrap interpreter: version detection and the wheel build only.
BOOTSTRAP_PREFIX="$SCRATCH/bootstrap/python"
extract_python "$BOOTSTRAP_PREFIX"
BOOTSTRAP_PY="$BOOTSTRAP_PREFIX/bin/python3"
validate_links "$BOOTSTRAP_PREFIX"

VERSION=$("$BOOTSTRAP_PY" -I -B - <<'PY'
import tomllib
with open("pyproject.toml", "rb") as fh:
    print(tomllib.load(fh)["project"]["version"])
PY
)
case $VERSION in
    ''|*[!0-9A-Za-z.+_-]*) fail "unexpected project version: $VERSION" ;;
esac
log "project version $VERSION"

# Pinned uv, extracted only after its archive digest was verified.
tar -xzf "$SCRATCH/downloads/uv.tar.gz" -C "$SCRATCH/tools" \
    --strip-components=1 --no-same-owner --no-same-permissions
UV="$SCRATCH/tools/uv"
[ -x "$UV" ] || fail "pinned uv binary missing"
"$UV" --version | grep -q "uv $UV_TAG" || fail "pinned uv did not report $UV_TAG"

# appimagetool runs from its own extracted AppImage so no FUSE is needed to build.
log "extract appimagetool $APPIMAGETOOL_TAG"
chmod 755 "$SCRATCH/downloads/appimagetool.AppImage"
APPT_TOOL_DIR="$SCRATCH/tools/appimagetool"
mkdir -p "$APPT_TOOL_DIR"
( cd "$APPT_TOOL_DIR" && "$SCRATCH/downloads/appimagetool.AppImage" --appimage-extract >/dev/null )
APPIMAGETOOL="$APPT_TOOL_DIR/squashfs-root/AppRun"
[ -x "$APPIMAGETOOL" ] || fail "extracted appimagetool entry point missing"
RUNTIME_FILE="$SCRATCH/downloads/runtime-x86_64"
chmod 755 "$RUNTIME_FILE"

# Export the locked runtime dependency set with hashes. This reads uv.lock and
# fails if it is out of date (--locked); it does not add the project itself.
RUNTIME_REQUIREMENTS="$SCRATCH/requirements-runtime.txt"
log "export runtime requirements from uv.lock"
"$UV" export --locked --no-dev --no-emit-project --no-header --no-annotate \
    -o "$RUNTIME_REQUIREMENTS" >/dev/null
grep -q -- '--hash=sha256:' "$RUNTIME_REQUIREMENTS" || fail "uv export produced no hashes"

# Internal wheel, built with a separately pinned, hashed Hatchling environment.
log "build xemfg-helper wheel with hatchling"
"$BOOTSTRAP_PY" -m venv --without-pip "$SCRATCH/buildenv"
"$UV" pip install --python "$SCRATCH/buildenv/bin/python" \
    --python-version "$TARGET_PYTHON" --python-platform "$TARGET_PLATFORM" \
    --require-hashes --only-binary :all: --no-deps --link-mode copy \
    -r "$SCRIPT_DIR/requirements-build.txt" >&2
mkdir -p "$SCRATCH/wheels"
"$SCRATCH/buildenv/bin/python" -m hatchling build -t wheel -d "$SCRATCH/wheels" >&2
WHEEL=$(find "$SCRATCH/wheels" -maxdepth 1 -type f -name '*.whl' -print -quit)
[ -n "$WHEEL" ] || fail "hatchling did not produce a wheel"
WHEEL_SHA=$(sha256sum "$WHEEL" | awk '{print $1}')
# The dist-info folder uses the normalized spelling (0.4.0b1); METADATA keeps the stated one.
WHEEL_VERSION=$("$SCRATCH/buildenv/bin/python" -I -B -c 'import sys; from packaging.version import Version; print(Version(sys.argv[1]))' "$VERSION")
"$BOOTSTRAP_PY" -I -B - "$WHEEL" "$WHEEL_VERSION" <<'PY'
import sys
import zipfile

wheel, version = sys.argv[1], sys.argv[2]
expected = f"xemfg_helper-{version}.dist-info/METADATA"
with zipfile.ZipFile(wheel) as zf:
    names = zf.namelist()
    if expected not in names:
        raise SystemExit(f"wheel metadata {expected} missing")
    forbidden = [n for n in names if "__pycache__" in n or n.endswith(".pyc") or
                 n.startswith(("tests/", ".venv/")) or n.endswith((".dll", ".7z"))]
    if forbidden:
        raise SystemExit("wheel contains build or game payload: " + ", ".join(forbidden[:5]))
    manifest = "xemfg/data/manifest.toml"
    if manifest not in names:
        raise SystemExit("wheel is missing package data " + manifest)
print(f"wheel {wheel} contains {len(names)} files", file=sys.stderr)
PY

PYTHON_VERSION=$("$BOOTSTRAP_PY" -I -B -c 'import platform; print(platform.python_version())')
MANIFEST_SHA=$(sha256sum "$REPO_ROOT/src/xemfg/data/manifest.toml" | awk '{print $1}')

stage_appdir() {
    local stage=$1
    local appdir="$stage/AppDir"
    local prefix="$appdir/usr/python"
    local site="$prefix/lib/python3.12/site-packages"
    local py="$prefix/bin/python3"

    log "stage $appdir"
    mkdir -p "$appdir/usr"
    extract_python "$prefix"
    py="$prefix/bin/python3"
    validate_links "$prefix"

    # Remove the interpreter's bootstrap/build tools; the payload is the app
    # runtime only. Omit the unused _dbm extension, which statically links
    # Berkeley DB and carries a separate source-availability condition.
    rm -rf \
        "$prefix/include" \
        "$prefix/lib/pkgconfig" \
        "$prefix/lib/tcl9.0" "$prefix/lib/tcl9" "$prefix/lib/tk9.0" \
        "$prefix/lib/libtcl9.0.so" "$prefix/lib/libtcl9tk9.0.so" \
        "$prefix/lib/itcl4.3.8" "$prefix/lib/thread3.0.6" \
        "$prefix/lib/python3.12/ensurepip" \
        "$prefix/lib/python3.12/idlelib" \
        "$prefix/lib/python3.12/tkinter" \
        "$prefix/lib/python3.12/test" \
        "$prefix/lib/python3.12/site-packages/pip" \
        "$prefix/lib/python3.12/site-packages/README.txt" \
        "$prefix/lib/python3.12/lib-dynload/_tkinter"*.so \
        "$prefix/lib/python3.12/lib-dynload/_dbm"*.so \
        "$prefix/bin/pip" "$prefix/bin/pip3" "$prefix/bin/pip3.12" \
        "$prefix/bin/2to3" "$prefix/bin/2to3-3.12" \
        "$prefix/bin/idle3" "$prefix/bin/idle3.12" \
        "$prefix/bin/pydoc3" "$prefix/bin/pydoc3.12" \
        "$prefix/bin/python3-config" "$prefix/bin/python3.12-config"
    rm -rf "$site"/pip-*.dist-info
    find "$prefix" -depth -type d -name __pycache__ -exec rm -rf {} +
    find "$prefix" -type f -name '*.pyc' -delete

    log "install locked runtime dependencies for $TARGET_PLATFORM"
    "$UV" pip install --python "$py" \
        --python-version "$TARGET_PYTHON" --python-platform "$TARGET_PLATFORM" \
        --require-hashes --only-binary :all: --no-deps --link-mode copy \
        -r "$RUNTIME_REQUIREMENTS" >&2

    log "install xemfg-helper wheel without re-resolving"
    "$UV" pip install --python "$py" --no-deps --no-index --link-mode copy \
        "$WHEEL" >&2
    rm -f "$site"/xemfg_helper-*.dist-info/direct_url.json

    # Console scripts created by the wheel or its dependencies contain absolute
    # shebangs to this staging interpreter. AppRun uses -m xemfg.cli, so only
    # the interpreter itself is needed in bin.
    find "$prefix/bin" -mindepth 1 -maxdepth 1 \
        ! -name python ! -name python3 ! -name python3.12 -exec rm -rf {} +

    # uv records the staging path in direct_url.json, a wall-clock timestamp in
    # uv_cache.json, and hashes of the removed console scripts in RECORD. Drop
    # those so the payload contains no build path or build-time value.
    find "$site" -mindepth 2 -maxdepth 2 -name uv_cache.json -delete
    "$py" -I -B - "$site" <<'PY'
import pathlib
import sys

site = pathlib.Path(sys.argv[1])
for record in sorted(site.glob("*.dist-info/RECORD")):
    kept = []
    with record.open("r", encoding="utf-8") as fh:
        for line in fh:
            path = line.split(",", 1)[0]
            if path.startswith("../../../bin/"):
                continue
            if path.endswith(("/direct_url.json", "/uv_cache.json")):
                continue
            kept.append(line)
    with record.open("w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(kept)
PY

    # The payload must be relocatable and must not contain host build paths.
    validate_links "$appdir"

    local installed_version
    installed_version=$("$py" -I -B -c 'import importlib.metadata as m; print(m.version("xemfg-helper"))')
    [ "$installed_version" = "$VERSION" ] || \
        fail "installed xemfg-helper version $installed_version does not match project $VERSION"
    "$py" -I -B - <<'PY'
import importlib.metadata as md
import importlib.util
import pathlib
import sys

for name in ("pip", "pytest", "hatchling", "setuptools"):
    if importlib.util.find_spec(name) is not None:
        raise SystemExit(f"build/test tool leaked into payload: {name}")
import certifi
import httpx
import pefile
import pydantic_core
import rapidfuzz.fuzz_cpp
import rich
import textual
import tomli_w
import typer
import xemfg
from xemfg.core import manifest

site = pathlib.Path(next(p for p in sys.path if p.endswith("site-packages"))).resolve()
for mod in (xemfg, certifi, httpx, pefile, pydantic_core, rapidfuzz, rich, textual, tomli_w, typer):
    p = pathlib.Path(mod.__file__).resolve()
    if site != p and site not in p.parents:
        raise SystemExit(f"module outside bundled site-packages: {mod.__name__} -> {p}")
print("runtime imports and site-packages are bundled", file=sys.stderr)
PY

    log "collect licenses and package data"
    mkdir -p "$appdir/usr/share/applications" \
             "$appdir/usr/share/icons/hicolor/scalable/apps" \
             "$appdir/usr/share/licenses/xemfg-helper" \
             "$appdir/usr/share/xemfg-helper"
    install -m 755 "$SCRIPT_DIR/AppRun" "$appdir/AppRun"
    install -m 644 "$SCRIPT_DIR/xemfg-helper.desktop" "$appdir/xemfg-helper.desktop"
    install -m 644 "$SCRIPT_DIR/xemfg-helper.desktop" \
        "$appdir/usr/share/applications/xemfg-helper.desktop"
    install -m 644 "$SCRIPT_DIR/xemfg-helper.svg" "$appdir/xemfg-helper.svg"
    install -m 644 "$SCRIPT_DIR/xemfg-helper.svg" "$appdir/.DirIcon"
    install -m 644 "$SCRIPT_DIR/xemfg-helper.svg" \
        "$appdir/usr/share/icons/hicolor/scalable/apps/xemfg-helper.svg"
    install -m 644 "$REPO_ROOT/LICENSE" "$appdir/LICENSE"
    install -m 644 "$REPO_ROOT/LICENSE" \
        "$appdir/usr/share/licenses/xemfg-helper/xemfg-helper-LICENSE.txt"
    install -m 644 "$prefix/lib/python3.12/LICENSE.txt" \
        "$appdir/usr/share/licenses/xemfg-helper/python-$PYTHON_VERSION-LICENSE.txt"
    install -m 644 "$SCRIPT_DIR/licenses/type2-runtime-LICENSE.txt" \
        "$appdir/usr/share/licenses/xemfg-helper/appimage-type2-runtime-LICENSE.txt"
    mkdir -p "$appdir/usr/share/licenses/xemfg-helper/appimage-type2-runtime-third-party"
    cp -a "$SCRIPT_DIR/licenses/type2-runtime-third-party/." \
        "$appdir/usr/share/licenses/xemfg-helper/appimage-type2-runtime-third-party/"
    mkdir -p "$appdir/usr/share/licenses/xemfg-helper/python-build-standalone"
    cp -a "$SCRIPT_DIR/licenses/python-build-standalone/." \
        "$appdir/usr/share/licenses/xemfg-helper/python-build-standalone/"

    "$py" -I -B - "$site" \
        "$appdir/usr/share/licenses/xemfg-helper" <<'PY'
import importlib.metadata as md
import pathlib
import shutil
import sys

site = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
rows = []
dists = sorted(md.distributions(path=[str(site)]),
               key=lambda d: ((d.metadata.get("Name") or "").lower(), d.version or ""))
for dist in dists:
    name = dist.metadata.get("Name") or "unknown"
    version = dist.version or "unknown"
    base = pathlib.Path(dist._path)
    files = [p for p in base.rglob("*") if p.is_file() and
             any(k in p.name.lower() for k in ("license", "copying", "notice"))]
    if not files:
        raise SystemExit(f"no license file in wheel metadata for {name} {version}")
    dest_root = out / "python-packages" / f"{name}-{version}"
    for p in files:
        dest = dest_root / p.relative_to(base)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
    expression = (dist.metadata.get("License-Expression") or dist.metadata.get("License") or "")
    expression = " ".join(expression.replace("\t", " ").split())
    rows.append((name, version, str(len(files)), expression or "see license files"))

with (out / "index.tsv").open("w", encoding="utf-8", newline="\n") as fh:
    fh.write("name\tversion\tlicense_files\tlicense_expression\n")
    for row in rows:
        fh.write("\t".join(row) + "\n")
with (out / "THIRD_PARTY_LICENSES.md").open("w", encoding="utf-8", newline="\n") as fh:
    fh.write("# Third-party licenses\n\n")
    fh.write("This AppImage bundles CPython from python-build-standalone, the AppImage\n")
    fh.write("type 2 runtime, and the Python distributions listed below. The full texts\n")
    fh.write("are in this directory; package metadata is from each wheel's dist-info.\n\n")
    fh.write("| package | version | license files | license |\n")
    fh.write("| --- | --- | --- | --- |\n")
    for name, version, count, expression in rows:
        fh.write(f"| {name} | {version} | {count} | {expression} |\n")
    fh.write("\nThe AppImage type 2 runtime also contains statically linked musl libc,\n")
    fh.write("libfuse, squashfuse, libzstd, zlib and mimalloc code; see appimage-type2-runtime-LICENSE.txt\n")
    fh.write("and appimage-type2-runtime-third-party/ for the upstream notices.\n")
    fh.write("libfuse is covered by LGPL 2.1. For source and relinking instructions, see\n")
    fh.write("`usr/share/xemfg-helper/runtime-source/README.md` in the extracted AppImage.\n")
    fh.write("python-build-standalone/ holds the dependency notices for the bundled CPython.\n")
print(f"license audit: {len(rows)} distributions", file=sys.stderr)
PY
    [ -s "$appdir/usr/share/licenses/xemfg-helper/index.tsv" ] || \
        fail "license index was not created"

    MANIFEST_SHA="$MANIFEST_SHA" WHEEL_SHA="$WHEEL_SHA" VERSION="$VERSION" \
    PYTHON_VERSION="$PYTHON_VERSION" "$py" -I -B - \
        "$appdir/usr/share/xemfg-helper/build-info.json" <<'PY'
import json
import os
import sys

info = {
    "name": "xemfg-helper",
    "version": os.environ["VERSION"],
    "python": os.environ["PYTHON_VERSION"],
    "python_build": "20261124",
    "wheel_sha256": os.environ["WHEEL_SHA"],
    "manifest_sha256": os.environ["MANIFEST_SHA"],
    "target_platform": "x86_64-manylinux_2_28",
    "source_date_epoch": 1704067200,
    "inputs": {
        "python_build_standalone_sha256": "7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff",
        "uv_sha256": "bf65ac1a0af10f92c522d91ac096c7c0a39657647b155577e7836c2cbbb4526c",
        "appimagetool_sha256": "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0",
        "type2_runtime_sha256": "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d",
    },
}
with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as fh:
    json.dump(info, fh, indent=2, sort_keys=True)
    fh.write("\n")
PY

    # No game mods, upstream DLLs, archives, or test/build leftovers.
    local foreign
    foreign=$(find "$appdir" \( -iname '*.dll' -o -iname '*.7z' -o -iname '*.tar.gz' \
            -o -iname 'optiscaler*' -o -iname 'mfgunlocker*' \) -print -quit)
    [ -z "$foreign" ] || fail "payload contains game-mod or archive file: $foreign"

    # Add the verified source archives after checking the application payload.
    cp -a "$SCRIPT_DIR/runtime-source" "$appdir/usr/share/xemfg-helper/"
    validate_shebangs "$appdir"
    if [ -n "$(find "$appdir" \( -name '*.pyc' -o -name '__pycache__' \) -print -quit)" ]; then
        fail "payload contains bytecode"
    fi
    if grep -rIl -- "$SCRATCH" "$appdir" >/dev/null 2>&1; then
        fail "payload contains the build scratch path $SCRATCH"
    fi

    # Fixed timestamps and ownership-friendly modes for reproducible squashfs.
    find "$appdir" -type d -exec chmod 755 {} +
    find "$appdir" -type f -exec chmod u+rwX,go+rX {} +
    find "$appdir" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

    printf '%s\n' "$appdir"
}

build_appimage() {
    local appdir=$1 out=$2
    mkdir -p "$(dirname "$out")"
    log "pack $(basename "$out")"
    ( cd "$(dirname "$appdir")" && \
      ARCH=x86_64 SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" TZ=UTC LC_ALL=C LANG=C \
      "$APPIMAGETOOL" --no-appstream --runtime-file "$RUNTIME_FILE" --comp zstd \
        --mksquashfs-opt -no-xattrs --mksquashfs-opt -no-exports \
        "$appdir" "$out" >&2 )
    [ -f "$out" ] || fail "appimagetool did not create $out"
    chmod 755 "$out"
}

APP_A=$(stage_appdir "$SCRATCH/stage-a")
APP_B=$(stage_appdir "$SCRATCH/stage-b")

NAME="xemfg-helper-${VERSION}-x86_64.AppImage"
OUT_A="$SCRATCH/out-a/$NAME"
OUT_B="$SCRATCH/out-b/$NAME"
build_appimage "$APP_A" "$OUT_A"
build_appimage "$APP_B" "$OUT_B"

HASH_A=$(sha256sum "$OUT_A" | awk '{print $1}')
HASH_B=$(sha256sum "$OUT_B" | awk '{print $1}')
if [ "$HASH_A" != "$HASH_B" ]; then
    printf 'first  %s\nsecond %s\n' "$HASH_A" "$HASH_B" >&2
    fail "AppImage hashes differ between two fresh staging paths"
fi
log "two fresh staging paths produced the same AppImage: $HASH_A"

mkdir -p -- "$DIST"
RELEASE_TMP=$(mktemp -d "$DIST/.release.tmp.XXXXXX")
chmod 755 "$RELEASE_TMP"
install -m 755 "$OUT_A" "$RELEASE_TMP/$NAME"
( cd "$RELEASE_TMP" && sha256sum "$NAME" > SHA256SUMS )
[ "$(wc -l < "$RELEASE_TMP/SHA256SUMS")" -eq 1 ] || fail "SHA256SUMS must contain one entry"
[ "$(awk '{print $2}' "$RELEASE_TMP/SHA256SUMS")" = "$NAME" ] || \
    fail "SHA256SUMS entry does not use the AppImage basename"

[ "$(find "$RELEASE_TMP" -mindepth 1 -maxdepth 1 | wc -l)" -eq 2 ] || \
    fail "release directory must contain exactly the AppImage and SHA256SUMS"

# Use a same-filesystem rename and refuse to clobber a concurrently created output.
mv -T -n -- "$RELEASE_TMP" "$RELEASE"
[ ! -d "$RELEASE_TMP" ] || fail "release output already exists: $RELEASE"
RELEASE_TMP=

FINAL="$REPO_ROOT/dist/release/$NAME"
[ -x "$FINAL" ] || fail "final AppImage is missing or not executable"
[ "$(sha256sum "$FINAL" | awk '{print $1}')" = "$HASH_A" ] || fail "final checksum mismatch"

printf '\nversion: %s\n' "$VERSION"
printf 'appimage: %s\n' "$FINAL"
printf 'sha256: %s\n' "$HASH_A"
printf 'second staging sha256: %s\n' "$HASH_B"
printf 'byte-identical across two fresh staging paths: yes (same tool/runtime inputs, SOURCE_DATE_EPOCH=%s)\n' "$SOURCE_DATE_EPOCH"
printf 'checksum file: %s\n' "$REPO_ROOT/dist/release/SHA256SUMS"
