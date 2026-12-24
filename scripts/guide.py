#!/usr/bin/env python3
"""Check the guide's curl request against a running add server. Pass its port."""
import http.client
import json
from pathlib import Path
import re
import shlex
import sys

guide = (Path(__file__).resolve().parents[1] / "docs/guide.md").read_text()
example = re.search(r"```sh\n(curl .*?)\n```", guide, re.S)
assert example, "missing curl example"
assert "--enable mcp_2026_07_28" in guide
args = shlex.split(example[1].replace("\\\n", ""))
assert args[:3] == ["curl", "-sS", "http://127.0.0.1:3000/mcp"]
headers = {}
for flag, header in zip(args[3:-2:2], args[4:-2:2], strict=True):
    assert flag == "-H"
    name, value = header.split(": ", 1)
    headers[name] = value
assert args[-2] == "-d"
conn = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=10)
try:
    conn.request("POST", "/mcp", args[-1], headers)
    reply = json.load(conn.getresponse())
    assert reply["result"]["content"][0]["text"] == "42", reply
finally:
    conn.close()
print("ok   guide request returned 42")
