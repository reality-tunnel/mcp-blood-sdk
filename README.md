<img src="assets/demo.svg" alt="Someone in headphones sits backwards on a chair, chin in hand, with a mug, reading a Blood-style page about this SDK on a big monitor. A blood moon hangs over the city outside." width="100%">

# MCP Blood SDK

A [Model Context Protocol](https://modelcontextprotocol.io) SDK written in [Blood](https://blood-lang.org).

It implements protocol revision `2026-07-28`: servers and [clients](docs/guide.md#client) over Streamable HTTP and stdio, with the [Tasks](https://github.com/modelcontextprotocol/ext-tasks) and [Events](https://github.com/modelcontextprotocol/ext-events) extensions on both sides, tools with [pages](docs/guide.md#pages) ([MCP Apps](https://github.com/modelcontextprotocol/ext-apps)), [skills](docs/guide.md#skills), and OAuth. It passes every required server and client scenario of the [official conformance suite](https://github.com/modelcontextprotocol/conformance) 0.2.0 for that revision, and the [proposed Events scenarios](https://github.com/modelcontextprotocol/conformance/pull/521). See the [roadmap](ROADMAP.md).

> [!WARNING]
> Not for production. Blood itself is early pre-alpha. Its ownership checker, which is what keeps memory safe, has [known gaps](https://github.com/anomalyco/blood#readme), and its cryptography and TLS, which this SDK uses for signing in, for request state and for webhooks, are unaudited.

## A server

```blood
namespace hello

const ADD: str = r#"{
  "type": "object",
  "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
  "required": ["a", "b"]
}"#

layer Hello: mcp.Handler {
    fn info() -> mcp.Implementation { mcp.Implementation { name: "hello", version: "1.0.0" } }

    fn tools(_cx: mcp.Context) -> Vec<mcp.Tool> {
        [mcp.Tool { name: "add", description: "Adds two integers", input_schema: ADD }]
    }

    fn call_tool(_cx: mcp.Context, name: str, args: std.json.Value) -> mcp.ToolReply fails { mcp.RpcError } {
        if name != "add" { fail mcp.RpcError.invalid_params("Unknown tool: $name") }
        // The arguments already match the schema.
        let a = int_arg(args, "a")
        let b = int_arg(args, "b")
        let sum = std.i64.checked_add(a, b) catch { std.Overflow => return .Done(mcp.ToolResult.error("That sum is too large")) }
        .Done(mcp.ToolResult.text("$sum"))
    }
}

fn int_arg(args: std.json.Value, name: str) -> i64 {
    if args.get_view(name) is .Some(v) { v.as_i64() ?? 0 } else { 0 }
}

pub fn main() fails { std.sys.IoError, std.os.Errno } {
    provide { std.sys.Host, std.tasks.PoolTasks, mcp.Local, Hello } {
        mcp.stdio.serve(mcp.stdio.Config {})?
    }
}
```

To serve HTTP instead, provide `mcp.http.Auth.Open` as well and call `mcp.http.serve(mcp.http.Config { port: 3000 })`. When building from this branch, use `serve_on_host` to check the Linux [open-file limit](docs/guide.md#open-files) at startup. That helper is new since v0.3.0.

The [guide](docs/guide.md) covers every feature. [`examples/hello`](examples/hello/main.blood) is the server above, and [`examples/notes`](examples/notes/main.blood) uses most of the server side. [`examples/dice`](examples/dice/main.blood) has a page to roll its dice on, and [`examples/library`](examples/library/main.blood) serves skills. [`examples/tools`](examples/tools/main.blood) is a client.

## Install

You need Blood 0.0.21. Add the package to `package.blood`, with the permissions it and its dependencies use:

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

Then run `blood pkg lock`.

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
- `mcp.Local` keeps tasks, events and subscriptions in one process, where they do not survive a restart.
- A client gets the pages of MCP Apps and the rules for showing them, but showing them is up to your program.

## Speed

On an Apple M2, a small tool call over HTTP takes about 26 µs of CPU, against 85 µs with the official Rust SDK, 149 µs with TypeScript and 237 µs with Go. Slow tools keep up with the others too, as long as they use `.Wait`. See [the benchmark](bench/README.md).

## Project

[Contributing](CONTRIBUTING.md) · [How it is built](docs/architecture.md) · [Versioning and dependency policy](docs/policies.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Apache-2.0](LICENSE)
