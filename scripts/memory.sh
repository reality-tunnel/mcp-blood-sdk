#!/bin/sh
# Builds the programs with Blood's memory checker, and runs the end-to-end and security checks against them.
set -eu
dir=build/memory
rm -rf "$dir"
mkdir -p "$dir"
# Two at a time, each with a store of its own, because two Blood commands in one store interrupt each other.
# usage: build STORE PROGRAM ...
build() {
  store=$1
  shift
  for program; do
    name=${program##*.}
    blood --db "build/store-$store" build "$program.main" --asan -o "$dir/$name" || return 1
  done
}
build memory-one conformance.server gate library &
first=$!
build memory-two conformance.client tools dice || { wait "$first" || true; exit 1; }
wait "$first"

# Without this, released memory is used again at once, which hides mistakes.
export BLOOD_RT_NOCACHE=1
# Into files, because the scripts do not show what the programs print.
export ASAN_OPTIONS="log_path=$PWD/$dir/report:detect_stack_use_after_return=1"

i=0
run() {
  i=$((i + 1))
  { python3 "$@" >"$dir/$i.out" 2>&1 || echo "$*" >>"$dir/failed"; } &
}
run scripts/e2e.py "$dir/server" http
run scripts/e2e.py "$dir/server" stdio
run scripts/client_e2e.py "$dir/client" "$dir/server"
run scripts/client_stdio.py "$dir/client" "$dir/server" "$dir/tools"
run scripts/client_streams.py "$dir/client" "$dir/server"
run scripts/client_extauth.py "$dir/client"
wait
run scripts/client_memo.py "$dir/client"
run scripts/client_extensions.py "$dir/client" "$dir/server" "$dir/library"
run scripts/client_hostile.py "$dir/client"
run scripts/apps.py "$dir/dice" "$dir/client"
for name in http_edges cors scopes tokens framing callbacks isolation; do run "tests/security/$name.py" "$dir/gate"; done
wait

code=0
[ ! -f "$dir/failed" ] || { echo "failed:"; cat "$dir/failed"; grep -h '^FAIL' "$dir"/*.out | cut -c1-300; code=1; }
for f in "$dir"/report.*; do
  [ -f "$f" ] || continue
  cat "$f"
  code=1
done
echo "$(cat "$dir"/*.out | grep -c '^ok') checks under the memory checker"
exit "$code"
