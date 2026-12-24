#!/bin/sh
# For the scripts that run the conformance server in the background: `. scripts/server.sh`

# usage: start_server PROGRAM LOG   Sets `pid` and `port`. The server chooses the port, and says so once it is bound: two
# suites cannot want the same one.
start_server() {
  : >"$2"
  "$1" 0 2>>"$2" &
  pid=$!
  tries=0
  until port=$(sed -n 's|.*listening on http://127\.0\.0\.1:\([1-9][0-9]*\)/.*|\1|p' "$2") && [ -n "$port" ]; do
    tries=$((tries + 1))
    if [ "$tries" -ge 100 ] || ! kill -0 "$pid" 2>/dev/null; then
      echo "the server did not start" >&2
      cat "$2" >&2
      return 1
    fi
    sleep 0.1
  done
}
