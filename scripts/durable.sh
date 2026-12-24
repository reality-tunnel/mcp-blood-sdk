#!/bin/sh
# Run after building the test programs, installing tear and building events-suite.
set -eu
stores=$(mktemp -d "$PWD/build/stores.XXXXXXXX")
trap 'rm -rf "$stores"' EXIT
export MCP_SERVER="$stores/server"
cp scripts/durable-server.sh "$MCP_SERVER"
python3 scripts/restart.py build/durable-server
python3 scripts/e2e.py "$MCP_SERVER"
python3 scripts/client_streams.py build/conformance-client "$MCP_SERVER"
python3 scripts/client_both.py build/conformance-client "$MCP_SERVER"
python3 scripts/stalled_stream.py "$MCP_SERVER" 47401 25
(cd tests/tear && npm run tasks && npm run webhooks)
scripts/conformance.sh "$MCP_SERVER" build/results-durable
scripts/events.sh "$MCP_SERVER" build/events-suite/dist/index.js build/events-durable
