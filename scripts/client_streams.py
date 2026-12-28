#!/usr/bin/env python3
"""Checks what the client does with streams, tasks and events: against our own server, and against
small servers that break the rules.

usage: client_streams.py path/to/conformance-client path/to/conformance-server
"""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import SHUT_WR, create_connection, create_server, timeout

from servers import start
from together import together

CLIENT, SERVER = sys.argv[1:3]
SUB = "io.modelcontextprotocol/subscriptionId"
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"), flush=True)
    if not ok:
        failures.append(name)


class Ran:
    def __init__(self, r, took):
        self.code, self.out, self.err, self.took = r.returncode, r.stdout, r.stderr, took
        self.lines = r.stdout.splitlines()

    def __repr__(self):
        return f"exit {self.code} after {self.took:.1f}s\n{self.out[-1500:]}\n{self.err[-800:]}"

    def has(self, *wanted):
        return all(w in self.lines for w in wanted)


def until(ok, seconds=60):
    """Waits for `ok`. The limit is only against what never happens."""
    end = time.monotonic() + seconds
    while not ok():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


def run(scenario, url, /, hold=None, **context):
    """Runs a scenario. With `hold`, the client stays alive when it is done until `hold()` is true, and `held` says
    whether it became so. That way what the client did is told from what the end of its process did."""
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "streams/" + scenario, "MCP_CONFORMANCE_CONTEXT": json.dumps({**context, "hold": hold is not None})}
    since = time.monotonic()
    with subprocess.Popen([CLIENT, url], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
        held = hold is not None and until(lambda: hold() or p.poll() is not None) and p.poll() is None
        try:
            out, err = p.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            p.kill()
            raise
    r = Ran(subprocess.CompletedProcess(p.args, p.returncode, out, err), time.monotonic() - since)
    r.held = held
    return r


# ---- Our own server, behind a proxy that sees who hangs up

class Proxy:
    """Notes when the client closes each connection, and what it asked for."""

    def __init__(self, port):
        self.to, self.seen, self.server = port, [], create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.server.getsockname()[1]}/mcp"
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                near, _ = self.server.accept()
            except OSError:
                return
            far = create_connection(("127.0.0.1", self.to))
            note = {"asked": b"", "closed": False, "answered": False}
            self.seen.append(note)
            threading.Thread(target=self.pump, args=(near, far, note, "asked"), daemon=True).start()
            threading.Thread(target=self.pump, args=(far, near, note, "answered"), daemon=True).start()

    @staticmethod
    def pump(a, b, note, way):
        try:
            while data := a.recv(65536):
                if way == "asked":
                    note["asked"] += data
                b.sendall(data)
                note["answered"] |= way == "answered"
        except OSError:
            pass
        if way == "asked":
            note["closed"] = True
        try:
            b.shutdown(SHUT_WR)
        except OSError:
            pass

    def closed(self, method):
        """Whether every connection that asked for `method` is closed."""
        mine = [n for n in self.seen if b'"method":"' + method + b'"' in n["asked"]]
        return bool(mine) and all(n["closed"] for n in mine)

    def count(self, method):
        return sum(n["asked"].count(b'"method":"' + method + b'"') for n in self.seen)


@contextmanager
def our_server():
    server, port = start(SERVER)
    try:
        yield server, port
    finally:
        server.kill()
        server.wait()


def control(name, /, **args):
    return {"tool": "events_conformance_" + name, "args": args}


def test_listen_ours(server, port):
    p = Proxy(port)
    r = run("listen", p.url, tools=True, prompts=True, uris=["test://watched-resource"], calls=["test_trigger_tool_change", "test_trigger_prompt_change"], stop=3, hold=lambda: p.closed(b"subscriptions/listen"))
    check("changes arrive, after what was agreed", r.has("agreed tools=true prompts=true resources=false events=false uris=1 tasks=0", "change tools", "change prompts", "ended stopped", "bye"), r)
    check("stopping closes the connection", r.held, p.seen)
    p = Proxy(port)
    r = run("leave", p.url, tools=True, hold=lambda: p.closed(b"subscriptions/listen"))
    check("cancelling the task leaves a quiet stream", r.has("leaving", "left", "bye"), r)
    check("and closes its connection", r.held, p.seen)


def test_tasks_ours(_, port):
    url = f"http://127.0.0.1:{port}/mcp"
    slow = dict(tool="slow_compute", args={"seconds": 1, "label": "x"})
    r = run("task", url, how="call", **slow)
    check("without tasks turned on, a tool answers directly", r.has("result Computed x") and "notifications/tasks" not in r.out, r)
    r = run("task", url, how="call", tool="failing_job")
    check("and one that needs them is an error", r.code == 1 and "-32021" in r.err, r)
    r = run("task", url, **slow)
    check("start_tool needs tasks turned on", r.code == 1 and "not turned on" in r.err, r)
    r = run("task", url, tasks_on=True, how="call", **slow)
    check("call_tool waits for a task", r.has("result Computed x", "notified notifications/tasks"), r)
    r = run("task", url, tasks_on=True, **slow)
    check("a task can be started, then waited for", r.has("started working", "result Computed x"), r)
    r = run("task", url, tasks_on=True, tool="test_simple_text")
    check("start_tool takes a direct answer", r.lines[:1] == ["done This is a simple text response for testing."], r)
    r = run("task", url, tasks_on=True, tool="slow_compute", args={"seconds": 30}, most=1500)
    check("waiting can end before the task", r.has("no result, same task true: the task is still running"), r)
    r = run("task", url, tasks_on=True, tool="slow_compute", args={"seconds": 30}, how="cancel")
    check("a task can be cancelled", r.has("looked cancelled", "no result, same task true: the task was cancelled"), r)
    r = run("task", url, tasks_on=True, tool="confirm_delete", args={"filename": "f"}, how="call")
    check("a task's question is answered", r.has("result Deleted f"), r)
    r = run("task", url, tasks_on=True, tool="multi_input", how="call")
    check("so are two at once", r.has("result Both answered"), r)
    r = run("task", url, tasks_on=True, tool="test_tool_with_task", how="call")
    check("and one before the task exists", "result Hello" in r.out, r)
    r = run("task", url, tasks_on=True, tool="failing_job", how="call")
    check("a tool that failed is a result", r.has("result The job failed"), r)
    r = run("task", url, tasks_on=True, tool="protocol_error_job", how="call")
    check("a request that failed is an error", r.code == 1 and "-32603" in r.err and "The job crashed" in r.err, r)


def test_long_task_ours(_, port):
    p = Proxy(port)
    r = run("task", p.url, tasks_on=True, tool="slow_compute", args={"seconds": 14, "label": "long"}, how="call")
    listens, looks = p.count(b"subscriptions/listen"), p.count(b"tasks/get")
    # It listens after ten looks. On a slow machine the task can be over before that.
    check("a long task is listened to, not asked about", r.has("result Computed long") and looks <= 12 and (listens == 1 or looks <= 10), (r, listens, looks))


def test_events_ours(_, port):
    url = f"http://127.0.0.1:{port}/mcp"
    r = run("poll", url, name="clock.tick", list=True, times=4)
    check("event types are listed", r.has("type clock.tick true true true", "type polled.tick true false false"), r)
    check("the first poll only gives a place", "page 0 gap=false wait=1000 moved=true" in r.lines[7:9], r)
    check("polling brings events", 'event clock.tick {"count":' in r.out, r)
    r = run("poll", url, name="clock.tick", cursor="nonsense")
    check("a poll reports a gap", "gap=true" in r.out, r)
    r = run("poll", url, name="regional.tick", args={"region": "é"}, times=1)
    check("header arguments are found out", r.code == 0 and "page 0" in r.out, r)
    r = run("poll", url, name="no.such")
    check("an unknown type is an error", r.code == 1 and "-32023" in r.err, r)

    p = Proxy(port)
    r = run("events", p.url, name="clock.tick", beat=1000, stop=4, rounds=2, hold=lambda: p.closed(b"events/stream"))
    check("a stream brings events and beats", r.lines.count("active gap=false cursor=true") == 2 and "quiet" in r.lines and "event clock.tick" in r.out, r)
    counts = [int(n) for n in re.findall(r'"count":(\d+)', r.out)]
    check("and goes on from a cursor without a hole", len(counts) >= 2 and counts == list(range(counts[0], counts[0] + len(counts))), counts)
    check("stopping closes it", r.held, p.seen)
    r = run("events", url, name="clock.tick", cursor="nonsense", stop=1)
    check("a stream reports a gap", r.has("active gap=true cursor=true"), r)
    r = run("events", url, name="live.tick", stop=2)
    check("no cursor where there is no replay", r.has("active gap=false cursor=false", "cursor none"), r)
    # Only two are allowed at once, so the server must have let go of the earlier ones.
    r = run("events", url, name="capped.tick", stop=1, rounds=8)
    kept = r.lines.count("ended stopped")
    check("the server drops a stopped stream", kept == 8, r)
    r = run("events", url, name="regional.tick", args={"region": "a"}, stop=1)
    check("streams find header arguments out too", r.has("ended stopped"), r)
    r = run("events", url, name="clock.tick", stop=4, control=control("yield_error", name="clock.tick"))
    check("trouble upstream does not end it", r.has("trouble -32603", "ended stopped"), r)
    r = run("events", url, name="spare.tick", stop=5, beat=60000, control=control("terminate", name="spare.tick"))
    check("a subscription that is taken away is an error", "broke: the server answered with error -32024: Access revoked" in r.lines, r)
    r = run("events", url, name="clock.tick", stop=2, control=control("yield_gap", name="clock.tick"))
    check("a gap in the middle is reported", r.lines[0] == "active gap=false cursor=true" and "active gap=true cursor=true" in r.lines, r)


class Receiver(BaseHTTPRequestHandler):
    """Hands each delivery to `mcp.client.receive`, and does what it says."""

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        x = {"headers": dict(self.headers.items()), "body": body, "secrets": self.server.secrets}
        said = run("receive", "http://127.0.0.1:1/", **x).lines[0]
        self.server.got.append((x, said))
        status, reply = 200, b""
        if said.startswith("refused "):
            status = int(said.split()[1])
        elif said.startswith("reply "):
            reply = said[6:].encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


def test_webhooks_ours(_, port):
    url = f"http://127.0.0.1:{port}/mcp"
    first, second, other = (run("hook", url, secret_only=True).lines[0] for _ in range(3))
    check("secrets are new each time", first != second and re.fullmatch(r"whsec_[A-Za-z0-9+/]{43}=", first), first)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    server.secrets, server.got = [other], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{server.server_port}"
    base = dict(name="clock.tick", url=here + "/hook")

    def said(start, seconds=60):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for x, s in list(server.got):
                if s.startswith(start):
                    return x, s
            time.sleep(0.05)
        return None, ""

    r = run("hook", url, secret=first, control=control("allow_callback_origin", origin=here), **base)
    check("a receiver without the secret cannot vouch for the endpoint", r.code == 1 and "-32027" in r.err, r)
    check("and refuses the challenge", server.got[-1][1] == "refused 401 no signature fits", server.got[-1])
    server.secrets = [other, first]
    r = run("hook", url, secret=first, **base)
    ok = re.match(r"subscribed (sub_\S+) ends=true gap=false status=false", r.out)
    check("a webhook is set up, challenge and all", ok and said("reply ")[1].startswith('reply {"challenge":"'), r)
    x, line = said("got event")
    check("a delivery is believed", re.fullmatch(r'got event clock.tick \{"count":\d+\} cursor=true by=1', line), line)
    check("it names the subscription", ok and x and {k.lower(): v for k, v in x["headers"].items()}["x-mcp-subscription-id"] == ok[1], x)

    def judged(change):
        y = json.loads(json.dumps(x))
        y["headers"] = {k.lower(): v for k, v in y["headers"].items()}
        change(y)
        return run("receive", url, **y).lines[0]

    check("a copy is still good", judged(lambda y: None).startswith("got event"), "")
    for name, change in {
        "a changed body": lambda y: y.update(body=y["body"].replace("clock", "clack")),
        "a changed id": lambda y: y["headers"].update({"webhook-id": "msg_other"}),
        "a changed time": lambda y: y["headers"].update({"webhook-timestamp": str(int(y["headers"]["webhook-timestamp"]) + 1)}),
        "no signature": lambda y: y["headers"].update({"webhook-signature": "v1, v1a,xx"}),
    }.items():
        got = judged(change)
        check(f"{name} is refused", got == "refused 401 no signature fits", got)
    got = judged(lambda y: y["headers"].update({"webhook-timestamp": str(int(time.time()) - 301)}))
    check("an old delivery is refused", got.startswith("refused 401 webhook-timestamp"), got)
    got = judged(lambda y: y["headers"].pop("webhook-id"))
    check("so is one without an id", got == "refused 400 webhook-id is missing", got)

    server.got.clear()
    r = run("hook", url, secret=second, **base)
    check("renewing changes the secret, and tells how it went", "status=true" in r.out, r)
    x, line = said("got event")
    check("the old secret still works for a while", line.endswith("by=1") and " v1," in {k.lower(): v for k, v in x["headers"].items()}["webhook-signature"], x)
    server.secrets = [second]
    server.got.clear()
    check("and so does the new one", said("got event")[1].endswith("by=0"), server.got)
    run("task", url, how="call", **control("webhook_gap", id=ok[1]))
    check("a gap reaches the receiver", said("got gap")[1] == "got gap cursor=true", server.got)
    r = run("hook", url, drop=True, **base)
    check("a webhook is taken down", r.has("unsubscribed"), r)
    r = run("hook", url, drop=True, **base)
    check("but only once", r.code == 1 and "-32023" in r.err, r)
    run("hook", url, secret=second, **base)
    run("task", url, how="call", **control("webhook_terminate", id=ok[1]))
    check("so does the end", said("got terminated")[1] == "got terminated -32024", server.got)
    r = run("hook", url, name="clock.tick", url="http://example.com/x", secret=first)
    check("a webhook without TLS is not sent", r.code == 1 and "https" in r.err and first not in r.err, r)
    r = run("hook", url, secret="whsec_hunter2", **base)
    check("a weak secret is not used, or shown", r.code == 1 and "hunter2" not in r.err + r.out, r)
    server.shutdown()
    server.server_close()


# ---- Servers that break the rules

class Fake(BaseHTTPRequestHandler):
    """`self.server.play(h, message)` answers each request."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with self.server.lock:
            self.server.asked.append(m)
        self.close_connection = True
        try:
            self.server.play(self, m)
        except OSError:
            pass

    def result(self, m, **result):
        self.body({"jsonrpc": "2.0", "id": m["id"], "result": {"resultType": "complete", **result}})

    def error(self, m, code, message="no"):
        self.body({"jsonrpc": "2.0", "id": m["id"], "error": {"code": code, "message": message}})

    def body(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

    def say(self, value):
        self.wfile.write(b"data: " + json.dumps(value).encode() + b"\n\n")

    def note(self, m, method, sub=None, **params):
        self.say({"jsonrpc": "2.0", "method": "notifications/" + method, "params": {**params, "_meta": {SUB: m["id"] if sub is None else sub}}})

    def finish(self, m):
        self.say({"jsonrpc": "2.0", "id": m["id"], "result": {"resultType": "complete", "_meta": {SUB: m["id"]}}})

    def wait_for_leaving(self, seconds=60):
        """Notes in `left` whether the client hung up."""
        self.connection.settimeout(seconds)
        try:
            gone = self.connection.recv(1) == b""
        except timeout:
            gone = False
        except OSError:
            gone = True
        self.server.left.append(gone)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *_):
        """The client leaves by dropping its connections."""


@contextmanager
def fake(play):
    s = Server(("127.0.0.1", 0), Fake)
    s.play, s.asked, s.left, s.lock = play, [], [], threading.Lock()
    s.url = f"http://127.0.0.1:{s.server_port}/mcp"
    s.count = lambda method: sum(m["method"] == method for m in s.asked)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        yield s
    finally:
        s.shutdown()
        s.server_close()


ACK = "subscriptions/acknowledged"
YES = {"toolsListChanged": True}


def test_listen_fakes():
    def picky(h, m):
        h.stream()
        h.note(m, "tools/list_changed")
        h.note(m, ACK, sub=m["id"] + 7, notifications={"toolsListChanged": True, "promptsListChanged": True})
        h.note(m, ACK, notifications={"toolsListChanged": True, "eventsListChanged": True, "taskIds": ["x"], "resourceSubscriptions": ["a", "c"]})
        h.note(m, "tools/list_changed", sub=m["id"] + 1)
        h.note(m, "tools/list_changed", sub=str(m["id"]))
        h.say({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        h.note(m, "events/list_changed")
        h.note(m, "resources/updated", uri="a/b")
        h.note(m, "tools/list_changed")
        h.finish(m)
    with fake(picky) as s:
        r = run("listen", s.url, tools=True, prompts=True, uris=["a", "b"])
        want = ["agreed tools=true prompts=false resources=false events=false uris=1 tasks=0", "change resource a/b", "change tools", "ended by server", "bye"]
        check("only this subscription counts, and only what was asked for", r.lines == want, r)
        check("strangers are warned about once", r.err.count("warning") == 1, r)

    def comments(h, m):
        h.stream()
        h.note(m, ACK, notifications=YES)
        for _ in range(9):
            time.sleep(0.4)
            h.wfile.write(b":\n\n")
        h.note(m, "tools/list_changed")
        h.wait_for_leaving()
    with fake(comments) as s:
        r = run("listen", s.url, tools=True, stop=2, quiet=3000, hold=lambda: s.left)
        check("a quiet stream with comments does not time out", r.has("change tools", "ended stopped") and r.took > 3, r)
        check("and is left at once", r.held and s.left[0], (r.held, s.left))

    def dead(h, m):
        h.stream()
        h.note(m, ACK, notifications=YES)
        h.wait_for_leaving()
    with fake(dead) as s:
        r = run("listen", s.url, tools=True, quiet=800)
        check("a dead stream does", r.code == 1 and r.has("agreed tools=true prompts=false resources=false events=false uris=0 tasks=0") and "bye" not in r.lines, r)
    # The first handler can record its timeout after the next client has
    # already stopped. Give the closure its own connection history.
    with fake(dead) as s:
        r = run("listen", s.url, tools=True, stop=1, hold=lambda: s.left)
        check("a closure can stop at once", r.has("ended stopped") and r.held and s.left[0], (r, s.left))

    def silent(h, m):
        h.stream()
        h.wait_for_leaving()
    with fake(silent) as s:
        r = run("listen", s.url, tools=True, quiet=800)
        check("a stream that never says anything fails", r.code == 1 and not r.lines, r)

    def mute(h, m):
        h.stream()
        while True:
            h.wfile.write(b":\n\n")
            time.sleep(0.1)
    with fake(mute) as s:
        r = run("listen", s.url, tools=True, client_quiet=1000)
        check("so does one that only sends comments", r.code == 1 and not r.lines, r)

    def babble(h, m):
        h.stream()
        while True:
            h.note(m, "tools/list_changed")
            time.sleep(0.05)
    with fake(babble) as s:
        r = run("listen", s.url, tools=True, client_quiet=1000)
        check("and one that never acknowledges", r.code == 1 and "acknowledged" in r.err, r)

    def hasty(h, m):
        h.stream()
        h.finish(m)
    with fake(hasty) as s:
        r = run("listen", s.url, tools=True)
        check("an end without an acknowledgment is an error", r.code == 1 and "acknowledged" in r.err, r)

    def huge(h, m):
        h.stream()
        h.note(m, ACK, notifications=YES)
        h.wfile.write(b"data: ")
        for _ in range(400):
            h.wfile.write(b"x" * 65536)
    with fake(huge) as s:
        r = run("listen", s.url, tools=True)
        check("a message without end is cut off", r.code == 1 and "too large" in r.err, r)


def test_listen_again():
    turns = []

    def flaky(h, m):
        turns.append(1)
        h.stream()
        if len(turns) in (1, 4):
            h.note(m, ACK, notifications=YES)
        if len(turns) == 4:
            h.note(m, "tools/list_changed")
            h.wait_for_leaving()
    with fake(flaky) as s:
        r = run("listen", s.url, tools=True)
        check("a dropped stream is an error", r.code == 1 and "closed the stream" in r.err and len(s.asked) == 1, r)
        turns.clear()
        r = run("listen", s.url, tools=True, reconnects=3, stop=3)
        check("connecting again is agreed again", [l[:6] for l in r.lines] == ["agreed", "agreed", "change", "ended ", "bye"] and r.took > 3, r)
        turns.clear()
        r = run("listen", s.url, tools=True, reconnects=1)
        check("but not forever", r.code == 1 and len(turns) == 2, (r, len(turns)))

    with fake(lambda h, m: h.error(m, -32601)) as s:
        r = run("listen", s.url, tools=True, reconnects=5)
        check("a refusal is not tried again", r.code == 1 and "-32601" in r.err and len(s.asked) == 1, r)
        r = run("listen", s.url)
        check("listening for nothing is not sent", r.code == 1 and len(s.asked) == 1, r)
        r = run("listen", s.url, tasks=["t"])
        check("nor for tasks that are not turned on", r.code == 1 and len(s.asked) == 1, r)


def task(status, **more):
    return {"taskId": "t 1", "status": status, "createdAt": "2026-01-01T00:00:00Z", "lastUpdatedAt": "2026-01-01T00:00:00Z", "ttlMs": None, **more}


DONE = task("completed", result={"content": [{"type": "text", "text": "fine"}]})


def question(key, method="elicitation/create"):
    return {key: {"method": method, "params": {"mode": "form", "message": "?", "requestedSchema": {"type": "object"}}}}


def tasks_that(get, listen=None, seed=None):
    """A server whose `tasks/get` answers with `get(n)` the nth time: a task, an error code, or None to hang up."""
    looks = []

    def play(h, m):
        if m["method"] == "tools/call":
            return h.result(m, **{**(seed or task("working", pollIntervalMs=1)), "resultType": "task"})
        if m["method"] == "tasks/get":
            looks.append(1)
            got = get(len(looks))
            return None if got is None else h.error(m, got) if isinstance(got, int) else h.result(m, **got)
        if m["method"] == "subscriptions/listen":
            return listen(h, m) if listen else h.error(m, -32601)
        h.result(m)
    return play


def go(play, how="call", hold=None, **more):
    with fake(play) as s:
        return run("task", s.url, tasks_on=True, how=how, tool="t", hold=hold and (lambda: hold(s)), **more), s


def test_task_fakes():
    r, s = go(tasks_that(lambda n: DONE if n > 3 else task("working", pollIntervalMs=0)))
    # Four looks, each at least half a second after what came before. All of that is within the time the client ran.
    check("a server cannot make the client hurry", r.has("result fine") and s.count("tasks/get") == 4 and r.took > 2, (r, s.asked))
    declared = s.asked[0]["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"]
    check("tasks are declared", declared.get("extensions") == {"io.modelcontextprotocol/tasks": {}}, declared)
    r, _ = go(tasks_that(lambda n: DONE, seed=task("completed", pollIntervalMs=10**18)))
    # Pauses are cut to a minute, so whoever took one would be later than this.
    check("a task that is over at once is fetched at once", r.has("result fine") and r.took < 50, r)
    r, _ = go(tasks_that(lambda n: task("working", pollIntervalMs=10**18, ttlMs=2**63)), how="wait", most=1500)
    check("huge numbers do no harm", r.code == 0 and "still running" in r.out and r.took < 50, r)
    r, s = go(tasks_that(lambda n: task("pondering")))
    check("an unknown status is an error, and the task is cancelled", r.code == 1 and "status" in r.err and s.count("tasks/cancel") == 1, r)
    r, _ = go(tasks_that(lambda n: -32602 if n > 1 else task("working")), how="wait")
    check("a task can vanish", r.has("no result, same task true: the server does not have the task, or no longer"), r)
    # Lose only the first status reply. A retry would see a completed task,
    # but the shortest retry delay is longer than this caller's whole wait.
    r, s = go(tasks_that(lambda n: None if n == 1 else DONE), how="wait", deaf=True, most=20)
    check("a status retry stops at the wait limit", r.code == 0 and r.has("no result, same task true: the task is still running")
          and s.count("tasks/get") == 1 and not s.count("tasks/cancel"), (r, s.count("tasks/get")))
    r, s = go(tasks_that(lambda n: None if n == 1 else DONE), how="wait", deaf=True, most=5000)
    check("a retry can finish within the wait limit", r.has("result fine") and s.count("tasks/get") == 2, r)


def test_task_hangups():
    r, _ = go(tasks_that(lambda n: None if n in (1, 2) else DONE))
    check("a broken connection is not the end of a task", r.has("result fine"), r)
    r, s = go(tasks_that(lambda n: None))
    check("many are", r.code == 1 and s.count("tasks/get") == 5, (r, s.count("tasks/get")))


def test_task_new_questions():
    r, s = go(tasks_that(lambda n: task("input_required", pollIntervalMs=1, inputRequests=question(f"q{n}"))), how="call")
    check("a question under ever new keys ends", r.code == 1 and "keeps asking" in r.err and s.count("tasks/update") == 16 and s.count("tasks/cancel") == 1, (r, s.count("tasks/update")))


def test_task_same_question():
    r, s = go(tasks_that(lambda n: task("input_required", pollIntervalMs=1, inputRequests=question("q"))), how="call")
    check("the same question is answered once, and not waited for forever", r.code == 1 and s.count("tasks/update") == 1, r)


def test_task_replies():
    r, s = go(tasks_that(lambda n: task("input_required", inputRequests=question("q", "sampling/createMessage"))))
    check("a question nobody can answer cancels the task", r.code == 1 and "cannot give: q" in r.err and s.count("tasks/cancel") == 1, r)
    r, _ = go(tasks_that(lambda n: {**DONE, "taskId": "other"}))
    check("another task's result is not taken", r.code == 1 and "another task" in r.err, r)
    r, _ = go(tasks_that(lambda n: task("completed")))
    check("a result that is missing is an error", r.code == 1 and "not a task" in r.err, r)
    r, _ = go(tasks_that(lambda n: task("completed", result={"content": [{"type": "extra"}]})))
    check("a completed task cannot lose a result block", r.code == 1 and "not a task" in r.err, r)
    with fake(lambda h, m: h.result(m, content={})) as s:
        r = run("task", s.url, tasks_on=True, how="wait", tool="t")
        check("start_tool checks direct answers too", r.code == 1 and "content" in r.err, r)
    with fake(tasks_that(lambda n: DONE)) as s:
        r = run("task", s.url, how="call", tool="t")
        check("a task nobody asked for is an error", r.code == 1 and "unexpected result type task" in r.err and len(s.asked) == 1, r)


def test_task_pushes():
    def pushes(h, m):
        h.stream()
        h.note(m, ACK, notifications={"taskIds": ["t 1"]})
        time.sleep(0.5)
        h.note(m, "tasks", **{**DONE, "taskId": "stranger"})
        h.note(m, "tasks", **task("working", statusMessage="half"))
        h.note(m, "tasks", **DONE)
        h.wait_for_leaving()
    # A minute is the longest pause there is. Whatever arrives in less was not asked for.
    slow = task("working", pollIntervalMs=60_000)
    r, s = go(tasks_that(lambda n: slow, pushes), how="wait", hold=lambda s: s.left)
    check("a server that wants to be asked rarely is listened to", r.has("result fine") and r.took < 50 and r.lines.count("notified notifications/tasks") == 3, r)
    check("and left afterwards", r.held and s.left[0], (r.held, s.left))

    answered = []

    def thinks(h, m):
        answered.append(1)
        h.stream()
        h.note(m, ACK, notifications={"taskIds": ["t 1"]})
        time.sleep(0.5)
        h.note(m, "tasks", **DONE)
        h.wait_for_leaving()
    asks = {**slow, **task("input_required", inputRequests=question("q"))}
    r, s = go(tasks_that(lambda n: asks if n == 1 else slow, thinks), how="wait")
    check("an answer that is taken is noticed soon, too", r.has("result fine") and r.took < 50 and s.count("tasks/update") == 1, r)

    def forgets(h, m):
        h.stream()
        h.note(m, ACK, notifications={"taskIds": ["t 1"]})
        h.wait_for_leaving()
    r, _ = go(tasks_that(lambda n: slow if n == 1 else DONE, forgets), how="wait")
    check("a change just before listening is noticed", r.has("result fine") and r.took < 50, r)

    def declines(h, m):
        h.stream()
        h.note(m, ACK, notifications={})
        h.wait_for_leaving()
    for name, listen in {"declines": declines, "refuses": None}.items():
        r, s = go(tasks_that(lambda n: DONE if n > 2 else task("working", pollIntervalMs=5_000), listen), how="wait")
        check(f"if the server {name}, it is asked instead", r.has("result fine") and s.count("subscriptions/listen") == 1, (r, s.asked))


def test_event_fakes():
    beat = {"heartbeatMs": 1000}
    event = dict(eventId="e1", name="n", timestamp="2026-01-01T00:00:00Z", data={"a": 1})

    def picky(h, m):
        h.stream()
        h.note(m, "events/event", **event, cursor="0")
        h.note(m, "events/active", cursor="1", truncated=False, **beat)
        h.note(m, "events/event", sub=99, **event, cursor="2")
        h.note(m, "events/event", **{**event, "name": "other"}, cursor="3")
        h.note(m, "events/event", **event, cursor="5")
        h.finish(m)
    with fake(picky) as s:
        r = run("events", s.url, name="n")
        check("only this stream's events count", r.lines == ["active gap=false cursor=true", 'event n {"a":1} at=true meta=', "ended by server", "cursor 5", "bye"], r)

    def malformed(h, m):
        h.stream()
        h.note(m, "events/active", cursor="1", truncated=False, **beat)
        h.note(m, "events/event", **{**event, "data": 5}, cursor="4")
        h.note(m, "events/heartbeat", cursor="5")
        h.finish(m)
    with fake(malformed) as s:
        r = run("events", s.url, name="n")
        check("the stream stops before a malformed event", "broke: the server does not speak MCP" in r.out and "cursor 1" in r.lines and "quiet" not in r.lines, r)

    def bad_beat(h, m):
        h.stream()
        h.note(m, "events/active", cursor="1", truncated=False, **beat)
        h.note(m, "events/heartbeat", cursor=2)
        h.finish(m)
    with fake(bad_beat) as s:
        r = run("events", s.url, name="n")
        check("a bad heartbeat cursor cannot erase the last good one", "broke: the server does not speak MCP" in r.out and "cursor 1" in r.lines and "quiet" not in r.lines, r)

    for modes in [{}, [], ["poll", "other"]]:
        descriptor = {"name": "n", "description": "test", "inputSchema": {"type": "object"}, "delivery": modes}
        with fake(lambda h, m: h.result(m, events=[descriptor])) as s:
            r = run("poll", s.url, name="n", list=True, times=0)
            check(f"the list rejects delivery {modes}", r.code == 1 and "events/list" in r.err, r)
    page = dict(events=[event], cursor="c", truncated=False, hasMore=False, nextPollMs=1000)
    for bad in [dict(events={}), dict(events=[event, {"name": "n"}]), dict(events=[{**event, "timestamp": "bad"}]),
                dict(cursor=2), dict(truncated="yes"), dict(hasMore=1)]:
        with fake(lambda h, m: h.result(m, **{**page, **bad})) as s:
            r = run("poll", s.url, name="n", times=1)
            check(f"a poll refuses {bad}", r.code == 1 and "event" in r.err, r)

    with fake(lambda h, m: h.result(m, id="sub_1", refreshBefore=None, cursor=3, truncated=False)) as s:
        r = run("hook", s.url, name="n", url="https://example.com/h", secret="whsec_" + "A" * 32)
        check("a bad cursor fails the subscription", r.code == 1 and "cursor" in r.err, r)


def test_event_beats():
    beat = {"heartbeatMs": 1000}
    event = dict(eventId="e1", name="n", timestamp="2026-01-01T00:00:00Z", data={"a": 1})

    def slow(h, m):
        h.stream()
        h.note(m, "events/active", cursor=f"at {m['params']['cursor']}", truncated=m["params"]["cursor"] is None, heartbeatMs=2500)
        time.sleep(4)
        h.note(m, "events/heartbeat", cursor="z")
        h.wait_for_leaving()
    with fake(slow) as s:
        r = run("events", s.url, name="n", beat=1000, stop=2)
        check("a slower beat than asked for is put up with", r.lines == ["active gap=true cursor=true", "quiet", "ended stopped", "cursor z", "bye"] and len(s.asked) == 2, (r, s.asked))
        check("without losing the place", s.asked[-1]["params"]["cursor"] == "at None", s.asked)

    greed = [1000]

    def greedy(h, m):
        greed[0] += 500
        h.stream()
        h.note(m, "events/active", cursor="c", truncated=False, heartbeatMs=2**62 if greed[0] > 9e9 else greed[0] * 1000)
        h.wait_for_leaving()
    with fake(greedy) as s:
        r = run("events", s.url, name="n", beat=1000, stop=1)
        check("a server cannot make the client reconnect for long", r.has("ended stopped") and len(s.asked) <= 12, (r, len(s.asked)))

    def drops(h, m):
        h.stream()
        h.note(m, "events/active", cursor="1", truncated=False, **beat)
        h.note(m, "events/event", **event, cursor="2")
    with fake(drops) as s:
        r = run("events", s.url, name="n", rounds=2)
        check("a dropped stream is an error, and the cursor survives", "broke: the server closed the stream without an answer" in r.lines and s.asked[-1]["params"]["cursor"] == "2", r)

    def dies(h, m):
        h.stream()
        h.note(m, "events/active", cursor="1", truncated=False, **beat)
        h.wait_for_leaving()
    with fake(dies) as s:
        r = run("events", s.url, name="n", beat=1000)
        check("three missing beats are a lost connection", "broke:" in r.out and r.took > 2.5, r)

    with fake(lambda h, m: h.result(m, events=[], cursor="same", truncated=False, hasMore=True, nextPollMs=0)) as s:
        r = run("poll", s.url, name="n", cursor="same", times=3)
        check("polls for nothing are spread out", r.lines.count("page 0 gap=false wait=1000 moved=false") == 3, r)
    with fake(lambda h, m: h.result(m, events=[event], cursor="c", truncated=True, hasMore=True, nextPollMs=10**17)) as s:
        r = run("poll", s.url, name="n")
        check("events after a gap come with it", r.has('event n {"a":1}', "page 1 gap=true wait=0 moved=true"), r)
    with fake(lambda h, m: h.result(m, events=[], nextPollMs=10**17)) as s:
        r = run("poll", s.url, name="n")
        check("a missing cursor is none, and a long wait is bounded", r.has("page 0 gap=false wait=3600000 moved=false"), r)
    with fake(lambda h, m: h.result(m, id="sub_1", refreshBefore="soon", cursor=None, truncated=False)) as s:
        r = run("hook", s.url, name="n", url="https://example.com/h", secret="whsec_" + "A" * 32)
        check("a lifetime that makes no sense is an error", r.code == 1 and "how long it lasts" in r.err, r)


def test_goodbye_ours(server, port):
    p = Proxy(port)

    def stop():
        until(lambda: any(n["answered"] for n in p.seen))
        server.send_signal(signal.SIGTERM)
    threading.Thread(target=stop, daemon=True).start()
    r = run("listen", p.url, tools=True)
    check("a server that stops says goodbye", r.has("ended by server"), r)


def ours(test):
    """A server for each, because they turn on faults in it and count what it holds."""
    with our_server() as (server, port):
        test(server, port)


OURS = [test_listen_ours, test_tasks_ours, test_long_task_ours, test_events_ours, test_webhooks_ours, test_goodbye_ours]
failures += together(
    test_listen_fakes, test_listen_again, test_task_fakes, test_task_hangups, test_task_new_questions, test_task_same_question, test_task_replies,
    test_task_pushes, test_event_fakes, test_event_beats, *((ours, t) for t in OURS),
)
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
