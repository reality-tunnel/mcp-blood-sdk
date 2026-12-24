#!/usr/bin/env python3
"""Checks the client against our own server, and against a server whose tokens keep running out.

usage: client_e2e.py path/to/conformance-client path/to/conformance-server
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import create_connection, socket

CLIENT, SERVER = sys.argv[1:3]
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def run(scenario, url):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": scenario}
    return subprocess.run([CLIENT, url], env=env, capture_output=True, text=True, timeout=60)


def free_port():
    with socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_tour():
    port = free_port()
    server = subprocess.Popen([SERVER, str(port)], stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                create_connection(("127.0.0.1", port)).close()
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        r = run("self", f"http://127.0.0.1:{port}/mcp")
    finally:
        server.kill()
    lines = r.stdout.splitlines()
    check("the tour ends well", r.returncode == 0, r.stderr + r.stdout)
    for want in ["greet Hello, Ada!", "header True", "failed True", "asked True", "missing -32602", "resources 6 templates 1", "complete 4"]:
        check(f"tour: {want}", want.lower() in r.stdout.lower(), lines)
    check("progress arrives before the answer", lines.count("notified notifications/progress") == 3 and any(l.startswith("progress ") for l in lines), lines)


class Fragile(BaseHTTPRequestHandler):
    """A server and its authorization server. Each access token lasts for twenty calls, and each refresh
    token works once: using one again is what a careless client does."""

    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    visits = refreshes = reused = registered = left = 0
    access = refresh = challenge = ""

    def log_message(self, *_):
        pass

    def answer(self, status, body=None, **headers):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        url = urllib.parse.urlparse(self.path)
        S = Fragile
        if url.path == "/.well-known/oauth-protected-resource/mcp":
            return self.answer(200, {"resource": base + "/mcp", "authorization_servers": [base], "scopes_supported": ["use"]})
        if url.path == "/.well-known/oauth-authorization-server":
            return self.answer(200, {
                "issuer": base, "authorization_endpoint": base + "/authorize", "token_endpoint": base + "/token",
                "registration_endpoint": base + "/register", "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
            })
        if url.path == "/authorize":
            q = dict(urllib.parse.parse_qsl(url.query))
            with S.lock:
                S.visits += 1
                S.challenge = q["code_challenge"]
            to = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "c", "state": q["state"], "iss": base})
            return self.answer(302, None, Location=to)
        self.answer(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        S = Fragile
        if self.path == "/register":
            with S.lock:
                S.registered += 1
            return self.answer(201, {"client_id": "me"})
        if self.path == "/token":
            form = dict(urllib.parse.parse_qsl(body.decode()))
            with S.lock:
                if form["grant_type"] == "refresh_token":
                    if form["refresh_token"] != S.refresh:
                        S.reused += 1
                        return self.answer(400, {"error": "invalid_grant"})
                    S.refreshes += 1
                else:
                    sum = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
                    if sum != S.challenge:
                        return self.answer(400, {"error": "invalid_grant"})
                n = S.visits + S.refreshes
                S.access, S.refresh, S.left = f"a{n}", f"r{n}", 20
                return self.answer(200, {"access_token": S.access, "token_type": "bearer", "refresh_token": S.refresh})
        with S.lock:
            good = S.left > 0 and self.headers.get("Authorization") == f"Bearer {S.access}"
            S.left -= good
        if not good:
            return self.answer(401, {}, WWW_Authenticate="Bearer")
        self.answer(200, {"jsonrpc": "2.0", "id": json.loads(body)["id"], "result": {"resultType": "complete", "content": []}})


class Quiet(ThreadingHTTPServer):
    connections = 0

    def process_request(self, *args):
        self.connections += 1
        super().process_request(*args)

    def handle_error(self, *_):
        """The client leaves by dropping its connections."""


def test_crowd():
    server = Quiet(("127.0.0.1", 0), Fragile)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    r = run("auth/crowd", f"http://127.0.0.1:{server.server_port}/mcp")
    server.shutdown()
    S = Fragile
    seen = dict(visits=S.visits, refreshes=S.refreshes, reused=S.reused, registered=S.registered)
    check("200 calls on 8 threads outlive their tokens", r.returncode == 0 and "failed 0" in r.stdout, (seen, r.stdout, r.stderr[:500]))
    check("connections are used again", server.connections <= 20, server.connections)
    check("the user signs in once", S.visits == 1 and S.registered == 1, seen)
    check("refresh tokens are used once each", S.reused == 0 and S.refreshes >= 9, seen)


test_tour()
test_crowd()
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
