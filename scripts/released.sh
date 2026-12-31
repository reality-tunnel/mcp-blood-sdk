#!/bin/sh
# Prints the release that README.md names, and fetches its tag if this checkout has none, as on GitHub.
set -eu
version=$(sed -n 's/.*tag: "\(v[0-9.]*\)".*/\1/p' README.md | head -1)
[ -n "$version" ] || { echo "README.md names no release" >&2; exit 1; }
git rev-parse -q --verify "refs/tags/$version" >/dev/null || git fetch -q --depth 1 origin "refs/tags/$version:refs/tags/$version"
echo "$version"
