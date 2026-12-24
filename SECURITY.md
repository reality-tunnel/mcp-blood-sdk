# Security

Do not use this SDK in production yet. Blood is early pre-alpha, its ownership checker has known gaps, and its cryptography is unaudited.

Please report vulnerabilities privately through GitHub's "Report a vulnerability" button, not in an issue. Expect an answer within two business days. Vulnerabilities with a CVSS score of 7.0 or more are fixed within seven days.

## Limits to know about

- `mcp.http.Auth.Open` lets anyone in who can reach the port, and each of them can send bodies of `Config.max_body` on up to `Config.max_connections` connections. On a network, require credentials, and lower both to what you need. Bodies from callers that `Auth` refuses are not kept.
- Callers without a name share one budget for tasks. Named callers each have their own.
- A [`Fallback`](docs/guide.md#other-http-paths) is your own HTTP handler behind the checks of Host, Origin and `Auth`, and behind nothing else. `Options.rate` does not count its requests. Paths reach `access` and `handle` as they were sent, so `/a/../b`, `/a//b` and `/%61` are not `/b`, `/a/b` and `/a`: compare them exactly, and never join one to a directory. A route that `access` calls `.Public` takes bodies of `Config.max_body` from anyone. A page on another port of this machine, or of a listed origin, can send it a form.
- The optional `durable` package keeps what it stores in plain text: webhook signing secrets, callback URLs, and the arguments, answers and results of tasks. Whoever reads the directory or a backup of it has them. See [Operating the store](docs/guide.md#operating-the-store).
- A server with `durable` storage stops when a commit fails for good, and a store that cannot open its next file has no room for a commit. The HTTP server finds out the limit on open files and keeps callers to half of what is left after its own needs, and the store waits five seconds for a shortage to pass. What your own code opens comes out of the same limit: with a `file_limit` that is too high, or many files of your own, idle connections from callers without credentials can still use up the descriptors and stop the server that way. See [Open files](docs/guide.md#open-files).
- What `caps` promise is checked by the compiler, and is no sandbox. They hold for packages from outside. For your own code and packages of the same workspace, what `main` provides decides. See [Without the network](docs/guide.md#without-the-network).
- A program that the client starts inherits any file descriptor your program holds open without close-on-exec.
