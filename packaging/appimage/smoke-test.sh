#!/usr/bin/env bash
# Smoke-test one built xemfg-helper x86_64 AppImage.
#
# Usage: bash packaging/appimage/smoke-test.sh /absolute/path/to/xemfg-helper-<version>-x86_64.AppImage
#
# The checksum and architecture are verified before the AppImage is executed or
# extracted. All application state is confined to a disposable HOME/XDG tree.
# No host Python is required: the bundled interpreter drives the metadata and
# PTY checks after extraction.
set -Eeuo pipefail
umask 022

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
pass() { printf 'ok: %s\n' "$*"; }

if [ "$#" -ne 1 ]; then
    printf 'usage: %s /absolute/path/to/xemfg-helper-<version>-x86_64.AppImage\n' "$0" >&2
    exit 2
fi

APPIMAGE_ARG=$1
case $APPIMAGE_ARG in
    /*) ;;
    *) fail "the AppImage path must be absolute: $APPIMAGE_ARG" ;;
esac
[ -f "$APPIMAGE_ARG" ] || fail "AppImage not found: $APPIMAGE_ARG"
APPIMAGE_DIR=$(CDPATH= cd -- "$(dirname -- "$APPIMAGE_ARG")" && pwd -P)
BASE=${APPIMAGE_ARG##*/}
APPIMAGE="$APPIMAGE_DIR/$BASE"

# Name, architecture and the single adjacent checksum are checked before any
# execution or extraction of the AppImage payload.
case $BASE in
    xemfg-helper-*-x86_64.AppImage) ;;
    *) fail "unexpected AppImage name: $BASE" ;;
esac
VERSION=${BASE#xemfg-helper-}
VERSION=${VERSION%-x86_64.AppImage}
case $VERSION in
    ''|*[!0-9A-Za-z.+_-]*) fail "unexpected version in AppImage name: $VERSION" ;;
esac

MACHINE=$(od -An -tu2 -j18 -N2 "$APPIMAGE" | tr -d ' \n')
[ "$MACHINE" = "62" ] || fail "AppImage is not an x86_64 ELF (e_machine=$MACHINE)"

CHECKSUM="$APPIMAGE_DIR/SHA256SUMS"
[ -f "$CHECKSUM" ] || fail "missing adjacent checksum file: $CHECKSUM"
[ "$(wc -l < "$CHECKSUM")" -eq 1 ] || fail "SHA256SUMS must contain exactly one entry"
read -r EXPECTED ENTRY EXTRA < "$CHECKSUM" || fail "could not read SHA256SUMS"
[ -z "${EXTRA:-}" ] || fail "SHA256SUMS has more than two fields"
case $ENTRY in
    "$BASE"|"*$BASE") ;;
    *) fail "SHA256SUMS names '$ENTRY', expected '$BASE'" ;;
esac
ACTUAL=$(sha256sum "$APPIMAGE" | cut -d' ' -f1)
[ "$ACTUAL" = "$EXPECTED" ] || fail "checksum mismatch: expected $EXPECTED, got $ACTUAL"

printf 'appimage: %s\n' "$APPIMAGE"
printf 'version:  %s\n' "$VERSION"
printf 'sha256:   %s\n' "$ACTUAL"
printf 'host:     %s %s\n' "$(uname -s)" "$(uname -m)"
printf 'glibc:    %s\n' "$(getconf GNU_LIBC_VERSION 2>/dev/null || printf 'unknown')"

SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/xemfg-smoke.XXXXXX")
export HOME="$SCRATCH/home"
export XDG_CONFIG_HOME="$SCRATCH/xdg/config"
export XDG_DATA_HOME="$SCRATCH/xdg/data"
export XDG_CACHE_HOME="$SCRATCH/xdg/cache"
export XDG_STATE_HOME="$SCRATCH/xdg/state"
export XDG_RUNTIME_DIR="$SCRATCH/xdg/runtime"
export TMPDIR="$SCRATCH/tmp"
EMPTYBIN="$SCRATCH/emptybin"
ELSEWHERE="$SCRATCH/elsewhere"
TRANSCRIPT="$SCRATCH/tui-transcript.log"
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" \
         "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" "$EMPTYBIN" "$ELSEWHERE"

cleanup() {
    local status=$? dest
    trap - EXIT INT TERM
    if [ "$status" -ne 0 ] && [ -s "$TRANSCRIPT" ]; then
        dest="${XEMFG_SMOKE_FAILURE_DIR:-$PWD}/xemfg-helper-tui-failure.log"
        if ! cp "$TRANSCRIPT" "$dest" 2>/dev/null; then
            dest="/tmp/xemfg-helper-tui-failure.log"
            cp "$TRANSCRIPT" "$dest" 2>/dev/null || true
        fi
        printf 'TUI transcript preserved for failure: %s\n' "$dest" >&2
        printf '%s\n' '--- TUI transcript (tail) ---' >&2
        tail -n 80 "$TRANSCRIPT" >&2 || true
        printf '%s\n' '--- end TUI transcript ---' >&2
    fi
    if [ "${XEMFG_SMOKE_KEEP_SCRATCH:-0}" = "1" ]; then
        printf 'smoke scratch kept: %s\n' "$SCRATCH" >&2
    else
        rm -rf -- "$SCRATCH"
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM

snapshot_state() {
    find "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" \
         "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" -type f -print 2>/dev/null | sort
}

# env -i removes host Python settings and credentials. PATH points at an empty
# directory so a host python/python3 cannot be found by AppRun or the app.
run_runtime() {
    env -i \
        HOME="$HOME" \
        XDG_CONFIG_HOME="$XDG_CONFIG_HOME" \
        XDG_DATA_HOME="$XDG_DATA_HOME" \
        XDG_CACHE_HOME="$XDG_CACHE_HOME" \
        XDG_STATE_HOME="$XDG_STATE_HOME" \
        XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \
        TMPDIR="$TMPDIR" \
        PATH="$EMPTYBIN" \
        LC_ALL=C.UTF-8 LANG=C.UTF-8 \
        PYTHONHOME=/nonexistent/hostile \
        PYTHONPATH=/nonexistent/hostile \
        PYTHONUSERBASE=/nonexistent/hostile \
        PYTHONSTARTUP=/nonexistent/hostile \
        PYTHONNOUSERSITE=0 \
        VIRTUAL_ENV=/nonexistent/hostile \
        LD_LIBRARY_PATH=/nonexistent/hostile \
        LD_PRELOAD= \
        "$APPIMAGE" "$@"
}

run_isolated() {
    ( cd "$ELSEWHERE" && run_runtime --appimage-extract-and-run "$@" )
}

step "CLI through extract-and-run (isolated HOME/XDG, no host Python)"
BEFORE=$(snapshot_state)
HELP_OUT=$(run_isolated --help 2>&1) || { printf '%s\n' "$HELP_OUT" >&2; fail "--help failed"; }
grep -q 'Usage:' <<<"$HELP_OUT" || fail "--help did not print usage"
grep -q 'manifest' <<<"$HELP_OUT" || fail "--help does not list the manifest command"
pass "--help"

MANIFEST_OUT=$(run_isolated manifest show 2>&1) || {
    printf '%s\n' "$MANIFEST_OUT" >&2
    fail "manifest show failed"
}
grep -q 'pairings (combinations upstream documents' <<<"$MANIFEST_OUT" || fail "manifest pairings missing"
grep -q '^components:' <<<"$MANIFEST_OUT" || fail "manifest components missing"
grep -q '  nightly ' <<<"$MANIFEST_OUT" || fail "manifest nightly component missing"
pass "manifest show (pairings and components)"

ROOTS_OUT=$(run_isolated config list-roots 2>&1) || {
    printf '%s\n' "$ROOTS_OUT" >&2
    fail "config list-roots failed"
}
grep -q 'No custom directories registered.' <<<"$ROOTS_OUT" || fail "config list-roots was not empty"
AFTER=$(snapshot_state)
[ "$BEFORE" = "$AFTER" ] || fail "read-only CLI commands wrote into HOME/XDG:
$BEFORE
---
$AFTER"
pass "config list-roots (empty) and read-only commands left HOME/XDG untouched"
if run_isolated manifest show --definitely-not-a-real-option >/dev/null 2>&1; then
    fail "invalid CLI option returned success instead of a non-zero exit status"
fi
pass "CLI exit status is preserved through AppRun"

step "explicit extraction"
EXTRACT_DIR="$SCRATCH/extract"
mkdir -p "$EXTRACT_DIR"
( cd "$EXTRACT_DIR" && run_runtime --appimage-extract >/dev/null ) || fail "--appimage-extract failed"
APPDIR="$EXTRACT_DIR/squashfs-root"
[ -d "$APPDIR" ] || fail "extraction did not create squashfs-root"
[ -x "$APPDIR/AppRun" ] || fail "AppRun is missing or not executable"
[ -f "$APPDIR/usr/share/applications/xemfg-helper.desktop" ] || fail "desktop entry missing"
[ -f "$APPDIR/usr/share/icons/hicolor/scalable/apps/xemfg-helper.svg" ] || fail "icon missing"
[ -f "$APPDIR/.DirIcon" ] || fail ".DirIcon missing"
[ -f "$APPDIR/LICENSE" ] || fail "root LICENSE missing"
head -n1 "$APPDIR/AppRun" | grep -q '^#!' || fail "AppRun is not a script"
if grep -q "$SCRATCH" "$APPDIR/AppRun"; then fail "AppRun contains a build path"; fi
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?LD_LIBRARY_PATH=' "$APPDIR/AppRun"; then
    fail "AppRun sets LD_LIBRARY_PATH"
fi
grep -q -- '-I -B -m xemfg.cli "\$@"' "$APPDIR/AppRun" || \
    fail "AppRun does not run the bundled interpreter in isolated mode with argument boundaries"
grep -q '^Terminal=true$' "$APPDIR/usr/share/applications/xemfg-helper.desktop" || \
    fail "desktop entry is not Terminal=true"
grep -q '^Icon=xemfg-helper$' "$APPDIR/usr/share/applications/xemfg-helper.desktop" || \
    fail "desktop entry icon is wrong"
grep -q '^Exec=xemfg-helper$' "$APPDIR/usr/share/applications/xemfg-helper.desktop" || \
    fail "desktop entry Exec is wrong"
if [ "$(sha256sum "$APPDIR/xemfg-helper.desktop" | cut -d' ' -f1)" != \
     "$(sha256sum "$APPDIR/usr/share/applications/xemfg-helper.desktop" | cut -d' ' -f1)" ]; then
    fail "root and applications desktop entries differ"
fi
pass "AppRun, desktop entry, icon and license"

step "AppImage runtime source and relinking materials"
bash "$SCRIPT_DIR/verify-runtime-source.sh" "$APPDIR/usr/share/xemfg-helper/runtime-source" \
    || fail "runtime source inventory or checksum mismatch"
pass "the extracted source bundle matches the release checkout"

PY="$APPDIR/usr/python/bin/python3"
[ -x "$PY" ] || fail "bundled Python is missing"

step "bundled interpreter, package data, native dependencies and licenses"
SMOKE_APPDIR="$APPDIR" SMOKE_VERSION="$VERSION" "$PY" -I -B - <<'PY'
import hashlib
import importlib.metadata as md
import importlib.util
import json
import os
import pathlib
import struct
import sys
import tomllib

appdir = pathlib.Path(os.environ["SMOKE_APPDIR"]).resolve()
expected_version = os.environ["SMOKE_VERSION"]
problems = []

def check(condition, message):
    if not condition:
        problems.append(message)

check(sys.version_info[:2] >= (3, 11), f"Python is too old: {sys.version}")
prefix = pathlib.Path(sys.prefix).resolve()
check(prefix == (appdir / "usr/python").resolve(), f"unexpected Python prefix: {prefix}")
executable = pathlib.Path(sys.executable).resolve()
check(appdir == executable or appdir in executable.parents, f"interpreter outside AppDir: {executable}")
with open(executable, "rb") as fh:
    elf = fh.read(20)
check(elf[:4] == b"\x7fELF", "bundled interpreter is not ELF")
check(struct.unpack_from("<H", elf, 18)[0] == 62 if len(elf) >= 20 else False,
      "bundled interpreter is not x86_64")

for entry in sys.path:
    if not entry:
        continue
    p = pathlib.Path(entry).resolve()
    check(appdir == p or appdir in p.parents, f"sys.path entry outside AppDir: {p}")

check(md.version("xemfg-helper") == expected_version,
      f"installed version {md.version('xemfg-helper')} != {expected_version}")
for tool in ("pip", "pytest", "hatchling", "setuptools"):
    if importlib.util.find_spec(tool) is not None:
        problems.append(f"build/test tool present: {tool}")

import certifi
import httpx
import pefile
import pydantic_core
import rapidfuzz
import rapidfuzz.fuzz
import rapidfuzz.fuzz_cpp
import rich
import textual
import tomli_w
import typer
import xemfg

check(rapidfuzz.fuzz.ratio.__module__.startswith("rapidfuzz.fuzz_cpp"),
      f"rapidfuzz is not using its native extension: {rapidfuzz.fuzz.ratio.__module__}")
native = pathlib.Path(rapidfuzz.fuzz_cpp.__file__).resolve()
check(native.suffix == ".so", f"rapidfuzz native module is not a shared object: {native}")
check(appdir == native or appdir in native.parents, f"rapidfuzz native module outside AppDir: {native}")
check(rapidfuzz.fuzz.ratio("library", "library") == 100.0, "rapidfuzz native ratio failed")

ca_bundle = pathlib.Path(certifi.where()).resolve()
check(ca_bundle.is_file() and ca_bundle.stat().st_size > 0, f"certifi CA bundle missing: {ca_bundle}")
check(appdir in ca_bundle.parents, f"certifi CA bundle outside AppDir: {ca_bundle}")

site = pathlib.Path(next(p for p in sys.path if p.endswith("site-packages"))).resolve()
manifest_path = site / "xemfg/data/manifest.toml"
check(manifest_path.is_file(), f"bundled manifest missing: {manifest_path}")
if manifest_path.is_file():
    raw = manifest_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    data = tomllib.loads(raw.decode("utf-8"))
    check(data.get("schema", 0) >= 1, "manifest schema is missing")
    check(data.get("current") in data.get("pairings", {}), "manifest current pairing is missing")
    check(all(k in data.get("components", {}) for k in ("nightly", "optiscaler", "mfgu")),
          "manifest components are incomplete")
    info_path = appdir / "usr/share/xemfg-helper/build-info.json"
    check(info_path.is_file(), "build-info.json is missing")
    if info_path.is_file():
        info = json.loads(info_path.read_text())
        check(info.get("version") == expected_version, "build-info version mismatch")
        check(info.get("manifest_sha256") == digest, "manifest SHA-256 does not match build-info")
    print(f"manifest sha256 {digest}")

license_root = appdir / "usr/share/licenses/xemfg-helper"
index_path = license_root / "index.tsv"
check(index_path.is_file(), "license index is missing")
index = {}
if index_path.is_file():
    for line in index_path.read_text(encoding="utf-8").splitlines()[1:]:
        if not line:
            continue
        name, version, count, *rest = line.split("\t")
        index[(name.lower(), version)] = int(count)
for dist in md.distributions():
    name = dist.metadata.get("Name") or ""
    version = dist.version or ""
    count = index.get((name.lower(), version))
    check(count is not None and count > 0, f"no license recorded for {name} {version}")
    package_dir = license_root / "python-packages" / f"{name}-{version}"
    check(package_dir.is_dir(), f"license directory missing for {name} {version}")
    if package_dir.is_dir():
        check(any(p.is_file() and p.stat().st_size > 0 for p in package_dir.rglob("*")),
              f"license files are empty for {name} {version}")
for required in (
    "xemfg-helper-LICENSE.txt",
    f"python-{sys.version.split()[0]}-LICENSE.txt",
    "appimage-type2-runtime-LICENSE.txt",
):
    p = license_root / required
    check(p.is_file() and p.stat().st_size > 0, f"required license missing: {required}")
runtime_notices = license_root / "appimage-type2-runtime-third-party"
for required in (
    "libfuse-LICENSE.txt",
    "libfuse-LGPL2.txt",
    "mimalloc-LICENSE.txt",
    "musl-COPYRIGHT.txt",
    "squashfuse-LICENSE.txt",
    "zlib-LICENSE.txt",
    "zstd-LICENSE.txt",
):
    p = runtime_notices / required
    check(p.is_file() and p.stat().st_size > 0, f"AppImage runtime notice missing: {required}")

python_notices = license_root / "python-build-standalone"
for required in (
    "LICENSE.bzip2.txt",
    "LICENSE.cpython.txt",
    "LICENSE.expat.txt",
    "LICENSE.libedit.txt",
    "LICENSE.libffi.txt",
    "LICENSE.liblzma.txt",
    "LICENSE.libuuid.txt",
    "LICENSE.mpdecimal.txt",
    "LICENSE.ncurses.txt",
    "LICENSE.openssl-3.txt",
    "LICENSE.sqlite.txt",
    "LICENSE.zlib.txt",
):
    p = python_notices / required
    check(p.is_file() and p.stat().st_size > 0, f"CPython notice missing: {required}")
check(importlib.util.find_spec("_dbm") is None, "Berkeley DB extension leaked into the payload")

# Relative links only, and every link must resolve inside the AppDir.
for path in appdir.rglob("*"):
    if path.is_symlink():
        target = os.readlink(path)
        check(not os.path.isabs(target), f"absolute symlink in payload: {path} -> {target}")
        resolved = path.resolve()
        check(appdir == resolved or appdir in resolved.parents,
              f"symlink escapes AppDir: {path} -> {target}")

if problems:
    for problem in problems:
        print("FAIL:", problem, file=sys.stderr)
    raise SystemExit(1)
print(f"python {sys.version.split()[0]} prefix {prefix}")
print(f"rapidfuzz native {native.name}")
print(f"licenses {len(index)} distributions")
PY
pass "bundled Python, manifest bytes/parsing, native deps, certifi and required notices"

step "no-argument TUI in a real PTY (fixed 100x30, isolated environment)"
"$PY" -I -B - "$APPIMAGE" "$TRANSCRIPT" "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" \
    "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" "$EMPTYBIN" \
    "$ELSEWHERE" <<'PY'
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

(appimage, transcript_path, home, config_home, data_home, cache_home,
 state_home, runtime_dir, temp_dir, empty_bin, elsewhere) = sys.argv[1:]

env = {
    "HOME": home,
    "XDG_CONFIG_HOME": config_home,
    "XDG_DATA_HOME": data_home,
    "XDG_CACHE_HOME": cache_home,
    "XDG_STATE_HOME": state_home,
    "XDG_RUNTIME_DIR": runtime_dir,
    "TMPDIR": temp_dir,
    "PATH": empty_bin,
    "TERM": "xterm-256color",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "NO_PROXY": "",
    "PYTHONHOME": "/nonexistent/hostile",
    "PYTHONPATH": "/nonexistent/hostile",
    "PYTHONUSERBASE": "/nonexistent/hostile",
    "PYTHONSTARTUP": "/nonexistent/hostile",
    "PYTHONNOUSERSITE": "0",
    "VIRTUAL_ENV": "/nonexistent/hostile",
    "LD_LIBRARY_PATH": "/nonexistent/hostile",
    "LD_PRELOAD": "",
}
winsize = struct.pack("HHHH", 30, 100, 0, 0)
transcript = open(transcript_path, "wb", buffering=0)
pid, master = pty.fork()
if pid == 0:
    os.chdir(elsewhere)
    fcntl.ioctl(0, termios.TIOCSWINSZ, winsize)
    os.execve(appimage, [appimage, "--appimage-extract-and-run"], env)

fcntl.ioctl(master, termios.TIOCSWINSZ, winsize)
buffer = b""
marker = False
sent = False
returncode = None
start = time.time()
marker_deadline = start + 30
exit_deadline = None
try:
    while True:
        now = time.time()
        if not sent and now > marker_deadline:
            print("TUI did not render the Library/Games marker within 30s", file=sys.stderr)
            break
        if sent and now > exit_deadline:
            print("TUI did not exit within 120s after q", file=sys.stderr)
            break
        readable, _, _ = select.select([master], [], [], 0.2)
        if readable:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                chunk = b""
            if chunk:
                buffer += chunk
                transcript.write(chunk)
                if not marker and b"Library" in buffer and b"Games" in buffer:
                    marker = True
                    sent = True
                    exit_deadline = time.time() + 120
                    os.write(master, b"q")
            else:
                # The slave closed. Reap it without letting a wedged child block
                # the harness longer than the same scoped timeout.
                eof_deadline = time.time() + 10
                while time.time() < eof_deadline:
                    waited, status = os.waitpid(pid, os.WNOHANG)
                    if waited:
                        returncode = os.waitstatus_to_exitcode(status)
                        break
                    time.sleep(0.05)
                break
        waited, status = os.waitpid(pid, os.WNOHANG)
        if waited:
            returncode = os.waitstatus_to_exitcode(status)
            break
finally:
    if returncode is None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
    transcript.close()
    try:
        os.close(master)
    except OSError:
        pass

if not marker:
    print("last TUI output:", file=sys.stderr)
    print(buffer.decode("utf-8", "replace")[-2000:], file=sys.stderr)
    raise SystemExit(1)
if returncode != 0:
    print(f"TUI exited with status {returncode}", file=sys.stderr)
    print(buffer.decode("utf-8", "replace")[-2000:], file=sys.stderr)
    raise SystemExit(1)
print("TUI rendered Library/Games, accepted q, and exited 0")
PY
pass "no-argument TUI startup and clean q exit"

step "normal FUSE launch (when available)"
FUSE_REASON=""
if [ ! -e /dev/fuse ]; then
    FUSE_REASON="/dev/fuse is absent"
elif [ ! -r /dev/fuse ] || [ ! -w /dev/fuse ]; then
    FUSE_REASON="/dev/fuse is not readable and writable"
else
    FUSERMOUNT=$(command -v fusermount3 2>/dev/null || command -v fusermount 2>/dev/null || true)
    if [ -z "$FUSERMOUNT" ]; then
        FUSE_REASON="fusermount3/fusermount is not installed"
    fi
fi
if [ -n "$FUSE_REASON" ]; then
    printf 'SKIP: normal FUSE launch: %s (extract-and-run was tested)\n' "$FUSE_REASON"
else
    if FUSE_OUT=$(env -i \
        HOME="$HOME" XDG_CONFIG_HOME="$XDG_CONFIG_HOME" XDG_DATA_HOME="$XDG_DATA_HOME" \
        XDG_CACHE_HOME="$XDG_CACHE_HOME" XDG_STATE_HOME="$XDG_STATE_HOME" \
        XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" TMPDIR="$TMPDIR" PATH="$PATH" \
        LC_ALL=C.UTF-8 LANG=C.UTF-8 LD_LIBRARY_PATH=/nonexistent/hostile LD_PRELOAD= \
        "$APPIMAGE" --help 2>&1); then
        grep -q 'Usage:' <<<"$FUSE_OUT" || fail "normal FUSE launch did not print usage"
        pass "normal FUSE mount and --help"
    else
        case $FUSE_OUT in
            *"fuse: device not found"*|*"failed to open /dev/fuse"*|\
            *"fusermount"*"Permission denied"*|*"fusermount"*"Operation not permitted"*)
                printf 'SKIP: normal FUSE launch: the mount is unavailable in this environment:\n%s\n' "$FUSE_OUT"
                ;;
            *)
                printf '%s\n' "$FUSE_OUT" >&2
                fail "normal FUSE launch failed even though /dev/fuse and fusermount are available"
                ;;
        esac
    fi
fi

step "archive extraction support"
if command -v bsdtar >/dev/null 2>&1; then
    printf 'host extractor available: %s (used for game archives)\n' "$(command -v bsdtar)"
elif command -v 7z >/dev/null 2>&1; then
    printf 'host extractor available: %s (used for game archives)\n' "$(command -v 7z)"
else
    printf 'note: this AppImage does not bundle a game-archive extractor; host bsdtar or 7z is required.\n'
fi

step "summary"
printf 'PASS %s sha256=%s\n' "$BASE" "$ACTUAL"
