# Security

Do not use this SDK in production yet. Blood is early pre-alpha, its ownership checker has known gaps, and its cryptography is unaudited.

Please report vulnerabilities privately through GitHub's "Report a vulnerability" button, not in an issue. Expect an answer within two business days. Vulnerabilities with a CVSS score of 7.0 or more are fixed within seven days.

## Limits to know about

- `mcp.http.Auth.Open` lets anyone in who can reach the port, and each of them can send bodies of `Config.max_body` on up to `Config.max_connections` connections. On a network, require credentials, and lower both to what you need. Bodies from callers that `Auth` refuses are not kept.
- Callers without a name share one budget for tasks. Named callers each have their own.
- A [`Fallback`](docs/guide.md#other-http-paths) is your own HTTP handler behind the checks of Host, Origin and `Auth`, and behind nothing else. `Options.rate` does not count its requests. Paths reach `access` and `handle` as they were sent, so `/a/../b`, `/a//b` and `/%61` are not `/b`, `/a/b` and `/a`: compare them exactly, and never join one to a directory. A route that `access` calls `.Public` takes bodies of `Config.max_body` from anyone. A page on another port of this machine, or of a listed origin, can send it a form.
- The optional `durable` package keeps what it stores in plain text: webhook signing secrets, callback URLs, and the arguments, answers and results of tasks. Whoever reads the directory or a backup of it has them. See [Operating the store](docs/guide.md#operating-the-store).
- A server with `durable` storage stops when a commit fails, and a commit fails when the store cannot open its next file. If the server does not know its limit on open files, idle connections from callers without credentials can use up every descriptor and stop it that way. Use `serve_on_host` or `Config.for_host` on Linux, and set `Config.file_limit` yourself elsewhere, or keep `max_connections` well below the limit of the process.
- What `caps` promise is checked by the compiler, and is no sandbox. They hold for packages from outside. For your own code and packages of the same workspace, what `main` provides decides. See [Without the network](docs/guide.md#without-the-network).
- A program that the client starts inherits any file descriptor your program holds open without close-on-exec.
