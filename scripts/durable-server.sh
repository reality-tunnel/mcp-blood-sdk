#!/bin/sh
# Run a fresh server for each conformance scenario. This script is copied
# inside a temporary directory under build, even for sanitized stdio launches.
set -eu
root=$(dirname "$0")
export MCP_STORE="$root/data-$$"
exec "$root/../durable-server" "$@"
