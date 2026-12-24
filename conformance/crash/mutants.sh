#!/bin/sh
# Plants four realistic mistakes, one per copy of this worktree, and shows which the crash survey finds.
set -eu
root=$(mktemp -d)
trap 'ls "$root" >/dev/null && rm -rf "$root"' EXIT
plant() { # name, file, text to find, replacement
    git ls-files >/dev/null 2>&1 || true
    mkdir "$root/$1"
    tar -cf - --exclude=./build --exclude=./node_modules --exclude=./.git . | tar -xf - -C "$root/$1"
    grep -qF "$3" "$1/$2" 2>/dev/null || grep -qF "$3" "$root/$1/$2" || { echo "$1: nothing to change" >&2; exit 1; }
    python3 - "$root/$1/$2" "$3" "$4" <<'PY'
import sys
path, old, new = sys.argv[1:]
s = open(path).read()
assert old in s, old
open(path, "w").write(s.replace(old, new, 1))
PY
}
plant no-sync durable/store.blood "durability: .Ordered" "durability: .Async"
plant answers-not-saved mcp/tasks/memory.blood "if waiting { save_task(t.all[i]) }" "if waiting && ready { save_task(t.all[i]) }"
plant event-before-commit mcp/events/log.blood "if LogJournal.enabled() { append_record(r, event) }" "if LogJournal.enabled() && r.items.len() % 2 == 0 { append_record(r, event) }"
plant settle-not-saved mcp/events/memory.blood "drop_message(mut r.hooks[i], d.message)
                    }
                    save_hook(r.hooks[i])" "drop_message(mut r.hooks[i], d.message)
                    }"
for m in "$root"/*; do
    (cd "$m" && blood build crash.main -o survey >build.log 2>&1 || { echo "$(basename "$m"): does not build"; tail -3 build.log; }) &
done
wait
for m in "$root"/*; do
    echo "== $(basename "$m")"
    sh conformance/crash/survey.sh "$m/survey" 2 server | cut -c1-200
done
