#!/usr/bin/env python3
"""Checks that subscriptions, tasks and events also work with a local server, over pipes.

usage: client_both.py path/to/conformance-client path/to/conformance-server
"""

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

CLIENT, SERVER = sys.argv[1:3]
failures = []

# Agrees to a subscription, and ends it at once.
POLITE = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m["method"] != "subscriptions/listen": continue
    tag = {"_meta": {"io.modelcontextprotocol/subscriptionId": m["id"]}}
    say = lambda o: print(json.dumps({"jsonrpc": "2.0", **o}), flush=True)
    say({"method": "notifications/subscriptions/acknowledged", "params": {**tag, "notifications": {"toolsListChanged": True}}})
    say({"method": "notifications/cancelled", "params": {"requestId": m["id"]}})
    if "result" in sys.argv: say({"id": m["id"], "result": {"resultType": "complete", **tag}})
"""


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def run(scenario, server=(SERVER, "--stdio"), **context):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "streams/" + scenario, "MCP_CONFORMANCE_CONTEXT": json.dumps(context)}
    start = time.time()
    r = subprocess.run([CLIENT, "--", *server], env=env, capture_output=True, text=True, timeout=60)
    r.took = time.time() - start
    r.lines = r.stdout.splitlines()
    return r


def control(tool, **args):
    return {"tool": f"events_conformance_{tool}", "args": args}


def told(r):
    return (r.lines, r.stderr[-400:], round(r.took, 1))


with ThreadPoolExecutor(8) as pool:
    calls = ["test_trigger_tool_change", "test_trigger_prompt_change"]
    listen = pool.submit(run, "listen", tools=True, prompts=True, calls=calls, stop=3)
    short = pool.submit(run, "task", tasks_on=True, how="call", tool="slow_compute", args={"seconds": 1, "label": "x"})
    long = pool.submit(run, "task", tasks_on=True, how="call", tool="slow_compute", args={"seconds": 14, "label": "long"})
    asks = pool.submit(run, "task", tasks_on=True, how="call", tool="multi_input")
    cancel = pool.submit(run, "task", tasks_on=True, how="cancel", tool="slow_compute", args={"seconds": 30})
    poll = pool.submit(run, "poll", name="clock.tick", times=3)
    events = pool.submit(run, "events", name="clock.tick", beat=1000, stop=4, rounds=2)
    error = pool.submit(run, "events", name="clock.tick", stop=4, control=control("yield_error", name="clock.tick"))
    ended = [pool.submit(run, "listen", (sys.executable, "-c", POLITE, *more), tools=True) for more in ([], ["result"])]

r = listen.result()
check("calls made from inside a subscription do not block it", r.returncode == 0 and {"change tools", "change prompts", "ended stopped"} <= set(r.lines), told(r))
r = short.result()
check("a task's result arrives", "result Computed x" in r.lines, told(r))
r = long.result()
check("a long task is watched by subscription", "result Computed long" in r.lines and r.took < 17, told(r))
r = asks.result()
check("a task's questions are answered", "result Both answered" in r.lines, told(r))
r = cancel.result()
check("a task can be cancelled", "looked cancelled" in r.lines, told(r))
r = poll.result()
check("events can be polled", any(l.startswith("event clock.tick") for l in r.lines), told(r))
r = events.result()
check("events stream, and stream again from a cursor", sum(l.startswith("event clock.tick") for l in r.lines) >= 2 and r.lines.count("ended stopped") == 2, told(r))
r = error.result()
check("trouble upstream is reported", any(l.startswith("trouble ") for l in r.lines), told(r))
for name, r in zip(["with a notification", "with a result too"], (e.result() for e in ended)):
    check(f"a server that ends a subscription {name} ends it well", r.returncode == 0 and "ended by server" in r.lines, told(r))
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
