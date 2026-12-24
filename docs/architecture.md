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
| `mcp/dispatch.blood`, `dispatch/` | Every method, and what is checked before it |
| `mcp/tasks.blood`, `events.blood`, `waits.blood`, `hub.blood` | A service each. Except for the hub, its in-memory layer is in the folder |
| `mcp/apps.blood` | Pages of tools: their types, and what of `_meta` they use |
| `mcp/trace.blood`, `extensions.blood` | Trace context, and extensions that the SDK does not know |
| `mcp/skills.blood`, `skills/` | Skills: their entries and methods, and the book that makes entries from files |
| `mcp/http.blood`, `http/`, `stdio.blood` | The transports. `http/tokens.blood` and `keys.blood` check access tokens |
| `mcp/client.blood`, `client/` | The client. Signing in is in `client/auth/` |

What one process keeps is always a service: `TaskStore`, `EventLog`, `Events`, `Hub`, `Waits`. To keep it in a database instead, write another layer for that service. Nothing else has to change.

## Rules that are easy to break

- **Numbers.** An overflow ends the process. Settings are `std.time.Duration`, and `mcp.span_ns` turns them into something safe to add to a clock. Never subtract the clock readings of two threads: either can be the later one.
- **Names from outside.** Blood's `Map` can be slow for keys that an attacker picked. Use `std.SecureMap`, or a list with a limit.
- **Check and act together.** Counting under one lock and adding under another lets two callers through. So limits are checked where the entry is added.
- **Text from the other side** goes through `mcp.client.printable` before it is shown.
- **Public types.** Give one a private field that has to be released, such as a lock, and programs that copy or drop it no longer compile. Return what you own, and not a view into something: Blood infers what a view borrows from, so a change inside the function can break its callers.
- **A refresh token works once.** `Vault.take_turn` keeps programs that share a vault from using the same one.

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
| `tests/outside/` | Types that programs outside can no longer copy, drop or share |
| `scripts/previous.sh` | Changes that break the example programs of the last release |

`just events-suite` fetches the pinned commit in a temporary bare repository and exports it to `build/events-<commit>`. The cache contains plain files so checkout tools see only the SDK repository. Run `scripts/test-events-build.sh` to check a cold build and a second run with Git transfers disabled. The old `build/events-suite` checkout, if present, is left alone.

A new model or script should be seen to fail first: plant the bug it is for in a copy.
