#!/bin/sh
# Run after building the test programs, installing tear and building events-suite.
set -eu
stores=$(mktemp -d "$PWD/build/stores.XXXXXXXX")
trap 'rm -rf "$stores"' EXIT
export MCP_SERVER="$stores/server"
cp scripts/durable-server.sh "$MCP_SERVER"
python3 scripts/restart.py build/durable-server
# Callers that use up the file descriptors must not stop the store.
python3 tests/security/storage_files.py build/durable-server
# Evict a real cursor before running other journal writers in parallel.
bun tests/tear/eviction.ts

# As in just test, run independent scenarios together and collect every result.
pids=
run_durable() {
    "$@" &
    pids="$pids $!"
}
run_durable python3 scripts/e2e.py "$MCP_SERVER"
run_durable python3 scripts/client_streams.py build/conformance-client "$MCP_SERVER"
run_durable python3 scripts/client_both.py build/conformance-client "$MCP_SERVER"
run_durable python3 scripts/stalled_stream.py "$MCP_SERVER" 47401 25
run_durable npm --prefix tests/tear run tasks
# Each tick writes seven events. At 5 ms a busy journal can exhaust the bounded
# replay log during the outage. Keep the ordinary webhook model's 50 ms tick.
run_durable env MCP_BACKLOG_TICK_MS="${MCP_BACKLOG_TICK_MS:-50}" npm --prefix tests/tear run webhooks
run_durable scripts/conformance.sh "$MCP_SERVER" build/results-durable
run_durable scripts/events.sh "$MCP_SERVER" "$1" build/events-durable
code=0
for pid in $pids; do wait "$pid" || code=1; done
exit "$code"
