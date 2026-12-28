#!/usr/bin/env python3
"""A second HTTP handler on the MCP listener. Run with the path to gate."""

import http.client
import sys

from probe import Server, body_of, json_of, post, status_of


def check_routes(server):
    port = server.port
    auth = {"Authorization": "Bearer alice"}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)

    def ask(method, path, status, body=None, headers=auth):
        conn.request(method, path, body, headers)
        r = conn.getresponse()
        data = r.read()
        assert r.status == status, (method, path, r.status, data[:100])
        return r, data

    try:
        r, data = ask("GET", "/health?probe=1", 200)
        assert data == b"ok alice" and r.getheader("X-Gate") == "ok"
        sock = conn.sock
        _, data = ask("GET", "/public?v=1", 200, headers={})
        assert data == b"public"
        ask("GET", "/public", 403, headers={"Host": "foreign.example"})
        ask("GET", "/public", 403, headers={"Origin": "https://foreign.example"})
        ask("POST", "/public", 401, headers={})
        ask("POST", "/mcp", 401, b"{}", {})
        ask("GET", "/missing", 404, headers={})
        r, data = ask("HEAD", "/health", 200)
        assert data == b"" and r.getheader("Content-Length") == "8"
        ask("GET", "/unknown", 404)
        ask("GET", "/health", 401, headers={})
        ask("GET", "/health", 403, headers={**auth, "Host": "foreign.example"})
        ask("GET", "/health", 403, headers={**auth, "Origin": "https://foreign.example"})
        r, _ = ask("GET", "/health", 200, headers={**auth, "Origin": "https://app.example"})
        assert r.getheader("Access-Control-Allow-Origin") == "https://app.example"
        # Both a chunked body and a large declared length go through early admission.
        for body in ([b"abc", b"def"], b"x" * 70000):
            r, data = ask("POST", "/hook", 200, body, {**auth, "X-Hook": "test"})
            assert data == (b"abcdef" if isinstance(body, list) else body)
        ask("POST", "/hook", 401, [b"abc"], {})
        ask("GET", "/mcp?probe=1", 405)
        ask("POST", "/mcp", 415, b"{}")
        ask("POST", "/mcp", 400, b"?", {**auth, "Content-Type": "application/json"})
        assert sock is not None and conn.sock is sock
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            _, data = ask("GET", path, 200, headers={})
            assert b"https://gate.example/mcp" in data
            ask("POST", path, 404)
        ask("POST", "/hook", 413, b"x" * 80001)
        reply = post(port, body_of(1, "tools/list"), authorization="Bearer alice")
        assert status_of(reply) == 200 and json_of(reply)["result"]["tools"]
    finally:
        conn.close()


if __name__ == "__main__":
    server = Server(sys.argv[1], extra=("--fallback", "https://app.example"))
    try:
        check_routes(server)
    finally:
        server.stop()
    print("ok   HTTP fallback shares admission, limits and connections with MCP")
