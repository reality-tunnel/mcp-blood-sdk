# Guide

This guide follows the checkout. The [installation examples](../README.md#install) pin the latest release, v0.6.0. The [changelog](../CHANGELOG.md) has upgrade notes.

## A complete server

Here is [hello](../examples/hello/main.blood) in full. The tool adds two integers and reports overflow to the caller. The derived `Sums.Server` supplies the handler. The last line inside `provide` starts the server over stdio.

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

From the repository root, build it with Blood 0.0.28 and send one request. Look for `42` in the first text block.

```sh
blood pkg fetch
mkdir -p build
blood build hello.main -o build/hello
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"add","arguments":{"a":19,"b":23},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}' | build/hello
```

For [HTTP](#http), add `mcp.http.Auth.Open` to the providers and replace `mcp.stdio.serve(mcp.stdio.Config {})?` with `mcp.http.serve_on_host(mcp.http.Config { port: 3000 })?`.

A server is a layer for the `mcp.Handler` service. Only `info` is required. Every other operation has a default, and `capabilities` says which ones to offer: a method whose capability is off answers "method not found". By default only tools are on.

[`examples/notes`](../examples/notes/main.blood) shows most of what follows working together.

## State

Requests run at the same time on several threads, one for each. A process can run about 210 handlers at once, and thousands more can [wait](#waiting-without-a-thread). Keep anything that changes in a `std.sync.Mutex` inside the layer:

```blood
layer Notes: mcp.Handler needs { mcp.Hub } {
    let all: std.sync.Mutex<Map<str, str>> = std.sync.Mutex.new(Map.new<str, str>())
    // ...
}
```

The protocol has no sessions. Do not infer anything from earlier requests, even on the same connection. If calls must share something, return an identifier from one tool and accept it in the next.

### Testing a handler

Call a handler directly with a test context. It starts with an anonymous caller and no capabilities. Set fields such as `principal`, `scopes` and `state` to exercise a particular case.

```blood
test "the server offers tools" {
    provide { Live, Sums.Server(mcp.Implementation { name: "hello", version: "1" }) } {
        let cx = mcp.Context.for_test()
        defer mcp.Context.close(move cx)
        assert !mcp.Handler.tools(cx).is_empty()
    }
}
```

Pass input responses and wakeups to simulate a later call, for example `mcp.Context.for_test(.Null, .Some([.Slept]))`. Notifications are discarded. Calling the handler directly skips transport, schema, authorization and request-state checks. Close only contexts you create yourself.

## Tools

A service with `@derive(mcp.Tools)` is a set of tools. Each function is one: its doc comment is the description, its parameters are the arguments, and what it returns is the result. The schemas are made from the types while compiling.

```blood
/// How to order what was found
@derive(mcp.Schema)
enum Sort { Newest, BestMatch }

@derive(mcp.Schema)
struct Search {
    /// What to look for
    @mcp.Schema(min_len: 1)
    words: str,
    limit: u32 = 20,
    sort: Option<Sort>,
}

@derive(mcp.Schema)
struct Found { titles: Vec<str>, more: bool }

@derive(mcp.Tools)
shareable service Library {
    /// Searches the library
    @mcp.tool(read_only: true)
    fn search(query: Search) -> Found fails { mcp.ToolError };

    /// Lends a book
    @mcp.params(days: "For how long. A week if left out")
    fn lend(cx: mcp.Context, title: str, days: Option<u8>) -> str;
}

layer Shelves: Library { ... }
```

A server that has only tools is then complete: `provide { Shelves, Library.Server(mcp.Implementation { name: "library", version: "1.0.0" }) }`. For one with resources, prompts or anything else, write a `Handler` without `tools` and `call_tool`, and put the tools beside it: `provide { Books, Shelves, Library.Added }`. One layer can be both, `layer Books: mcp.Handler, Library`, and then they share its state. `Added` also turns on the capabilities that the tools need. If the handler beside it has a tool of the same name, the added one takes its place, in the list as well as when called. A function whose body is in the service needs none in the layer, as in [`examples/hello`](../examples/hello/main.blood).

What a function returns decides what the client gets:

| Return | The client gets |
|---|---|
| `str`, a number or a `bool` | Text |
| A struct with `@derive(mcp.Schema)` | Structured content, with an output schema |
| `mcp.Said<T>` of such a struct | The same, with your own text for the model instead of the JSON |
| Nothing | "Done" |
| `mcp.ToolResult` or `mcp.ToolReply` | What you put in, such as images or a question |

`fail mcp.ToolError { text }` tells the model about something it could fix. `fail mcp.RpcError` is for a request that was wrong in itself, and the model does not see it.

A parameter of type `mcp.Context` is not an argument. If the only other parameter is a struct, its fields are the arguments. That is the way to give them defaults, because a derive cannot see those of parameters. `@mcp.tool(..)` sets a `name`, a `title`, hints such as `read_only`, `task`, and the `page`.

| Type | Schema |
|---|---|
| `str`, `bool`, `f64` | `string`, `boolean`, `number` |
| `i64`, `i32`, `u64` to `u8` | `integer` with the limits of the type |
| `type Percent = u64 where self <= 100` | The limits of its rule. A rule that is not a comparison with a number does not compile |
| `Option<T>`, or a field with a default | Not required. The default is in the schema if it is a literal |
| `Vec<T>` | `array` |
| An enum without payloads | `enum` of its names in snake_case |
| A struct | `object` that refuses other properties |
| `std.json.Value` | Anything |

**When moving from handwritten schemas**, check clients for extra keys. Generated tool inputs and nested structs set `additionalProperties: false`. The server returns a tool error naming the unknown field before running the handler. If callers depend on accepting arbitrary keys, keep a handwritten schema or model that field as `std.json.Value`.

On a field, `@mcp.Schema(..)` takes `name`, `title`, `min`, `max`, `min_len`, `max_len`, `pattern`, `format`, `unique` and `header`. Maps, enums with payloads and types that contain themselves do not compile. Take a `std.json.Value` for those.

The same types work elsewhere: `mcp.form<T>(message)` asks the user for one and `cx.form<T>(key)` reads it, `mcp.schema_of<T>()` is the schema for an event type, `mcp.read<T>(value)` reads any other JSON, and `mcp.json_of(x)` writes an event's data.

### Tools by hand

If the tools are only known when the server runs, `Handler.tools` lists them and `Handler.call_tool` runs one. `input_schema` is JSON Schema text. The SDK checks arguments against it first and tells the model what is wrong, so `call_tool` only sees valid arguments. Read numbers with `mcp.read<i64>(value)`: `1.0` is a valid integer in JSON Schema, and `Value.as_i64` does not read it.

| To say | Return |
|---|---|
| Here is some text | `.Done(mcp.ToolResult.text("..."))` |
| Here is data matching `output_schema` | `.Done(mcp.ToolResult.json("{...}"))` |
| A summary plus separate data | `.Done(mcp.ToolResult.both("Two rows", r#"{"rows":[1,2]}"#))` |
| That failed, and the model could fix it | `.Done(mcp.ToolResult.error("..."))` |
| The request itself was wrong | `fail mcp.RpcError.invalid_params("...")` |
| I need something from the user first | `.NeedInput(...)`, see [Asking for input](#asking-for-input) |

Both an argument rejection and a handler’s `ToolResult.error` set `isError`. When the SDK rejects a call against the input schema or cannot decode the derived arguments, it sets `result._meta["io.github.reality-tunnel.mcp-blood-sdk/errorReason"]` to `"invalid_arguments"`. A Blood client can check `result.arguments_rejected()`. A missing marker leaves the cause unknown, especially with older servers. A server controls its own metadata, so never rely on this marker alone to decide that retrying is safe.

If a tool has an `output_schema`, a result that does not match it becomes an internal error.

Results can mix kinds of content. Images and audio take raw bytes:

```blood
.Done(mcp.ToolResult { content: [
    mcp.Content.text("A chart:"),
    mcp.Content.image(png_bytes, "image/png"),
    mcp.Content.audio(wav_bytes, "audio/wav"),
    mcp.Content.link(mcp.Resource { uri: "file:///data.csv", name: "data.csv" }),
    mcp.Content.embedded(mcp.ResourceContents { uri: "note:///a", body: .Text("...") }),
] })
```

### Schemas

The validator covers JSON Schema 2020-12, the only dialect supported. A schema that names another dialect, or refers to anything outside itself, is an error, and nothing is ever downloaded. `format` is not checked. `$dynamicRef` is treated as `$ref`, and `$id` does not change how references resolve.

### Header parameters

Mark a property with `"x-mcp-header": "Region"`, or a field with `@mcp.Schema(header: "Region")`, and HTTP clients repeat it in the `Mcp-Param-Region` header, where a proxy can see it. The SDK refuses requests whose headers and body disagree.

## Resources

Turn on `resources`. `resources` lists what exists, `resource_templates` describes families of URIs, and `read_resource` answers for both. For a URI you do not know, `fail mcp.RpcError.resource_not_found(uri)`.

## Prompts

Turn on `prompts`. The SDK checks that required arguments are present before calling `get_prompt`.

## Completions

Turn on `completions`. `complete` suggests values for a prompt argument or a template variable. `request.resolved` holds the arguments already filled in. At most 100 values are sent.

## Asking for input

A handler cannot wait for the user. It returns what it needs, and the client sends the whole request again with the answers. Look for the answer first, and ask if it is missing:

```blood
let .Some(form) = cx.form<Confirm>("confirm") else {
    return .NeedInput(mcp.InputRequired {
        requests: [mcp.InputRequest { key: "confirm", kind: mcp.form<Confirm>("Really?") }],
        state: .Some("step-1"),
    })
}
```

- `Confirm` is a struct with `@derive(mcp.Schema)`, and `cx.form<Confirm>(key)` is what the user submitted, or nothing if they declined. By hand, write `.Form { message, schema }` and read `cx.accepted(key)`. `cx.input(key)` is the whole answer, including a refusal, so use it when you must tell "no" from "not asked yet".
- `.Url` sends the user to a web page. `.Sampling` asks for a completion and `.Roots` for the client's folders. The protocol has deprecated the last two.
- If the client never declared the capability a request needs, the SDK reports that instead of asking. Check with `cx.client_supports("sampling")` to offer an alternative.
- The SDK refuses a form that does not fit its `schema`, and drops answers to questions you did not ask. It knows both from the request state, which clients must send back. One that leaves it out gets around the check, so read the answers with care where it matters.

`state` comes back as `cx.state` on the retry. It is signed, so the client cannot change it or use it for another caller, tool or set of arguments, and it expires after `Options.state_ttl`. The client can read it, and can send it twice, so keep secrets out and do not rely on it for one-time actions. If several processes serve the same clients, give them all the same `Options.state_key`.

Prompts and resources can ask for input too.

## Waiting without a thread

A handler that sleeps or calls a slow service keeps a thread the whole time, and there are only about 210. Return `.Wait` instead. The SDK does the waiting, and then runs the handler again from the top with the results in `cx.woken()`:

```blood
let .Some(ends) = cx.woken() else {
    return .Wait(mcp.Wait { on: [.Fetch(http.ClientRequest.get("https://api.example.com/weather"))] })
}
match ends[0] {
    .Fetched(r) => .Done(mcp.ToolResult.text(r.text())),
    _ => .Done(mcp.ToolResult.error("The weather service did not answer")),
}
```

`on` can hold several things. They run at the same time, and `cx.woken()` has one entry for each, in the same order:

| Wait for | Ends as |
|---|---|
| `.Fetch(request)` | `.Fetched` with `status`, `headers` and `body`, whatever the status |
| `.Sleep(duration)` | `.Slept` |
| `.Signal(name)` | `.Signaled(value)`, once something calls `mcp.Waits.signal(name, value)` |

Anything can end as `.Failed(reason)` instead, and does if it takes longer than `timeout`, which is a minute unless you say otherwise. The reason can contain the URL, so log it rather than showing it to a model.

- One call at a time can wait for a signal name on a transport. Once registered, that call gets the next signal even if a new wait arrives before the driver handles it. Another call asking for the same name before a signal arrives gets `.Failed`. Concurrent calls can register in either order.
- To wait again, return another `.Wait`. Its `timeout` starts afresh. For a deadline across steps, keep the deadline in `state` and use the remaining time on each pass. The next call receives `cx.state`.
- Code before the check for `cx.woken()` runs on every pass, so put anything that must happen once after it.
- If the client leaves or cancels, the request is dropped and the handler does not run again.
- Tools, prompts, resources and tasks can all wait, over HTTP and stdio. A waiting task does not count against `Options.task_workers`.
- A server that is stopping gives waits `Options.drain` to finish. After that they end as `.Failed`.

If a number of milliseconds comes from the caller, use `mcp.span_from_ms`. `std.time.millis` ends the process when the number is too large.

To build requests, add Blood's `http` package to your dependencies next to `mcp`. Fetches do not follow redirects, need TLS 1.3, and by default reach only `https` addresses outside your network, so that a model cannot steer a tool into it. To change that, provide `mcp.Waits.With(config)` in a `provide` inside the one with `mcp.Local`.

### Databases and other blocking libraries

Blood's database clients block their thread, and so does any library that waits by itself. If about 210 at once is enough, call them directly. For more, give the work to a few threads of your own, and let each call wait for a signal:

```blood
let .Some(ends) = cx.woken() else {
    let ticket = mcp.Waits.ticket()
    Jobs.add(ticket, query)  // your own queue: a worker runs the query and calls mcp.Waits.signal
    return .Wait(mcp.Wait { on: [.Signal(ticket)] })
}
```

A signal may come before the wait starts. One that nobody waits for is dropped after a minute.

## Progress, logs and cancellation

```blood
cx.progress(3.0, .Some(10.0), "Reading files")
if cx.cancelled() { return .Done(mcp.ToolResult.error("Cancelled")) }
```

`progress` does nothing unless the client asked for it, and must only go up. `cancelled` becomes true when an HTTP client disconnects or a stdio client cancels, and `Options.drain` after an HTTP server was told to stop. A client that closes only its sending side counts as disconnected. Nothing stops a handler that never looks.

`cx.log` sends log messages to clients that request them, if you turn on `logging`. The protocol has deprecated it in favor of stderr.

## Tasks

A [task](https://github.com/modelcontextprotocol/ext-tasks) is a tool call that outlives its request. Turn on `tasks`, and mark the tool:

```blood
mcp.Tool { name: "count_words", description: "Counts the words in every note", task: .Optional }
```

With `.Optional`, clients that support tasks get one, and others get the answer directly. With `.Required`, the others get an error. `call_tool` is the same either way:

- `cx.progress` sets the task's status message.
- Returning `.NeedInput` makes the task wait. When the answers arrive, `call_tool` runs again from the top with them and with your `state`, as it would for a retried request. Wait for `input_required` before sending `tasks/update`. The server acknowledges updates for a known task but ignores answers to questions it has yet to ask.
- `cx.cancelled` becomes true when the task is cancelled or its time is up.

To ask something before the work is accepted at all, return it from `before_task`.

A task belongs to the caller who started it, and is kept for `Options.task_ttl`. A caller with a name can have `Options.max_tasks_per_caller` of them. At most `Options.task_workers` run at once. `TaskStore.Memory` loses tasks when the process stops, and clients must reach the process that started their task. Over HTTP the task's id is in the `Mcp-Name` header, so a proxy can route by it.

## Events

[Events](https://github.com/modelcontextprotocol/ext-events) let clients subscribe to things that happen elsewhere. The extension is in beta. Turn on `events`, describe your event types, and emit:

```blood
fn events(_principal: str) -> Vec<mcp.EventType> {
    [mcp.EventType { name: "note.saved", description: "A note was saved", input_schema: PREFIX, payload_schema: TITLE }]
}

mcp.Events.emit(mcp.Event { name: "note.saved", data: "{\"title\":\"shopping\"}" })
```

You can emit from any task that `needs { mcp.Events }`. Keep `data` small, and let clients fetch the rest with a tool. If the upstream gives events ids, pass them as `id` so that clients can drop duplicates.

- `event_for` decides what one subscription gets: the event, a changed copy, or nothing.
- `authorize_event` decides who may subscribe. It is asked again before each delivery, so access that you take away ends the subscription.
- `mcp.Events.end` ends subscriptions yourself, `report_gap` says that events were missed, and `report_error` says that the upstream is failing for now.
- Set `replay: false` for events that cannot be caught up on. They cannot be polled.

`EventLog.Memory` keeps the newest few thousand events. A client that reconnects after a restart is told that it may have missed some. For replay after a restart, use [durable storage](#durable-storage) or write an `EventLog` layer over a database or message bus.

### Webhooks

Set `webhook: true` on the event type, provide `mcp.LocalWithWebhooks` in place of `mcp.Local`, and use an `Auth` layer that names callers. Callers without a name cannot subscribe.

The SDK makes an endpoint prove that it wants events before it sends any, signs each delivery as [Standard Webhooks](https://www.standardwebhooks.com), retries with growing delays, and refuses addresses inside your network. To accept known endpoints without the proof, wrap the sender:

```blood
layer OurCallbacks: mcp.Webhooks needs { mcp.Webhooks } {
    fn rule(_principal: str, url: str) -> mcp.CallbackRule {
        mcp.CallbackRule { trust: if url.starts_with("https://hooks.example.com/") { .Trust } else { .Verify } }
    }
    ..
}
```

With `LocalWithWebhooks`, subscriptions live in memory for at most `Options.webhook_max_ttl`, and clients renew them. The first renewal after a restart brings a subscription back.

An endpoint accepts a delivery with any 2xx status. If it answers `204`, it must not send `Transfer-Encoding` or a `Content-Length` other than 0 with it: Blood's HTTP client refuses that, so the event would be sent again. `200` always works.

Not implemented, and optional in the extension: subscriptions that never expire, `v1a` signatures, and the well-known receiver document.

## Durable storage

The optional [`durable`](../durable/package.blood) package stores tasks, events and webhook subscriptions in a directory. The [restart example](../examples/restart/main.blood) uses a derived tool, a typed form and a health check on one HTTP port. Run it from the checkout with Blood 0.0.28.

```sh
mkdir -p build
blood build restart.main -o build/restart
python3 scripts/restart_example.py build/restart
```

The script starts the server on a free port, checks `GET /health`, calls `ask` and stops the server while the task waits for input. It reopens the same directory, answers with `tasks/update` and checks the text and structured result. To run it yourself, start `build/restart 0` in a private directory and use the URL printed on standard error. Without an argument it listens on port 3000. Restart in the same directory to reopen `decisions.db`.

Add `durable` next to `mcp` in your dependencies. This workspace uses [these declarations](../examples/restart/package.blood). When fetching from Git, use the same revision of the SDK for both, with path `durable` for the second, and grant `[.Fs]` via `["durable", "kv"]`. Replace `mcp.Local` with these three providers and handle `durable.OpenError` at startup.

```blood
provide { std.sys.Host, std.tasks.PoolTasks, durable.Store("my-state"), durable.Services, mcp.Webhooks.Off, tls.Unaudited, MyHandler } {
    mcp.stdio.serve(mcp.stdio.Config {})?
}
```

For webhooks, replace `mcp.Webhooks.Off` with `http.DnsLookup, mcp.Webhooks.Send`, and use an HTTP authentication layer that gives each caller a stable, distinct name. Keep the same authentication policy on restart. Treat unnamed task ids like secrets. Use a separate directory for each server and trust boundary.

### What comes back after a process restart

- Completed results, errors and cancellations remain visible to the original caller until the original expiry. A task asking for input keeps its open questions, earlier answers, tool state and original caller scopes. HTTP request headers are discarded. A resumed tool should check current access itself if it can change. A task queued, running or parked on I/O becomes `failed` on restart. Its external effects are unknown. Repeating it is an application decision.
- Cursors, including a cursor issued before the first event, keep their meaning. The log drops the oldest 4,096 entries on reaching 8,192, just like the memory layer. Gaps still occur when a reader falls behind that far.
- Webhooks keep their expiry, rotation window, backlog and retry schedule. A POST may have reached its destination just before a crash. The receiver should deduplicate by `webhook-id` before acknowledging. An unacknowledged POST may return with the same id, subject to expiry, termination and the retry policy. Pending messages have already passed subscription authorization. End subscriptions explicitly on revocation. Callback challenge limits survive, while a new subscription or renewal may have to prove its URL again.
- Open connections, stream subscriptions, listeners and waits belong to one process. Reconnect with the last cursor. Handler state is saved only when the application checkpoints it. External side effects are separate from SDK commits. A task that emitted an event can fail after the event committed.

### Saving state with an event

When the application state and its event must be saved together, use `mcp.Events.emit_with_checkpoint` with `durable.Store` and `durable.Services`. The event and the new bytes for one key go into one journal transaction. The bytes stay in the store and never become event data. Ordinary `Events.emit` leaves checkpoints alone.

```blood
fn save_count(n: u64) needs { mcp.Events } fails { mcp.CheckpointUnavailable } {
    let event = mcp.Event { name: "count.changed", data: "{}" }
    mcp.Events.emit_with_checkpoint(event, "count", std.bytes.of_str("$n"))?
}
```

At startup call `mcp.load_checkpoint("count")` with `mcp.Journal` provided by the same store. It returns `.None` for a missing key or `.Some(bytes)` for the latest value, including an empty value. Reserve the journal prefix `checkpoint/` for the SDK. Use a bounded set of keys. Checkpoints survive event eviction and each key keeps its latest value until replaced.

Serialize application changes under your own lock. Compute the next state, commit it with the event, then publish the change in memory before releasing the lock. The memory log and layers without checkpoint support fail with `CheckpointUnavailable` before emitting. A process crash can lose the caller’s reply even after the pair committed. Check the saved state before retrying. Task completion, external writes and delivery acknowledgments have their own commits.

**The pair is saved together, but not kept together.** On reaching 8,192 events the log drops the oldest 4,096, and the checkpoint stays. This needs no crash, and nothing reports it. If a checkpoint holds a queue and the events are the receipts, a job that waits long enough is still queued when its receipt is gone. Every event counts, from any part of the server, and only the newest 4,096 are certain to be there. So never let state depend on an event that can be evicted:

- Put everything the state needs into the checkpoint itself, and use the event only to tell others.
- Or keep both records as rows of your own and write them in one `mcp.Journal.commit([…])`. The log never drops those. Delete them yourself when they are done. Give your keys a prefix of your own, such as `myapp/`: the SDK uses `version`, `epoch`, `challenges`, `event/`, `hook/`, `task/` and `checkpoint/` in the same store. An event emitted afterwards is a commit of its own, and a crash in between can lose it.
- To find out whether an event may be gone, save `mcp.EventLog.head()` from just before it was emitted. `mcp.EventLog.read(cursor, 0).lost` is true once something after that position was evicted.

### When a receiver falls behind

On a shared Linux test machine, the journal kept up with our webhook recovery check at **140 events per second** (seven event types every 50 ms). At **1,400 events per second** (every 5 ms) it fell behind. A test receiver was offline while events accumulated. Once the log discarded the oldest 4,096 entries, the receiver could no longer replay those events from the SDK. These are two tested rates on one disk. Check your own workload, especially the number of subscriptions and the length of an outage.

To rebuild application state, save the first `mcp.EventLog.head()` before emitting anything. On restart, `mcp.EventLog.read(cursor, limit)` returns retained events in order. Follow each page’s `cursor` while `more` is true. An unknown, evicted or rolled-back cursor sets `lost` and starts at the oldest retained event. With a zero limit the page gives just the recovery position. If `lost` is true, the retained history may be incomplete or contain events already processed. Reconcile before applying it. A missing or null cursor on the wire still starts at the head.

For replayable events, **clients are told about the gap**. A poll with an evicted cursor returns `truncated: true` and a fresh cursor. A subscribed webhook receiver gets a signed `{"type":"gap","cursor":"…"}` delivery, subject to the usual retries and expiry. The SDK cannot bring back evicted data. Reconcile with the source of truth before resuming from the new cursor. `just durable` exercises both signals by keeping a real receiver offline until its cursor is evicted.

### Operating the store

Use a trusted local parent directory. The store creates the last directory with mode `0700` and refuses a symlink or group/other permission bits there. One running process owns it. Keep its whole contents private, including backups, old tables and write-ahead logs. **Data is plaintext**, including current and previous webhook signing secrets, callback URLs, task arguments, answers and results. Deletion and expiry do not securely erase historical bytes. Use encrypted storage where appropriate, restrict backup access, and rotate secrets after exposure. Stop the server before copying the directory. Restoring a backup can replay old messages and restore old grants. If you restore a snapshot of a running VM, restart the server before serving requests so it uses a fresh writer id.

Blood's `kv` provides a checksummed write-ahead log. The server waits for ordered writes before acknowledging a change. **Recovery covers process crashes, including SIGKILL. Power loss is outside this guarantee.** On macOS an ordered write can still be in the device cache. After rollback, a new writer can reuse a sequence number. Each stored event records the writer id for its cursor, so a cursor from the discarded suffix reports a gap even if the new writer has reached the same position. A gap cannot restore missing events. Reconcile with the source of truth after a rollback. A torn write can also leave the store unable to open. Keep a tested backup.

Keep the wall clock accurate for deadlines across restarts. The server loads live records into memory at startup and keeps the usual in-memory limits. Budget extra space for log files, especially with slow webhook receivers. A storage read, decode or commit failure during service operation stops the process because the SDK cannot safely proceed with an uncertain commit. A store that has no room for a commit, because the process is out of file descriptors or the disk is full, is different: nothing was written, so it lets go of the eight descriptors it keeps in reserve, tries again for five seconds, and says so on standard error. Over HTTP the server keeps callers to their share of the [file budget](#open-files), so that idle connections cannot bring this about. Leave room in that budget for what your own code opens. Check disk space, permissions and ownership before restarting.

## Pages

With [MCP Apps](https://github.com/modelcontextprotocol/ext-apps), a tool can bring a page that shows its results. [`examples/dice`](../examples/dice/main.blood) is a whole server with one. Turn on `apps`, name the page, and serve it:

```blood
mcp.Tool { name: "roll", description: "Rolls dice", ui: .Some(mcp.ToolUi { page: "ui://dice/table" }) }

fn read_resource(_cx: mcp.Context, uri: str) -> mcp.ReadReply fails { mcp.RpcError } {
    if uri != "ui://dice/table" { fail mcp.RpcError.resource_not_found(uri) }
    .Done(mcp.ReadResult.page(uri, PAGE, mcp.PageUi { connect_domains: ["https://api.example.com"] }))
}
```

- **The page** is one HTML document. The host shows it in a sandbox and hands it the tool's result. The two talk in JSON-RPC, which the page has to do itself: by hand as in the example, or with `@modelcontextprotocol/ext-apps`, bundled into the document.
- **What it may reach.** Nothing on the network, unless `PageUi` names the origin. The same goes for the camera, the microphone, the location and the clipboard, and the host may still refuse.
- **Always return `content` too.** The model reads it, and so do clients that show no pages. `cx.shows_pages()` tells you who said that they do.
- **Tools for the page only.** With `mcp.ToolUi { for_model: false }`, hosts keep a tool from the model, and the page can still call it. This is a request to the host and not a lock: check such calls like any other.
- **Members of `_meta.ui` that this SDK does not know**, such as those of the draft specification, can be set in `meta`.

## Skills

A [skill](https://agentskills.io) is a directory with a `SKILL.md`: text that tells a model how to do something, with the files that it refers to. With the [Skills extension](https://github.com/modelcontextprotocol/ext-skills), which is in beta, clients find and load the skills of a server. [`examples/library`](../examples/library/main.blood) serves every skill in a directory.

Turn on `skills`, and let a `SkillBook` do the work. It checks each skill, and computes the digests with which clients check the files:

```blood
let book = mcp.SkillBook.load("skills")?   // each directory below that has a SKILL.md
book.add("acme/refunds", [mcp.SkillPage.text("SKILL.md", REFUNDS), mcp.SkillPage.text("letters/yes.md", YES)])?

layer Library(book: mcp.SkillBook): mcp.Handler {
    fn skills(_cx: mcp.Context) -> Vec<mcp.Skill> { book.skills() }
    fn read_resource(_cx: mcp.Context, uri: str) -> mcp.ReadReply fails { mcp.RpcError } {
        let .Some(file) = book.read(uri) else { fail mcp.RpcError.resource_not_found(uri) }
        .Done(file)
    }
    // ...
}
```

- `skill.file_uri("letters/yes.md")?` builds a URI from a relative path. It checks the path even when the skill has no file list. `book.locate(uri)` returns the skill and decoded relative path for a listed file. If nested skills both list the file, the innermost wins.
- For a skill that changes while the server runs, include a version in the directory before the name, such as `v3/refunds`. Keep the old directory readable while clients finish using that entry. This lets a client read exactly the bytes whose digests it received.
- `load` leaves out hidden files and symbolic links. Everything else in a skill's directory is published, so keep secrets elsewhere.
- The last part of the path must be the skill's `name`. A skill may have 512 files and 16 MiB. The book refuses others, and says why.
- To show skills only to some callers, filter `book.skills()`, and check in `read_resource` too.
- If there are too many skills to list, return some or none from `skills`, and the others from `find_skill`.
- If the files are made up as they are read, there are no digests. Build the `Skill` yourself with `files: .None`, and implement `read_directory`. Some clients will not load such a skill.

## Telling clients about changes

Clients can listen for changes. Turn on `tools_changed`, `prompts_changed`, `resources_changed`, `events_changed` or `resources_subscribe`, add `mcp.Hub` to the layer's `needs`, and publish:

```blood
mcp.Hub.publish(.ToolsChanged)
mcp.Hub.publish(.ResourceUpdated("note:///shopping"))
```

If some callers cannot read every resource, implement `authorize_resource` too. Otherwise anyone who knows a URI can watch when it changes.

`mcp.Hub.Memory` reaches the clients of this process. To reach those of other processes, write a `Hub` layer over your message bus.

## Tracing

If the client traces its requests, `cx.trace` has the [trace context](https://www.w3.org/TR/trace-context/) that came with this one. Begin your span under `cx.trace.span_id()`, and pass the trace on to the services that you call:

```blood
if cx.trace.within(my_span_id) is .Some(t) {
    for h in t.headers() { request = (move request).with_header(h.0, h.1)? }
}
```

Malformed values never get to you. The ids are the caller's word, so do not use them to tell callers apart.

## Extensions of your own

A server can offer methods that the protocol does not have, as an [extension](https://modelcontextprotocol.io/extensions/overview):

```blood
fn extensions() -> Vec<mcp.Extension> { [mcp.Extension { name: "com.acme/search", settings: "{\"languages\":[\"en\"]}" }] }

fn call_method(cx: mcp.Context, method: str, params: std.json.Value) -> mcp.MethodReply fails { mcp.RpcError } {
    if method != "acme/search" { fail mcp.RpcError { code: mcp.METHOD_NOT_FOUND, message: "Method not found: $method" } }
    cx.require_extension("com.acme/search")?   // the client has to declare it too
    .Done("{\"hits\":[]}")
}
```

The SDK does not check `params`, because it does not know them: `mcp.validate` checks a value against a JSON Schema. Methods of the protocol never get here, not even those that you have turned off. `cx.extension(name)` has the settings that the client declared, and `cx.notify` sends notifications before the result.

## Options

`mcp.http.Config` and `mcp.stdio.Config` both take `options: mcp.Options`: how long clients may cache lists and resources (`cache`), how many entries a page has (`page_size`), and the state settings above. By default nothing is cached. Only set `cache.shared` if every user sees the same thing.

## HTTP

`mcp.http.serve(config)` runs until SIGINT or SIGTERM, then ends subscriptions and waits for running requests. If your program starts a thread before that, for example to emit events, open `std.sys.Signals.open([.Int, .Term])` before the first `fork` and close it at the end. Without it, those signals end the program at once on Linux. Calls that have returned `.Wait` get `Options.drain`. To control it yourself, use `Server.bind`, `Server.run` and `Stop`.

To ask the OS for a free port and keep the signal handling of `serve`, bind once and pass that same server on. This avoids a race between finding a port and opening it.

```blood
let config = mcp.http.Config.for_host(mcp.http.Config { port: 0 })
let server = mcp.http.Server.bind(move config)?
std.sys.Stdio.write_out("Listening on http://127.0.0.1:${server.port()}/mcp\n") ?? ()
mcp.http.Server.run_on_signals(move server)?
```

The server listens on `127.0.0.1` and accepts only local `Host` and `Origin` values, which stops web pages from reaching it through DNS rebinding. To serve others, set `address`, and list your public names in `allowed_hosts`.

Clients that run in a browser, such as some hosts of [pages](#pages), are web pages of another origin. List each in `allowed_origins`, like `https://app.example.com`. The server then sends the headers (CORS) without which browsers keep the answers from them. Pages on your own machine need that too: list `http://localhost:8080`, for example.

### Open files

Use `mcp.http.serve_on_host(config)` for a standalone server. This calls `mcp.http.Config.for_host(move config)` before binding. For `serve_with` or `Server.bind`, call `Config.for_host` yourself. On Linux it reads the soft open-file limit from `/proc/self/limits` using `std.sys.Fs`. Elsewhere, or when procfs is unavailable, set `Config.file_limit` to your process budget if you know it. The SDK leaves process limits unchanged.

When `file_limit` is still zero at startup, the server estimates its budget by opening up to 2,048 sockets and closing them again. Other threads can run out of descriptors briefly during this check. On a Mac the check added about 1 ms with a limit of 256, 6 ms with 1,024 and up to 20 ms with higher limits. The estimate allows about 900 incoming connections even on a host that could support more. For higher concurrency, supply a budget as described above.

With a known budget, the server reserves 32 descriptors for the runtime and listener, then up to a quarter of the remainder for worker pollers. Up to half the sockets left go to incoming connections, capped at `max_connections`. The rest cover active and idle fetches for `.Wait`. A single call can request many fetches. Those beyond the budget return `.Failed` individually. Allow extra space for files and sockets your own code opens by choosing a smaller `file_limit`.

At the connection cap, every entry point sends HTTP 503 with `Retry-After: 1`. If the process runs out first, the server uses a spare descriptor to attempt the same reply. Other threads can still claim that descriptor first.

`serve_on_host`, `serve_with`, `Server.run_on_signals`, `Server.run_on_signals_with` and `Server.run_with` log any reduction at startup and the first exhaustion to standard error. The original `serve` and `Server.run` work without file or console permissions. They apply the same budget without logging reductions.

For example, check `ulimit -n` in the shell that starts the server. A budget of 1,024 cannot support 1,000 concurrent callers and their outgoing fetches. Set an adequate limit in the service manager before launch.

### Try a request

With the [README server](../README.md#a-server) serving HTTP on port 3000, this calls `add` and returns `42` in the first text block. The method and tool name in the headers must match the body.

```sh
curl -sS http://127.0.0.1:3000/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' -H 'Mcp-Method: tools/call' -H 'Mcp-Name: add' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"add","arguments":{"a":19,"b":23},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientInfo":{"name":"curl","version":"1"},"io.modelcontextprotocol/clientCapabilities":{}}}}'
```

With this HTTP server configured in Codex CLI 0.179.0, start it with `codex --enable mcp_2026_07_28`. Otherwise that version sends the older `initialize` request, which this SDK does not implement.

### TLS

Outgoing HTTPS goes through whichever `tls.Tls` layer `main` provides. That covers tools that wait for a request, webhooks and the client. `mcp.Local` brings `tls.Unaudited`, Blood's own. To use another, start from `mcp.Services`, which is `mcp.Local` without webhooks and TLS. This server uses AWS-LC:

```blood
provide { std.sys.Host, std.tasks.PoolTasks, mcp.Services, mcp.Webhooks.Off, tls.awslc.Sys, tls.awslc.Live, MyHandler } {
    mcp.stdio.serve(mcp.stdio.Config {})?
}
```

It needs `Dep { name: "tls.awslc", source: .Blood, allow_ffi: true, caps: [.Fs, .Random] }`. Blood's bindings to AWS-LC are unaudited too. The signatures of access tokens still use Blood's own code.

### Other HTTP paths

To serve a page, health check or webhook on the same port, provide a `mcp.http.Fallback` layer alongside your handler and call `mcp.http.serve_with(config)`. Add `http` as a direct dependency as in the [client manifest](../README.md#standalone-client).

```blood
layer Pages: mcp.http.Fallback {
    fn handle(mut req: http.Request, _caller: mcp.http.Caller) -> http.Response {
        if req.method() is .Get && std.text.from_utf8_lossy(req.path()) == "/health" {
            return http.Response.text(200, "ok")
        }
        http.Response.status(404)
    }
}
```

The server still owns the MCP path, OAuth resource metadata and CORS preflights. A rejected MCP request never reaches the fallback. Host, Origin, CORS, body, connection, worker and timeout settings apply on every path. By default, `Auth.check` runs before `handle`. Check any extra scopes, rate limits and webhook signatures in your handler. `Options.rate` covers MCP methods only.

To serve a public page on a server that requires a token for MCP, implement `access` in the layer. It gets the path without the query, possibly before the body arrives. A public route gets an anonymous caller, even if credentials were sent. Return `.Missing` for a 404 without calling `handle`.

```blood
fn access(method: http.Method, path: str) -> mcp.http.Access {
    if method is .Get && path == "/health" { return .Public }
    .Protected
}
```

The request has the decoded body (`req.body_bytes()`) and headers (`req.header("name")`). No router has run. Return a buffered `http.Response`. The worker stays busy until you return.

For an already bound server, use `Server.run_on_signals_with` or `Server.run_with`. The original `serve`, `run_on_signals` and `run` still return 404 for other paths.

### Authorization

Provide your own `mcp.http.Auth` layer in place of `Auth.Open`:

```blood
layer TokenAuth(token: str): mcp.http.Auth {
    fn check(authorization: Option<str>) -> mcp.http.Caller fails { mcp.http.Denied } {
        if !std.crypto.ct_eq(authorization ?? "", "Bearer $token") {
            fail mcp.http.Denied { status: 401, challenge: "Bearer" }
        }
        mcp.http.Caller { name: "owner" }
    }
}
```

The `name` that `check` returns becomes `cx.principal`. Everything that belongs to somebody is kept under this name.

With an OAuth authorization server that issues signed tokens (JWT), as most do, `Auth.Tokens` does all of this for you:

```blood
let rules = mcp.http.TokenRules {
    resource: "https://notes.example.com/mcp",   // this server, as clients know it
    issuer: "https://auth.example.com",
    scopes: ["notes"],                           // what everybody needs
}
provide { http.DnsLookup } { provide { tls.Unaudited, http.Client.Reactor(mcp.client.reach(rules.issuer)) } {
    provide { Notes, mcp.http.Auth.Tokens(rules) } { mcp.http.serve(config)? }
} }
```

It fetches the keys of the authorization server, checks signature, issuer, audience and times, tells clients where to sign in, and fills in `cx.principal` and `cx.scopes`. Tokens must name this server in `aud`: set that up at the authorization server, or list the name that it uses instead in `audiences`. A good token is remembered for up to five minutes, so one that is revoked works for that much longer. Tokens that are bound to a key (DPoP) are refused, because this does not check their proofs.

For anything else, do it in your own layer. Check that a token was issued for this server and not for another one, name your metadata URL in `challenge`, and return the metadata document from `resource_metadata`.

If a token allows some things and not others, return its `scopes` too, and let each tool say what it takes:

```blood
cx.require_scopes(["notes:read", "notes:write"])?
```

A caller whose token lacks one gets a `403` that names them all, and clients then ask their user for more and try again. Name every scope that the operation needs, or the user is asked twice. Do this first in the handler: once you have reported progress, the answer has begun, and it is too late for a `403`. A tool that can run as a task has to do it in `before_task`, since the task's own errors come later.

### Limits for callers

`Options.rate` limits how often each caller may call tools, get completions and use methods of your extensions:

```blood
options: mcp.Options { rate: .Some(mcp.Rate { count: 60, per: std.time.seconds(60) }) }
```

Whoever goes over it gets a `429` that says when to try again. Callers without a name share one limit. For limits that depend on the tool, count yourself, and `fail mcp.RpcError.too_often(std.time.seconds(5))`. Each process counts for itself.

## Stdio

`mcp.stdio.serve(config)` runs until standard input closes. Never write to standard output yourself: it carries the protocol. Use `std.sys.Stdio.eprintln` for logs.

### Without the network

The stdio edition omits HTTP, TLS, file loading and the client. It uses four permissions and no `grants`. In this checkout, run `just stdio-edition` to build and test a [derived server](../tests/stdio/server/main.blood) against a temporary local release.

From v0.4.0 on, each release has a second tag for this edition:

```blood
Dep {
    name: "mcp"
    source: .Git { url: "https://github.com/reality-tunnel/mcp-blood-sdk", tag: "v0.6.0-stdio", path: "mcp" }
    caps: [.Clock, .Random, .Scheduler, .Stdio]
}
```

| Permission | What for |
|---|---|
| `.Stdio` | Messages come and go over standard input and output |
| `.Clock` | Time-outs, sleeps, and how long state and tasks are kept |
| `.Random` | The key that signs request state, and names of tasks that nobody can guess |
| `.Scheduler` | Threads, so that calls run at the same time |

The compiler refuses the build if the SDK or one of its dependencies wants more. Your own code has no such list, so let `main` provide only what is needed, and not `std.sys.Host`:

```blood
provide { std.sys.SystemStdio, std.sys.Clock.Live, std.sys.Random.Live, std.tasks.PoolTasks, mcp.Local, Live, Sums.Server(mcp.Implementation { name: "hello", version: "1" }) } {
    mcp.stdio.serve(mcp.stdio.Config {})?
}
```

Now a tool that needs files does not compile until you add `std.sys.SystemFs` here. That makes this line the list of what your server can do. It is also what decides for packages of your own workspace: Blood does not hold those to their `caps` if they say what they need. Packages from outside are held to them, whatever `main` provides.

What is different:

- `mcp.http` and `mcp.client` are missing.
- `.Wait` can sleep and wait for signals, but there is no `.Fetch`.
- There are no webhooks. Clients get events by polling or from a stream.
- `SkillBook.load` is missing, because it reads files. Read them yourself and use `SkillBook.add`.

A program can use only one of the two editions, and so do its dependencies.

`scripts/permissions.py DIR PROGRAM` lists what each package may do, and compares that with what the program imports from the system. The report scans provider lists in source files, skipping the top-level `build/` directory, tests and package caches. It can miss indirect providers or report code that never runs. The check does not sandbox the program, and C code (`allow_ffi`) may do anything.

# Client

`mcp.client` talks to MCP servers over HTTP, and to [programs on this machine](#local-servers). [`examples/tools`](../examples/tools/main.blood) is a whole program. The heart of it:

```blood
provide { tls.Unaudited, http.Client.Reactor(mcp.client.reach(url)), mcp.client.App.Quiet, mcp.client.Browser.None, mcp.client.Vault.Forget } {
    let c = mcp.client.Client.new(mcp.client.Config { url, info: mcp.Implementation { name: "my-app", version: "1.0.0" } })
    for t in c.list_tools()? { ... }
    let r = c.call_tool("add", args)?
    mcp.client.Client.close(move c)
}
```

- One `Client` can be shared by many threads. Make one for each server.
- `list_tools`, `list_resources`, `list_templates` and `list_prompts` fetch every page. `call_tool`, `read`, `get_prompt`, `complete` and `discover` do what they say.
- A missing or wrongly typed required array, an unreadable item or an unknown content block fails the whole typed call with `Failure.Protocol`. An empty `content` array is valid. Older servers may omit `resultType`. To inspect a result the SDK cannot represent, use `Client.call` from the start. Repeating a tool call may repeat its effects.
- Lists fail on malformed entries. Exceptions that the client filters with `App.warn` include invalid HTTP header mappings and invalid skills.
- A tool that fails returns a result with `is_error`, for the model to read. Everything else that goes wrong is a `mcp.client.Failure`. The example `tools` client prints the tool’s text and exits 3 on `is_error`. It exits 0 on success, 1 on client or RPC failure and 2 for a usage error.
- `reach(url)` allows `https` to public addresses, or this machine if that is where the server is. Servers tell clients where to sign in, so do not replace it with something looser.
- A result that does not fit the output schema its tool declared is a `Failure`. The client knows the schema once you have called `list_tools`.
- Lists, resources and `discover` are not fetched again while they are fresh, if the server says for how long they are. `listen` forgets what has changed, `c.forget()` forgets everything, and `Config.cache` turns this off.
- `Config.quiet` and `Config.total` limit how long a request may take. Every method also takes `mcp.client.Limits` as its last argument, for a call that needs more time than others, or less.
- What a server says about itself and its tools is not to be trusted. Ask the user before calling tools that change things.

## Writing results as JSON

To return both a readable summary and structured data from a tool, use `mcp.ToolResult.both("Two rows", r#"{"rows":2}"#)`.

Use `mcp.client.write_tool_result`, `write_read_result` or `write_prompt_result` for a complete JSON result object, including `resultType` and any top-level `_meta`. Each writes one value, so it can go into an array too.

```blood
let w = std.json.Writer.new()
mcp.client.write_tool_result(mut w, result)?
let json = w.finish()
```

These writers can fail with `std.json.Bad` on invalid raw JSON. They render the typed result. For the original result including fields the SDK does not model, use `Client.call`. The lower-level `mcp.put_tool_result`, `put_read_result` and `put_prompt_result` write only fields inside an open object.

## Local servers

A server can also be a program that the client starts and talks to over its standard input and output:

```blood
provide { mcp.client.Offline, mcp.client.App.Quiet } {
    let c = mcp.client.Client.start(
        mcp.client.Config { info: mcp.Implementation { name: "my-app", version: "1.0.0" } },
        mcp.client.Program { argv: ["npx", "-y", "some-server", "/data"] },
    )?
    let ended = try use_it(c)
    mcp.client.Client.close(move c)
    ended?
}
```

Everything else works as it does over HTTP, from many threads too. `Offline` stands in for the HTTP client, the browser and the vault, which are not needed.

- **It runs with your user's rights.** Start only programs the user chose. No shell reads `argv`.
- **Environment.** The program sees `HOME`, `LANG`, `LC_ALL`, `LOGNAME`, `PATH`, `SHELL`, `TERM`, `TMPDIR` and `USER`, and nothing else, because the rest may hold secrets. Name others in `inherit`, or set them in `env`: `env: [("API_KEY", key)]`.
- **Logs.** What it writes to standard error goes to yours, unless you set `show_errors: false`.
- **Ending.** Always call `close`. It closes the program's input, waits `grace`, sends `SIGTERM`, waits again, and then kills the program and what it left in its process group.
- **Crashes.** If the program exits, or writes something that is not JSON-RPC, the requests that were running fail, and so do later ones. `c.restart()` starts it again. Nothing is repeated for you, since the server may already have acted on a request.
- **Limits.** `quiet`, `total` and `max_message` count for each request as over HTTP. A request that gives up is cancelled at the server. A `subscriptions/listen` that has been acknowledged may stay silent.
- **Log messages** from the protocol do not say which request they are about. Each one goes to the oldest request that is running.

## Answering the server

Servers may ask for input in the middle of a request. Say what you can do, and answer, in an `App` layer:

```blood
layer MyApp: mcp.client.App {
    fn abilities() -> mcp.client.Abilities { mcp.client.Abilities { forms: true } }
    fn answer(q: mcp.InputRequest) -> Option<str> {
        match q.kind {
            .Form { message, schema } => .Some(show_form(message, schema)),  // accept(json), decline() or cancel()
            _ => .None,
        }
    }
}
```

The SDK repeats the request with the answers. It fails if a form is filled in wrongly. `notified` gets progress reports, if `Config.progress` is on, and log messages.

## Listening for changes

`listen` blocks and calls your closure with each change until it returns false:

```blood
let want = mcp.Filter { tools: true, uris: ["note:///shopping"] }
c.listen(want) { change =>
    match change {
        .Agreed(f) => fetch_everything(c, f),  // f is what the server will really report
        .Tools => fetch_tools(c),
        .Resource(uri) => fetch_note(c, uri),
        _ => (),
    }
    true
}?
```

- `Agreed` always comes first. Servers leave out what they do not support, so look at it. Changes are reported from then on, so that is the moment to fetch what you keep a copy of. You can use the client inside the closure.
- `listen` returns `.Stopped` or `.ByServer`. A connection that breaks is `Failure.Network`. Nothing tells you what changed after that, so call `listen` again and fetch everything again at `Agreed`. With `mcp.client.Listen { reconnects: 5 }` the SDK connects again itself, with growing delays, and `Agreed` comes once more each time. It gives up after that many failures in a row.
- The closure only runs when there is news. To stop a quiet stream, cancel the task it runs in. Stopping either way closes the connection, which ends the subscription.
- A stream may be quiet for as long as it likes, provided that something arrives every `Listen.quiet`, 60 seconds by default. Servers built with this SDK send a comment every 15. The protocol encourages that but does not demand it. If yours sends none, raise `quiet_ms`, or set it to `0` and accept that a connection that died without a word goes unnoticed.

## Tasks

A server can turn a slow tool call into a [task](https://github.com/modelcontextprotocol/ext-tasks), but only if you set `Config.tasks`. Then `call_tool` still returns the tool's result, however long it takes: it waits for the task, passes its questions to `App.answer`, and its status to `App.notified` as `notifications/tasks`. If a question goes unanswered, it cancels the task.

To do something else meanwhile, or to come back after a restart, take the task yourself:

```blood
match c.start_tool("count_words", args)? {
    .Done(r) => show(r),              // the server answered directly
    .Task(t) => {
        store(t.id)
        show(c.wait_task(t.id)?)      // or get_task to look, cancel_task to stop it
    }
}
```

- `wait_task` asks as often as the server suggests, but between twice a second and once a minute. For slow tasks it listens for changes instead, if the server can do that.
- `Waiting { most: .Some(std.time.seconds(5)) }` limits how long the client pauses between polls and retries a lost status reply. At the end of the wait it can still make a final poll. An answer to that poll or to a request already in flight can arrive later and still count. The limit does not interrupt an application callback. If a retry would start after the limit, the client returns `.StillRunning` and leaves the task available under the same id.
- A task that gives no result is `Failure.NoResult`, whose `why` is `.Cancelled`, `.Vanished` or `.StillRunning`. A request that failed inside the task is `Failure.Rpc`, as it would be without one.
- If `wait_task` fails for any other reason, the task goes on. Wait for it again with the same id.
- Some servers let anyone who knows a task's id use the task. Store ids like secrets.

## Events

[Events](https://github.com/modelcontextprotocol/ext-events) are things that happen elsewhere. `list_events` tells what a server has, and there are three ways to get them. In each, a cursor marks how far you are. Store the newest one, and pass it as `Since { cursor }` to go on from there. The same event can come twice, so recognize it by its `id`. Where there is no cursor, whatever happens while you are away is lost. `gap` says that events were missed and will not come, so fetch the current state some other way.

Treat events like the results of tools: anyone may have written what is in them.

```blood
// Ask now and then. Wait `page.wait` before the next time.
let page = c.poll_events("note.saved", args, mcp.client.Since { cursor: last.clone() })?

// Or keep a stream open.
c.stream_events("note.saved", args, mcp.client.Since { cursor: last.clone() }) { a =>
    match a {
        .Event { event, cursor } => {
            handle(event)
            store(cursor)
        }
        .Active { cursor, gap } => {
            if gap { catch_up() }
            store(cursor)
        }
        .Quiet { cursor } => store(cursor),
        .Trouble(e) => log(e.message),
    }
    true
}?
```

A malformed event, cursor or gap flag fails the poll or stream with `Failure.Protocol`. Keep the last cursor you processed. A null or omitted cursor still means no replay. The client also rejects event types with empty or unknown delivery modes. A stream that breaks is `Failure.Network`. Wait a moment, and call `stream_events` again with the newest cursor. If the server takes your access away, that is `Failure.Rpc`.

### Webhooks

`subscribe_webhook` has the server send events to a URL of yours. Make the secret with `new_secret`, and give it to the receiver first, because the server checks the URL before the call returns:

```blood
let secret = mcp.client.new_secret()?
store_secret(secret)
let s = c.subscribe_webhook("note.saved", args, mcp.client.Hook { url: "https://my-app.example/hook", secret })?
```

Subscribe again with the same name, arguments and URL well before `s.refresh_before`, with the newest cursor. `unsubscribe_webhook` ends it.

The receiver can be any HTTP server. Pass each POST to `mcp.client.receive`, with the headers and the bytes of the body as they came:

```blood
let r = mcp.client.receive(secrets, headers, body) catch {
    mcp.client.Refused { status, reason } => return respond(status, reason),
}
match r.news {
    .Challenge { reply } => respond(200, reply),
    .Event { event, cursor } => keep(r.message, event, cursor),
    .Gap { cursor } => catch_up(cursor),
    .Terminated(_) => forget(r.subscription),
    .Other(_) => (),
}
// respond(204, "") to everything but the challenge
```

It checks the signature in constant time, against every secret you pass, and refuses deliveries that are more than five minutes off. `subscription_of(headers)` tells which secret to look up. For the first challenge the id is still unknown to you, so pass the secrets that have no id yet. Dropping repeats is up to you: `r.message` is the same each time a delivery is sent.

## Pages

To show the [pages](#pages) of tools, set `Config.apps`. Fetch a page with `c.page(uri)`, where `uri` is the tool's `ui.page`:

```blood
let page = c.page(ui.page)?
serve(page.html, mcp.client.page_policy(page.ui))   // the Content-Security-Policy header
```

The SDK does not show it. That takes a browser or a web view, and code there that talks to the page, such as the bridge in `@modelcontextprotocol/ext-apps`. The page is the server's code, so:

- Put it in a sandboxed `<iframe>` on an origin of its own, with the policy above as a header. `page_permissions` gives the frame's `allow` attribute. Ask the user first.
- Offer your model only tools for which `is_for_model()` is true.
- When a page calls a tool, call it only on the server that the page came from, and only if `is_for_page()` is true. Ask the user as you would for the model.

## Skills

`list_skills` returns the skills of a server, and `get_skill` one that you know the URI of. Neither fetches any files.

```blood
let text = c.load_skill(skill)?                       // SKILL.md, for the model
let letter = c.skill_file(skill, "letters/yes.md")?   // a file that the text refers to
```

Both fail if a file is not what the entry describes. Then the skill has changed: get its entry again, and ask the user again.

A skill is text from a server, and it tells your model what to do. The SDK checks that you get what the server announced, and not that it means well. So:

- Ask the user before you load a skill. If you remember the answer, remember it for this server, this URI and these digests, and not for the name: any server can call its skill anything.
- Tell the model which server a skill is from, by the name that you or the user gave the server.
- Ignore `allowed-tools` and anything else in a skill that would give it permissions, and ask before the model runs code because a skill says so.
- Read the files of a skill only from the server that it is from.

## Tracing and extensions

To let servers join your traces, return the current span from `App.trace`. It is asked before every request, on the thread that makes it:

```blood
fn trace() -> mcp.Trace { mcp.Trace { parent: "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01" } }
```

Every server that you call sees it, so put nothing private into `baggage`.

For an [extension](#extensions-of-your-own) that the SDK does not know, declare it in `Config.extensions`, and call its methods with `c.call("acme/search", params)`. `c.extension(name)` tells you whether the server has it.

## Signing in

Give a token you already have as `sign_in: .Token(token)`. For servers that use OAuth, describe your program instead, and the SDK does the rest when a server asks for it:

```blood
sign_in: .OAuth(mcp.client.OAuth { redirect_uri: "http://localhost:3118/callback", metadata_url: "https://my-app.example/client.json" })
```

You provide two layers, next to your `App`:

```blood
provide { tls.Unaudited, http.Client.Reactor(mcp.client.reach(url)), MyApp, mcp.client.Browser.System, mcp.client.Vault.File("$home/.local/state/my-app/secrets.json") } { ... }
```

`Browser.System` opens the user's default browser on macOS and Linux, and catches the redirect on this machine.

- `redirect_uri` must be `http` on `localhost`, `127.0.0.1` or `[::1]`, with a port that is free. Pick a fixed one: port `0` is refused, because the address is registered before the port is opened.
- If no browser opens, the address is printed to standard error, for the user to open on the same machine.
- The user has five minutes. To change that, or the program that opens the page, use `Browser.With(mcp.client.BrowserOptions { timeout: std.time.seconds(60), opener: ["firefox"] })`.
- To show the page in another way, write your own layer. `visit(url, redirect_uri)` returns the whole address the user was sent to.

`Vault.File(path)` keeps tokens and registrations between runs, in a file that only its owner can read.

- They are not encrypted. With `dpop`, the tokens' private key is among them. To use the system's keychain, write your own layer with `load` and `save`. If several programs share it, add `take_turn` and `yield_turn`, so that two never use one refresh token or both ask the user. With `Vault.Forget` the user signs in every time.
- If the file is missing or damaged, the user signs in again. If others can read it, it is left alone. Problems go to `App.warn`, so do show those.
- Several programs can share the file without losing each other's secrets. If two of them refresh the token for one server at the same moment, one may have to sign in again.

The SDK finds the authorization server, registers with it unless you set `registered` or it accepts your `metadata_url`, uses PKCE, asks for the scopes the server names, asks for more when a tool needs them, and refreshes tokens. It refuses to go on if the issuer, the `state`, or the server the metadata is about does not match.

### Without a browser

Three more kinds of `sign_in` need no user at the keyboard:

| Your program acts | Use | It needs |
|---|---|---|
| As itself | `.ClientCredentials(registered)` | Credentials from the authorization server's owner |
| As a workload, such as a job in a cluster | `.Workload(workload)` | A signed token that the platform makes for it |
| For an employee who signed in to their company | `.Enterprise(enterprise)` | The user's ID token, and credentials at both servers |

```blood
sign_in: .ClientCredentials(mcp.client.Registered { issuer: "https://auth.example", client_id: "nightly-report", key: pem })
sign_in: .Workload(mcp.client.Workload { issuer: "https://auth.example" })
sign_in: .Enterprise(mcp.client.Enterprise {
    provider: mcp.client.Registered { issuer: "https://login.company.example", client_id: "my-app" },
    client: mcp.client.Registered { issuer: "https://auth.example", client_id: "my-app", client_secret: secret },
})
```

`Registered` is also what `OAuth.registered` takes. It proves who your program is in one of three ways:

- `client_secret` is sent to the authorization server.
- `key` is a private key in PEM, and only signatures made with it are sent. P-256, P-384, Ed25519 and RSA keys work, for `ES256`, `ES384`, `EdDSA` and `PS256`. `RS256` does not.
- `asserts: true` leaves the signing to your program, for a key in a hardware module or a cloud service.

`issuer` is required, because the MCP server says where to sign in, and it must not be able to send your credentials somewhere else.

Workload tokens and ID tokens expire, so you do not pass them in. The SDK asks for one each time it needs it:

```blood
layer MyJob: mcp.client.App needs { Platform } {
    fn assertion(w: mcp.client.AssertionRequest) -> str fails { mcp.client.NoAssertion } {
        match w.kind {
            .Workload => Platform.token_for(w.audience)?,  // a JWT whose `aud` is exactly w.audience
            _ => fail mcp.client.NoAssertion { reason: "only workload tokens here" },
        }
    }
}
```

`.User` asks for the ID token, and `.Client` for the signature that `asserts` promises. A workload or client assertion made for another audience is not sent. If the authorization server refuses, the call fails at once with its reason. The SDK does not send the assertion again or try another grant. The next call asks for a new one.

Nothing from these three goes into the `Vault`, and secrets, keys and assertions never appear in a `Failure`. Keep them out of the `reason` you give, too, because that does.

### Tokens bound to a key

Whoever steals an ordinary token can use it. Set `dpop: true` in `Config` to have tokens bound to a key that only this `Client` holds ([DPoP](https://www.rfc-editor.org/rfc/rfc9449)). It works with every kind of `sign_in` except `.Token`. The SDK makes the key, signs a new proof for each request, and handles nonces.

- Both servers must support it with `ES256`. If they do not, or an ordinary token comes back, the call fails. It never falls back to an ordinary token.
- A bound token is useless without its key, so with `.OAuth` the `Vault` keeps the private key next to the token. Whoever can read the vault can use both. With `Vault.Forget`, the key never leaves memory, and the user signs in on every run.
- Turning `dpop` on or off makes the user sign in again.
- Proofs carry the time, so the machine's clock must be right to within a few minutes.
