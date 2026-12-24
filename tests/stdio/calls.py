#!/usr/bin/env python3
"""Talks to tests/stdio/server over stdio.

usage: calls.py path/to/server
"""
import json, subprocess, sys, threading, time

META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


class Server:
    def __init__(self, path):
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.got, self.news = {}, threading.Condition()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.p.stdout:
            m = json.loads(line)
            with self.news:
                self.got[m.get("id")] = (time.monotonic(), m)
                self.news.notify_all()

    def send(self, id, method, **params):
        m = {"jsonrpc": "2.0", "method": method, "params": {**params, "_meta": META}}
        if id is not None:
            m["id"] = id
        self.p.stdin.write((json.dumps(m) + "\n").encode())
        self.p.stdin.flush()

    def call(self, id, tool, **args):
        self.send(id, "tools/call", name=tool, arguments=args)

    def answer(self, id, wait=10):
        with self.news:
            self.news.wait_for(lambda: id in self.got, wait)
            return self.got.get(id, (0, None))

    def text(self, id, wait=10):
        m = self.answer(id, wait)[1]
        return m["result"]["content"][0]["text"] if m and "result" in m else m


s = Server(sys.argv[1])
s.send(1, "tools/list")
tools = s.answer(1)[1]["result"]["tools"]
check("lists its tools", [t["name"] for t in tools] == ["nap", "listen", "ring"])
check("nap takes a derived, closed object", tools[0]["inputSchema"].get("additionalProperties") is False)
s.call("invalid", "nap", ms=1, typo=True)
invalid = s.answer("invalid")[1]["result"]
check("rejects an undeclared argument", invalid.get("isError") and "/typo: unknown property" in s.text("invalid"), invalid)

start = time.monotonic()
s.call("n", "nap", ms=300)
got = s.text("n")
took = s.answer("n")[0] - start
check("a call sleeps as long as it asked", got == "slept" and 0.29 < took < 0.6, (got, took))

start = time.monotonic()
for i in range(500):
    s.call(f"many{i}", "nap", ms=500)
check("500 calls sleep at once", all(s.text(f"many{i}") == "slept" for i in range(500)) and time.monotonic() - start < 3, time.monotonic() - start)

took = []
for i in range(20):
    s.call(f"l{i}", "listen", name=f"a{i}")
    time.sleep(0.13)
    start = time.monotonic()
    s.call(f"r{i}", "ring", name=f"a{i}")
    if s.text(f"l{i}") == "rung":
        took.append(s.answer(f"l{i}")[0] - start)
# The driver looks around every 100 ms by itself, so half of the answers would be this quick without being woken, and 17 of
# 20 would be in one run of 800. A busy machine delays one or two.
check("signals wake the driver at once", len(took) == 20 and sum(t < 0.05 for t in took) >= 17, took)

s.call("early", "ring", name="b")
s.text("early")
s.call("late", "listen", name="b")
check("a signal may come first", s.text("late") == "rung")

s.call("gone", "listen", name="c")
time.sleep(0.2)
s.send(None, "notifications/cancelled", requestId="gone")
time.sleep(0.2)
s.call("next", "listen", name="c")
time.sleep(0.2)
s.call("rc", "ring", name="c")
check("a cancelled call gives up its signal", s.text("next") == "rung" and "gone" not in s.got)

s.call("never", "listen", name="d")
check("a wait times out", "Timed out" in (s.text("never", 8) or ""), s.text("never", 0))

s.send("w", "events/subscribe", name="e", delivery={"mode": "webhook", "url": "https://hooks.example/a", "secret": "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"})
check("webhooks are refused", "error" in s.answer("w")[1], s.answer("w")[1])

s.call("last", "nap", ms=300)
time.sleep(0.05)
s.p.stdin.close()
check("answers what still waits when its input ends", s.text("last") == "slept")
check("then exits", s.p.wait(5) == 0)
sys.exit(1 if failures else 0)
