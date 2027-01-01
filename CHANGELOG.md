# Changelog

## Unreleased

Breaking:

- Needs Blood 0.0.30. Install it with `blood toolchain install 0.0.30`, and run `blood pkg update`.

## 0.6.0 (2026-12-30)

Breaking:

- Needs Blood 0.0.28. Install it with `blood toolchain install 0.0.28`. Every `Grant` in your manifest now needs `source: .Blood`. Then run `blood pkg update`.
- Blood's HTTP client no longer brings its own TLS. Programs that provide `http.Client.Reactor`, `mcp.Webhooks.Send` or `durable.Services` also provide a TLS layer. `tls.Unaudited` is the one they used until now. It needs `Dep { name: "tls", source: .Blood, caps: [.Fs] }`.
- Servers with `mcp.Local` or `mcp.LocalWithWebhooks` need no change. Both bring `tls.Unaudited`.
- A function of your own that serves, and so names what it needs, now needs `mcp.Wires` instead of `std.sys.Net` and `std.sys.Poll`.

New:

- `mcp.Services` is `mcp.Local` without webhooks and TLS, for a server that [brings its own TLS](docs/guide.md#tls), such as AWS-LC.

## 0.5.0 (2026-12-27)

Breaking:

- Needs Blood 0.0.25. Install it with `blood toolchain install 0.0.25`, and run `blood pkg update`.

Fixed:

- A local server that never stops sending notifications no longer keeps a request going past `Config.total` or `Limits.total`.

## 0.4.0 (2026-12-24)

### Before upgrading from v0.3.0

- Generated [tool inputs and structs](docs/guide.md#tools) reject unknown properties. Remove extra keys before switching to derived schemas. Existing handwritten handlers still work. When a derived tool added with `Added` shares a name with a handwritten tool, its schema and implementation both take precedence.
- The [typed client](docs/guide.md#client) reports `Failure.Protocol` for incomplete results, incorrectly typed required fields and unknown content blocks. Return `content: []` for a successful tool call with no blocks. Use `Client.call` up front to inspect unmodeled results. Retrying a tool can repeat its side effects.
- **High-concurrency HTTP servers** should [set a file budget](docs/guide.md#open-files). With the default `file_limit`, startup checks up to 2,048 sockets. Even on hosts with a higher limit, that allows about 900 simultaneous connections. Above the cap, new requests receive HTTP 503. On Linux, use `serve_on_host` or `Config.for_host` to read the process limit.
- The example `tools` client now exits 3 when a tool reports `isError`. Client and RPC failures still exit 1.
- The hello and dice examples now treat `3.0` as an integer. If you copied their old `int_arg`, use `mcp.read<i64>(value)` and handle out-of-range values.
- Only for an `Events` layer of your own: `deliver` has a new second argument, `from`. Return false when the subscription is no longer at that cursor. Calls pass the `cursor` of the `Reader`.

### New

- `Events.emit_with_checkpoint` commits one [application checkpoint](docs/guide.md#saving-state-with-an-event) and its event together. Use `mcp.load_checkpoint` on restart.
- `ToolResult.arguments_rejected()` recognizes the [metadata](docs/guide.md#tools-by-hand) the SDK sets when validation rejects tool arguments before the implementation runs.
- `@derive(mcp.Tools)` turns a service into tools. `@derive(mcp.Schema)` generates schemas for structs and enums. Arguments arrive decoded. Test a handler directly with `Context.for_test` and `Context.close`.
- The [stdio edition](docs/guide.md#without-the-network) needs Clock, Random, Scheduler and Stdio, with no dependency grants. `scripts/permissions.py` checks a server's permissions. The edition has its own manifest and release script.
- [HTTP servers](docs/guide.md#http) can share a port with a fallback handler, report an assigned port before handling signals and budget open files across callers and outgoing fetches. Existing `serve` and `Server.run` keep their permission requirements.
- The optional [durable package](docs/guide.md#durable-storage) recovers tasks, events and webhook subscriptions after a process restart. It needs a private directory and one writer. Data is plaintext and a power cut can still lose data. A commit that finds no file descriptor or disk space is tried again for five seconds before the server stops.
- `ToolResult.both` pairs text with structured content. The client can [write complete JSON results](docs/guide.md#writing-results-as-json) for tools, resources and prompts. `Skill.file_uri` and `SkillBook.locate` map skill files to resource URIs and back.

### Reliability and performance

- `Events.report_gap` and the delivery loop no longer undo each other. A gap reported while events were being handed over could give a webhook a cursor past events that it had yet to accept, so that resuming there missed them, or send events again under new message ids. Streams could be moved back too.
- `EventLog.read` reports a gap and replays from the oldest retained position for unknown cursors, including after restart. On the wire a truncated poll gives a recovery cursor. Applications may see previously processed events again.
- The client counts task status retry delays against `Waiting.most`. A lost reply no longer lets a retry start after the wait has expired. A final poll or an in-flight request can still return a result.
- `subscriptions/listen` registers the listener before acknowledging it. Changes that arrive during the acknowledgment are queued and delivered afterward.
- A newly parked call can no longer take a queued signal from the call already waiting for it on the same transport.
- An answer to a waiting stdio call now releases its request ID before the client can reuse it. Malformed event positions fail before advancing the client's cursor.
- Moving request parameters and borrowing values during validation reduce copying. In isolated Linux HTTP comparisons against v0.3.0, CPU per call dropped 63% for a declared array of 1,500 rows, about 42% for a declared 64 KB escaped string and 28% for 8 KB. Small calls and 1 KB strings showed no meaningful gain. These figures describe the parsing and validation changes in isolation.

## 0.3.0 (2026-12-23)

New:

- `Context.require_scopes` tells clients which scopes an operation takes, and `Context.scopes` says what the caller's token allows.
- The client uses lists, resources and what a server says about itself again for as long as the server allows. See `Config.cache` and `Client.forget`.
- Every client method takes `Limits` for how long this one call may take.
- `Abilities.sampling_tools`.
- `mcp.http.Auth.Tokens` checks the access tokens of an OAuth authorization server.
- `Options.rate` limits how often each caller may call tools, and `RpcError.too_often` is for limits of your own.
- Tracing: `Context.trace` on the server, and `App.trace` on the client.
- Extensions of your own: `Handler.extensions` and `Handler.call_method`, `Config.extensions` and `Client.call`.
- The Skills extension: see `SkillBook`, `Handler.skills`, `Client.list_skills` and `Client.load_skill`.

Breaking:

- `mcp.http.Auth.check` returns a `Caller` and not a `str`. Write `mcp.http.Caller { name: "owner" }` for `"owner"`.
- The client fails a call whose result does not fit the output schema that `list_tools` declared, or for which `App.answer` filled in a form wrongly.
- The server refuses forms that do not fit their schema, drops answers to questions that were not asked, and does not send a prompt with tools to clients that cannot use them. Handlers need not change.
- The package has new dependencies, all from Blood itself. Run `blood pkg lock` again.

## 0.2.0 (2026-12-23)

New:

- MCP Apps: tools can have pages. See `Tool.ui`, `ReadResult.page` and `Client.page`.
- Web pages can call a server that lists them in `allowed_origins` (CORS).

Breaking:

- Needs Blood 0.0.21. Install it with `blood toolchain install 0.0.21`, and run `blood pkg lock` again.
- `Client.close` needs `std.sys.Clock`. Add it to the `needs` of functions that call it. `std.sys.Host` provides it.
- Cancelling the task that runs an HTTP server now stops the server. Before, that did nothing. To keep a server running, do not cancel its task.

Fixed:

- Clients that speak only older revisions are told which one the server speaks.
- A task's `lastUpdatedAt` changes when its tool reports progress.
- A webhook endpoint may answer `204` with `Content-Length: 0`. The event is no longer sent again.

## 0.1.0 (2026-12-22)

The first version: servers and clients for protocol revision 2026-07-28, over Streamable HTTP and stdio, with the Tasks and Events extensions, and OAuth with its client credentials, enterprise-managed authorization, workload identity and DPoP extensions. Needs Blood 0.0.19.
