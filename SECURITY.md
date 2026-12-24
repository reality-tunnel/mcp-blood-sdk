# Security

Do not use this SDK in production yet. Blood is early pre-alpha, its ownership checker has known gaps, and its cryptography is unaudited.

Please report vulnerabilities privately through GitHub's "Report a vulnerability" button, not in an issue. Expect an answer within two business days. Vulnerabilities with a CVSS score of 7.0 or more are fixed within seven days.

## Limits to know about

- `mcp.http.Auth.Open` lets anyone in who can reach the port, and each of them can send bodies of `Config.max_body` on up to `Config.max_connections` connections. On a network, require credentials, and lower both to what you need. Bodies from callers that `Auth` refuses are not kept.
- Callers without a name share one budget for tasks. Named callers each have their own.
- What `caps` promise is checked by the compiler, and is no sandbox. They hold for packages from outside. For your own code and packages of the same workspace, what `main` provides decides. See [Without the network](docs/guide.md#without-the-network).
- A program that the client starts inherits any file descriptor your program holds open without close-on-exec.
