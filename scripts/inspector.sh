#!/bin/sh
# Uses our servers through the command line of the official MCP Inspector, as an independent client.
# usage: inspector.sh path/to/conformance-server path/to/hello path/to/dice
set -eu
# shellcheck source=scripts/server.sh
. "$(dirname "$0")/server.sh"
server=$(realpath "$1")
hello=$(realpath "$2")
dice=$(realpath "$3")
scripts=$(realpath "$(dirname "$0")")
version=2.20.0

dir=$(mktemp -d)
pids=
p=
trap 'for p in $pids; do kill "$p" 2>/dev/null && wait "$p" || :; done; rm -rf "$dir"' EXIT
cd "$dir"
npm install --ignore-scripts --no-audit --no-fund --silent "@modelcontextprotocol/inspector@$version"

# It would keep what it learns in the home directory and the keychain.
export MCP_INSPECTOR_SECRET_STORE=memory MCP_AUTO_OPEN_ENABLED=false MCP_STORAGE_DIR="$dir/storage"
export MCP_CATALOG_PATH="$dir/catalog.json" MCP_CLIENT_CONFIG_PATH="$dir/storage/client.json"

free_port() { PYTHONPATH="$scripts" python3 -c 'from servers import free_port; print(free_port())'; }
wait_for() {
  i=0
  until curl -s -o /dev/null "$1"; do
    i=$((i + 1))
    [ "$i" -lt 50 ] || { echo "no server at $1" >&2; exit 1; }
    sleep 0.1
  done
}
start_server "$server" server.log
pids="$pids $pid"
everything="http://127.0.0.1:$port/mcp"
port=$(free_port)
PORT=$port "$dice" 2>/dev/null &
pids="$pids $!"
table="http://127.0.0.1:$port/mcp"
wait_for "$table"

code=0
# check NAME FILTER ARGUMENTS...: whether what the Inspector prints passes the jq filter.
check() {
  name=$1 filter=$2
  shift 2
  node_modules/.bin/inspector --cli "$@" --format json --connect-timeout 5000 >out.json 2>err.txt || :
  if cat out.json err.txt | jq -e -s "$filter" >/dev/null 2>&1; then echo "ok   $name"; else
    echo "FAIL $name"
    cat out.json err.txt
    code=1
  fi
}
modern() { check "$@" --protocol-era modern; }

modern "stdio: a tool answers" '.[0].result.content[0].text == "5"' "$hello" --method tools/call --tool-name add --tool-arg a=2 b=3
modern "http: the revision is agreed on" '.[0].result.protocolVersion == "2026-07-28"' "$everything" --method initialize
modern "http: strict clients accept every schema" '.[0].result.tools | any(.name == "slow_compute")' "$everything" --method tools/list --strict
modern "http: a task is followed to its end" '.[0].result.content[0].text == "Computed ok"' "$everything" --method tools/call --tool-name slow_compute --tool-arg seconds=0 label=ok
modern "http: a page is read" '.[0].result.contents[0].mimeType == "text/html;profile=mcp-app"' "$table" --method resources/read --uri ui://dice/table
for how in "stdio $hello" "http $everything"; do
  check "${how%% *}: an older client is told what the server speaks" 'tostring | contains("speaks only protocol version 2026-07-28")' "${how#* }" --method tools/list --protocol-era legacy
done
exit "$code"
