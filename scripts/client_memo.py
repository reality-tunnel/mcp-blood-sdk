#!/usr/bin/env python3
"""What the client keeps of a server's answers, what it lets pass, and how long it waits.

usage: client_memo.py path/to/conformance-client
"""

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from together import together

CLIENT = sys.argv[1]
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


NUMBER = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
FORM = {"type": "object", "required": ["n"], "properties": {"n": {"type": "string", "enum": ["only this"]}}}


def tool(name, schema=None):
    return {"name": name, "inputSchema": {"type": "object"}, **({"outputSchema": schema} if schema else {})}


class Server(ThreadingHTTPServer):
    """Lists stay fresh for `ttl` ms. `asked` collects the methods it was asked for."""

    daemon_threads = True

    def __init__(self, ttl=60_000, page_ttl=None):
        self.ttl, self.page_ttl, self.asked = ttl, page_ttl, []
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def result(self, q):
        p, m = q["params"], q["method"]
        fresh = {"ttlMs": self.ttl, "cacheScope": "private"}
        if m == "tools/list":
            if "cursor" in p:
                return {"tools": [tool("last")], "ttlMs": self.page_ttl, "cacheScope": "private"}
            tools = [tool("plain"), tool("good", NUMBER), tool("bad", NUMBER), tool("none", NUMBER), tool("sorry", NUMBER), tool("odd", {"$ref": "https://x.example/s"}), tool("slow"), tool("form")]
            return {"tools": tools, **fresh, **({"nextCursor": "2"} if self.page_ttl is not None else {})}
        if m == "prompts/list":
            return {"prompts": [], **fresh}
        if m == "server/discover":
            return {"supportedVersions": ["2026-07-28"], "capabilities": {}, "serverInfo": {"name": "s", "version": "1"}, **fresh}
        if m == "resources/read":
            if p["uri"] == "a:asks" and "inputResponses" not in p:
                return {"resultType": "input_required", "requestState": "s", "inputRequests": {"k": {"method": "elicitation/create", "params": {"mode": "form", "message": "?", "requestedSchema": {"type": "object"}}}}}
            return {"contents": [{"uri": p["uri"], "text": "x"}], **fresh}
        name = p["name"]
        if name == "slow":
            time.sleep(1.5)
        if name == "form" and "inputResponses" not in p:
            return {"resultType": "input_required", "requestState": "s", "inputRequests": {"k": {"method": "elicitation/create", "params": {"mode": "form", "message": "?", "requestedSchema": FORM}}}}
        extra = {"good": {"structuredContent": {"n": 1}}, "bad": {"structuredContent": {"n": "one"}}, "sorry": {"isError": True}, "odd": {"structuredContent": {}}}
        return {"content": [{"type": "text", "text": "done"}], **extra.get(name, {})}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.asked.append(q["method"])
        try:
            if q["method"] == "subscriptions/listen":
                return self.stream(q["id"])
            data = json.dumps({"jsonrpc": "2.0", "id": q["id"], "result": {"resultType": "complete", **self.server.result(q)}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream(self, id):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        meta = {"_meta": {"io.modelcontextprotocol/subscriptionId": id}}
        for method, params in [("notifications/subscriptions/acknowledged", {"notifications": {"toolsListChanged": True, "resourceSubscriptions": ["a:1"]}}), ("notifications/tools/list_changed", {})]:
            self.wfile.write(b"data: " + json.dumps({"jsonrpc": "2.0", "method": method, "params": {**params, **meta}}).encode() + b"\n\n")
            self.wfile.flush()
        time.sleep(0.5)


def go(server, *steps, **context):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "own/steps", "MCP_CONFORMANCE_CONTEXT": json.dumps({"steps": steps, **context})}
    start = time.time()
    r = subprocess.run([CLIENT, f"http://127.0.0.1:{server.server_port}/mcp"], env=env, capture_output=True, text=True, timeout=30)
    r.took = time.time() - start
    r.said = r.stdout.splitlines()
    r.asked = server.asked
    server.shutdown()
    return r


def test_memory():
    r = go(Server(), "tools", "tools", "read a:1", "read a:1", "read a:2", "discover", "discover")
    check("fresh answers are used again", r.asked == ["tools/list", "resources/read", "resources/read", "server/discover"], r.asked)
    check("  and say the same", r.said[0] == r.said[1] == "tools: 8", r.said)
    r = go(Server(ttl=0), "tools", "tools")
    check("without a time, nothing is kept", r.asked == ["tools/list"] * 2, r.asked)
    r = go(Server(ttl=-5), "tools", "tools")
    check("nor with a negative one", r.asked == ["tools/list"] * 2, r.asked)
    r = go(Server(ttl=10**18), "tools", "tools")
    check("a huge time does no harm", r.asked == ["tools/list"], (r.asked, r.stderr))
    r = go(Server(), "tools", "tools", no_cache=True)
    check("a program can do without", r.asked == ["tools/list"] * 2, r.asked)
    r = go(Server(ttl=300), "tools", "sleep 600", "tools")
    check("stale answers are asked for again", r.asked == ["tools/list"] * 2, r.asked)
    r = go(Server(page_ttl=300), "tools", "sleep 600", "tools")
    check("a list is as fresh as its least fresh page", r.asked == ["tools/list"] * 4 and r.said[0] == "tools: 9", (r.asked, r.said))
    r = go(Server(), "tools", "read a:1", "forget", "tools", "read a:1")
    check("a program can forget", r.asked == ["tools/list", "resources/read"] * 2, r.asked)
    r = go(Server(), "tools", "listen", "tools", "tools")
    check("a change makes it forget", r.asked == ["tools/list", "subscriptions/listen", "tools/list"], r.asked)
    r = go(Server(), "read a:asks", "read a:asks")
    check("what depends on the user's answers is not kept", r.asked == ["resources/read"] * 4, (r.asked, r.said))
    r = go(Server(), "call plain", "call plain")
    check("tools always run", r.asked == ["tools/call"] * 2, r.asked)


def test_promises():
    r = go(Server(), "tools", "call good", "call bad", "call none", "call sorry", "call odd", "call plain", "call form")
    said = dict(line.split(": ", 1) for line in r.said)
    check("a result that fits is passed on", said["call good"] == "done", said)
    check("one that does not is refused", "does not fit its output schema" in said["call bad"], said)
    check("so is one without the structured part", "no structured result" in said["call none"], said)
    check("a tool may fail without it", said["call sorry"] == "done", said)
    check("a schema that cannot be used is mentioned", said["call odd"] == "done" and "could not check" in r.stderr, (said, r.stderr))
    check("a tool without a schema promises nothing", said["call plain"] == "done", said)
    check("a form that is filled in wrongly is not sent", "filled in a form wrongly" in said["call form"], said)


def test_decoding():
    text = {"type": "text", "text": "partial"}
    good = {"uri": "a:1", "text": "ok"}
    cases = [
        ("call missing", {"structuredContent": 1}),
        ("call wrong", {"content": {}}),
        ("call unknown", {"content": [text, {"type": "extra"}]}),
        ("call text", {"content": [{"type": "text"}]}),
        ("call image", {"content": [{"type": "image", "data": "AQ=="}]}),
        ("call audio", {"content": [{"type": "audio", "data": "!", "mimeType": "audio/wav"}]}),
        ("call link", {"content": [{"type": "resource_link", "uri": "a:1"}]}),
        ("call error", {"content": [], "isError": "true"}),
        ("call wrongtype", {"content": [], "resultType": 3}),
        ("read a:1", {"contents": [good, {"uri": "a:2", "blob": "!"}]}),
        ("read a:2", {"contents": {}}),
        ("read a:3", {"contents": [{**good, "blob": "AQ=="}]}),
        ("prompt a", {"messages": [{"role": "user", "content": text}, {"role": "other", "content": text}]}),
        ("prompt b", {"messages": [{"role": "user", "content": {"type": "unknown"}}]}),
        ("prompt c", {}),
        ("tools", {"tools": {}}),
        ("tools", {"tools": [tool("ok"), {}]}),
        ("tools", {"tools": [{"name": "bad", "inputSchema": 7}]}),
        ("resources", {"resources": [{"name": "a", "uri": "a:1"}, {}]}),
        ("templates", {"resourceTemplates": [{"uriTemplate": "a:{x}"}]}),
        ("prompts", {"prompts": [{"name": "a", "arguments": [{}]}]}),
        ("prompts", {"prompts": [], "nextCursor": 3}),
        ("complete a", {"completion": {"values": ["ok", 1]}}),
        ("complete b", {"completion": {"values": [], "hasMore": "true"}}),
    ]
    server = Server()
    replies = iter([result for _, result in cases] + [{"content": []}])
    server.result = lambda q: next(replies)
    r = go(server, *(step for step, _ in cases), "call empty", no_cache=True)
    for (step, result), line in zip(cases, r.said):
        check(f"{step} refuses {result}", line.startswith(f"{step}: failed the server does not speak MCP"), line)
    check("an empty content array is valid", len(r.said) == len(cases) + 1 and r.said[-1] == "call empty: ", r.said)


def test_limits():
    r = go(Server(), "within 300 slow", "within 5000 slow")
    check("one call can be given less time", "failed" in r.said[0] and r.took < 4, (r.said, r.took))
    check("and the next one more", r.said[1] == "within 5000 slow: done", r.said)


failures += together(test_decoding, test_memory, test_promises, test_limits)
sys.exit(f"{len(failures)} failed" if failures else 0)
