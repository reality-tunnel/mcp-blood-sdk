#!/bin/sh
# Builds a server from the edition of the SDK for stdio, as people outside would, and checks what that edition is for:
# the compiler grants it four permissions, and refuses code that wants more.
#
# usage: stdio_edition.sh [tests | server | refusals]   (everything, side by side, without an argument)
set -eu
root=$PWD
work=$root/build/stdio
part=${1:-all}

# usage: git_in DIR ...   Git without the settings of whoever runs this
git_in() {
  where=$1
  shift
  git -C "$where" -c user.name=test -c user.email=test@example.com -c commit.gpgSign=false -c tag.gpgSign=false "$@"
}

commit() {
  git_in "$1" init -q
  git_in "$1" add -A
  git_in "$1" commit -qm "$2"
  git_in "$1" tag "$2"
}

# A repository with the SDK as it is now, and both tags of a release
prepare() {
  rm -rf "$work"
  mkdir -p "$repos/release" "$work/tree"
  cp -R mcp "$repos/release/mcp"
  commit "$repos/release" v0
  (
    cd "$repos/release"
    export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com
    export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=tag.gpgSign GIT_CONFIG_VALUE_0=false
    "$root/scripts/stdio_tag.sh" v0
  )
  git -C "$repos/release" archive v0-stdio | tar -x -C "$work/tree"
  echo 'Workspace { members: ["mcp"] }' > "$work/tree/workspace.blood"
}

# The unit tests of what is shared, against what stands in for the network. No lint: signatures are shared too, and
# name services that only the other edition uses.
tests() {
  cd "$work/tree"
  blood pkg lock
  blood check
  blood test
}

server() {
  mkdir -p "$work/server"
  cp tests/stdio/server/main.blood "$work/server/"
  sed "s|@SDK@|file://$repos/release|" tests/stdio/server/package.blood.in > "$work/server/package.blood"
  cd "$work/server"
  blood pkg lock
  blood check
  blood build quiet.main -o ./quiet
  python3 "$root/tests/stdio/calls.py" ./quiet
  # What Blood's runtime imports by itself differs between systems and versions, so a program that does nothing says it.
  mkdir -p "$work/nothing"
  echo 'Package { name: "nothing" }' > "$work/nothing/package.blood"
  printf 'namespace nothing\n\npub fn main() {}\n' > "$work/nothing/main.blood"
  (cd "$work/nothing" && blood build nothing.main -o ./nothing)
  python3 "$root/scripts/permissions.py" . ./quiet --only Clock,Random,Scheduler,Stdio --nothing "$work/nothing/nothing"

  # A handler with enough state once passed blood check and failed native
  # lowering at the webhook fork, even with events and tasks turned off.
  mkdir -p "$work/state"
  cp "$root/tests/stdio/state/main.blood" "$work/state/"
  sed -e 's/"quiet/"blackbox/g' -e "s|@SDK@|file://$repos/release|" "$root/tests/stdio/server/package.blood.in" > "$work/state/package.blood"
  cd "$work/state"
  blood pkg lock
  blood check
  blood build blackbox.main -o ./blackbox
  ./blackbox < /dev/null
  echo "ok   native handler with eleven strings"
}

# A program that calls `dep.go()`. usage: app NAME DEP EXTERNAL|MEMBER CAPS PROVIDED
app() {
  dir=$work/refusals/$1
  mkdir -p "$dir/dep" "$dir/app"
  cp "$root/tests/stdio/deps/$2.blood" "$dir/dep/dep.blood"
  ffi=
  [ "$2" != c ] || ffi=', ffi: Ffi { symbols: ["socket"] }'
  echo "Package { name: \"dep\"$ffi }" > "$dir/dep/package.blood"
  source=
  if [ "$3" = external ]; then
    mv "$dir/dep" "$repos/$1"
    commit "$repos/$1" v1
    source=", source: .Git { url: \"file://$repos/$1\", tag: \"v1\" }"
  else
    echo 'Workspace { members: ["dep", "app"] }' > "$dir/workspace.blood"
  fi
  echo "Package { name: \"app\", entry: \"app.main\", deps: [Dep { name: \"dep\"$source, caps: [$4] }] }" > "$dir/app/package.blood"
  cat > "$dir/app/app.blood" <<P
namespace app

pub fn main() { provide { $5 } { std.sys.Stdio.eprintln(dep.go()) } }
P
  # Joined with `&&`, because `set -e` does nothing in a function that `if` calls
  cd "$dir/app" && { { [ "$3" = member ] || blood pkg lock; } && blood check && blood build app.main -o ./app; } > ../log.txt 2>&1
}

fail() {
  echo "FAIL $1"
  sed 's/^/     /' "$2" | cut -c1-300 | head -8
  touch "$work/failed"
}

# usage: refused REASON NAME DEP ...
refused() {
  reason=$1
  shift
  if (app "$@"); then fail "$1 was allowed" "$work/refusals/$1/log.txt"
  elif grep -q "$reason" "$work/refusals/$1/log.txt"; then echo "ok   refused: $1"
  else fail "$1 was refused, but for another reason" "$work/refusals/$1/log.txt"; fi
}

allowed() { if (app "$@"); then echo "ok   allowed: $1"; else fail "$1 was refused" "$work/refusals/$1/log.txt"; fi; }

refusals() {
  granted='external package was not granted'
  held='which the enclosing definition does not hold'
  wide=std.sys.Host
  narrow=std.sys.SystemStdio
  # A package from outside gets what its line in the manifest says, whatever the code around the call provides.
  {
    refused "$granted" outside-net net external '' $wide
    refused "$granted" outside-files fs external '' $wide
    refused "$granted" outside-hidden hidden external '' $wide
  } &
  {
    # Even with permission: only the project itself may bring a service of the system along.
    refused 'only the project itself may wire' outside-live live external .Net $wide
    refused 'allow_ffi' outside-c c external '' $wide
  } &
  # The same with permission, so that the refusals above are about nothing else.
  {
    allowed outside-net-granted net external .Net $wide
    allowed outside-files-granted fs external .Fs $wide
    allowed outside-harmless harmless external '' $narrow
  } &
  # A member of the same workspace is not held to its `caps` when it says what it needs. What `main` provides decides.
  {
    allowed inside-files-under-host fs member '' $wide
    refused "$held" inside-files fs member '' $narrow
    refused "$held" inside-net net member '' $narrow
  } &
  wait
  # A server whose tool wants the network, though `main` does not provide it
  dir=$work/refusals/tool
  mkdir -p "$dir"
  sed 's|fn ring(name: str) -> str {|fn ring(name: str) -> str { let _ = try std.sys.Net.listen(std.sys.SocketAddr.localhost(0), std.sys.ListenOptions {});|' \
    tests/stdio/server/main.blood > "$dir/main.blood"
  sed "s|@SDK@|file://$repos/release|" tests/stdio/server/package.blood.in > "$dir/package.blood"
  if (cd "$dir" && blood pkg lock && blood check) > "$dir/log.txt" 2>&1; then fail "a tool used the network" "$dir/log.txt"
  elif grep -q 'needs .std.sys.Net., which the enclosing definition does not hold' "$dir/log.txt"; then echo "ok   refused: tool"
  else fail "the tool was refused, but for another reason" "$dir/log.txt"; fi
  [ ! -f "$work/failed" ]
}

# Keep the test repositories outside the checkout. Worktree managers can mistake
# even ignored nested repositories for additional projects.
if [ "$#" -lt 2 ]; then
  repos=$(mktemp -d)
  trap 'rm -rf "$repos"' EXIT
  prepare
else
  repos=$2
fi

if [ "$part" = all ]; then
  # Three programs at once, and their output one after the other
  for p in tests server refusals; do (if "$0" "$p" "$repos" > "$work/$p.txt" 2>&1; then :; else touch "$work/$p.failed"; fi) & done
  wait
  code=0
  for p in tests server refusals; do
    echo "== $p"
    if [ -f "$work/$p.failed" ]; then cat "$work/$p.txt"; code=1; else grep -v '^ok   ' "$work/$p.txt" | tail -12; echo "$(grep -c '^ok   ' "$work/$p.txt" || true) checks"; fi
  done
  exit $code
fi
"$part"
