<img src="assets/demo.svg" alt="Someone in headphones sits backwards on a chair, chin in hand, with a mug, reading a Blood-style page about this SDK on a big monitor. A blood moon hangs over the city outside." width="100%">

# MCP Blood SDK

A [Model Context Protocol](https://modelcontextprotocol.io) SDK written in [Blood](https://blood-lang.org).

It implements protocol revision `2026-07-28`: servers and [clients](docs/guide.md#client) over Streamable HTTP and stdio, with the [Tasks](https://github.com/modelcontextprotocol/ext-tasks) and [Events](https://github.com/modelcontextprotocol/ext-events) extensions on both sides, tools with [pages](docs/guide.md#pages) ([MCP Apps](https://github.com/modelcontextprotocol/ext-apps)), [skills](docs/guide.md#skills), and OAuth. It passes every required server and client scenario of the [official conformance suite](https://github.com/modelcontextprotocol/conformance) 0.2.0 for that revision, and the [proposed Events scenarios](https://github.com/modelcontextprotocol/conformance/pull/521). See the [roadmap](ROADMAP.md).

> [!WARNING]
> Not for production. Blood itself is early pre-alpha. Its ownership checker, which is what keeps memory safe, has [known gaps](https://github.com/anomalyco/blood#readme), and its cryptography and TLS, which this SDK uses for signing in, for request state and for webhooks, are unaudited.

## A server

This example uses the unreleased SDK in this checkout. With Blood 0.0.21, run `blood pkg fetch` and `blood run hello.main` from the repository root. The server reads MCP messages on standard input. To use the published SDK in a separate project, see [Install](#install).

```blood
namespace hello

@derive(mcp.Tools)
shareable service Sums {
    /// Adds two integers
    fn add(a: i64, b: i64) -> i64 fails { mcp.ToolError } {
        std.i64.checked_add(a, b) catch { std.Overflow => fail mcp.ToolError { text: "That sum is too large" } }
    }
}

layer Live: Sums {}

pub fn main() fails { std.sys.IoError, std.os.Errno } {
    provide { std.sys.Host, std.tasks.PoolTasks, mcp.Local, Live, Sums.Server(mcp.Implementation { name: "hello", version: "1.0.0" }) } {
        mcp.stdio.serve(mcp.stdio.Config {})?
    }
}
```

The SDK derives the schema and decodes the arguments. For HTTP, add `mcp.http.Auth.Open` to the providers and replace the call to `mcp.stdio.serve` with `mcp.http.serve_on_host(mcp.http.Config { port: 3000 })`. This checks the Linux [open-file limit](docs/guide.md#open-files). Try a [curl request](docs/guide.md#try-a-request).

The [guide](docs/guide.md) covers both transports. Start with [hello](examples/hello/main.blood) for tools, [notes](examples/notes/main.blood) for shared state, [restart](examples/restart/main.blood) for persistent tasks and a health check, or [tools](examples/tools/main.blood) for a client. [Dice](examples/dice/main.blood) includes an app page and [library](examples/library/main.blood) serves skills.

## Install

The standalone manifests below pin **v0.3.0** and use Blood 0.0.21. That release predates derived tools, the stdio edition, durable storage and the HTTP helpers above. See the [unreleased changes](CHANGELOG.md#unreleased) before upgrading, especially the stricter checks on client results and generated schemas.

### Standalone server

Copy [the v0.3.0 hello server](https://github.com/reality-tunnel/mcp-blood-sdk/blob/v0.3.0/examples/hello/main.blood) to `main.blood` in a new directory. Save this as `package.blood` beside it.

```blood
Package {
    name: "app"
    entry: "hello.main"
    deps: [
        Dep {
            name: "mcp"
            source: .Git { url: "https://github.com/reality-tunnel/mcp-blood-sdk", tag: "v0.3.0", path: "mcp" }
            caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio]
        }
    ]
    grants: [
        Grant { via: ["mcp", "http"], caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
        Grant { via: ["mcp", "http", "schedule"], caps: [.Clock] }
        Grant { via: ["mcp", "http", "tls"], caps: [.Fs] }
        Grant { via: ["mcp", "http", "tls.io"], caps: [.Fs, .Net] }
    ]
}
```

Run `blood pkg lock` and `blood build hello.main -o hello`. The [stdio edition](docs/guide.md#without-the-network) in this checkout uses four permissions and no grants. The manifests on this page use the full package.

### Standalone client

Copy [the tools client](examples/tools/main.blood) into a new directory as `main.blood`. Save this beside it as `package.blood` and run `blood pkg lock`, then `blood build tools.main -o tools`.

```blood
Package {
    name: "tools"
    entry: "tools.main"
    deps: [
        Dep { name: "http", source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
        Dep {
            name: "mcp"
            source: .Git { url: "https://github.com/reality-tunnel/mcp-blood-sdk", tag: "v0.3.0", path: "mcp" }
            caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio]
        }
    ]
    grants: [
        Grant { via: ["http", "schedule"], caps: [.Clock] }
        Grant { via: ["http", "tls"], caps: [.Fs] }
        Grant { via: ["http", "tls.io"], caps: [.Fs, .Net] }
    ]
}
```

The client uses `http` directly. Its permissions belong on the `Dep`, and grants for its dependencies start at `["http", ...]`. The same applies to servers that import `http` themselves.

## Limits

- Connections are cheap: `Config.max_connections` defaults to 10,000. So are slow tools that return [`.Wait`](docs/guide.md#waiting-without-a-thread) while they sleep or call another service. A handler that blocks is not: it holds a thread, and a process can run about 210 of those at once. The rest wait in line.
- HTTP is unencrypted and binds IPv4 only. Put a TLS proxy in front of anything that is not local.
- `mcp.Local` keeps tasks, events and subscriptions in one process, where they do not survive a restart. The optional [durable package](docs/guide.md#durable-storage) keeps them on disk for a single server.
- A client gets the pages of MCP Apps and the rules for showing them, but showing them is up to your program.

## Speed

In the [published benchmark](bench/README.md) on an Apple M2, a small tool call over HTTP takes about 26 µs of CPU, against 85 µs with the official Rust SDK, 149 µs with TypeScript and 237 µs with Go. Slow tools keep up with the others too, as long as they use `.Wait`.

## Project

[Contributing](CONTRIBUTING.md) · [How it is built](docs/architecture.md) · [Versioning and dependency policy](docs/policies.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Apache-2.0](LICENSE)
