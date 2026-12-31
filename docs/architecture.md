# How the SDK is built

For people who want to change it. To use it, read the [guide](guide.md).

## The way of a request

```mermaid
flowchart LR
    C([client]) --> T["transport<br/>http.blood, stdio.blood"]
    T -->|Call| A["admission<br/>dispatch/admit.blood"]
    A -->|Context| M["method<br/>dispatch.blood"]
    M --> H([your Handler])
    H -->|result| T
    H -->|.Wait| P["parking<br/>waits/"]
    P -->|runs it again| M
```

1. A transport turns bytes into a `Call`: the method, its parameters, and who is calling.
2. `mcp.answer` checks it and runs the method. What a handler reports on the way goes to the client through a channel of `Frame`s.
3. `answer` returns an `Outcome`. The call was `.Answered`, it is `.Held` because it stays open, or it was `.Dropped` because the client left.

Both transports do only this much, so a feature that works over one works over the other.

A stdio client can reuse a request ID as soon as it reads the answer. Each job gets a fresh internal key before a worker sees it. The resumer queues that key for removal before sending the final frame, even if the original worker has yet to record the wait. A late worker can only touch its own key. Over HTTP, each call has its own output channel and the keeper reads it when the key arrives, so the resumer sends the frame first.

## Threads

A handler blocks its thread, and a process has a few hundred at most. So threads go to requests that are running, and to nothing else.

| Thread | How many | What it does |
|---|---|---|
| main | 1 | Accepts connections, and starts workers while requests queue |
| worker | up to about 200 | Reads a request, runs its handler, writes the answer |
| keeper | 1 | Holds every other connection: idle, half-received, streaming, or waiting |
| driver | 1 | Holds every call that returned `.Wait`, with its timers and sockets |
| resumer | up to `Options.wait_workers` | Runs a handler again once its wait is over |
| task, event and webhook workers | see `Options` | Run beside the requests |

An answer belongs to its worker until 20 ms have passed. Then the keeper helps: it sends what the handler has reported, and notices if the client leaves. The two take turns through the lock in `http/exchange.blood`. The worker must take the exchange back before it closes the channel, or the keeper would think the answer complete.

## Where things are

Files that belong together form a folder, beside a file of the same name that holds what is public.

| Path | What it holds |
|---|---|
| `mcp/handler.blood`, `context.blood`, `options.blood` | What a server author sees |
| `mcp/protocol/` | JSON-RPC, the types and their encoding, headers, JSON Schema |
| `mcp/typed.blood`, `typed/` | `@derive(mcp.Tools)` and `@derive(mcp.Schema)`. The derivers run while compiling, and `typed/values.blood` is what their code calls |
| `mcp/dispatch.blood`, `dispatch/` | Every method, and what is checked before it |
| `mcp/tasks.blood`, `events.blood`, `waits.blood`, `hub.blood` | A service each. Except for the hub, its in-memory layer is in the folder |
| `mcp/apps.blood` | Pages of tools: their types, and what of `_meta` they use |
| `mcp/trace.blood`, `extensions.blood` | Trace context, and extensions that the SDK does not know |
| `mcp/skills.blood`, `skills/` | Skills: their entries and methods, and the book that makes entries from files |
| `mcp/http.blood`, `http/`, `stdio.blood` | The transports. `http/tokens.blood` and `keys.blood` check access tokens |
| `mcp/client.blood`, `client/` | The client. Signing in is in `client/auth/` |
| `mcp/stdio_only/` | What stands in for the network in the edition for stdio, and that edition's manifest |

What one process keeps is always a service: `TaskStore`, `EventLog`, `Events`, `Hub`, `Waits`. To keep it in a database instead, write another layer for that service. The optional `durable` package uses the same state machines under `TaskStore.Stored`, `EventLog.Stored` and `Events.Stored`. The three services have no operation for restoring state, and observing their public calls would miss private data like generated delivery ids and mappings from question keys. Instead, a small `Journal` service loads records when a layer opens and accepts atomic batches while its mutex is held. The memory bundles disable it. The five existing service interfaces are unchanged.

The exclusive store lock makes each in-memory table the only current view of its keys. Quota check, insertion and commit are one transaction under its mutex. The service never releases the mutex with uncommitted state. Task creation and completion are separate visible changes. No write is needed to dequeue, report progress, or claim an outgoing message. For an event, append, any eviction and an optional application checkpoint share a batch. The log mutex covers the commit and the update of the in-memory ring. Only then does the event layer wake subscribers. Each new event binds its cursor position to the writer’s random id. A restart keeps the ids of surviving positions, including the lower bound after eviction. Positions reused after rollback get the new writer’s id, so a stale cursor reports a gap. For a webhook, advancing the cursor and queueing the message share a record. Streams, listeners and parked sockets are local. A failed commit stops the process. Reopening recovers the committed state.

## Two editions

The tag `vX.Y.Z-stdio` is for servers that use only stdio, and whose compiler should refuse them a network. It has the same files as `vX.Y.Z`, except that `mcp/stdio_only/manifest.txt` has taken the place of `mcp/package.blood`. That manifest leaves out (`unloaded`) everything that needs `http`, `tls`, `jwt`, files or a poller, and loads `stdio_only/` instead:

| With the network | For stdio | What differs |
|---|---|---|
| `waits/fetches.blood`, `waits/flights.blood` | `stdio_only/waits.blood` | The kinds of wait, and how the driver sleeps |
| `events/post.blood` | `stdio_only/post.blood` | Sending webhooks, which the other refuses |
| `skills/load.blood`, `http/`, `client/` | nothing | |

Both sides declare the same private names, and everything else is shared: there is one dispatcher, one validator and one parser. `mcp.Wires` is the bundle of services that waiting needs, so that signatures are the same in both.

It is done this way because of what Blood 0.0.21 allows. A package from outside may only declare names below its own, and nothing can be exported again under another name, so a package `mcp.core` would have renamed `mcp.Handler` and everything else. And two manifests cannot share files within one commit, because a folder with a `package.blood` is invisible to the package around it.

- **New files** that need the network, files or processes go into the `unloaded` list of `stdio_only/manifest.txt`. `scripts/stdio_edition.sh` fails if one is forgotten.
- `std.sys.Poll`, and so `std.sys.Waker`, costs one of `.Net`, `.Fs`, `.Process` and `.Tty`. Shared code uses `Bell` instead.
- **A release** needs both tags. `scripts/stdio_tag.sh vX.Y.Z` makes the second from the first, and refuses if more than the manifest would differ.

## Rules that are easy to break

- **Numbers.** An overflow ends the process. Settings are `std.time.Duration`, and `mcp.span_ns` turns them into something safe to add to a clock. Never subtract the clock readings of two threads: either can be the later one.
- **Names from outside.** Blood's `Map` can be slow for keys that an attacker picked. Use `std.SecureMap`, or a list with a limit.
- **Check and act together.** Counting under one lock and adding under another lets two callers through. So limits are checked where the entry is added.
- **Text from the other side** goes through `mcp.client.printable` before it is shown.
- **Public types.** Give one a private field that has to be released, such as a lock, and programs that copy or drop it no longer compile. Return what you own, and not a view into something: Blood infers what a view borrows from, so a change inside the function can break its callers.
- **A new function of `Handler`** also goes into `typed/forward.blood`, or the layer `Added` would not pass it on. The compiler says so if you forget.
- **A refresh token works once.** `Vault.take_turn` keeps programs that share a vault from using the same one.

## Security limits

- `mcp.http.Auth.Open` lets anyone in who can reach the port, and each of them can send bodies of `Config.max_body` on up to `Config.max_connections` connections. On a network, require credentials, and lower both to what you need. Bodies from callers that `Auth` refuses are not kept.
- Callers without a name share one budget for tasks. Named callers each have their own.
- A [`Fallback`](guide.md#other-http-paths) is your own HTTP handler behind the checks of Host, Origin and `Auth`, and behind nothing else. `Options.rate` does not count its requests. Paths reach `access` and `handle` as they were sent, so `/a/../b`, `/a//b` and `/%61` are not `/b`, `/a/b` and `/a`: compare them exactly, and never join one to a directory. A route that `access` calls `.Public` takes bodies of `Config.max_body` from anyone. A page on another port of this machine, or of a listed origin, can send it a form.
- The optional `durable` package keeps what it stores in plain text: webhook signing secrets, callback URLs, and the arguments, answers and results of tasks. Whoever reads the directory or a backup of it has them. See [Operating the store](guide.md#operating-the-store).
- A server with `durable` storage stops when a commit fails for good, and a store that cannot open its next file has no room for a commit. The HTTP server finds out the limit on open files and keeps callers to half of what is left after its own needs, and the store waits five seconds for a shortage to pass. What your own code opens comes out of the same limit: with a `file_limit` that is too high, or many files of your own, idle connections from callers without credentials can still use up the descriptors and stop the server that way. See [Open files](guide.md#open-files).
- What `caps` promise is checked by the compiler, and is no sandbox. They hold for packages from outside. For your own code and packages of the same workspace, what `main` provides decides. See [Without the network](guide.md#without-the-network).
- A program that the client starts inherits any file descriptor your program holds open without close-on-exec.

## How it is tested

| Where | What it finds |
|---|---|
| `*_tests.blood` | Mistakes in one function, with a clock that the test controls |
| `scripts/*.sh` | Departures from the protocol, with the official conformance suites |
| `scripts/*.py` | Mistakes in the real programs, end to end, and what hostile servers can do to a client |
| `tests/security/` | What hostile callers can do to a server |
| `tests/tear/*.tear.ts` | Races: random orders of overlapping actions |
| `tests/tear/properties.test.ts` | Mistakes in parsers and the schema validator, with random input and a reference to compare with |
| `just memory` | Uses of memory after it was released, in the real programs, with Blood's `--asan` |
| `scripts/stdio_edition.sh` | A dependency or tool that gets more than its server was granted, and whatever only breaks the edition for stdio |
| `tests/outside/` | Types that programs outside can no longer copy, drop or share |
| `scripts/previous.sh` | Changes that break the example programs of the last release |
| `scripts/refused.sh` | Mistakes with derived tools that compile, or that the compiler does not explain |
| `just nightly` | The same models with ten times as many random orders, 10,400 connections of which none may stay counted, and a planted bug in the durable store |

`just durable` runs the restart checks and the task and event scenarios with a private journal per server. Its webhook backlog check uses the model's 50 ms tick. The in-memory check uses 5 ms. Each tick publishes seven events. Both checks require 100 distinct attempts during an outage, deliveries spanning more than 400 sequence numbers after recovery, no duplicate or lost pending messages and no gap. Run `MCP_BACKLOG_TICK_MS=5 just durable` to stress the journal at the higher rate. On busy disks the producer can outrun delivery and exhaust the bounded replay log. Test the expected event rate and outage length on the deployment filesystem.

`just events-suite` fetches the pinned commit in a temporary bare repository and exports it to `build/events-<commit>`. The cache contains plain files so checkout tools see only the SDK repository. Run `scripts/test-events-build.sh` to check a cold build and a second run with Git transfers disabled. The old `build/events-suite` checkout, if present, is left alone.

### Rules for tests

- **See it fail first.** Plant the bug that a new test, model or script is for in a copy.
- **No fixed ports.** The conformance server and `gate` take port 0 and say which port they got once it is bound: `scripts/servers.py`, `scripts/server.sh`, `Server` in `tests/security/probe.py` and `startHttp` in `tests/tear/server.ts` read it. A program that cannot do that gets a port from `free_port()`, which keeps other tests away from it. This is why several suites can run on one machine.
- **Wait for what you need, with a limit.** A fixed pause is right only if nothing must happen meanwhile, or if the time is what is tested.
- **No check may depend on how fast the machine is.** Time limits are tested on `std.sys.Clock.Test`, which only the test moves. That something holds nobody up is shown by holding it open meanwhile, as `Upstream.held` in `scripts/e2e.py` does. If a clock is all there is, the mistake must take many times longer than the limit. A limit against hanging can be long.
- **Run side by side what waits.** `together()` in `scripts/together.py` runs the parts of a script at the same time and says how long each took. A part needs servers and files of its own.
- **A failure under load is a finding until it is explained.** One of them was a change notification that the SDK lost.

`just test` starts each check as soon as the program it needs is built, so its recipes depend on `server`, `client` or `gate` and not on `build`. Two Blood commands at once interrupt each other unless each has a store of its own (`blood --db`). `build/store-one` and `build/store-two` hold the programs, `build/store-three` the sanitizers.
