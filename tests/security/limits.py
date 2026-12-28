#!/usr/bin/env python3
"""What one caller can cost the server, and everyone else who uses it.

usage: limits.py path/to/gate
"""

import http.client
import json
import socket
import sys
import time

from probe import VERSION, Server, body_of, post, status_of

TASKS = {"io.modelcontextprotocol/clientCapabilities": {"extensions": {"io.modelcontextprotocol/tasks": {}}}}
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def call(conn, who, method, **params):
    body = body_of(1, method, meta=TASKS, **params)
    heads = {"Content-Type": "application/json", "MCP-Protocol-Version": VERSION, "Mcp-Method": method, "Authorization": "Bearer " + who}
    if "name" in params or "taskId" in params:
        heads["Mcp-Name"] = params.get("name") or params["taskId"]
    conn.request("POST", "/mcp", json.dumps(body), heads)
    return json.loads(conn.getresponse().read())


def seconds_for(port, keys):
    """How long the server takes to refuse a made-up requestState on a call with `keys` arguments."""
    body = body_of(1, "tools/call", name="whoami", arguments={f"k{i}": 1 for i in range(keys)}, requestState="1.x.y")
    start = time.time()
    reply = post(port, body, authorization="Bearer mallory", wait=60)
    return time.time() - start, status_of(reply)


def state_cost(port):
    # The quickest of several, because a busy machine only ever adds time.
    small = min(seconds_for(port, 12_500)[0] for _ in range(5))
    large, status = min(seconds_for(port, 50_000) for _ in range(5))
    # Four times the keys: about 4.5 times the work if sorted once, 16 times if every key is searched for.
    check("a made-up requestState costs time in proportion to the request", status == 400 and (large < 0.3 or large < small * 8), (small, large))


def credentials_first(server):
    """Without credentials a body is read, because many clients look for an answer only then, but not kept."""
    before = server.rss_mb()
    head = f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\nContent-Type: application/json\r\nContent-Length: 4194304\r\n\r\n".encode()
    all_ = [socket.create_connection(("127.0.0.1", server.port), timeout=60) for _ in range(40)]
    for s in all_:
        s.sendall(head + b"x" * 4_000_000)
    time.sleep(0.5)
    grown = server.rss_mb() - before
    check("bodies without credentials are not kept (40 of 4 MB)", grown < 40, f"{grown:.0f} MB more")
    all_[0].sendall(b"x" * 194_304)
    got = all_[0].recv(100)
    check("and are refused in the end", status_of(got) == 401, got[:40])
    for s in all_:
        s.close()


def task_room(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=60)
    # Together just under what one caller's unfinished tasks may take.
    pad = "x" * 1_900_000
    sizes = []
    for _ in range(4):
        replies = [call(conn, "mallory", "tools/call", name="secret", arguments={"pad": pad}) for _ in range(30)]
        ids = [r["result"]["taskId"] for r in replies if "result" in r]
        end = time.time() + 60
        while time.time() < end and call(conn, "mallory", "tasks/get", taskId=ids[-1])["result"]["status"] == "working":
            time.sleep(0.1)
        for i in ids:
            call(conn, "mallory", "tasks/cancel", taskId=i)
        time.sleep(0.3)
        sizes.append((len(ids), round(server.rss_mb())))
    # The allocator keeps pages, so the first rounds say nothing.
    check("finished tasks do not keep their arguments (4 times 30 of 1.9 MB)", all(n == 30 for n, _ in sizes) and sizes[3][1] - sizes[1][1] < 40, sizes)

    made = 0
    for _ in range(12_000):
        if "error" in call(conn, "mallory", "tools/call", name="secret", arguments={}):
            break
        made += 1
    other = call(conn, "alice", "tools/call", name="secret", arguments={})
    check("one caller's tasks leave room for another's", "result" in other, (made, other))
    conn.close()


def main():
    server = Server(sys.argv[1])
    try:
        state_cost(server.port)
        credentials_first(server)
        task_room(server)
        check("the server is still running", server.alive())
    finally:
        code, err = server.stop()
        if code not in (0, -15):
            print("server exit", code, err[-500:])
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
