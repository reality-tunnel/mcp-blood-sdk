# Changelog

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
