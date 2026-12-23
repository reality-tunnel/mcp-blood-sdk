#!/usr/bin/env python3
"""A stream whose client stops reading while events pour in, and then reads again.

usage: stalled_stream.py path/to/conformance-server PORT SECONDS

The server is made to emit fast enough to fill the stream's queue and to push its place out of the
log (8192 events) within SECONDS: 25 are enough everywhere. Fails if a hole in what was read was not announced
with `truncated`.
"""
import json, os, socket, subprocess, sys, time
server, port, stall = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
p = subprocess.Popen([server, str(port)], stderr=subprocess.PIPE, env={**os.environ, "MCP_TICK_MS": "1"})
p.stderr.readline()
time.sleep(0.3)
ok = False
try:
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    s.connect(("127.0.0.1", port))
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {"extensions": {"io.modelcontextprotocol/events": {}}}}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "events/stream", "params": {"name": "clock.tick", "arguments": {}, "heartbeatMs": 1000, "_meta": meta}}).encode()
    s.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nMCP-Protocol-Version: 2026-07-28\r\nMcp-Method: events/stream\r\nMcp-Name: clock.tick\r\nContent-Length: %d\r\n\r\n" % (port, len(body)) + body)
    time.sleep(stall)  # not reading
    s.settimeout(2)
    data = b""
    end = time.time() + 6
    while time.time() < end:
        try:
            more = s.recv(65536)
        except socket.timeout:
            break
        if not more:
            print("the server closed the stream"); break
        data += more
    seen, last, holes, told = 0, None, [], 0
    for line in data.split(b"\n"):
        if not line.startswith(b"data: "): continue
        try: m = json.loads(line[6:])
        except ValueError: continue
        if m.get("method") == "notifications/events/active" and m["params"].get("truncated"): told += 1; last = None
        if m.get("method") == "notifications/events/event":
            n = m["params"]["data"]["count"]; seen += 1
            if last is not None and n != last + 1: holes.append((last, n))
            last = n
    ok = told > 0 and not holes
    print(f"events read: {seen}; told of a gap {told} times; holes nobody mentioned: {holes[:5]} ({len(holes)} in all)")
finally:
    p.terminate()
    try: print("server exit", p.wait(timeout=10))
    except subprocess.TimeoutExpired: p.kill(); ok = False; print("server had to be killed")
sys.exit(0 if ok else 1)
