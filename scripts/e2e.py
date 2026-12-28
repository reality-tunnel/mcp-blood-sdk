#!/usr/bin/env python3
"""Checks the transports against a real process: what the conformance suite does not cover.

usage: e2e.py path/to/conformance-server [http | stdio]

No check may depend on how fast the machine is. That something does not hold others up is shown by holding it open for as
long as the others take (`Upstream.held`), and not by a clock. `PATIENCE` is only against what hangs.
"""

import asyncio
import json
import resource
import signal
import socket
import subprocess
import sys
import threading
import time

from servers import free_port, start

VERSION = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": VERSION,
    "io.modelcontextprotocol/clientCapabilities": {},
}
failures = []
PATIENCE = 60


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def message(id, method, **params):
    meta = {**META, **params.pop("meta", {})}
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": {**params, "_meta": meta}}


class Http:
    """One raw connection, so tests control every byte."""

    def __init__(self, port):
        self.port = port
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=PATIENCE)
        self.buf = b""

    def head(self, body, **extra):
        lines = {
            "Host": f"127.0.0.1:{self.port}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": VERSION,
            "Mcp-Method": body["method"],
        }
        if "name" in body["params"]:
            lines["Mcp-Name"] = body["params"]["name"]
        lines.update(extra)
        return "POST /mcp HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in lines.items())

    def send(self, body, **extra):
        data = json.dumps(body).encode()
        self.sock.sendall(self.head(body, **extra).encode() + b"Content-Length: %d\r\n\r\n" % len(data) + data)

    def until(self, mark):
        while mark not in self.buf:
            more = self.sock.recv(65536)
            if not more:
                raise EOFError(self.buf)
            self.buf += more
        out, self.buf = self.buf.split(mark, 1)
        return out

    def exactly(self, n):
        while len(self.buf) < n:
            more = self.sock.recv(65536)
            if not more:
                raise EOFError(self.buf)
            self.buf += more
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def response(self):
        head = self.until(b"\r\n\r\n").decode()
        status = int(head.split()[1])
        headers = {k.lower(): v.strip() for k, v in (l.split(":", 1) for l in head.split("\r\n")[1:])}
        if headers.get("transfer-encoding") == "chunked":
            return status, headers, None
        return status, headers, self.exactly(int(headers["content-length"]))

    def chunk(self):
        size = int(self.until(b"\r\n"), 16)
        data = self.exactly(size)
        self.exactly(2)
        return data

    def event(self):
        """The next SSE message, or None at the end of the stream."""
        while True:
            data = self.chunk()
            if not data:
                return None
            if data.startswith(b"event:"):
                return json.loads(data.decode().split("data: ", 1)[1])

    def ask(self, body, **extra):
        self.send(body, **extra)
        status, _, data = self.response()
        return status, json.loads(data) if data else None

    def raw(self, data):
        self.sock.sendall(data)
        return self.response()

    def close(self):
        self.sock.close()


def test_http(port):
    c = Http(port)
    status, r = c.ask(message(1, "tools/list"))
    check("keep-alive: first request", status == 200 and r["id"] == 1, r)
    status, r = c.ask(message("two", "server/discover"))
    check("keep-alive: second request on the connection", status == 200 and r["id"] == "two", r)

    c.send(message(3, "tools/list"))
    c.send(message(4, "tools/list"))
    ids = [json.loads(c.response()[2])["id"] for _ in range(2)]
    check("pipelined requests are answered in order", ids == [3, 4], ids)

    c.send(message(5, "tools/call", name="test_tool_with_progress", arguments={}, meta={"progressToken": "p"}))
    status, headers, _ = c.response()
    events = [c.event() for _ in range(5)]
    check("progress streams as SSE", headers.get("content-type") == "text/event-stream", headers)
    check("the answer ends the stream", events[3]["id"] == 5 and events[4] is None, events)
    status, r = c.ask(message(6, "tools/list"))
    check("the connection survives a stream", r["id"] == 6, r)

    body = json.dumps(message(7, "tools/list")).encode()
    c.sock.sendall(c.head(message(7, "tools/list")).encode() + b"Transfer-Encoding: chunked\r\n\r\n")
    for i in range(0, len(body), 7):
        part = body[i : i + 7]
        c.sock.sendall(b"%x\r\n" % len(part) + part + b"\r\n")
    c.sock.sendall(b"0\r\n\r\n")
    check("chunked request body", json.loads(c.response()[2])["id"] == 7)

    c.sock.sendall(c.head(message(8, "tools/list")).encode() + b"Expect: 100-continue\r\nContent-Length: %d\r\n\r\n" % len(body))
    check("100-continue", b"100" in c.until(b"\r\n\r\n"))
    c.sock.sendall(body)
    check("body after 100-continue", c.response()[0] == 200)

    status, r = c.ask({"jsonrpc": "2.0", "method": "notifications/x", "params": {}})
    check("notifications get 202", status == 202 and r is None, (status, r))
    host = f"Host: localhost:{port}\r\n".encode()
    status, headers, _ = c.raw(b"GET /mcp HTTP/1.1\r\n" + host + b"\r\n")
    check("GET gets 405", status == 405 and headers.get("allow") == "POST", (status, headers))
    check("other paths get 404", c.raw(b"GET /else HTTP/1.1\r\n" + host + b"\r\n")[0] == 404)
    check("foreign Host gets 403", c.ask(message(1, "tools/list"), Host="evil.example")[0] == 403)
    check("foreign Origin gets 403", c.ask(message(1, "tools/list"), Origin="https://localhost.evil.example")[0] == 403)
    check("null Origin gets 403", c.ask(message(1, "tools/list"), Origin="null")[0] == 403)
    check("local Origin is allowed", c.ask(message(1, "tools/list"), Origin="http://localhost:5173")[0] == 200)
    check("IPv6 loopback Host is allowed", c.ask(message(1, "tools/list"), Host="[::1]:80")[0] == 200)
    check("other media types get 415", c.ask(message(1, "tools/list"), **{"Content-Type": "text/plain"})[0] == 415)
    c.close()

    for name, data, want in [
        ("garbage", b"\x00\x01\x02\r\n\r\n", 400),
        ("two lengths", b"POST /mcp HTTP/1.1\r\n" + host + b"Content-Length: 1\r\nContent-Length: 2\r\n\r\n", 400),
        ("huge body", b"POST /mcp HTTP/1.1\r\n" + host + b"Content-Length: 99999999\r\n\r\n", 413),
        ("bad chunk", b"POST /mcp HTTP/1.1\r\n" + host + b"Transfer-Encoding: chunked\r\n\r\nzz\r\n", 400),
    ]:
        c = Http(port)
        status, _, _ = c.raw(data)
        check(f"{name} gets {want}", status == want, status)
        try:
            check(f"{name} closes the connection", c.sock.recv(1) == b"")
        except ConnectionResetError:
            check(f"{name} closes the connection", True)
        c.close()

    c = Http(port)
    c.sock.sendall(b"POST /mcp HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: 1\r\n\r\n{")
    status, _, data = c.response()
    check("bad JSON gets 400", status == 400 and json.loads(data)["error"]["code"] == -32700, data)
    c.close()


def listen(port, id, **wanted):
    c = Http(port)
    c.send(message(id, "subscriptions/listen", notifications=wanted))
    c.response()
    return c, c.event()


def test_subscriptions(port):
    key = "io.modelcontextprotocol/subscriptionId"
    streams = [listen(port, f"s{i}", toolsListChanged=True) for i in range(60)]
    acked = all(a["method"] == "notifications/subscriptions/acknowledged" and a["params"]["_meta"][key] == f"s{i}" for i, (_, a) in enumerate(streams))
    check("60 subscriptions open at once", acked)
    other, _ = listen(port, "other", promptsListChanged=True)
    c = Http(port)
    c.ask(message(1, "tools/call", name="test_trigger_tool_change", arguments={}))
    got = [s.event() for s, _ in streams]
    check("each gets the change under its own id", all(g["params"]["_meta"][key] == f"s{i}" for i, g in enumerate(got)))
    c.ask(message(2, "tools/call", name="test_trigger_prompt_change", arguments={}))
    check("a stream carries only what it asked for", other.event()["method"] == "notifications/prompts/list_changed")
    for s, _ in streams[:50]:
        s.close()
    time.sleep(0.5)
    again = [Http(port) for _ in range(80)]
    check("closed subscriptions free their connections", all(a.ask(message(1, "tools/list"))[0] == 200 for a in again))
    for a in again:
        a.close()
    time.sleep(0.5)
    return [s for s, _ in streams[50:]] + [other]


TASKS = {"io.modelcontextprotocol/clientCapabilities": {"elicitation": {}, "extensions": {"io.modelcontextprotocol/tasks": {}}}}


def stream(port, id, name, **params):
    c = Http(port)
    c.send(message(id, "events/stream", name=name, **params))
    c.response()
    return c, c.event()


def test_events(port):
    key = "io.modelcontextprotocol/subscriptionId"
    streams = [stream(port, f"e{i}", "clock.tick") for i in range(150)]
    check("150 event streams, beyond the connection limit", all(a["method"] == "notifications/events/active" for _, a in streams))
    c = Http(port)
    check("other requests still get through", c.ask(message(1, "tools/list"))[0] == 200)
    c.close()

    def next_event(s):
        while (e := s.event())["method"] != "notifications/events/event":
            pass
        return e["params"]

    got = [next_event(s) for s, _ in streams]
    check("each stream gets events under its own id", all(g["_meta"][key] == f"e{i}" for i, g in enumerate(got)))
    cursor = got[0]["cursor"]
    late = next_event(streams[0][0])
    again, active = stream(port, "again", "clock.tick", cursor=cursor)
    check("reconnecting with a cursor replays what was missed", next_event(again)["eventId"] == late["eventId"] and not active["params"]["truncated"], late)
    for s, _ in streams[1:]:
        s.close()
    again.close()
    return [streams[0][0]]


def test_tasks(port):
    c = Http(port)
    _, r = c.ask(message(1, "tools/call", name="slow_compute", arguments={"seconds": 3}, meta=TASKS))
    id = r["result"]["taskId"]
    look = lambda: c.ask(message(2, "tasks/get", taskId=id, meta=TASKS), **{"Mcp-Name": id})[1]
    until(lambda: "statusMessage" in look()["result"])
    r = look()
    check("progress becomes the task's status message", " of 60" in r["result"].get("statusMessage", ""), r)
    w = Http(port)
    w.send(message("t", "subscriptions/listen", notifications={"taskIds": [id, "unknown"]}, meta=TASKS))
    w.response()
    ack = w.event()
    check("only known tasks are watched", ack["params"]["notifications"] == {"taskIds": [id]}, ack)
    first, last = w.event(), w.event()
    check("a watched task announces its result", first["params"]["status"] == "working" and last["params"]["status"] == "completed" and "content" in last["params"]["result"], last)
    w.close()
    status, r = c.ask(message(3, "subscriptions/listen", notifications={"taskIds": [id]}))
    check("watching tasks needs the extension", status == 400 and r["error"]["code"] == -32021, r)
    c.close()


def test_cancel(port):
    watcher, _ = listen(port, "w", resourceSubscriptions=["test://cancelled"])
    c = Http(port)
    c.send(message(1, "tools/call", name="test_wait_for_cancel", arguments={}, meta={"progressToken": "p"}))
    # It says so when it runs. Only a tool that was cancelled tells the watcher.
    c.response()
    c.event()
    c.close()
    r = watcher.event()
    check("a disconnect cancels the running tool", r["params"]["uri"] == "test://cancelled", r)
    watcher.close()


class Upstream:
    """A slow service for tools to call. `/PATH?ms=N` answers after N ms, and `/held...` after `release`. Counts clients
    that hang up."""

    def __init__(self):
        self.port = 0
        self.calls = self.hangups = self.connections = self.waiting = 0
        started = threading.Event()
        threading.Thread(target=lambda: asyncio.run(self.serve(started)), daemon=True).start()
        started.wait()

    async def serve(self, started):
        self.loop, self.gate = asyncio.get_running_loop(), asyncio.Event()
        server = await asyncio.start_server(self.client, "127.0.0.1", 0, backlog=2048)
        self.port = server.sockets[0].getsockname()[1]
        started.set()
        await server.serve_forever()

    async def client(self, reader, writer):
        self.connections += 1
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                self.calls += 1
                path = head.split()[1].decode()
                ms = int(path.split("ms=")[1]) if "ms=" in path else 0
                gone = asyncio.create_task(reader.read(1))
                if path.startswith("/held"):
                    freed = asyncio.create_task(self.gate.wait())
                    self.waiting += 1
                    await asyncio.wait([gone, freed], return_when=asyncio.FIRST_COMPLETED)
                    self.waiting -= 1
                    freed.cancel()
                else:
                    await asyncio.wait([gone], timeout=ms / 1000)
                if gone.done():
                    self.hangups += 1
                    break
                gone.cancel()
                await asyncio.gather(gone, return_exceptions=True)
                status, body = b"200 OK", path.split("?")[0].encode()
                if path.startswith("/missing"):
                    status = b"404 Not Found"
                if path.startswith("/huge"):
                    body = b"x" * 200_000
                writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        writer.close()

    def url(self, path, ms=0):
        return f"http://127.0.0.1:{self.port}/{path}?ms={ms}"

    def held(self, count):
        """Whether so many requests are being held at the same time."""
        return until(lambda: self.waiting >= count)

    def release(self):
        """Answers all that are held. Those that come afterwards are held again."""
        async def pulse():
            self.gate.set()
            self.gate = asyncio.Event()
        asyncio.run_coroutine_threadsafe(pulse(), self.loop).result()

    def saw_hangup(self, before):
        return until(lambda: self.hangups > before)


def until(ok):
    end = time.monotonic() + PATIENCE
    while not ok():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


def wait_for(id, meta={}, **arguments):
    return message(id, "tools/call", name="wait_for", arguments=arguments, meta=meta)


def text(r):
    return r["result"]["content"][0]["text"]


def test_waits(port):
    up = Upstream()
    c = Http(port)
    start = time.time()
    _, r = c.ask(wait_for(1, ms=100))
    check("a handler can sleep without a thread", text(r) == "slept" and time.time() - start >= 0.1, (r, time.time() - start))
    _, r = c.ask(wait_for(2, ms=20, urls=[up.url("a", 50), up.url("missing"), up.url("b")]))
    check("results come in the order they were asked for", text(r) == "slept\n200 /a\n404 /missing\n200 /b", r)
    _, r = c.ask(wait_for(3))
    check("waiting for nothing answers at once", text(r) == "", r)
    _, r = c.ask(wait_for(4, urls=[up.url("held-late"), up.url("a")], timeout=3000))
    check("a timeout keeps what did arrive", text(r) == "failed: Timed out\n200 /a", r)
    # Nobody listens on the first. A socket that is bound and does not listen would not do: macOS lets callers hang.
    _, r = c.ask(wait_for(5, urls=[f"http://127.0.0.1:{free_port()}/", "nonsense", up.url("huge")]))
    lines = text(r).split("\n")
    check("requests that fail say so", len(lines) == 3 and all(l.startswith("failed: ") for l in lines) and "large" in lines[2], r)
    _, r = c.ask(message(6, "resources/read", uri="test://waited"), **{"Mcp-Name": "test://waited"})
    check("reading a resource can wait too", r["result"]["contents"][0]["text"] == "Worth the wait", r)

    c.send(wait_for(7, ms=100))
    c.send(message(8, "tools/list"))
    ids = [json.loads(c.response()[2])["id"] for _ in range(2)]
    check("a request sent during a wait is answered after it", ids == [7, 8], ids)

    c.send(message(9, "tools/call", name="wait_twice", arguments={"ms": 100}, meta={"progressToken": "p"}))
    _, headers, _ = c.response()
    first, second, third, end = c.event(), c.event(), c.event(), c.event()
    good = [first["params"]["progress"], second["params"]["progress"], third.get("id"), end] == [1, 2, 9, None]
    check("a tool can wait twice and report progress between", good and text(third) == "two", (first, second, third))
    slow = Http(port)
    slow.send(message(9, "tools/call", name="wait_twice", arguments={"ms": 10 * PATIENCE * 1000}, meta={"progressToken": "p"}))
    slow.response()
    check("progress is sent while the tool still waits", slow.event()["params"]["progress"] == 1)
    slow.close()
    check("the connection survives a wait", c.ask(message(10, "tools/list"))[1]["id"] == 10)

    def signal_tool(id, name, value):
        return c.ask(message(id, "tools/call", name="send_signal", arguments={"signal": name, "value": value}))

    w = Http(port)
    w.send(wait_for(1, signal="s1"))
    time.sleep(0.1)
    signal_tool(11, "s1", "late")
    check("a signal ends a wait", text(json.loads(w.response()[2])) == "signal late")
    signal_tool(12, "s2", "early")
    check("a signal can come first", text(w.ask(wait_for(2, signal="s2"))[1]) == "signal early")

    # The first call has its signal and still sleeps when the second begins to wait for the next one.
    # A machine that stalls can let the second go first. Then nothing is lost either, but it proves
    # nothing, so there is another try.
    other = Http(port)
    ends = []
    for n in range(10):
        name = f"next-{n}"
        w.send(wait_for(20, signal=name, ms=300, timeout=3000))
        time.sleep(0.1)
        signal_tool(21, name, "one")
        other.send(wait_for(22, signal=name, timeout=3000))
        time.sleep(0.5)
        signal_tool(23, name, "two")
        ends.append((text(json.loads(w.response()[2])).split("\n")[-1], text(json.loads(other.response()[2]))))
        if ends[-1] == ("signal one", "signal two"):
            break
    check("a call that ends leaves the next one's signal alone", all(sorted(e) == ["signal one", "signal two"] for e in ends) and ends[-1][1] == "signal two", ends)
    other.close()

    before = up.hangups
    w.send(wait_for(3, urls=[up.url("held-abandoned")]))
    up.held(1)
    w.close()
    check("a disconnect gives up the request behind it", up.saw_hangup(before))

    # The caller has its task although what the task waits for does not come before `release`.
    _, r = c.ask(wait_for(13, meta=TASKS, urls=[up.url("held-task")]))
    id = r["result"]["taskId"]
    look = lambda: c.ask(message(14, "tasks/get", taskId=id, meta=TASKS), **{"Mcp-Name": id})[1]["result"]
    held = up.held(1) and look()["status"] == "working"
    up.release()
    until(lambda: look()["status"] != "working")
    r = look()
    check("a task can wait", held and r["status"] == "completed" and text(r) == "200 /held-task", (held, r))
    before = up.hangups
    _, r = c.ask(wait_for(15, meta=TASKS, urls=[up.url("held-task")]))
    id = r["result"]["taskId"]
    up.held(1)
    c.ask(message(16, "tasks/cancel", taskId=id, meta=TASKS), **{"Mcp-Name": id})
    check("cancelling a task gives up its request", up.saw_hangup(before))

    crowd = [Http(port) for _ in range(1000)]
    for i, k in enumerate(crowd):
        k.send(wait_for(i, ms=1000) if i % 2 else wait_for(i, urls=[up.url(f"held-{i}")]))
    # More than there are threads, and none of them can end yet.
    together = up.held(500)
    check("calls that wait hold nobody up", together and c.ask(message(17, "tools/list"))[1]["id"] == 17, up.waiting)
    up.release()
    ok = 0
    for i, k in enumerate(crowd):
        r = json.loads(k.response()[2])
        ok += r["id"] == i and text(r) == ("slept" if i % 2 else f"200 /held-{i}")
    check("1000 calls wait at once", ok == 1000 and together, (ok, together))
    again = sum(k.ask(message(i, "tools/list"))[1]["id"] == i for i, k in enumerate(crowd))
    check("their connections go on", again == 1000, again)
    for k in crowd:
        k.close()


def is_closed(sock):
    """Whether the server has said something or hung up. Not with `select`, which takes no descriptor above 1024."""
    sock.setblocking(False)
    try:
        sock.recv(1, socket.MSG_PEEK)
        return True
    except BlockingIOError:
        return False
    except OSError:
        return True
    finally:
        sock.settimeout(PATIENCE)


def test_crowd(port):
    crowd = [Http(port) for _ in range(1500)]
    ok = sum(c.ask(message(i, "tools/list"))[1]["id"] == i for i, c in enumerate(crowd))
    time.sleep(0.2)
    again = sum(c.ask(message(i, "tools/list"))[1]["id"] == i for i, c in enumerate(crowd))
    check("1500 connections stay open and usable", ok == again == 1500, (ok, again))
    # Half a request each: they must not keep threads from anyone else.
    for c in crowd[:600]:
        c.sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nContent-")
    c = Http(port)
    status = c.ask(message(1, "tools/list"))[0]
    # The server still waits for the rest of them. If it had to give them up first, they would be closed.
    given_up = sum(is_closed(k.sock) for k in crowd[:600])
    check("stalled requests hold nobody up", status == 200 and given_up == 0, given_up)
    c.close()
    for c in crowd[600:1100]:
        c.send(message(7, "tools/call", name="test_tool_with_progress", arguments={}, meta={"progressToken": 1}))
    done = 0
    for c in crowd[600:1100]:
        c.response()
        events = [c.event() for _ in range(5)]
        done += events[3].get("id") == 7 and events[4] is None
    check("500 slow requests at once all finish", done == 500, done)
    for c in crowd:
        c.close()


def test_load(port):
    errors = []

    def worker(n):
        c = Http(port)
        for i in range(200):
            status, r = c.ask(message(f"{n}-{i}", "tools/call", name="test_simple_text", arguments={}))
            if status != 200 or r["id"] != f"{n}-{i}":
                errors.append(r)
        c.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("3200 calls over 16 connections", not errors, errors[:1])


def test_shutdown(server, port, streams, beats):
    # New ones, because the server closes a connection that has been idle for a minute.
    soon, never = Http(port), Http(port)
    up, stuck = Upstream(), Upstream()
    soon.send(wait_for(1, urls=[up.url("held-soon")]))
    never.send(wait_for(2, urls=[stuck.url("held-never")], timeout=90_000))
    check("both wait", up.held(1) and stuck.held(1))
    server.send_signal(signal.SIGTERM)
    # A subscription that ends says that the server is stopping. It then has two seconds.
    first = streams[0].event()
    up.release()
    for s in beats:
        while (e := s.event()) and "result" not in e:
            pass
        check("shutdown ends event streams with a result", e and e["result"]["resultType"] == "complete" and s.event() is None, e)
    endings = [[first if i == 0 else s.event(), s.event(), s.event()] for i, s in enumerate(streams)]
    good = all(e[0]["method"] == "notifications/cancelled" and e[1]["result"]["resultType"] == "complete" and e[2] is None for e in endings)
    check("shutdown ends subscriptions gracefully", good, endings[:1])
    check("shutdown lets short waits finish", text(json.loads(soon.response()[2])) == "200 /held-soon")
    check("shutdown ends long waits", text(json.loads(never.response()[2])) == "failed: The server is stopping")
    try:
        check("shutdown exits cleanly", server.wait(timeout=PATIENCE) == 0, server.returncode)
    except subprocess.TimeoutExpired:
        check("shutdown exits cleanly", False, "still running")
        server.kill()


def test_stdio():
    p = subprocess.Popen([SERVER, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    # Only against a server that hangs. A busy machine may take several times as long as usual.
    watchdog = threading.Timer(3 * PATIENCE, p.kill)
    watchdog.start()

    def send(*messages):
        p.stdin.write("".join(json.dumps(m) + "\n" for m in messages))
        p.stdin.flush()

    def read():
        return json.loads(p.stdout.readline())

    send(message(1, "server/discover"))
    check("stdio: discover", read()["result"]["supportedVersions"] == [VERSION])
    p.stdin.write("nonsense\n\n")
    p.stdin.flush()
    check("stdio: bad JSON is answered without an id", "id" not in (r := read()) and r["error"]["code"] == -32700, r)

    send(message("sub", "subscriptions/listen", notifications={"toolsListChanged": True}))
    check("stdio: acknowledgment", read()["method"] == "notifications/subscriptions/acknowledged")
    send(message(2, "tools/call", name="test_trigger_tool_change", arguments={}))
    pair = [read(), read()]
    check("stdio: change notification", any(m.get("method") == "notifications/tools/list_changed" for m in pair), pair)
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "sub"}})
    time.sleep(0.1)
    send(message(3, "tools/call", name="test_trigger_tool_change", arguments={}))
    r = read()
    check("stdio: a cancelled subscription is silent", r.get("id") == 3, r)

    # Cancelled before the server has opened them, most of them. None may stay open unseen.
    send(*[m for i in range(300) for m in (message(f"early{i}", "subscriptions/listen", notifications={"toolsListChanged": True}), {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": f"early{i}"}})])
    time.sleep(0.5)
    send(message("change", "tools/call", name="test_trigger_tool_change", arguments={}), message("after", "tools/call", name="wait_for", arguments={"ms": 200}))
    told = []
    while (m := read()).get("id") != "after":
        told += [m["params"]["_meta"]["io.modelcontextprotocol/subscriptionId"]] if m.get("method") == "notifications/tools/list_changed" else []
    check("stdio: a subscription that is cancelled at once is not left open", not told, told[:5])

    send(message(4, "tools/call", name="test_tool_with_progress", arguments={}, meta={"progressToken": 4}))
    read()
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 4}})
    time.sleep(0.3)
    send(message(5, "tools/list"))
    seen = []
    while not seen or seen[-1].get("id") != 5:
        seen.append(read())
    check("stdio: a cancelled request is never answered", all(m.get("id") != 4 for m in seen), seen[:2])

    send(message("ev", "events/stream", name="clock.tick", heartbeatMs=1000))
    kinds = [read()["method"].split("/")[-1] for _ in range(3)]
    check("stdio: event stream", kinds[0] == "active" and "event" in kinds, kinds)
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "ev"}})
    time.sleep(1.7)
    send(message("quiet", "tools/list"))
    seen = [read()]
    while seen[-1].get("id") != "quiet":
        seen.append(read())
    check("stdio: a cancelled event stream is silent", len(seen) <= 2, len(seen))

    send(*[message(f"n{i}", "tools/call", name="test_simple_text", arguments={}) for i in range(300)])
    ids = {read()["id"] for _ in range(300)}
    check("stdio: 300 requests at once", len(ids) == 300, len(ids))

    up = Upstream()
    send(wait_for("w1", signal="w1"), wait_for("w2", urls=[up.url("held-x")]), message("w3", "tools/list"))
    got = [read()]
    up.held(1)
    up.release()
    got.append(read())
    send(message("ring", "tools/call", name="send_signal", arguments={"signal": "w1", "value": "x"}))
    got += [m for m in (read(), read()) if m["id"] != "ring"]
    check("stdio: waits hold nobody up", [m["id"] for m in got] == ["w3", "w2", "w1"] and text(got[1]) == "200 /held-x", got)
    send(wait_for("w1", ms=1))
    check("stdio: the id of an answered wait can be used again", text(read()) == "slept")
    before = up.hangups
    send(wait_for("w4", urls=[up.url("held-y")]))
    up.held(1)
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "w4"}})
    check("stdio: cancelling gives up the request", up.saw_hangup(before))
    send(*[wait_for(f"m{i}", urls=[up.url(f"held-{i}")]) for i in range(500)])
    together = up.held(500)
    up.release()
    ids = {read()["id"] for _ in range(500)}
    check("stdio: 500 waits at once", len(ids) == 500 and together, (len(ids), together))
    send(message("last", "subscriptions/listen", notifications={"toolsListChanged": True}))
    read()
    send(wait_for("slow", ms=500))
    time.sleep(0.1)
    p.stdin.close()
    rest = [json.loads(l) for l in p.stdout]
    check("stdio: end of input waits for running calls", any(m.get("id") == "slow" and text(m) == "slept" for m in rest), rest)
    check("stdio: end of input ends subscriptions", rest[-1].get("id") == "last", rest)
    check("stdio: end of input exits cleanly", p.wait(timeout=PATIENCE) == 0, p.returncode)
    watchdog.cancel()


def run_http():
    # As the guide says for more than 900 connections: outside Linux, a server has to be told how many files it may open.
    files = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    server, port = start(SERVER, **({} if sys.platform == "linux" else {"MCP_FILE_LIMIT": str(min(files, 90_000))}))
    try:
        test_http(port)
        streams = test_subscriptions(port)
        beats = test_events(port)
        test_tasks(port)
        test_cancel(port)
        test_waits(port)
        test_load(port)
        test_crowd(port)
        test_shutdown(server, port, streams, beats)
    finally:
        server.kill()


def main():
    only = sys.argv[2:]
    if only != ["stdio"]:
        run_http()
    if only != ["http"]:
        test_stdio()
    print(f"{len(failures)} failed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    SERVER = sys.argv[1]
    main()
