#!/usr/bin/env python3
"""Can one caller see or change what belongs to another?

usage: isolation.py path/to/gate

`gate` names each caller after its bearer token. Alice starts tasks, asks for input, and has
events and a resource of her own. Bob then tries every way in.
"""

import json
import socket
import sys
import time

from probe import Server, body_of, json_of, post, status_of

TASKS = {"io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}, "extensions": {"io.modelcontextprotocol/tasks": {}, "io.modelcontextprotocol/events": {}}}}
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def call(port, who, method, **params):
    reply = post(port, body_of(1, method, meta=TASKS, **params), authorization=f"Bearer {who}")
    return status_of(reply), json_of(reply)


def listen(port, who, notifications, seconds):
    """Opens subscriptions/listen and returns everything the stream says within `seconds`."""
    body = json.dumps(body_of(7, "subscriptions/listen", meta=TASKS, notifications=notifications)).encode()
    head = (
        f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
        f"Accept: application/json, text/event-stream\r\nMCP-Protocol-Version: 2026-07-28\r\n"
        f"Mcp-Method: subscriptions/listen\r\nAuthorization: Bearer {who}\r\nContent-Length: {len(body)}\r\n\r\n"
    ).encode()
    s = socket.create_connection(("127.0.0.1", port), timeout=seconds)
    s.sendall(head + body)
    return s


def drain(s, seconds):
    out = b""
    end = time.time() + seconds
    while time.time() < end:
        s.settimeout(max(0.05, end - time.time()))
        try:
            more = s.recv(65536)
        except OSError:
            break
        if not more:
            break
        out += more
    s.close()
    return out.decode(errors="replace")


def main():
    server = Server(sys.argv[1])
    port = server.port
    try:
        _, who = call(port, "alice", "tools/call", name="whoami", arguments={})
        check("callers are told apart", who["result"]["content"][0]["text"] == "alice", who)
        status, _ = post(port, body_of(1, "tools/list")), None
        check("no credentials, no entry", status_of(status) == 401, status[:60])

        # Tasks.
        _, made = call(port, "alice", "tools/call", name="secret", arguments={})
        task = made["result"]["taskId"]
        for method in ("tasks/get", "tasks/cancel"):
            code, got = call(port, "bob", method, taskId=task)
            check(f"bob cannot {method} alice's task", "error" in got and "secret of" not in json.dumps(got), got)
        code, got = call(port, "bob", "tasks/update", taskId=task, inputResponses={"pin": {"action": "accept", "content": {}}})
        check("bob cannot tasks/update alice's task", "error" in got, got)
        stream = listen(port, "bob", {"taskIds": [task]}, 2)
        time.sleep(0.5)
        heard = drain(stream, 1.5)
        check("bob cannot listen to alice's task", task not in heard and "secret of" not in heard, heard)
        _, mine = call(port, "alice", "tasks/get", taskId=task)
        check("alice still has her task, and bob did not cancel it", mine["result"]["status"] in ("working", "completed"), mine)
        _, wrong = call(port, "alice", "tasks/get", taskId=task[:-1] + ("A" if task[-1] != "A" else "B"))
        check("a near miss of an id finds nothing", "error" in wrong, wrong)

        _, asked = call(port, "alice", "tools/call", name="ask", arguments={})
        asking = asked["result"]["taskId"]
        end = time.time() + 60
        while call(port, "alice", "tasks/get", taskId=asking)[1]["result"]["status"] == "working" and time.time() < end:
            time.sleep(0.02)
        _, got = call(port, "bob", "tasks/update", taskId=asking, inputResponses={"pin": {"action": "accept", "content": {"by": "bob"}}})
        _, after = call(port, "alice", "tasks/get", taskId=asking)
        check("bob cannot answer alice's question", "error" in got and after["result"]["status"] == "input_required", (got, after))

        # Sealed request state, without a task.
        plain = {"io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}}}
        first = json_of(post(port, body_of(1, "tools/call", meta=plain, name="ask", arguments={"n": 1}), authorization="Bearer alice"))
        state = first["result"]["requestState"]
        answers = {"pin": {"action": "accept", "content": {"pin": "1"}}}

        def retry(who, name, arguments, sealed):
            return json_of(post(port, body_of(1, "tools/call", meta=plain, name=name, arguments=arguments, requestState=sealed, inputResponses=answers), authorization=f"Bearer {who}"))

        check("alice's state works for alice", "asked by alice" in json.dumps(retry("alice", "ask", {"n": 1}, state)))
        check("alice's state works with reordered and respelled arguments", "asked by alice" in json.dumps(retry("alice", "ask", {"n": 1.0}, state)))
        check("not for bob", "error" in retry("bob", "ask", {"n": 1}, state))
        check("not for other arguments", "error" in retry("alice", "ask", {"n": 2}, state))
        check("not for another tool", "error" in retry("alice", "secret", {"n": 1}, state))
        expiry, body, mac = state.split(".")
        check("not with a later expiry", "error" in retry("alice", "ask", {"n": 1}, f"{int(expiry) + 600}.{body}.{mac}"))
        check("not with an altered body", "error" in retry("alice", "ask", {"n": 1}, f"{expiry}.{body[:-2]}AA.{mac}"))
        check("not with the mac cut short", "error" in retry("alice", "ask", {"n": 1}, f"{expiry}.{body}.{mac[:-1]}"))
        check("not with no mac", "error" in retry("alice", "ask", {"n": 1}, f"{expiry}.{body}."))

        # Events.
        call(port, "alice", "tools/call", name="whoami", arguments={})
        _, start = call(port, "bob", "events/poll", name="private.note", arguments={})
        cursor = start["result"]["cursor"]
        call(port, "alice", "tools/call", name="emit", arguments={"owner": "alice"})
        call(port, "alice", "tools/call", name="emit", arguments={"owner": "bob"})
        _, page = call(port, "bob", "events/poll", name="private.note", arguments={}, cursor=cursor)
        owners = [e["data"]["owner"] for e in page["result"]["events"]]
        check("bob polls only his own events", owners == ["bob"], page)

        # A resource of alice's.
        stream = listen(port, "bob", {"resourceSubscriptions": ["private:///alice"]}, 2)
        time.sleep(0.4)
        call(port, "alice", "tools/call", name="touch", arguments={})
        heard = drain(stream, 1.0)
        check("bob is not told when alice's resource changes", "notifications/resources/updated" not in heard, heard[-300:])
        check("the server is still running", server.alive())
    finally:
        code, err = server.stop()
        if code not in (0, -15):
            print("server exit", code, err[-500:])
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
