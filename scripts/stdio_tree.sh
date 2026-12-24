#!/bin/sh
# Writes the edition of `mcp` for stdio to DIR, as a workspace of its own: the same sources, with the manifest that
# leaves out what reaches the network. That one file is all that differs.
set -eu
dir=$1
rm -rf "$dir"
mkdir -p "$dir"
cp -R mcp "$dir/mcp"
mv "$dir/mcp/stdio_only/manifest.txt" "$dir/mcp/package.blood"
echo 'Workspace { members: ["mcp"] }' > "$dir/workspace.blood"
