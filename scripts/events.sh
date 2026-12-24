#!/bin/sh
# Runs the Events conformance scenarios against a built server, side by side.
# usage: events.sh path/to/conformance-server path/to/conformance/dist/index.js [results-dir]
#
# The scenarios are not in a released suite yet. They come from
# https://github.com/modelcontextprotocol/conformance/pull/521
set -eu
# shellcheck source=scripts/server.sh
. "$(dirname "$0")/server.sh"
server=$1
suite=$2
results=${3:-results-events}
rm -rf "$results"
mkdir -p "$results"

one() {
  start_server "$server" "$results/$1.server.log" || return 1
  node "$suite" server --url "http://127.0.0.1:$port/mcp" --scenario "$1" --timeout 60000 -o "$results" >"$results/$1.log" 2>&1 || :
  kill "$pid" 2>/dev/null || :
  wait "$pid" || :
}

for s in events-discovery events-poll events-push events-webhook events-webhook-delivery; do one "$s" & done
wait

code=0
for s in events-discovery events-poll events-push events-webhook events-webhook-delivery; do
  file=$(find "$results" -path "*server-$s-2*" -name checks.json | head -1)
  if [ -z "$file" ]; then
    echo "$s: no results"
    code=1
    continue
  fi
  jq -r --arg s "$s" '"\($s): \(map(select(.status == "SUCCESS")) | length) passed, \(map(select(.status == "FAILURE")) | length) failed, \(map(select(.status == "WARNING")) | length) warnings"' "$file"
  jq -r '.[] | select(.status == "FAILURE" or .status == "WARNING") | "  \(.status) \(.id): \(.errorMessage // "")"' "$file"
  jq -e 'all(.status != "FAILURE")' "$file" >/dev/null || code=1
done
exit "$code"
