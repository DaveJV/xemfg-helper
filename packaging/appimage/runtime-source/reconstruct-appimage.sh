#!/usr/bin/env bash
# Prepend a relinked type 2 runtime to the existing SquashFS bytes.
set -euo pipefail
umask 022

fail() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -eq 3 ] || fail "Usage: $0 ORIGINAL.AppImage REBUILT_RUNTIME NEW.AppImage"
original=$(realpath -e -- "$1")
runtime=$(realpath -e -- "$2")
output=$3
[ ! -e "$output" ] && [ ! -L "$output" ] || fail "Output already exists: $output"

for input in "$original" "$runtime"; do
    [ -f "$input" ] && [ -x "$input" ] || fail "Expected an executable file: $input"
    magic=$(od -An -tx1 -j8 -N3 -- "$input" | tr -d ' \n')
    [ "$magic" = 414902 ] || fail "Expected a type 2 AppImage runtime: $input"
done
offset=$("$original" --appimage-offset)
case $offset in
    ''|*[!0-9]*|0*) fail "Invalid AppImage offset: $offset" ;;
esac
[ "$(dd if="$original" bs=1 skip="$offset" count=4 status=none)" = hsqs ] || \
    fail "SquashFS magic missing at offset $offset"
[ "$("$runtime" --appimage-offset)" = "$(stat -c %s -- "$runtime")" ] || \
    fail "Rebuilt runtime is not a standalone prefix"

candidate=$(mktemp -- "$(dirname -- "$output")/.xemfg-relink.XXXXXX")
trap 'rm -f -- "$candidate"' EXIT
{
    cat -- "$runtime"
    tail -c "+$((offset + 1))" -- "$original"
} > "$candidate"
chmod 755 "$candidate"
# Atomic on the same filesystem, including when another process creates output.
ln -T -- "$candidate" "$output"
