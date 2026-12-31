#!/bin/sh
# Compiles the example programs of the last release with the SDK as it is now, so that nothing breaks for its users
# unnoticed. For a break that is meant, `tests/previous/VERSION.patch` changes them as the changelog tells users to.
set -eu
version=$(scripts/released.sh)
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
