server := "build/conformance-server"
client := "build/conformance-client"
events_commit := "1279d831cf49abb3cf25ab68ae0591aa94dd7e29"

# Everything, at once
test: build suites

# `memory` is not part of it, because it needs programs of its own
[parallel]
suites: lint stdio-edition security stalled e2e-http e2e-stdio e2e-client e2e-client-stdio e2e-client-streams e2e-client-auth apps tear-server tear-tasks tear-webhooks tear-client hostile properties conformance conformance-client events inspector

# The same in two halves for small machines. What measures time runs alone
ci-scripts: build steady hostile stalled e2e-http e2e-stdio e2e-client e2e-client-stdio e2e-client-streams apps

ci-memory: memory

ci-models: build tear-server tear-tasks tear-webhooks tear-client

[parallel]
steady: lint stdio-edition security properties conformance conformance-client events e2e-client-auth inspector

# What `package.lock` pins. Quick once it is there
packages:
    blood pkg fetch

unit: packages
    blood check
    blood test

# After `unit`, because two Blood commands at once interrupt each other
lint: unit
    blood lint
    shellcheck scripts/*.sh
    BLOOD_RT_NOCACHE=1 blood test mcp --asan --all-reaching --skip-tag vm-only
    BLOOD_RT_NOCACHE=1 blood test mcp --tsan --all-reaching --skip-tag vm-only
    scripts/previous.sh
    python3 scripts/manifest.py
    scripts/refused.sh

# A server without the network, built as people outside would, and what the compiler has to refuse
stdio-edition: unit
    python3 scripts/permissions_test.py
    scripts/stdio_edition.sh
    test -z "$(find build/stdio -name .git -print)"

# The real programs with every use of memory checked. Blood's ownership checker has gaps, and strangers talk to these
memory: packages
    scripts/memory.sh

build: packages
    mkdir -p build
    blood build conformance.server.main -o {{server}}
    blood build conformance.client.main -o {{client}}
    blood build hello.main -o build/hello
    blood build restart.main -o build/restart
    blood build notes.main -o build/notes
    blood build tools.main -o build/tools
    blood build dice.main -o build/dice
    blood build library.main -o build/library
    blood build gate.main -o build/gate
    scripts/probe.sh build/probe

# Compares this SDK with the official Go, Rust and TypeScript ones. Leave the machine alone meanwhile
bench:
    mkdir -p build/bench
    blood build bench.server.main -o build/bench/blood
    cd bench/load && go build -o ../../build/bench/load .
    cd bench/go && go build -o ../../build/bench/go .
    cd bench/rust && CARGO_TARGET_DIR=../../build/bench/rust-target cargo build --release
    cd bench/ts && npm ci --ignore-scripts --no-audit --no-fund
    python3 bench/run.py

e2e-http: build
    python3 scripts/e2e.py {{server}} http

e2e-stdio: build
    python3 scripts/e2e.py {{server}} stdio
    python3 scripts/stdio_reuse.py {{server}} 1000

e2e-client: build
    python3 scripts/client_e2e.py {{client}} {{server}}
    python3 scripts/client_browser.py {{client}}
    python3 scripts/client_memo.py {{client}}
    python3 scripts/client_extensions.py {{client}} {{server}} build/library

e2e-client-stdio: build
    python3 scripts/client_stdio.py {{client}} {{server}} build/tools

e2e-client-streams: build
    python3 scripts/client_streams.py {{client}} {{server}}
    python3 scripts/client_both.py {{client}} {{server}}

e2e-client-auth: build
    python3 scripts/client_extauth.py {{client}}

# Tools with pages
apps: build
    python3 scripts/apps.py build/dice {{client}}

tear-packages:
    cd tests/tear && npm ci --ignore-scripts --no-audit --no-fund --silent

# Random orders of overlapping actions. `cd tests/tear && npx tear test FILE --runs 1000` looks longer
tear: tear-server tear-tasks tear-webhooks tear-client properties

tear-server: build tear-packages
    cd tests/tear && npm run server

tear-tasks: build tear-packages
    cd tests/tear && npm run tasks

tear-webhooks: build tear-packages
    cd tests/tear && npm run webhooks

tear-client: build tear-packages
    cd tests/tear && npm run client

# Random input for the functions that read what others wrote
properties: build tear-packages
    cd tests/tear && npm run properties

# A client among servers and authorization servers that mean harm
hostile: build
    python3 scripts/client_hostile.py {{client}}

# What an untrusted caller can reach or cost
security: build
    python3 tests/security/http_edges.py build/gate
    python3 tests/security/fallback.py build/gate
    python3 tests/security/ports.py build/gate
    python3 tests/security/capacity.py build/gate
    python3 tests/security/cors.py build/gate
    python3 tests/security/scopes.py build/gate
    python3 tests/security/tokens.py build/gate
    python3 tests/security/framing.py build/gate
    python3 tests/security/callbacks.py build/gate
    python3 tests/security/isolation.py build/gate
    python3 tests/security/limits.py build/gate

# A client that stops reading for a while is told what it missed
stalled: build
    python3 scripts/stalled_stream.py {{server}} 47401 25

# The official MCP Inspector as a client. It is built on the TypeScript SDK
inspector: build
    scripts/inspector.sh {{server}} build/hello build/dice

conformance-client: build
    scripts/client.sh {{client}}

conformance: build
    scripts/conformance.sh {{server}}

events: build events-suite
    scripts/events.sh {{server}} build/events-{{events_commit}}/dist/index.js

# The Events scenarios are still a pull request, so they are built from one exact commit
events-suite:
    #!/bin/sh
    set -eu
    dir=build/events-{{events_commit}}
    if [ -f "$dir/.built" ] && [ -f "$dir/dist/index.js" ]; then exit 0; fi
    repo=$(mktemp -d)
    trap 'rm -rf "$repo"' EXIT
    git init --bare -q "$repo"
    git -C "$repo" fetch -q --depth 1 https://github.com/modelcontextprotocol/conformance {{events_commit}}
    git -C "$repo" archive {{events_commit}} > "$repo/source.tar"
    mkdir -p "$dir"
    tar -xf "$repo/source.tar" -C "$dir"
    cd "$dir"
    npm ci --ignore-scripts --no-audit --no-fund --silent
    npm run build --silent
    touch .built

# Restart tests and existing task and event suites with a private store per server.
durable: build tear-packages events-suite
    blood build conformance.restart.main -o build/durable-server
    python3 scripts/restart_example.py build/restart
    scripts/durable.sh build/events-{{events_commit}}/dist/index.js
