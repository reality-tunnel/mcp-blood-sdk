#!/bin/sh
# Compiles the example programs of the last release with the SDK as it is now, so that nothing breaks for its users
# unnoticed. For a break that is meant, `tests/previous/VERSION.patch` changes them as the changelog tells users to.
set -eu
version=$(sed -n 's/.*tag: "\(v[0-9.]*\)".*/\1/p' README.md | head -1)
[ -n "$version" ] || { echo "README.md names no release" >&2; exit 1; }
git rev-parse -q --verify "refs/tags/$version" >/dev/null || git fetch -q --depth 1 origin "refs/tags/$version:refs/tags/$version"
tree=build/previous
rm -rf "$tree"
mkdir -p "$tree"
# The whole release, so that every member its workspace names is there, then the SDK's packages as they are now
git archive "$version" | tar -x -C "$tree"
patch="tests/previous/$version.patch"
[ ! -f "$patch" ] || git apply --directory="$tree" "$patch"
for sdk in mcp durable; do
  rm -rf "${tree:?}/$sdk"
  cp -R "$sdk" "$tree/$sdk"
done
cd "$tree"
# Blood's own packages come from the cache that this checkout has already fetched
blood pkg lock --offline
blood check
echo "the programs of $version still compile"
