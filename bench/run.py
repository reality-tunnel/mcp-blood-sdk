#!/usr/bin/env python3
"""Compares the bench servers, one at a time, and prints a table.

usage: run.py [blood go rust ts ...]
"""
import json, os, socket, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
B = f"{ROOT}/build/bench"
SERVERS = {
    "blood": [f"{B}/blood"],
    "go": [f"{B}/go"],
    "rust": [f"{B}/rust-target/release/bench-server"],
    "ts": ["node", f"{ROOT}/bench/ts/server.mjs"],
}


def load(port, *args):
    out = subprocess.run([f"{B}/load", "-addr", f"127.0.0.1:{port}", *map(str, args)], capture_output=True, text=True)
    return json.loads(out.stdout)


def usage(pid):
    rss, cpu = subprocess.check_output(["ps", "-o", "rss=,time=", "-p", str(pid)], text=True).split()
    m, s = cpu.split(":")
    return int(rss) / 1024, int(m) * 60 + float(s)


def bench(name, port):
    # The first launch of a new binary includes the system's own checks of it.
    first = subprocess.Popen([*SERVERS[name], str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    first.kill()
    first.wait()
    t = time.time()
    p = subprocess.Popen([*SERVERS[name], str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                break
            except OSError:
                if p.poll() is not None or time.time() - t > 10:
                    raise SystemExit(f"{name} did not start")
                time.sleep(0.001)
        r = {"start_ms": round((time.time() - t) * 1000), "rss0": round(usage(p.pid)[0])}
        r["one"] = load(port, "-c", 1, "-s", 2, "-warm", 0.5)
        before = usage(p.pid)[1]
        r["busy"] = load(port, "-c", 64, "-s", 4, "-warm", 0)
        r["cpu_us"] = round((usage(p.pid)[1] - before) * 1e6 / max(1, r["busy"]["rps"] * 4))
        r["rss1"] = round(usage(p.pid)[0])
        r["wait"] = load(port, "-c", 500, "-s", 2, "-warm", 0.5, "-tool", "wait")
        r["wait2"] = load(port, "-c", 2000, "-s", 2, "-warm", 1.5, "-tool", "wait")
        r["idle"] = load(port, "-idle", 5000, "-c", 32, "-s", 2, "-warm", 0.3)
        r["rss2"] = round(usage(p.pid)[0])
        # Last, because the threads it starts would count against the numbers above.
        if name == "blood":
            up = subprocess.Popen([f"{B}/load", "-upstream", "127.0.0.1:4099"])
            try:
                time.sleep(0.5)
                r["block"] = load(port, "-c", 500, "-s", 2, "-warm", 0.5, "-tool", "block")
                r["fetch"] = load(port, "-c", 500, "-s", 2, "-warm", 0.5, "-tool", "fetch")
                r["fetch2"] = load(port, "-c", 2000, "-s", 2, "-warm", 1.5, "-tool", "fetch")
                r["threads"] = len(subprocess.check_output(["ps", "-M", "-p", str(p.pid)], text=True).splitlines()) - 1
            finally:
                up.kill()
        return r
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


names = sys.argv[1:] or list(SERVERS)
rows = {}
for i, n in enumerate(names):
    # Closed connections hold their local ports for a while, and running out would look like errors.
    while subprocess.check_output(["netstat", "-an", "-p", "tcp"], text=True).count("TIME_WAIT") > 2000:
        time.sleep(1)
    rows[n] = bench(n, 4100 + i)
print(json.dumps(rows), file=open(f"{B}/last.json", "w"))


def line(label, f):
    print(f"{label:34}" + "".join(f"{f(rows[n]):>16}" for n in names))


def bad(x):
    return f" ({x['errors']} err)" if x["errors"] else ""


line("", lambda r: next(n for n in names if rows[n] is r))
line("start, ms", lambda r: r["start_ms"])
line("1 connection, req/s", lambda r: f"{r['one']['rps']}{bad(r['one'])}")
line("  p50 / p99 ms", lambda r: f"{r['one']['p50']:.2f} / {r['one']['p99']:.2f}")
line("64 connections, req/s", lambda r: f"{r['busy']['rps']}{bad(r['busy'])}")
line("  p50 / p99 ms", lambda r: f"{r['busy']['p50']:.1f} / {r['busy']['p99']:.1f}")
line("  server CPU per request, us", lambda r: r["cpu_us"])
line("500 calls waiting 100 ms, req/s", lambda r: f"{r['wait']['rps']}{bad(r['wait'])}")
line("  p50 / p99 ms", lambda r: f"{r['wait']['p50']:.0f} / {r['wait']['p99']:.0f}")
line("2000 calls waiting 100 ms, req/s", lambda r: f"{r['wait2']['rps']}{bad(r['wait2'])}")
line("  p50 / p99 ms", lambda r: f"{r['wait2']['p50']:.0f} / {r['wait2']['p99']:.0f}")
line("5000 idle + 32 busy: idle held", lambda r: r["idle"]["idle"])
line("  req/s", lambda r: f"{r['idle']['rps']}{bad(r['idle'])}")
line("  p99 ms", lambda r: f"{r['idle']['p99']:.1f}")
line("memory MB: start / busy / idle", lambda r: f"{r['rss0']} / {r['rss1']} / {r['rss2']}")
for n in names:
    for k in ("block", "fetch", "fetch2"):
        if k in rows[n]:
            r = rows[n][k]
            print(f"{n} {k}: {r['rps']} req/s, p50 {r['p50']:.0f} ms, p99 {r['p99']:.0f} ms{bad(r)}")
    for k in ("one", "busy", "wait", "wait2", "block", "fetch", "fetch2", "idle"):
        if k in rows[n] and rows[n][k]["errors"]:
            print(f"{n} {k}: {rows[n][k]['error']}")
