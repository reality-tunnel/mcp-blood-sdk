#!/usr/bin/env python3
"""Checks MCP Apps with real programs: the dice example, our client as its host, and servers that describe
their pages in other ways.

usage: apps.py path/to/dice path/to/conformance-client
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import create_connection, socket

DICE, CLIENT = sys.argv[1:3]
PAGE = "text/html;profile=mcp-app"
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def free_port():
    with socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def show_page(url):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "own/page"}
    return subprocess.run([CLIENT, url], env=env, capture_output=True, text=True, timeout=30)


def ask(url, method, **params):
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
    name = params.get("name") or params.get("uri")
    if name:
        headers["Mcp-Name"] = name
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=10) as r:
        return json.load(r)["result"]


def test_dice():
    port = free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    server = subprocess.Popen([DICE], env={**os.environ, "PORT": str(port)}, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                create_connection(("127.0.0.1", port)).close()
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        r = show_page(url)
        lines = r.stdout.splitlines()
        check("a host can show the dice", r.returncode == 0, r.stderr)
        check("the model sees only the tool that is for it", "tool roll model true page true" in lines and "tool reroll model false page true" in lines, lines)
        check("the page arrives with its settings", any(l.startswith("page ") and l.endswith("border true") for l in lines), lines)
        check("the page may reach nothing", any("connect-src 'none'" in l for l in lines), lines)
        rolled = ask(url, "tools/call", name="roll", arguments={"count": 6})
        check("clients without pages get text", rolled["content"][0]["text"].startswith("Rolled "), rolled)
        again = ask(url, "tools/call", name="reroll", arguments={"dice": [6, 0, 5]})["structuredContent"]["dice"]
        check("held dice stay", again[0] == 6 and again[2] == 5 and 1 <= again[1] <= 6, again)
        # To JSON Schema, 6.0 is an integer.
        again = ask(url, "tools/call", name="reroll", arguments={"dice": [6.0] * 6})["structuredContent"]["dice"]
        check("  also when they are written as 6.0", again == [6] * 6, again)
        three = ask(url, "tools/call", name="roll", arguments={"count": 3.0})["structuredContent"]["dice"]
        check("  and the number of dice may be 3.0", len(three) == 3, three)
    finally:
        server.kill()


def serve(page, listed, declared):
    """A server with one page. `declared` collects the extensions that its client declares."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            declared.append(q["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"].get("extensions"))
            answer = {
                "tools/list": {"tools": [{"name": "t", "inputSchema": {"type": "object"}, "_meta": {"ui": {"resourceUri": "ui://x/y"}}}]},
                "resources/read": {"contents": [page]},
                "resources/list": listed,
            }[q["method"]]
            body = {"error": {"code": -32601, "message": "Method not found"}} if answer is None else {"result": {"resultType": "complete", "ttlMs": 0, "cacheScope": "private", **answer}}
            data = json.dumps({"jsonrpc": "2.0", "id": q["id"], **body}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_other_servers():
    page = {"uri": "ui://x/y", "mimeType": PAGE, "text": "<!doctype html>"}
    asks = {"ui": {"csp": {"connectDomains": ["https://api.example", "https://x; script-src *"]}, "prefersBorder": True}}
    entry = {"uri": "ui://x/y", "name": "y", "_meta": asks}
    cases = [
        ("settings from the list count", page, {"resources": [entry]}, "connect-src https://api.example;"),
        ("settings that come with the page count more", {**page, "_meta": {"ui": {}}}, {"resources": [entry]}, "connect-src 'none';"),
        ("a server need not list its pages", page, None, "connect-src 'none';"),
        ("other types are not shown", {**page, "mimeType": "text/html"}, {"resources": []}, None),
        ("other pages are not shown", {**page, "uri": "ui://x/z"}, {"resources": []}, None),
    ]
    for name, contents, listed, want in cases:
        declared = []
        server = serve(contents, listed, declared)
        r = show_page(f"http://127.0.0.1:{server.server_port}/mcp")
        server.shutdown()
        if want is None:
            check(name, r.returncode == 1 and "is not a page" in r.stderr, r.stdout + r.stderr)
        else:
            check(name, r.returncode == 0 and want in r.stdout and "script-src *" not in r.stdout, r.stdout + r.stderr)
        check("  the client says that it shows pages", declared and all(d == {"io.modelcontextprotocol/ui": {"mimeTypes": [PAGE]}} for d in declared), declared)


test_dice()
test_other_servers()
sys.exit(f"{len(failures)} failed" if failures else 0)
