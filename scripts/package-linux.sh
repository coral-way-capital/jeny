#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
scripts/build-linux.sh
name=jeny-0.9.0-linux-x86_64
mkdir -p dist
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/$name/bin"
cp bin/jeny "$tmp/$name/bin/"
cp -R .gitignore .jenyignore jeny.json README.md COMMANDS.md package.blood notices src tests showcase examples demo demo-after demo-ai scripts "$tmp/$name/"
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -C "$tmp" -czf "dist/$name.tar.gz" "$name"
sha256sum bin/jeny dist/jeny-*-linux-x86_64.tar.gz > dist/SHA256SUMS
sha256sum --check dist/SHA256SUMS
