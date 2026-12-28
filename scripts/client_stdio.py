#!/usr/bin/env python3
"""Checks the client's stdio transport against our own server, and against servers that misbehave.

usage: client_stdio.py path/to/conformance-client path/to/conformance-server [path/to/tools]

The misbehaving servers are this file too: `client_stdio.py --fake NAME DIR`.

Nothing here may depend on how fast the machine is. A limit is short only where the server never answers, and otherwise
a check looks at why something ended and not at when. What the limits themselves do is in `mcp/client/local_tests.blood`,
on a clock that only the test moves.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

from together import together


# The servers


def send(message):
    sys.stdout.buffer.write(json.dumps(message).encode() + b"\n")
    sys.stdout.buffer.flush()


def result(id, text="hi"):
    return {"jsonrpc": "2.0", "id": id, "result": {"resultType": "complete", "content": [{"type": "text", "text": text}]}}


def note(method, **params):
    send({"jsonrpc": "2.0", "method": method, "params": params})


def fake(name, dir):
    def write(file, text):
        with open(os.path.join(dir, file), "a") as f:
            f.write(text + "\n")

    def read():
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        m = json.loads(line)
        write("got", json.dumps([m["method"], m.get("id"), m["params"].get("requestId")]))
        return m

    write("pids", str(os.getpid()))
    match name:
        case "reverse":
            for id in reversed([read()["id"] for _ in range(8)]):
                send(result(id, "x" * id))
        case "die":
            for _ in range(8):
                read()
            sys.exit(3)
        case "killed":
            read()
            os.kill(os.getpid(), signal.SIGKILL)
        case "half-answer":
            read()
            sys.stdout.write('{"jsonrpc":"2.0","id":1,"resu')
            sys.exit(0)
        case "close-output":
            read()
            os.close(1)
            time.sleep(60)
        case "close-input":
            # Answers only once it is closed, so the client's next message is sure to find it so.
            id = read()["id"]
            os.close(0)
            send(result(id))
            time.sleep(60)
        case "garbage":
            read()
            print("Listening! password=hunter2", flush=True)
            time.sleep(60)
        case "array":
            read()
            print("[]", flush=True)
            time.sleep(60)
        case "huge":
            read()
            while True:
                sys.stdout.write("x" * 65536)
        case "deaf":
            time.sleep(60)
        case "late":
            # Answers the first two only once they are cancelled, and wrongly.
            for _ in range(2):
                id = read()["id"]
                m = read()
                note("notifications/progress", progressToken=id, progress=1)
                send(result(m["params"]["requestId"], "too late"))
            send(result(read()["id"], "right"))
        case "loud":
            for _ in range(8):
                id = read()["id"]
                for _ in range(100):
                    os.write(2, b"e" * 65535 + b"\n")
                send(result(id))
        case "both-ways":
            # Says 4 MB before it reads anything, while the client has as much to say.
            for _ in range(4):
                for _ in range(64):
                    note("notifications/progress", progressToken="none", progress=1, message="x" * 65536)
                m = read()
                send(result(m["id"], m["params"]["arguments"]["text"]))
        case "logs":
            ids = [read()["id"] for _ in range(8)]
            for i in range(3):
                note("notifications/message", level="info", data=i)
            for id in ids:
                send(result(id))
        case "odd":
            # Everything here is allowed, or harmless.
            ids = [read()["id"] for _ in range(8)]
            sys.stdout.write("\r\n  \n")
            send({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            send({"jsonrpc": "2.0", "id": "1", "result": {}})
            send({"jsonrpc": "2.0", "id": 999, "result": {}})
            note("notifications/cancelled", requestId=ids[0])
            for id in ids:
                for b in json.dumps(result(id)) + "\r\n":
                    sys.stdout.write(b)
                    sys.stdout.flush()
        case "no-result":
            while True:
                send({"jsonrpc": "2.0", "id": read()["id"], "result": 5})
        case "weak":
            # Dies on the first request of its first life.
            read()
            if len(open(os.path.join(dir, "pids")).readlines()) == 1:
                sys.exit(1)
            send(result(2))
            send(result(3))
        case "env":
            write("env", json.dumps(dict(os.environ)))
            send({"jsonrpc": "2.0", "id": read()["id"], "result": {"tools": []}})
        case "polite" | "stubborn" | "hard":
            if name == "hard":
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                write("pids", str(subprocess.Popen(["sleep", "60"]).pid))
            elif name == "stubborn":
                signal.signal(signal.SIGTERM, lambda *_: (write("end", "term"), os._exit(0)))
            send({"jsonrpc": "2.0", "id": read()["id"], "result": {"tools": []}})
            sys.stdin.buffer.read()
            write("end", "eof")
            while name != "polite":
                os.write(1, b"x" * 65536)
    while True:
        read()


if sys.argv[1] == "--fake":
    try:
        fake(sys.argv[2], sys.argv[3])
    except BrokenPipeError:
        os._exit(0)


# The checks

CLIENT, SERVER = sys.argv[1:3]
TOOLS = sys.argv[3] if len(sys.argv) > 3 else None
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def run(scenario, command, **env):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": scenario, "SECRET": "s3cret", **env}
    at = time.monotonic()
    r = subprocess.run([CLIENT, "--", *command], env=env, capture_output=True, text=True, timeout=60)
    r.took = time.monotonic() - at
    r.lines = r.stdout.splitlines()
    return r


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def meet(name, scenario="local/eight", **env):
    """Runs a scenario against a fake server, and checks that nothing of it is left."""
    with tempfile.TemporaryDirectory() as dir:
        r = run(scenario, [sys.executable, os.path.abspath(__file__), "--fake", name, dir], **env)
        r.files = {f: open(os.path.join(dir, f)).read().splitlines() for f in os.listdir(dir)}
    # Whoever inherits an orphan has to collect it, which takes a moment after the kill.
    end = time.monotonic() + 3
    while (left := [p for p in map(int, r.files.get("pids", [])) if alive(p)]) and time.monotonic() < end:
        time.sleep(0.01)
    check(f"{name}: no process is left", not left, left)
    r.got = [json.loads(line) for line in r.files.get("got", [])]
    return r


def fails(name, want, count=8, **env):
    r = meet(name, **env)
    bad = [line for line in r.lines if line.startswith("failed ")]
    check(f"{name}: every request fails and says why", len(bad) == count == len(r.lines) and all(re.search(want, b) for b in bad), (r.lines, r.stderr[-300:]))
    return r


def test_own_server():
    r = run("local/tour", [SERVER, "--stdio"])
    check("the tour ends well", r.returncode == 0, r.stderr + r.stdout)
    for want in ["greet Hello, Ada!", "header True", "failed True", "asked True", "missing -32602", "resources 6 templates 1", "complete 4"]:
        check(f"tour: {want}", want.lower() in r.stdout.lower(), r.lines)
    check("progress arrives before the answer", r.lines.count("notified notifications/progress") == 3, r.lines)
    r = run("local/calls", [SERVER, "--stdio"])
    check("500 calls from 8 threads get their own answers", r.lines == ["right 500"], (r.lines, r.stderr[-300:]))
    r = run("local/list", ["/nonexistent/server"])
    check("a missing program is reported", r.returncode == 1 and "could not start /nonexistent/server" in r.stderr, r.stderr)


def test_broken_servers():
    fails("die", "ended with exit code 3")
    fails("killed", "ended by signal 9")
    fails("half-answer", "ended with exit code 0")
    fails("close-output", "closed its output")


def test_broken_streams():
    r = meet("close-input", "local/retry")
    check("close-input: is noticed at the next message", r.lines[0] == "ok 2" and all("closed its input" in l for l in r.lines[1:]) and len(r.lines) == 3, r.lines)
    r = fails("garbage", "something other than JSON-RPC")
    check("garbage: is not repeated", "hunter2" not in r.stdout + r.stderr, r.stdout)
    fails("array", "something other than JSON-RPC")
    fails("huge", "too large")
    r = meet("no-result", "local/retry")
    check("no-result: fails at once", len(r.lines) == 3 and all("neither a result nor an error" in l for l in r.lines), r.lines)
    r = meet("weak", "local/restart")
    check("weak: works again after a restart, and not before", len(r.lines) == 3 and "exit code 1" in r.lines[0] and r.lines[0] == r.lines[1] and r.lines[2] == "ok 2", r.lines)


def test_timeouts():
    r = meet("late", "local/retry", QUIET_MS="700")
    check("late: only the last call works", len(r.lines) == 3 and all("said nothing about tools/call for 700 ms" in l for l in r.lines[:2]) and r.lines[2] == "ok 5", r.lines)
    check("late: both were cancelled by id", r.got[:5] == [["tools/call", 1, None], ["notifications/cancelled", None, 1], ["tools/call", 2, None], ["notifications/cancelled", None, 2], ["tools/call", 3, None]], r.got)


def test_deaf():
    r = meet("deaf", "local/big", QUIET_MS="1500")
    check("deaf: four calls of 3 MB give up", len(r.lines) == 4 and all("said nothing" in l for l in r.lines), r.lines)


def test_full_pipes():
    r = meet("loud", "local/eight")
    check("loud: 50 MB of standard error come through", r.lines == ["ok 2"] * 8 and r.stderr.count("e") == 8 * 100 * 65535, (r.lines, len(r.stderr)))
    r = meet("both-ways", "local/big")
    check("both-ways: full pipes do not deadlock", r.lines == ["ok 3000000"] * 4, (r.lines, r.stderr[-300:]))


def test_routing():
    r = meet("reverse")
    check("reverse: answers find their requests", sorted(r.lines) == [f"ok {i}" for i in range(1, 9)], r.lines)
    r = meet("logs")
    check("logs: each message arrives once", r.lines.count("notified notifications/message") == 3 and r.lines.count("ok 2") == 8, r.lines)
    r = meet("odd")
    check("odd: strange but harmless messages are ignored", r.lines == ["ok 2"] * 8, r.lines)
    check("odd: a request from the server gets no response", len(r.got) == 8, r.got)


def test_life():
    r = meet("env", "local/list")
    env = json.loads(r.files["env"][0])
    allowed = {"HOME", "LANG", "LC_ALL", "LOGNAME", "PATH", "SHELL", "TERM", "TMPDIR", "USER", "EXTRA"}
    # macOS and Python add some of their own.
    extra = {k for k in env if k not in allowed and not k.startswith("__") and k not in ("LC_CTYPE",)}
    check("env: only harmless variables are passed on", not extra and env.get("EXTRA") == "yes" and env.get("PATH") == os.environ["PATH"], env)
    # It would be given a minute, and is not waited for that long.
    r = meet("polite", "local/list", GRACE_MS="60000")
    check("polite: closing its input is enough", r.files.get("end") == ["eof"] and r.took < 30, (r.files, r.took))


# These two use up the time they are given, so it is long enough for a slow machine to do its part.
def test_stubborn():
    r = meet("stubborn", "local/list", GRACE_MS="3000")
    check("stubborn: then comes SIGTERM", r.files.get("end") == ["eof", "term"], r.files)


def test_hard():
    r = meet("hard", "local/list", GRACE_MS="3000")
    check("hard: then SIGKILL, for its children too", r.files.get("end") == ["eof"] and r.returncode == 0, (r.files, r.took))


def test_tools():
    r = subprocess.run([TOOLS, "greet", '{"name":"Ada"}', "--", SERVER, "--stdio"], capture_output=True, text=True, timeout=30)
    check("tools calls a tool of a local server", r.stdout == "Hello, Ada!\n" and r.returncode == 0, (r.stdout, r.stderr))
    r = subprocess.run([TOOLS, "test_error_handling", "{}", "--", SERVER, "--stdio"], capture_output=True, text=True, timeout=30)
    check("tools preserves a tool error and exits 3", r.stdout == "This tool intentionally returns an error for testing\n" and r.returncode == 3, (r.returncode, r.stdout, r.stderr))
    r = subprocess.run([TOOLS, "not_a_tool", "{}", "--", SERVER, "--stdio"], capture_output=True, text=True, timeout=30)
    check("tools exits 1 on an RPC error", not r.stdout and "-32602" in r.stderr and r.returncode == 1, (r.returncode, r.stdout, r.stderr))
    r = subprocess.run([TOOLS, "--", SERVER, "--stdio"], capture_output=True, text=True, timeout=30)
    check("tools lists them", "greet: " in r.stdout and r.returncode == 0, (r.stdout, r.stderr))


failures += together(test_own_server, test_broken_servers, test_broken_streams, test_timeouts, test_deaf, test_full_pipes, test_routing, test_life, test_stubborn, test_hard, *([test_tools] if TOOLS else []))
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
