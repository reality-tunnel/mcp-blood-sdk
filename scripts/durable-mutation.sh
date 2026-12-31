#!/bin/sh
# A crash after send must preserve the original message id even before settle.
# Remove the outbox commit in a disposable copy. A build failure never counts.
set -eu
tree=$(mktemp -d "$PWD/build/mutant.XXXXXXXX")
trap 'rm -rf "$tree"' EXIT
cp -R mcp durable conformance package.lock "$tree/"
sed 's|members: .*|members: ["mcp", "durable", "conformance/fixture", "conformance/restart"]|' workspace.blood >"$tree/workspace.blood"
file="$tree/mcp/events/memory.blood"
sed '/fn deliver(/,/fn tick()/ { /save_hook(r.hooks\[i\])/d; }' "$file" >"$tree/mutant"
cmp -s "$file" "$tree/mutant" && exit 1
mv "$tree/mutant" "$file"
(cd "$tree" && blood pkg fetch && blood build conformance.restart.main -o mutant-server)
if python3 scripts/restart.py "$tree/mutant-server" --rounds 1 >"$tree/output" 2>&1; then
    echo "the missing commit went undetected" >&2
    exit 1
fi
cat "$tree/output"
grep -q 'AssertionError: unacknowledged delivery was lost' "$tree/output"
