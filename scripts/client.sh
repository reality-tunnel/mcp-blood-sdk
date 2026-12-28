#!/bin/sh
# Runs the official MCP conformance suite against a built client.
# usage: client.sh path/to/conformance-client [results-dir]
#
# Every required scenario must pass, and so must those of the sign-in extensions, which the suite runs
# but does not count itself. Warnings count as failures.
set -eu
client=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
results=${2:-build/client-results}
version=0.2.0
# The path is quoted, because it may have spaces in it
here=$(cd "$(dirname "$0")" && pwd)
export NODE_OPTIONS="--require \"$here/loopback.cjs\" ${NODE_OPTIONS:-}"

rm -rf "$results"
mkdir -p "$results"
code=0
npx --yes "@modelcontextprotocol/conformance@$version" client \
  --command "$client" --requirements 2026-07-28 -o "$results" >"$results/log.txt" 2>&1 || code=$?
sed -n '/=== SUITE SUMMARY ===/,$p' "$results/log.txt"
grep -q '=== SUITE SUMMARY ===' "$results/log.txt" || { cat "$results/log.txt" >&2; exit 1; }

summary=$(sed -n '/=== SUITE SUMMARY ===/,/^Total:/p' "$results/log.txt")
warned=$(echo "$summary" | grep -E '^. .*[1-9][0-9]* warnings' || :)
[ -z "$warned" ] || { echo "warnings: $warned" >&2; code=1; }
for name in client-credentials-jwt client-credentials-basic enterprise-managed-authorization dpop dpop-nonce wif-jwt-bearer; do
  echo "$summary" | grep -qE "^✓ auth/$name: [1-9][0-9]* passed, 0 failed" || { echo "failed: auth/$name" >&2; code=1; }
done

# Skills are an extension, so the suite leaves them out too.
for name in no-prefetch verify-digest verify-size verify-frontmatter; do
  out=$(npx --yes "@modelcontextprotocol/conformance@$version" client --command "$client" --scenario "sep-2640-client-$name" -o "$results" 2>&1) || :
  if echo "$out" | grep -qE "Passed: [1-9][0-9]*/[1-9][0-9]*, 0 failed, 0 warnings"; then echo "✓ sep-2640-client-$name"; else
    echo "$out"
    code=1
  fi
done
exit "$code"
