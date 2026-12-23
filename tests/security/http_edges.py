#!/usr/bin/env python3
"""What the HTTP server lets in before the protocol starts: Host, Origin, framing.

usage: http_edges.py path/to/gate
"""

import json
import sys

from probe import Server, body_of, json_of, post, raw, status_of

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def main():
    server = Server(sys.argv[1])
    port = server.port
    body = body_of(1, "tools/list")
    auth = "Bearer alice"
    try:
        def with_headers(**h):
            return status_of(post(port, body, headers=h, authorization=auth))

        check("a plain request works", with_headers() == 200)
        for host in ("evil.example", f"evil.example:{port}", "127.0.0.1.evil.example", "localhost.evil.example", f"localhost:{port}@evil.example", "[::1].evil.example", "127.0.0.2", "", " "):
            check(f"Host {host!r} is refused", with_headers(Host=host) == 403 or with_headers(Host=host) == 400, with_headers(Host=host))
        for host in ("localhost", f"LOCALHOST:{port}", "127.0.0.1", f"[::1]:{port}"):
            check(f"Host {host!r} is accepted", with_headers(Host=host) == 200, with_headers(Host=host))
        for origin in ("https://evil.example", "null", "http://localhost.evil.example", "http://127.0.0.1.evil.example", "file://", "http://evil.example#http://localhost", "http://evil.example/?http://localhost", ""):
            check(f"Origin {origin!r} is refused", with_headers(Origin=origin) == 403, with_headers(Origin=origin))
        for origin in ("http://localhost:5173", "http://127.0.0.1", "https://[::1]:8443"):
            check(f"Origin {origin!r} is accepted", with_headers(Origin=origin) == 200, with_headers(Origin=origin))

        # Two Host lines: the one a proxy routes by and the one the server checks must not differ.
        data = json.dumps(body).encode()
        base = f"Content-Type: application/json\r\nAuthorization: {auth}\r\nMCP-Protocol-Version: 2026-07-28\r\nMcp-Method: tools/list\r\nConnection: close\r\n"
        two = f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nHost: evil.example\r\n{base}Content-Length: {len(data)}\r\n\r\n".encode() + data
        check("two Host lines are refused", status_of(raw(port, two)) in (400, 403), raw(port, two)[:80])
        none = f"POST /mcp HTTP/1.1\r\n{base}Content-Length: {len(data)}\r\n\r\n".encode() + data
        check("no Host is refused", status_of(raw(port, none)) in (400, 403), raw(port, none)[:80])

        # Pages can send these without a preflight; none may reach a handler.
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", ""):
            check(f"Content-Type {kind!r} is refused", with_headers(**{"Content-Type": kind}) == 415, with_headers(**{"Content-Type": kind}))

        # Framing a proxy and the server could read differently.
        head = f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{base}"
        smuggle = {
            "Content-Length with Transfer-Encoding": f"Content-Length: {len(data)}\r\nTransfer-Encoding: chunked\r\n\r\n",
            "two different Content-Lengths": f"Content-Length: {len(data)}\r\nContent-Length: 1\r\n\r\n",
            "a negative Content-Length": "Content-Length: -1\r\n\r\n",
            "a Content-Length with a sign": f"Content-Length: +{len(data)}\r\n\r\n",
            "a huge Content-Length": "Content-Length: 99999999999999999999999999\r\n\r\n",
            "Transfer-Encoding that only ends in chunked": "Transfer-Encoding: gzip, chunked\r\n\r\n",
            "Transfer-Encoding xchunked": "Transfer-Encoding: xchunked\r\n\r\n",
            "a space before the colon": f"Content-Length : {len(data)}\r\n\r\n",
            "a folded header": f"X-A: b\r\n Content-Length: 5\r\nContent-Length: {len(data)}\r\n\r\n",
            "a bare line feed": f"Content-Length: {len(data)}\nX: y\r\n\r\n",
        }
        for name, tail in smuggle.items():
            got = raw(port, head.encode() + tail.encode() + data, wait=3)
            check(f"{name} is refused", status_of(got) in (400, 411, 413, 501), got[:60])
        got = raw(port, (head + "Content-Length: 0\r\n" + "X-Pad: a\r\n" * 5000 + "\r\n").encode(), wait=3)
        check("too many headers are refused", status_of(got) in (400, 431), got[:60])
        got = raw(port, (head + "X-Pad: " + "a" * 70000 + "\r\n\r\n").encode(), wait=3)
        check("a huge header is refused", status_of(got) in (400, 431), got[:60])
        got = post(port, body, headers={"Mcp-Method": "tools/list\x00"}, authorization=auth)
        check("a NUL in a header is refused", status_of(got) == 400, got[:60])
        check("the server is still running", server.alive() and with_headers() == 200)
    finally:
        code, err = server.stop()
        if code not in (0, -15):
            print("server exit", code, err[-500:])
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
