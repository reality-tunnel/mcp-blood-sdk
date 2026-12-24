#!/usr/bin/env python3
"""Extensions with real programs. Skills: our client with our servers, and with servers whose skills are not right.

usage: client_extensions.py path/to/conformance-client path/to/conformance-server path/to/library
"""

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import create_connection, socket

CLIENT, SERVER, LIBRARY = sys.argv[1:4]
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def go(url, *steps, trace="", **context):
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "own/steps", "MCP_CONFORMANCE_CONTEXT": json.dumps({"steps": steps, **context}), "TRACEPARENT": trace}
    r = subprocess.run([CLIENT, url], env=env, capture_output=True, text=True, timeout=30)
    return dict(line.split(": ", 1) for line in r.stdout.splitlines()), r.stderr


def test_ours():
    with socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([SERVER, str(port)], stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                create_connection(("127.0.0.1", port)).close()
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        root = "skill://acme/billing/refunds"
        said, _ = go(f"http://127.0.0.1:{port}/mcp", "skills", f"skill {root}/SKILL.md", f"load {root}/SKILL.md letters/yes.md", f"load {root}/SKILL.md ./logo.png", f"dir {root}", f"dir {root}/letters", f"dir {root}/SKILL.md", f"load {root}/SKILL.md ../git-workflow/SKILL.md", f"load {root}/SKILL.md letters/maybe.md", "skill skill://nobody/SKILL.md")
        check("skills are listed", said["skills"] == "3", said)
        check("one can be asked for", said[f"skill {root}/SKILL.md"] == "refunds", said)
        check("its files are read", said[f"load {root}/SKILL.md letters/yes.md"] == "15", said)
        check("bytes too", said[f"load {root}/SKILL.md ./logo.png"] == "70", said)
        check("its directories can be looked at", said[f"dir {root}"] == "SKILL.md disputes letters logo.png" and said[f"dir {root}/letters"] == "no.md yes.md", said)
        check("a file is no directory", "-32602" in said[f"dir {root}/SKILL.md"], said)
        check("no path leads out of a skill", "not a path inside" in said[f"load {root}/SKILL.md ../git-workflow/SKILL.md"], said)
        check("a file that is not listed is not read", "not one of its files" in said[f"load {root}/SKILL.md letters/maybe.md"], said)
        check("a skill that does not exist is an error", "-32602" in said["skill skill://nobody/SKILL.md"], said)

        url, parent = f"http://127.0.0.1:{port}/mcp", "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01"
        said, _ = go(url, "echo hello", echo=True, trace=parent)
        check("a method of an extension is called, and the trace goes with it", said["echo hello"] == f"hello {parent}", said)
        said, _ = go(url, "echo hello", echo=True, trace="made up")
        check("a trace that is none is not sent", said["echo hello"] == "hello ", said)
        said, _ = go(url, "echo hello")
        check("the client has to declare the extension", "-32021" in said["echo hello"], said)
    finally:
        server.kill()


def entry(root, text, files=(), **change):
    all = [("SKILL.md", text), *files]
    name = root.rsplit("/", 1)[1]
    made = {"uri": f"{root}/SKILL.md", "frontmatter": {"name": name, "description": "d"}, "resources": [{"uri": f"{root}/{p}", "digest": "sha256:" + hashlib.sha256(t.encode()).hexdigest(), "size": len(t.encode())} for p, t in all]}
    return {**made, **change}


class Shelf(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, skills, texts, extensions):
        self.skills, self.texts, self.extensions, self.asked, self.ttl, self.later, self.swap = skills, texts, extensions, [], 0, None, None
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server_port}/mcp"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s, p = self.server, q["params"]
        s.asked.append(q["method"])
        fresh = {"resultType": "complete", "ttlMs": s.ttl, "cacheScope": "private"}
        # The skill changes once both of its files have been read.
        if s.later and s.asked.count("resources/read") == 2 and q["method"] != "resources/read":
            s.skills, s.texts = s.later
        if s.swap and "resources/read" in s.asked:
            s.skills = s.swap
        result = {
            "server/discover": lambda: {"supportedVersions": ["2026-07-28"], "capabilities": {"resources": {}, "extensions": s.extensions}},
            "skills/list": lambda: {"skills": s.skills},
            "skills/get": lambda: {"skill": next(k for k in s.skills if k["uri"] == p["uri"])},
            "resources/read": lambda: {"contents": [{"uri": p["uri"], "text": s.texts[p["uri"]]}]},
        }[q["method"]]()
        data = json.dumps({"jsonrpc": "2.0", "id": q["id"], "result": {**fresh, **result}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def md(name, more=""):
    return f"---\nname: {name}\ndescription: d\n{more}---\nbody\n"


def test_others():
    ours = {"io.modelcontextprotocol/skills": {}}
    good = entry("skill://a", md("a"))
    outside = entry("skill://b", md("b"))
    outside["resources"].append({"uri": "skill://a/SKILL.md", "digest": "sha256:" + "0" * 64, "size": 1})
    climbing = entry("skill://c", md("c"))
    climbing["resources"].append({"uri": "skill://c/../a/SKILL.md", "digest": "sha256:" + "0" * 64, "size": 1})
    hidden = entry("skill://c2", md("c2"))
    hidden["resources"].append({"uri": "skill://c2/%2e%2e/a", "digest": "sha256:" + "0" * 64, "size": 1})
    huge = entry("skill://d", md("d"))
    huge["resources"].append({"uri": "skill://d/x", "digest": "sha256:" + "0" * 64, "size": 2**63})
    bad = [outside, climbing, hidden, huge, entry("skill://e", md("e"), resources="sometimes"), {k: v for k, v in entry("skill://f", md("f")).items() if k != "resources"}, entry("skill://g", md("g"), frontmatter={"name": "other", "description": "d"}), entry("skill://h", md("h"), frontmatter={"name": "h"}), entry("skill://i", md("i"), resources=[])]
    s = Shelf([good, *bad], {}, ours)
    said, err = go(s.url, "skills")
    check("entries that break the rules are left out, one by one", said["skills"] == "1" and err.count("ignored") == len(bad), (said, err))
    check("listing reads no file", "resources/read" not in s.asked, s.asked)

    text = md("a", "version: 1.0\ntags: [x, y]\n")
    texts = {"skill://a/SKILL.md": text}
    s = Shelf([entry("skill://a", text, frontmatter={"tags": ["x", "y"], "version": 1, "description": "d", "name": "a"})], texts, ours)
    said, _ = go(s.url, "load skill://a/SKILL.md")
    check("the order of fields and the way a number is written do not count", said["load skill://a/SKILL.md"] == str(len(text)), said)
    for what, front in [("a field that the text lacks", {"name": "a", "description": "d", "version": 1, "tags": ["x", "y"], "allowed-tools": "Bash"}), ("a field that the entry lacks", {"name": "a", "description": "d", "version": 1})]:
        s = Shelf([entry("skill://a", text, frontmatter=front)], texts, ours)
        said, _ = go(s.url, "load skill://a/SKILL.md")
        check(f"{what} is noticed", "is not that of the entry" in said["load skill://a/SKILL.md"], said)
    s = Shelf([entry("skill://a", text, resources="dynamic", frontmatter={"name": "a", "description": "d", "version": 1, "tags": ["x", "y"]})], texts, ours)
    said, _ = go(s.url, "load skill://a/SKILL.md", "dir skill://a")
    check("a skill that is made up as it is read can be loaded", said["load skill://a/SKILL.md"] == str(len(text)), said)
    check("directories are only asked for where they are offered", "does not list directories" in said["dir skill://a"], said)
    # Everything is fresh for a minute, and the skill changes in between.
    old, new = md("a"), md("a", "version: 2\n")
    s = Shelf([entry("skill://a", old, [("x", "old")])], {"skill://a/SKILL.md": old, "skill://a/x": "old"}, ours)
    s.ttl, now = 60_000, {"skill://a/SKILL.md": new, "skill://a/x": "newer"}
    s.later = ([entry("skill://a", new, [("x", "newer")], frontmatter={"name": "a", "description": "d", "version": 2})], now)
    said, _ = go(s.url, "load skill://a/SKILL.md x", "skills", "load skill://a/SKILL.md x again", "forget", "skill skill://a/SKILL.md", "load skill://a/SKILL.md x once more")
    check("what is kept fits together", said["load skill://a/SKILL.md x"] == "3" == said["load skill://a/SKILL.md x again"], (said, s.asked))
    check("  and so does what is new", said["load skill://a/SKILL.md x once more"] == "5", (said, s.asked))
    # The entry was kept, and the files are new: the first try says so, and the next one gets it right.
    s = Shelf([entry("skill://a", old)], {"skill://a/SKILL.md": new}, ours)
    s.ttl, s.later = 60_000, None
    s.swap = [entry("skill://a", new, frontmatter={"name": "a", "description": "d", "version": 2})]
    said, _ = go(s.url, "load skill://a/SKILL.md", "load skill://a/SKILL.md SKILL.md again")
    check("a skill that changed is noticed, and its new entry works at once", "is not what its entry describes" in said["load skill://a/SKILL.md"] and said["load skill://a/SKILL.md SKILL.md again"] == str(len(new)), (said, s.asked))
    s = Shelf([], {}, {})
    said, _ = go(s.url, "skills")
    check("a server without skills is not asked for them", "has no skills" in said["skills"] and "skills/list" not in s.asked, (said, s.asked))


def test_library():
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples/library/skills")
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
    ask = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "skills/list", "params": {"_meta": meta}})
    r = subprocess.run([LIBRARY, here], input=ask + "\n", capture_output=True, text=True, timeout=10)
    skills = json.loads(r.stdout)["result"]["skills"]
    check("the example serves its directory", [s["frontmatter"]["name"] for s in skills] == ["commit-message", "changelog"] and len(skills[1]["resources"]) == 2, r.stdout + r.stderr)
    ok = all(hashlib.sha256(open(os.path.join(here, f["uri"].removeprefix("skill://")), "rb").read()).hexdigest() == f["digest"][7:] for s in skills for f in s["resources"])
    check("  with the digests of its files", ok, skills)
    r = subprocess.run([LIBRARY, os.path.join(here, "commit-message")], input="", capture_output=True, text=True, timeout=10)
    check("  and says what is wrong with a directory", r.returncode == 1 and "is itself a skill" in r.stderr, r.stderr)


test_ours()
test_others()
test_library()
sys.exit(f"{len(failures)} failed" if failures else 0)
