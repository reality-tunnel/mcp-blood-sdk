#!/bin/sh
# Builds the program that the property tests talk to. It reaches into the SDK's own functions, so it is
# built from a copy of the SDK with two files added, and the real package stays without them.
set -eu
out="$PWD/$1"
tree=build/probe-tree
mkdir -p "$tree/tests"
rm -rf "$tree/mcp" "$tree/tests/probe"
cp -R mcp "$tree/mcp"
cp tests/probe/mcp/*.blood "$tree/mcp/"
mkdir "$tree/tests/probe"
cp tests/probe/*.blood "$tree/tests/probe/"
sed 's|members: .*|members: ["mcp", "tests/probe"]|' workspace.blood > "$tree/workspace.blood"
cd "$tree"
# This smaller workspace has no durable package. Resolve its pinned Blood
# dependencies from the cache so the lock has no unused kv permission.
blood pkg lock --offline
blood build probe.main -o "$out"
