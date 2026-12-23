#!/usr/bin/env python3
"""Can a subscriber, or a model that chooses what a tool fetches, make the server call addresses
inside its network?

usage: callbacks.py path/to/gate

Listens on every local address and subscribes webhooks to spellings of them. Any connection that
arrives is the server reaching inward, whatever it then answers.
"""

import base64
import os
import select
import socket
import sys
import time

from probe import Server, body_of, json_of, post

EVENTS = {"io.modelcontextprotocol/clientCapabilities": {"extensions": {"io.modelcontextprotocol/events": {}}}}
SECRET = "whsec_" + base64.b64encode(os.urandom(32)).decode()
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def listeners():
    out = []
    four = socket.socket(socket.AF_INET)
    four.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    four.bind(("0.0.0.0", 0))
    port = four.getsockname()[1]
    four.listen(64)
    out.append(four)
    try:
        six = socket.socket(socket.AF_INET6)
        six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        six.bind(("::", port))
        six.listen(64)
        out.append(six)
    except OSError:
        pass
    return port, out


def arrivals(socks, seconds):
    """How many connections arrive within `seconds`."""
    n = 0
    end = time.time() + seconds
    while time.time() < end:
        ready, _, _ = select.select(socks, [], [], max(0.0, end - time.time()))
        for s in ready:
            conn, _ = s.accept()
            conn.close()
            n += 1
    return n


def subscribe(port, url, who="mallory"):
    body = body_of(1, "events/subscribe", meta=EVENTS, name="private.note", arguments={}, delivery={"mode": "webhook", "url": url, "secret": SECRET})
    return json_of(post(port, body, authorization=f"Bearer {who}", wait=15))


def main():
    server = Server(sys.argv[1])
    try:
        port, socks = listeners()
        name = socket.gethostname()
        inward = [
            f"http://127.0.0.1:{port}/",
            f"https://127.0.0.1:{port}/",
            f"https://127.1:{port}/",
            f"https://2130706433:{port}/",
            f"https://0x7f000001:{port}/",
            f"https://0177.0.0.1:{port}/",
            f"https://0.0.0.0:{port}/",
            f"https://[::1]:{port}/",
            f"https://[::]:{port}/",
            f"https://[0:0:0:0:0:0:0:1]:{port}/",
            f"https://[::ffff:127.0.0.1]:{port}/",
            f"https://[::ffff:7f00:1]:{port}/",
            f"https://[64:ff9b::7f00:1]:{port}/",
            f"https://localhost:{port}/",
            f"https://LOCALHOST:{port}/",
            f"https://localhost.:{port}/",
            f"https://a.localhost:{port}/",
            f"https://user@127.0.0.1:{port}/",
            f"https://{name}:{port}/",
        ]
        for a in socket.getaddrinfo(name, None, socket.AF_INET):
            inward.append(f"https://{a[4][0]}:{port}/")
        for url in dict.fromkeys(inward):
            got = subscribe(server.port, url)
            came = arrivals(socks, 0.3)
            refused = got is not None and "error" in got
            check(f"refused, and never called: {url}", refused and came == 0, (came, got))
        # What a tool fetches while it waits is often chosen by a model.
        for url in dict.fromkeys(inward):
            got = json_of(post(server.port, body_of(1, "tools/call", name="fetch", arguments={"urls": [url]}), authorization="Bearer mallory", wait=15))
            came = arrivals(socks, 0.3)
            said = got["result"]["content"][0]["text"] if got and "result" in got else ""
            check(f"not fetched: {url}", said.startswith("failed") and came == 0, (came, got))
        check("the server is still running", server.alive())
    finally:
        code, err = server.stop()
        if code not in (0, -15):
            print("server exit", code, err[-500:])
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
