#!/bin/sh
# Local release build. The optional sysroot must be set before invoking this script.
set -eu
cd "$(dirname "$0")/.."
export BLOOD_CPU=generic
export BLOOD_OFFLINE=1
mkdir -p bin
blood --frozen check
blood --frozen test
blood --frozen lint
blood --frozen build --release --target x86_64-unknown-linux-musl -o bin/jeny
headers="$(LC_ALL=C readelf -ldW bin/jeny)"
if printf '%s\n' "$headers" | grep -Eq '(INTERP|NEEDED)'; then
    printf '%s\n' "Expected a static Linux executable." >&2
    exit 1
fi
JENY_BIN="$PWD/bin/jeny" tests/cli.sh
