#!/bin/sh
# Runs the official MCP conformance suite against a built server.
# usage: conformance.sh path/to/conformance-server [results-dir]
#
# Every scenario must pass, including those that 2026-07-28 does not require: the Tasks extension
# and the pending ones. Warnings count as failures.
set -eu
server=$1
results=${2:-results}
port=${PORT:-3917}
version=0.2.0

rm -rf "$results"
mkdir -p "$results"
"$server" "$port" 2>"$results/server.log" &
pid=$!
trap 'kill "$pid" 2>/dev/null && wait "$pid" || :' EXIT
i=0
# Something else may hold the port: only this server's own greeting counts.
until grep -q listening "$results/server.log" && kill -0 "$pid" 2>/dev/null && curl -s -o /dev/null "http://127.0.0.1:$port/"; do
  i=$((i + 1))
  if [ "$i" -ge 50 ] || ! kill -0 "$pid" 2>/dev/null; then
    echo "the server did not start" >&2
    exit 1
  fi
  sleep 0.1
done

code=0
npx --yes "@modelcontextprotocol/conformance@$version" server \
  --url "http://127.0.0.1:$port/mcp" --requirements 2026-07-28 -o "$results" >"$results/log.txt" 2>&1 || code=$?
sed -n '/=== SUMMARY ===/,$p' "$results/log.txt"

# Skills are an extension that the suite leaves out.
for name in enumeration manifest directory; do
  npx --yes "@modelcontextprotocol/conformance@$version" server \
    --url "http://127.0.0.1:$port/mcp" --scenario "sep-2640-skills-$name" -o "$results" >"$results/skills-$name.txt" 2>&1 || code=$?
done
skills=$(jq -s 'add | length' "$results"/server-sep-2640-*/checks.json)
[ "${skills:-0}" -ge 30 ] || { echo "only ${skills:-0} checks of skills" >&2; code=1; }
echo "Skills: $skills checks"
skipped=$(jq -r '.[] | select(.status == "SKIPPED") | .id' "$results"/server-sep-2640-*/checks.json)
[ -z "$skipped" ] || { echo "skipped: $skipped" >&2; code=1; }

failures=$(jq -r '.[] | select(.status == "FAILURE") | .id' "$results"/server-*/checks.json)
[ -z "$failures" ] || { echo "failures: $failures" >&2; code=1; }
warnings=$(jq -r '.[] | select(.status == "WARNING") | .id' "$results"/server-*/checks.json)
[ -z "$warnings" ] || { echo "warnings: $warnings" >&2; code=1; }
exit "$code"
