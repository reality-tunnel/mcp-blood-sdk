#!/bin/sh
# survey.sh PROGRAM SEEDS SUBJECT...   every subject in 16 shards (SHARDS=n), 14 at a time, then the sums
n=${SHARDS:-16}
set -eu
export N="$n"
program=$1 seeds=$2
shift 2
out=$(mktemp -d)
for s in "$@"; do i=0; while [ "$i" -lt "$n" ]; do echo "$s $i"; i=$((i + 1)); done; done >"$out/list"
# shellcheck disable=SC2016
xargs -P 14 -L 1 sh -c '"$1" "$4" "$5" "$N" "$2" >"$3/$4.$5" 2>&1 || echo "$4 $5 stopped with $?" >>"$3/$4.$5"' sh "$program" "$seeds" "$out" <"$out/list"
for s in "$@"; do
    cat "$out/$s".* | awk -v s="$s" '/ worlds, /{w+=$1; c=$3; k=$8; b+=$11; n++} END{printf "%s: %d worlds, %d changes of the disk, %d confirmed states, %d broken (%d shards)\n", s, w, c, k, b, n}'
    cat "$out/$s".* | sed -n 's/^\([0-9]*\) times [^:]*: \(.*\)/\1 \2/p' | awk '{n=$1; $1=""; t[$0]+=n} END{for (k in t) printf "  %d%s\n", t[k], k}'
    cat "$out/$s".* | sed -n 's/^    worlds: //p' | tr ' ' '\n' | sort -t- -k2n | head -12 | tr '\n' ' '; echo
    cat "$out/$s".* | grep -a "stopped\|trap" || true
done
rm -r "$out"
