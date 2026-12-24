"""Reuse a stdio request ID as soon as a wait answers. Pass the conformance server and a count."""
import json
import subprocess
import sys
import threading

request = json.dumps({
    "jsonrpc": "2.0", "id": "reuse", "method": "tools/call",
    "params": {"name": "wait_for", "arguments": {"ms": 0}, "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }},
}).encode() + b"\n"
count = int(sys.argv[2])
with subprocess.Popen([sys.argv[1], "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
    timer = threading.Timer(60, p.kill)
    timer.start()
    try:
        for i in range(count):
            p.stdin.write(request)
            p.stdin.flush()
            reply = json.loads(p.stdout.readline())
            assert reply.get("id") == "reuse" and "result" in reply, (i, reply)
            assert reply["result"]["content"][0]["text"] == "slept", reply
        print(f"ok   reused a stdio ID for {count} consecutive waits")
    finally:
        p.stdin.close()
        p.wait(timeout=5)
        timer.cancel()
