#!/usr/bin/env bash
# Verify a staged or extracted bundle against the release checkout.
set -euo pipefail
export LC_ALL=C

[ "$#" -eq 1 ] || { printf 'Usage: %s SOURCE_DIR\n' "$0" >&2; exit 2; }
reference=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/runtime-source" && pwd -P)
[ ! -L "$1" ] || { printf 'Runtime source directory is a symlink\n' >&2; exit 1; }
cd -- "$1"
[ -z "$(find . ! -type f ! -type d -print -quit)" ] || {
    printf 'Unexpected file type in runtime source bundle\n' >&2
    exit 1
}
[ "$(sha256sum < SHA256SUMS)" = "$(sha256sum < "$reference/SHA256SUMS")" ] || {
    printf 'Runtime source checksum manifest differs from the release checkout\n' >&2
    exit 1
}
expected=$(sed 's/^[0-9a-f]\{64\}  //' "$reference/SHA256SUMS" | tr '\n' '\0' | sort -z | sha256sum)
actual=$(find . -type f ! -path './SHA256SUMS' -print0 | sort -z | sha256sum)
[ "$expected" = "$actual" ] || { printf 'Runtime source inventory differs\n' >&2; exit 1; }
sha256sum -c --strict --quiet "$reference/SHA256SUMS"
