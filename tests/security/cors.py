#!/usr/bin/env python3
"""Which web pages may call the server from a browser: those that are listed, and no others.

usage: cors.py path/to/gate
"""

import sys

from probe import Server, body_of, post, raw, status_of

GOOD = "https://app.example"
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def headers_of(answer):
    head = answer.split(b"\r\n\r\n")[0].decode().split("\r\n")[1:]
    return [(k.lower(), v.strip()) for k, v in (line.split(":", 1) for line in head)]


def preflight(port, origin, path="/mcp", asks="POST", host=None):
    lines = [f"OPTIONS {path} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}", "Connection: close"]
    if origin is not None:
        lines.append(f"Origin: {origin}")
    if asks:
        lines += [f"Access-Control-Request-Method: {asks}", "Access-Control-Request-Headers: authorization,content-type,mcp-method,mcp-param-region,mcp-protocol-version"]
    return raw(port, ("\r\n".join(lines) + "\r\n\r\n").encode())


def allowed(answer):
    return [v for k, v in headers_of(answer) if k == "access-control-allow-origin"]


def main():
    server = Server(sys.argv[1])
    try:
        got = preflight(server.port, "http://localhost:5173")
        check("local pages are not let in unless they are listed", status_of(got) == 405 and not allowed(got), got)
        got = post(server.port, body_of(1, "tools/list"), headers={"Origin": "http://localhost:5173"}, authorization="Bearer a")
        check("nor may they read answers", status_of(got) == 200 and not allowed(got), got[:300])
    finally:
        server.stop()

    server = Server(sys.argv[1], extra=[GOOD, "http://localhost:8080"])
    port = server.port
    try:
        got = preflight(port, GOOD)
        found = dict(headers_of(got))
        check("a listed page may ask first, without credentials", status_of(got) == 200 and allowed(got) == [GOOD], got)
        check("it may send every header the protocol needs", found.get("access-control-allow-headers") == "*, Authorization" and "POST" in found.get("access-control-allow-methods", ""), found)
        check("cookies are not welcome", "access-control-allow-credentials" not in found, found)
        check("the other listed page gets its own name", allowed(preflight(port, "http://localhost:8080")) == ["http://localhost:8080"])
        for bad in ("https://evil.example", "https://app.example.evil.example", "https://app.example:444", "http://app.example", "https://APP.example/", "null", "*", "http://localhost:5173", ""):
            got = preflight(port, bad)
            check(f"the page {bad!r} is refused", status_of(got) == 403 and not allowed(got), got)
        got = preflight(port, GOOD, host="evil.example")
        check("DNS rebinding is still refused", status_of(got) == 403 and not any(k == "access-control-allow-headers" for k, _ in headers_of(got)), got)
        check("OPTIONS that asks nothing is not a preflight", status_of(preflight(port, GOOD, asks=None)) == 405)
        check("nor is one without an origin", status_of(preflight(port, None)) == 405)

        def call(method, authorization="Bearer alice", **kw):
            return post(port, body_of(1, method, **kw), headers={"Origin": GOOD}, authorization=authorization)

        got = call("tools/list")
        check("a listed page can read an answer", status_of(got) == 200 and allowed(got) == [GOOD], got[:300])
        got = call("nope")
        check("and an error", status_of(got) == 404 and allowed(got) == [GOOD], got[:300])
        got = call("tools/list", authorization="")
        check("and where to sign in", status_of(got) == 401 and allowed(got) == [GOOD] and dict(headers_of(got)).get("access-control-expose-headers") == "WWW-Authenticate", got[:300])
        got = call("subscriptions/listen", notifications={"resourceSubscriptions": ["private:///alice"]})
        check("and a stream", b"text/event-stream" in got and allowed(got) == [GOOD], got[:400])
        got = post(port, body_of(1, "tools/list"), headers={}, authorization="Bearer alice")
        check("programs need no origin", status_of(got) == 200 and not allowed(got) and ("vary", "Origin") in headers_of(got), got[:300])
        two = f"OPTIONS /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nOrigin: {GOOD}\r\nOrigin: https://evil.example\r\nAccess-Control-Request-Method: POST\r\n\r\n"
        got = raw(port, two.encode(), wait=5)
        check("a second origin gets nothing", "https://evil.example" not in allowed(got), got)
        check("the server is still running", server.alive())
    finally:
        server.stop()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
