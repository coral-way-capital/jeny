#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
scripts/build-linux.sh
version=$(bin/jeny --version)
name="jeny-${version#jeny }-linux-x86_64"
mkdir -p dist
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/$name/bin"
cp bin/jeny "$tmp/$name/bin/"
# Use a tracked, allowlisted tree. Local reports, editor files and older
# artifacts must stay out of a public source package.
set -- .gitignore .jenyignore jeny.json README.md COMMANDS.md package.blood notices src tests showcase examples demo demo-after demo-ai scripts
git diff --quiet HEAD -- "$@" || {
    echo "Commit the release inputs before packaging." >&2
    exit 1
}
git archive --format=tar --output="$tmp/source.tar" HEAD -- "$@"
tar -xf "$tmp/source.tar" -C "$tmp/$name"
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --mode='u+rwX,go+rX,go-w' -C "$tmp" -czf "dist/$name.tar.gz" "$name"
cp bin/jeny "dist/$name"
(
    cd dist
    sha256sum "$name" "$name.tar.gz" > SHA256SUMS
    sha256sum --check SHA256SUMS
)
