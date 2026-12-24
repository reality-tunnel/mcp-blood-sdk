# Changelog

## Unreleased

- MCP Apps: tools can have pages. See `Tool.ui`, `ReadResult.page` and `Client.page`.
- Web pages can call a server that lists them in `allowed_origins` (CORS).
- Clients that speak only older revisions are told which one the server speaks.
- A task's `lastUpdatedAt` changes when its tool reports progress.
- Cancelling the task that runs an HTTP server stops the server.
- `Client.close` needs `std.sys.Clock`.
- Needs Blood 0.0.21. With it, a webhook endpoint may answer `204` with `Content-Length: 0`.

## 0.1.0 (2026-12-22)

The first version: servers and clients for protocol revision 2026-07-28, over Streamable HTTP and stdio, with the Tasks and Events extensions, and OAuth with its client credentials, enterprise-managed authorization, workload identity and DPoP extensions. Needs Blood 0.0.19.
