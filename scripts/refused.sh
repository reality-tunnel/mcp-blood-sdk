#!/bin/sh
# Mistakes with `@derive(mcp.Schema)` and `@derive(mcp.Tools)` must not compile, and the compiler must say why.
set -eu
tree=build/refused
mkdir -p "$tree/refused"
rsync -a --delete mcp "$tree/"
cp tests/refused/*.blood "$tree/refused/"
sed 's|members: \[.*\]|members: ["mcp", "refused"]|' workspace.blood >"$tree/workspace.blood"
cd "$tree"
# The negative tests omit durable. Resolve only their dependencies from the workspace cache.
blood pkg lock --offline
if blood check >said.txt 2>&1; then
    echo "all of tests/refused compiled" >&2
    exit 1
fi
bad=0
wanted=$(sed -n 's|^// want: ||p' refused/main.blood)
while IFS= read -r want; do
    grep -qF -- "$want" said.txt || { echo "the compiler did not say: $want" >&2; bad=1; }
done <<END
$wanted
END
[ "$bad" = 0 ] || { cat said.txt >&2; exit 1; }
echo "$(echo "$wanted" | wc -l | tr -d ' ') mistakes were refused"
