#!/usr/bin/env bash
# Reproducible Linux regression checks for a CachyOS/Arch checkout.
#
# This is release-validation tooling, not an installer. It never installs a
# package, enables a service, launches Flatpak, writes inside the checkout, or
# changes the user's real profile. Commands run with a disposable HOME/XDG tree
# and the project source on PYTHONPATH.
#
# Qt must come from the official CachyOS/Arch repositories (pacman-owned under
# /usr), not pip, a Flatpak runtime or a private wheel. Headless checks use the
# offscreen Qt platform. Native KDE Wayland checks run only on a real session;
# WSLg is reported separately and never treated as native GPU evidence.
#
# Usage:
#   bash packaging/linux/validation/run-cachyos-regression.sh
#   bash packaging/linux/validation/run-cachyos-regression.sh --mode native --scan
#   bash packaging/linux/validation/run-cachyos-regression.sh --mode wsl
#   bash packaging/linux/validation/run-cachyos-regression.sh --mode native --interactive
#   bash packaging/linux/validation/run-cachyos-regression.sh --skip-qt
set -Eeuo pipefail
umask 022

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../../.." && pwd -P)
MODE=auto
KEEP=0
INTERACTIVE=0
INTERACTIVE_WSLG=0
SCAN=0
SKIP_QT=0
ALLOW_OTHER_DISTRO=0
PYTHON=${PYTHON:-python3}

usage() {
    sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --mode)
            [ "$#" -ge 2 ] || { echo "error: --mode needs auto, wsl or native" >&2; exit 2; }
            MODE=$2
            shift 2
            ;;
        --repo-root)
            [ "$#" -ge 2 ] || { echo "error: --repo-root needs a path" >&2; exit 2; }
            REPO_ROOT=$(CDPATH= cd -- "$2" && pwd -P)
            shift 2
            ;;
        --python)
            [ "$#" -ge 2 ] || { echo "error: --python needs a path" >&2; exit 2; }
            PYTHON=$2
            shift 2
            ;;
        --keep) KEEP=1; shift ;;
        --interactive) INTERACTIVE=1; shift ;;
        --interactive-wslg) INTERACTIVE_WSLG=1; shift ;;
        --scan) SCAN=1; shift ;;
        --skip-qt) SKIP_QT=1; shift ;;
        --allow-other-distro) ALLOW_OTHER_DISTRO=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

case "$MODE" in auto|wsl|native) ;; *) echo "error: --mode must be auto, wsl or native" >&2; exit 2 ;; esac
[ -f "$REPO_ROOT/src/xemfg/__init__.py" ] || { echo "error: not a XeMFG checkout: $REPO_ROOT" >&2; exit 2; }

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
pass() { printf 'ok: %s\n' "$*"; }
warn() { printf 'warn: %s\n' "$*" >&2; }

# ---------------------------------------------------------------- hard preconditions
if [ -e /.flatpak-info ] || [ -n "${FLATPAK_ID:-}" ]; then
    fail "refusing to validate inside a Flatpak sandbox; run this on CachyOS from a normal terminal"
fi
case "$(command -v xemfg 2>/dev/null || true)" in
    /var/lib/flatpak/*|/app/*) fail "the xemfg command resolves inside a Flatpak runtime; use the source checkout" ;;
esac

if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    DISTRO_ID=${ID:-unknown}
    DISTRO_LIKE=${ID_LIKE:-}
else
    DISTRO_ID=unknown
    DISTRO_LIKE=
fi
case "$DISTRO_ID $DISTRO_LIKE" in
    *cachyos*|*arch*) ;;
    *)
        if [ "$ALLOW_OTHER_DISTRO" -ne 1 ]; then
            fail "this script targets CachyOS/Arch (found $DISTRO_ID); pass --allow-other-distro only for a documented exception"
        fi
        warn "non-CachyOS distribution: $DISTRO_ID"
        ;;
esac

WSL=0
if [ -n "${WSL_DISTRO_NAME:-}" ] || grep -qi 'microsoft' /proc/version 2>/dev/null; then
    WSL=1
fi
if [ "$MODE" = auto ]; then
    if [ "$WSL" -eq 1 ]; then MODE=wsl; else MODE=native; fi
fi
if [ "$MODE" = native ] && [ "$WSL" -eq 1 ]; then
    fail "native KDE Wayland validation cannot run from WSL; use --mode wsl for WSLg/headless checks"
fi
if [ "$MODE" = wsl ] && [ "$WSL" -eq 0 ]; then
    fail "--mode wsl requested but this is not WSL"
fi

[ -x "$PYTHON" ] || [ -x "$(command -v "$PYTHON" 2>/dev/null || true)" ] || fail "Python not executable: $PYTHON"
PYTHON=$(command -v "$PYTHON")
PY_VERSION=$("$PYTHON" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')
case "$("$PYTHON" -c 'import sys; print(1 if sys.version_info >= (3,11) else 0)')" in
    1) ;;
    *) fail "Python 3.11+ required, found $PY_VERSION" ;;
esac

# Classify the session before running anything graphical.
if [ "$WSL" -eq 1 ]; then
    if [ -d /mnt/wslg ]; then
        SESSION=wslg
    elif [ -n "${DISPLAY:-}" ]; then
        SESSION=wsl-x11
    else
        SESSION=wsl-headless
    fi
else
    if [ "${XDG_SESSION_TYPE:-}" = wayland ] && [ -n "${WAYLAND_DISPLAY:-}" ]; then
        case "${XDG_CURRENT_DESKTOP:-}" in
            *KDE*|*Plasma*) SESSION=native-kde-wayland ;;
            *) SESSION=native-wayland-other ;;
        esac
    elif [ -n "${DISPLAY:-}" ]; then
        SESSION=native-x11
    else
        SESSION=native-headless
    fi
fi

printf 'repo:    %s\n' "$REPO_ROOT"
printf 'python:  %s (%s)\n' "$PYTHON" "$PY_VERSION"
printf 'mode:    %s\n' "$MODE"
printf 'session: %s\n' "$SESSION"
printf 'distro:  %s %s\n' "$DISTRO_ID" "${VERSION_ID:-}"

# ---------------------------------------------------------------- Qt provenance
QT_AVAILABLE=0
QT_FILE=
QT_WHY=
if QT_FILE=$("$PYTHON" -c 'import PySide6; print(PySide6.__file__)' 2>/dev/null); then
    case "$QT_FILE" in
        /usr/*) QT_AVAILABLE=1 ;;
        *) QT_WHY="PySide6 resolves outside /usr: $QT_FILE" ;;
    esac
else
    QT_WHY='PySide6 is not importable'
fi

if command -v pacman >/dev/null 2>&1; then
    QT_REPO=0
    for pkg in pyside6 python-pyside6; do
        if pacman -Q "$pkg" >/dev/null 2>&1; then
            printf 'repo Qt: %s\n' "$(pacman -Q "$pkg")"
            QT_REPO=1
        fi
    done
    if [ "$QT_AVAILABLE" -eq 1 ] && [ "$QT_REPO" -eq 1 ]; then
        if pacman -Qo "$QT_FILE" >/dev/null 2>&1; then
            printf 'repo owner: %s\n' "$(pacman -Qo "$QT_FILE")"
        else
            warn "PySide6 is under /usr but pacman does not own $QT_FILE"
        fi
    fi
    if [ "$QT_AVAILABLE" -eq 1 ] && [ "$QT_REPO" -ne 1 ]; then
        fail "PySide6 is importable but not from the official pyside6/python-pyside6 repository package; remove the pip/private copy or use --skip-qt"
    fi
else
    warn 'pacman is unavailable; official-repository provenance cannot be recorded'
fi

if [ "$QT_AVAILABLE" -eq 0 ] && [ "$SKIP_QT" -eq 0 ]; then
    fail "$QT_WHY. Install the official repo package (for example: sudo pacman -S --needed pyside6 python-pytest python-pytest-qt) or rerun with --skip-qt."
fi
if [ "$QT_AVAILABLE" -eq 0 ]; then
    warn "$QT_WHY; Qt checks are skipped by --skip-qt"
fi
if [ "$QT_AVAILABLE" -eq 1 ]; then
    pass "Qt from official repository path: $QT_FILE"
fi

# ---------------------------------------------------------------- disposable profile
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/xemfg-cachyos-validation.XXXXXX")
ISO_HOME="$SCRATCH/home"
ISO_CONFIG="$SCRATCH/xdg/config"
ISO_DATA="$SCRATCH/xdg/data"
ISO_CACHE="$SCRATCH/xdg/cache"
ISO_STATE="$SCRATCH/xdg/state"
ISO_RUNTIME="$SCRATCH/xdg/runtime"
ISO_TMP="$SCRATCH/tmp"
ISO_RUN="$SCRATCH/run"
mkdir -p "$ISO_HOME" "$ISO_CONFIG" "$ISO_DATA" "$ISO_CACHE" "$ISO_STATE" "$ISO_RUNTIME" "$ISO_TMP" "$ISO_RUN"
chmod 700 "$ISO_RUNTIME"

cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [ "$status" -ne 0 ]; then
        printf 'validation scratch kept for inspection: %s\n' "$SCRATCH" >&2
    elif [ "$KEEP" -eq 1 ]; then
        printf 'validation scratch kept: %s\n' "$SCRATCH"
    else
        rm -rf -- "$SCRATCH"
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM

SAFE_PATH=/usr/local/bin:/usr/bin:/bin
run_iso() {
    local platform=${QT_QPA_PLATFORM:-offscreen}
    env -i \
        HOME="$ISO_HOME" \
        XDG_CONFIG_HOME="$ISO_CONFIG" \
        XDG_DATA_HOME="$ISO_DATA" \
        XDG_CACHE_HOME="$ISO_CACHE" \
        XDG_STATE_HOME="$ISO_STATE" \
        XDG_RUNTIME_DIR="$ISO_RUNTIME" \
        TMPDIR="$ISO_TMP" \
        PATH="$SAFE_PATH" \
        LC_ALL=C.UTF-8 LANG=C.UTF-8 \
        PYTHONPATH="$REPO_ROOT/src" \
        PYTHONDONTWRITEBYTECODE=1 \
        PYTHONNOUSERSITE=1 \
        QT_QPA_PLATFORM="$platform" \
        "$PYTHON" "$@"
}

run_gui_session() {
    local platform=$1
    shift
    env -i \
        HOME="$ISO_HOME" \
        XDG_CONFIG_HOME="$ISO_CONFIG" \
        XDG_DATA_HOME="$ISO_DATA" \
        XDG_CACHE_HOME="$ISO_CACHE" \
        XDG_STATE_HOME="$ISO_STATE" \
        XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-$ISO_RUNTIME}" \
        TMPDIR="$ISO_TMP" \
        PATH="$SAFE_PATH" \
        LC_ALL=C.UTF-8 LANG=C.UTF-8 \
        PYTHONPATH="$REPO_ROOT/src" \
        PYTHONDONTWRITEBYTECODE=1 \
        PYTHONNOUSERSITE=1 \
        QT_QPA_PLATFORM="$platform" \
        WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-}" \
        DISPLAY="${DISPLAY:-}" \
        XDG_SESSION_TYPE="${XDG_SESSION_TYPE:-}" \
        XDG_CURRENT_DESKTOP="${XDG_CURRENT_DESKTOP:-}" \
        DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-}" \
        "$PYTHON" "$@"
}

snapshot_profile() {
    find "$ISO_HOME" "$ISO_CONFIG" "$ISO_DATA" "$ISO_CACHE" "$ISO_STATE" "$ISO_RUNTIME" \
        -type f -print 2>/dev/null | sort
}

# ---------------------------------------------------------------- CLI and read-only checks
step 'CLI through the source checkout (isolated HOME/XDG)'
BEFORE=$(snapshot_profile)
HELP_OUT=$(cd "$REPO_ROOT" && run_iso -m xemfg --help 2>&1) || { printf '%s\n' "$HELP_OUT" >&2; fail 'xemfg --help failed'; }
grep -q 'Usage:' <<<"$HELP_OUT" || fail '--help did not print usage'
pass 'xemfg --help'

MANIFEST_OUT=$(cd "$REPO_ROOT" && run_iso -m xemfg manifest show 2>&1) || { printf '%s\n' "$MANIFEST_OUT" >&2; fail 'xemfg manifest show failed'; }
grep -q '^components:' <<<"$MANIFEST_OUT" || fail 'manifest components missing'
grep -q '^pairings' <<<"$MANIFEST_OUT" || fail 'manifest pairings missing'
pass 'xemfg manifest show'

ROOTS_OUT=$(cd "$REPO_ROOT" && run_iso -m xemfg config list-roots 2>&1) || { printf '%s\n' "$ROOTS_OUT" >&2; fail 'xemfg config list-roots failed'; }
grep -q 'No custom directories registered.' <<<"$ROOTS_OUT" || fail 'config list-roots was not empty'
AFTER=$(snapshot_profile)
[ "$BEFORE" = "$AFTER" ] || fail "read-only CLI commands wrote into the isolated profile:
$BEFORE
---
$AFTER"
pass 'read-only CLI commands left the isolated profile untouched'

# ---------------------------------------------------------------- pytest regression
step 'Python regression tests (offscreen Qt)'
PYTEST_ARGS=(-q -p no:cacheprovider --basetemp="$SCRATCH/pytest")
TEST_FILES=(
    tests/test_cli.py
    tests/test_gui_prototype.py
    tests/test_gui_bridge.py
    tests/test_gui_production.py
)
if [ "$SKIP_QT" -eq 1 ]; then
    TEST_FILES=(tests/test_cli.py)
fi
if ! (cd "$REPO_ROOT" && run_iso -m pytest "${PYTEST_ARGS[@]}" "${TEST_FILES[@]}"); then
    fail 'pytest regression failed'
fi
pass 'pytest regression passed (Qt tests may skip without pytest-qt)'

# ---------------------------------------------------------------- Qt smoke
if [ "$SKIP_QT" -eq 0 ] && [ "$QT_AVAILABLE" -eq 1 ]; then
    step 'Qt offscreen production self-test'
    (cd "$ISO_RUN" && run_iso -m xemfg.gui --self-test) || fail 'xemfg.gui --self-test failed'
    pass 'xemfg.gui --self-test exited 0 offscreen'

    if [ "$SCAN" -eq 1 ]; then
        step 'read-only library scan'
        if [ "$WSL" -eq 1 ]; then
            warn 'WSL: skipping the real library scan; WSLg/wsl-x11 is not native GPU or Steam evidence'
        else
            (cd "$ISO_RUN" && run_iso -m xemfg.gui --scan-smoke) || fail 'xemfg.gui --scan-smoke failed'
            pass 'xemfg.gui --scan-smoke exited 0'
        fi
    fi
fi

# ---------------------------------------------------------------- GPU limits
step 'GPU detection limits'
if [ "$WSL" -eq 1 ]; then
    GPU_COUNT=$(run_iso -c 'from xemfg.core.gpu import detect; print(len(detect()))' 2>/dev/null || printf 'error')
    printf 'WSL GPU detection result: %s\n' "$GPU_COUNT"
    warn 'WSL does not expose the native /sys/class/drm topology; this result is not native GPU, FSR4, HDR or frame-pacing evidence'
else
    GPU_COUNT=$(run_iso -c 'from xemfg.core.gpu import detect; print(len(detect()))' 2>/dev/null || printf 'error')
    printf 'native GPU detection result: %s\n' "$GPU_COUNT"
    if [ "$GPU_COUNT" = "0" ] || [ "$GPU_COUNT" = "error" ]; then
        warn 'no native GPU was detected; headless, VM and hybrid setups may legitimately report zero'
    else
        pass "native GPU detection returned $GPU_COUNT device(s)"
    fi
    if [ "$SESSION" != native-kde-wayland ]; then
        warn "real KDE Wayland rendering was not exercised (session: $SESSION)"
    fi
fi

# ---------------------------------------------------------------- optional interactive window
if [ "$INTERACTIVE" -eq 1 ]; then
    step 'interactive native KDE Wayland window'
    [ "$WSL" -eq 0 ] || fail '--interactive is only for a native KDE Wayland session; use --interactive-wslg for WSLg'
    [ "$SESSION" = native-kde-wayland ] || fail "--interactive needs a native KDE Wayland session (found $SESSION)"
    run_gui_session wayland -m xemfg.gui --demo
    pass 'interactive native KDE Wayland window closed normally'
fi
if [ "$INTERACTIVE_WSLG" -eq 1 ]; then
    step 'interactive WSLg window'
    [ "$WSL" -eq 1 ] || fail '--interactive-wslg is only for WSL'
    [ "$SESSION" = wslg ] || fail "--interactive-wslg needs WSLg (/mnt/wslg); found $SESSION"
    run_gui_session wayland -m xemfg.gui --demo
    warn 'WSLg window rendering is not native KDE Wayland or native GPU evidence'
    pass 'interactive WSLg window closed normally'
fi

step 'CachyOS validation passed'
printf 'logs/scratch: %s\n' "$SCRATCH"
