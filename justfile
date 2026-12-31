server := "build/conformance-server"
client := "build/conformance-client"
events_commit := "1279d831cf49abb3cf25ab68ae0591aa94dd7e29"

# Everything. Each check starts as soon as the program that it needs is built, and any number of suites can run at once.
[parallel]
test: suites compiled

# The checks that run the programs
[parallel]
suites: security stalled e2e-http e2e-stdio e2e-client e2e-client-stdio e2e-client-streams e2e-client-auth apps tear hostile conformance conformance-client events inspector

# The checks that only compile, and the unit tests
[parallel]
compiled: lint sanitizers previous stdio-edition others

# The same in two halves for small machines. What measures time runs alone, and few compilers at once
ci-scripts: build steady sanitizers previous hostile stalled e2e-http e2e-stdio e2e-client e2e-client-stdio e2e-client-streams apps

ci-memory: memory

ci-models: build tear-server tear-tasks tear-webhooks tear-client

[parallel]
steady: lint stdio-edition security properties conformance conformance-client events e2e-client-auth inspector

# What `package.lock` pins. Quick once it is there
packages:
    blood pkg fetch

unit: packages
    blood check
    # Only against tests that hang. The usual 30 s are too few for 8,192 commits to a disk that others use too
    BLOOD_TEST_TIMEOUT_MS=120000 blood test

# After `unit`, because two Blood commands at once interrupt each other, unless each has a store of its own
lint: unit
    blood lint
    shellcheck -x scripts/*.sh

# The unit tests again, with every use of memory and every race between threads checked
sanitizers: packages
    BLOOD_RT_NOCACHE=1 nice -n 5 blood --db build/store-three test mcp --asan --all-reaching --skip-tag vm-only
    BLOOD_RT_NOCACHE=1 nice -n 5 blood --db build/store-three test mcp --tsan --all-reaching --skip-tag vm-only

# What people outside compile: the programs of the last release, the examples in the docs, and mistakes that must be
# refused. Each builds a tree of its own. `nice`, because nothing waits for them and other checks measure time
[parallel]
previous: (compile "scripts/previous.sh") (compile "python3 scripts/manifest.py") (compile "scripts/refused.sh")

# Before the two checks that need it, because Git cannot fetch one tag twice at once
[private]
released:
    scripts/released.sh

[private]
compile command: packages released
    nice -n 10 {{command}}

# A server without the network, built as people outside would, and what the compiler has to refuse
stdio-edition: packages
    python3 scripts/permissions_test.py
    nice -n 10 scripts/stdio_edition.sh
    test -z "$(find build/stdio -name .git -print)"

# The real programs with every use of memory checked. Blood's ownership checker has gaps, and strangers talk to these
memory: packages
    scripts/memory.sh

# Two stores, so that two compilers can work at once. In each, what most checks wait for comes first
[parallel]
build: library others probe

[private]
server: (program "one" "conformance.server" server)

[private]
gate: server (program "one" "gate" "build/gate")

[private]
library: gate (program "one" "library" "build/library")

[private]
client: (program "two" "conformance.client" client)

[private]
tools: client (program "two" "tools" "build/tools")

[private]
hello: tools (program "two" "hello" "build/hello")

[private]
dice: hello (program "two" "dice" "build/dice")

# No check of `just test` runs these two, but they must build
[private]
others: dice (program "two" "notes" "build/notes") (program "two" "restart" "build/restart")

[private]
probe: packages
    scripts/probe.sh build/probe

[private]
program store name out: packages
    mkdir -p build
    blood --db build/store-{{store}} build {{name}}.main -o {{out}}

# Compares this SDK with the official Go, Rust and TypeScript ones. Leave the machine alone meanwhile
bench:
    mkdir -p build/bench
    blood build bench.server.main -o build/bench/blood
    cd bench/load && go build -o ../../build/bench/load .
    cd bench/go && go build -o ../../build/bench/go .
    cd bench/rust && CARGO_TARGET_DIR=../../build/bench/rust-target cargo build --release
    cd bench/ts && npm ci --ignore-scripts --no-audit --no-fund
    python3 bench/run.py

e2e-http: server
    python3 scripts/e2e.py {{server}} http

e2e-stdio: server
    python3 scripts/e2e.py {{server}} stdio
    python3 scripts/stdio_reuse.py {{server}} 1000

[parallel]
e2e-client: server client library
    python3 scripts/client_e2e.py {{client}} {{server}}
    python3 scripts/client_memo.py {{client}}
    python3 scripts/client_extensions.py {{client}} {{server}} build/library
    python3 scripts/client_browser.py {{client}}

[parallel]
e2e-client-stdio: server client tools
    python3 scripts/client_stdio.py {{client}} {{server}} build/tools

[parallel]
e2e-client-streams: (streams "client_streams") (streams "client_both")

[parallel, private]
streams name: server client
    python3 scripts/{{name}}.py {{client}} {{server}}

e2e-client-auth: client
    python3 scripts/client_extauth.py {{client}}

# Tools with pages
[parallel]
apps: client dice
    python3 scripts/apps.py build/dice {{client}}

tear-packages:
    cd tests/tear && npm ci --ignore-scripts --no-audit --no-fund --silent

# Random orders of overlapping actions. `cd tests/tear && npx tear test FILE --runs 1000` looks longer
[parallel]
tear: tear-server tear-tasks tear-webhooks tear-client properties

[parallel]
tear-server: (model "waits-http") (model "waits-stdio") (model "exchange") (model "connections")

[parallel]
tear-tasks: (model "tasks-model") (model "events") (model "races") (model "stop")

[parallel]
tear-webhooks: (model "webhooks-model") (model "backlog") (model "challenges")

[parallel]
tear-client: (client-model "sign-in") (client-model "pipe") (client-model "vault")

# A script of tests/tear/package.json
[parallel, private]
model name: server tear-packages
    npm --prefix tests/tear run {{name}}

[parallel, private]
client-model name: client tear-packages
    npm --prefix tests/tear run {{name}}

# What takes too long for every change: ten times the random orders and input, and what only shows after thousands of
# connections. Perhaps 10 minutes. Whatever it finds is a finding, also if the next run is green
nightly: build tear-packages events-suite
    just nightly-models
    RUNS=3000 npm --prefix tests/tear run properties
    python3 scripts/client_hostile.py {{client}} $(date +%s) 60
    npm --prefix tests/tear run many
    scripts/durable-mutation.sh
    scripts/test-events-build.sh

[parallel, private]
nightly-models: (long-model "waits-http" "250") (long-model "waits-stdio" "250") (long-model "exchange" "400") (long-model "connections" "400") (long-model "tasks" "200" "MCP_TASK_TTL_MS=2000") (long-model "events" "500" "MCP_TICK_MS=150") (long-model "webhooks" "250" "MCP_TICK_MS=50") (long-model "sign-in" "2000") (long-model "pipe" "400" "SOON_MS=1500") (long-model "vault" "1000")

[private]
long-model name runs env="":
    cd tests/tear && {{env}} npx tear test {{name}}.tear.ts --runs {{runs}}

# Random input for the functions that read what others wrote
[parallel]
properties: probe tear-packages
    npm --prefix tests/tear run properties

# A client among servers and authorization servers that mean harm
hostile: client
    python3 scripts/client_hostile.py {{client}}

# What an untrusted caller can reach or cost
[parallel]
security: (caller "http_edges") (caller "fallback") (caller "ports") (caller "capacity") (caller "cors") (caller "scopes") (caller "tokens") (caller "framing") (caller "callbacks") (caller "isolation") (caller "limits")

[private]
caller name: gate
    python3 tests/security/{{name}}.py build/gate

# A client that stops reading for a while is told what it missed
stalled: server
    python3 scripts/stalled_stream.py {{server}} 25

# The official MCP Inspector as a client. It is built on the TypeScript SDK
[parallel]
inspector: server hello dice
    scripts/inspector.sh {{server}} build/hello build/dice

conformance-client: client
    scripts/client.sh {{client}}

conformance: server
    scripts/conformance.sh {{server}}

[parallel]
events: server events-suite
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
