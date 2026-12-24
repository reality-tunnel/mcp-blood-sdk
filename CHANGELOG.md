# Changelog

## Unreleased

New:

- An edition for servers that only use stdio, as a second tag of each release: `vX.Y.Z-stdio`. It builds without `.Net`, `.Fs`, `.Process` and `.Env`, and without `grants`. See [Without the network](docs/guide.md#without-the-network).
- `scripts/permissions.py` shows what a server and its dependencies may do, and whether the program fits that.
- `@derive(mcp.Tools)` makes tools of a service, and `@derive(mcp.Schema)` makes a schema of a struct or an enum. Arguments arrive as the types you wrote. Handlers that write their schemas by hand work as before.

Fixed:

- The hello and dice examples read an integer written as `3.0` as if it were not there. If you copied `int_arg` from them, use `mcp.read<i64>(value)`.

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
