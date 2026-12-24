#!/bin/sh
# Makes the edition for stdio of a release: from the tag vX.Y.Z the tag vX.Y.Z-stdio, whose only difference is that
# mcp/package.blood is the manifest in mcp/stdio_only. It takes everything from the first tag and leaves the checkout
# alone. `scripts/stdio_edition.sh` runs this on every test, on what is about to be released.
#
# usage: stdio_tag.sh vX.Y.Z
set -eu
whole=$1
index=$(mktemp -d)
trap 'rm -rf "$index"' EXIT
export GIT_INDEX_FILE="$index/index"

version() { git show "$whole:$1" | sed -n 's/^    version: "\(.*\)"$/\1/p'; }
[ "$(version mcp/package.blood)" = "$(version mcp/stdio_only/manifest.txt)" ] || {
  echo "mcp/package.blood and mcp/stdio_only/manifest.txt name different versions" >&2
  exit 1
}

git read-tree "$whole"
git update-index --cacheinfo "100644,$(git rev-parse "$whole:mcp/stdio_only/manifest.txt"),mcp/package.blood"
commit=$(git commit-tree "$(git write-tree)" -p "$whole^{commit}" -m "The edition of $whole for stdio, without the network")
[ "$(git diff --name-only "$whole" "$commit")" = mcp/package.blood ] || { echo "more than the manifest differs" >&2; exit 1; }
git tag -m "$whole for stdio, without the network" "$whole-stdio" "$commit"
echo "$whole-stdio"
