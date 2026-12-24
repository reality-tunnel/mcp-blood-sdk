#!/bin/sh
# Check a cold build and a cache hit without changing the checkout's existing cache.
set -eu
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp justfile "$tmp/"
cd "$tmp"
just --list >/dev/null
just events-suite
test -z "$(find build -name .git -print)" || { echo 'the Events build left a nested repository' >&2; exit 1; }
test -n "$(find build -maxdepth 3 -path 'build/*/dist/index.js' -print)"
GIT_ALLOW_PROTOCOL=none just events-suite
