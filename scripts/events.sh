#!/bin/sh
# Runs the Events conformance scenarios against a built server, side by side.
# usage: events.sh path/to/conformance-server path/to/conformance/dist/index.js [results-dir]
#
# The scenarios are not in a released suite yet. They come from
# https://github.com/modelcontextprotocol/conformance/pull/521
set -eu
server=$1
suite=$2
results=${3:-results-events}
port=${PORT:-3940}
rm -rf "$results"
mkdir -p "$results"

one() {
  # The parent can poll before the background shell opens its redirection.
  : >"$results/$1.server.log"
  "$server" "$2" 2>>"$results/$1.server.log" &
  pid=$!
  i=0
  until grep -q listening "$results/$1.server.log" || [ "$i" -ge 50 ]; do i=$((i + 1)); sleep 0.1; done
  sleep 0.2
  node "$suite" server --url "http://127.0.0.1:$2/mcp" --scenario "$1" --timeout 60000 -o "$results" >"$results/$1.log" 2>&1 || :
  kill "$pid" 2>/dev/null || :
  wait "$pid" || :
}

n=0
for s in events-discovery events-poll events-push events-webhook events-webhook-delivery; do
  one "$s" $((port + n)) &
  n=$((n + 1))
done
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
