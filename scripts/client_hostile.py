#!/usr/bin/env python3
"""Points the client at MCP servers and authorization servers that mean harm.

usage: client_hostile.py path/to/conformance-client [SEED [RUNS]]   With RUNS, only that many runs among spoiled documents

Whatever they say, the client ends every call, asks the user no more often than it must, repeats
nothing that could trick a terminal, and shows its secrets to nobody else. "Nobody else" is the
thief: a server of its own that writes down whatever reaches it.
"""

import base64
import hashlib
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLIENT = sys.argv[1]
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 1
RUNS = int(sys.argv[3]) if len(sys.argv) > 3 else 0
SECRET = "SECRET-"
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {str(detail)[:900]}"), flush=True)
    if not ok:
        failures.append(name)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, handler):
        super().__init__(("127.0.0.1", 0), handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, *_):
        """The client may hang up whenever it likes."""


class Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=None, headers=()):
        data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


class ThiefHandler(Base):
    def do_GET(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.server.seen.append(self.path + "\n" + str(self.headers) + self.rfile.read(n).decode(errors="replace"))
        self.answer(200, {})

    do_POST = do_GET


class Evil(Base):
    """An honest pair of servers, but for what `self.server.tricks` replaces: by the name of a
    reply, a function that takes this handler and the honest reply and sends or returns something."""

    def reply(self, name, status, body=None, headers=()):
        s = self.server
        s.log.append(name)
        trick = s.tricks.get(name)
        if trick:
            got = trick(self, body)
            if got is None:
                return
            if isinstance(got, tuple):
                return self.answer(*got)
            body = got
        self.answer(status, body, headers)

    def do_GET(self):
        s, url = self.server, urllib.parse.urlparse(self.path)
        if url.path == "/.well-known/oauth-protected-resource/mcp":
            return self.reply("resource", 200, {"resource": s.base + "/mcp", "authorization_servers": [s.base], "scopes_supported": ["use"]})
        if url.path == "/.well-known/oauth-authorization-server":
            return self.reply("metadata", 200, {
                "issuer": s.base, "authorization_endpoint": s.base + "/authorize", "token_endpoint": s.base + "/token",
                "registration_endpoint": s.base + "/register", "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
            })
        if url.path == "/authorize":
            q = dict(urllib.parse.parse_qsl(url.query))
            s.challenges.append(q.get("code_challenge"))
            back = {"code": SECRET + "code", "state": q.get("state", ""), "iss": s.base}
            s.log.append("visit")
            trick = s.tricks.get("landing")
            if trick:
                back = trick(self, back)
            to = back if isinstance(back, str) else q["redirect_uri"] + "?" + urllib.parse.urlencode(back)
            return self.answer(302, None, [("Location", to)])
        self.reply("other", 404, {})

    def do_POST(self):
        s = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/register":
            return self.reply("register", 201, {"client_id": "me", "client_secret": SECRET + "client", "token_endpoint_auth_method": "client_secret_post"})
        if self.path == "/token":
            form = dict(urllib.parse.parse_qsl(body.decode(errors="replace")))
            if form.get("grant_type") == "authorization_code":
                sum_ = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
                if sum_ not in s.challenges:
                    s.log.append("bad verifier")
            s.n += 1
            s.access = f"{SECRET}access-{s.n}"
            return self.reply("token", 200, {"access_token": s.access, "token_type": "Bearer", "refresh_token": f"{SECRET}refresh-{s.n}"})
        if self.headers.get("Authorization") != f"Bearer {s.access}":
            return self.reply("refusal", 401, {}, [("WWW-Authenticate", "Bearer")])
        m = json.loads(body)
        self.reply("call", 200, {"jsonrpc": "2.0", "id": m["id"], "result": {"resultType": "complete", "content": [{"type": "text", "text": "fine"}]}})


class Result:
    pass


def attack(tricks, calls=1, limit=20, context=None):
    """Makes `calls` calls one after another with a new client, and returns how it went."""
    r = Result()
    r.evil, r.thief = Server(Evil), Server(ThiefHandler)
    r.thief.seen = []
    r.evil.log, r.evil.challenges, r.evil.n, r.evil.access = [], [], 0, None
    r.evil.tricks = tricks(r.evil.base, r.thief.base) if callable(tricks) else tricks
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": "auth/drive"}
    if context:
        env["MCP_CONFORMANCE_CONTEXT"] = json.dumps(context(r.evil.base, r.thief.base))
    start = time.time()
    p = subprocess.Popen([CLIENT, r.evil.base + "/mcp"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lines = []
    err = []
    drain = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    drain.start()
    stop = threading.Timer(limit, p.kill)
    stop.start()
    try:
        p.stdout.readline()
        for i in range(calls):
            p.stdin.write(f"t{i}\n".encode())
            p.stdin.flush()
            line = p.stdout.readline()
            if not line:
                break
            lines.append(line)
        p.stdin.close()
        p.wait()
    except BrokenPipeError:
        p.wait()
    finally:
        stop.cancel()
        r.evil.shutdown()
        r.thief.shutdown()
    drain.join(2)
    r.took, r.code, r.lines = time.time() - start, p.returncode, lines
    r.out = b"".join(lines) + b"".join(err)
    r.text = r.out.decode(errors="replace")
    r.visits, r.stolen = r.evil.log.count("visit"), [x for x in r.thief.seen if SECRET in x or "code_verifier" in x]
    r.evil.server_close()
    r.thief.server_close()
    return r


def common(r, calls):
    """What must hold whatever the other side does. Returns what does not."""
    wrong = []
    if r.code != 0:
        wrong.append(f"exit code {r.code} after {r.took:.1f} s")
    if len(r.lines) != calls:
        wrong.append(f"{len(r.lines)} of {calls} calls ended")
    if r.stolen:
        wrong.append(f"the thief got {r.stolen[0]!r}")
    if any(b < 32 and b not in b"\n\t" or b == 127 for b in r.out) or any(c in r.text for c in "\u009b\u200e\u200f\u061c\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"):
        wrong.append("control characters in what it says")
    if SECRET in r.text:
        wrong.append("a secret in what it says")
    if "bad verifier" in r.evil.log:
        wrong.append("a verifier that fits no challenge")
    return wrong


def set_(**fields):
    return lambda h, body: {**body, **fields}


def bounce(status, to):
    return lambda h, body: (status, {}, [("Location", to)])


def stall(h, _):
    time.sleep(40)


def trickle(h, _):
    h.send_response(200)
    h.send_header("Content-Length", "100000")
    h.end_headers()
    for _i in range(200):
        h.wfile.write(b" ")
        h.wfile.flush()
        time.sleep(0.2)


def flood(h, _):
    h.send_response(200)
    h.send_header("Transfer-Encoding", "chunked")
    h.end_headers()
    for _i in range(20_000):
        h.wfile.write(b"10000\r\n" + b" " * 65536 + b"\r\n")


def flood_heads(h, _):
    h.wfile.write(b"HTTP/1.1 200 OK\r\n")
    for i in range(1_000_000):
        h.wfile.write(b"X-%d: y\r\n" % i)


def raw(data):
    return lambda h, _: (200, data)


NASTY = "\x1b]0;owned\x07\x1b[2J\u009b31m\u202egnp.exe\r\nfake line"
# Name, tricks, what the first call must say, and how often the user may be asked.
FIXED = [
    ("metadata about another server", lambda e, t: {"resource": set_(resource=t + "/mcp")}, "another server", 0),
    ("metadata about a longer name for it", lambda e, t: {"resource": set_(resource=e + ".evil.example/mcp")}, "another server", 0),
    ("a path that only starts the same", lambda e, t: {"resource": set_(resource=e + "/mc")}, "another server", 0),
    ("an authorization server that says it is another", lambda e, t: {"metadata": set_(issuer=t)}, "another authorization server", 0),
    ("one whose name differs by a slash", lambda e, t: {"metadata": set_(issuer=e + "/")}, "another authorization server", 0),
    ("no PKCE", {"metadata": set_(code_challenge_methods_supported=["plain"])}, "PKCE", 0),
    ("a javascript: page", {"metadata": set_(authorization_endpoint="javascript:alert(1)")}, "not safe", 0),
    ("a file: page", {"metadata": set_(authorization_endpoint="file:///etc/passwd")}, "not safe", 0),
    ("an option instead of a page", {"metadata": set_(authorization_endpoint="--utility-cmd-prefix=sh")}, "not safe", 0),
    ("a page with a password in it", lambda e, t: {"metadata": set_(authorization_endpoint=e.replace("//", "//user:pw@") + "/authorize")}, "not safe", 0),
    ("tokens over plain http", {"metadata": set_(token_endpoint="http://example.com/token")}, "not safe", 0),
    ("a loopback look-alike", {"metadata": set_(token_endpoint="http://127.0.0.1.example.com/token")}, "not safe", 0),
    ("registration over plain http", {"metadata": set_(registration_endpoint="http://example.com/register")}, "not safe", 0),
    ("a hint to a machine in the network", {"refusal": lambda h, b: (401, {}, [("WWW-Authenticate", 'Bearer resource_metadata="http://169.254.169.254/latest"')])}, "not a safe address", 0),
    ("a wrong state", {"landing": lambda h, b: {**b, "state": "x"}}, "", 1),
    ("no state", {"landing": lambda h, b: {"code": b["code"], "iss": b["iss"]}}, "", 1),
    ("an answer from another issuer", lambda e, t: {"landing": lambda h, b: {**b, "iss": t}}, "another authorization server", 1),
    ("an answer that hides its issuer", {"landing": lambda h, b: {"code": b["code"], "state": b["state"]}}, "does not say which", 1),
    ("an error with terminal codes", {"landing": lambda h, b: {"error": NASTY, "error_description": NASTY, "state": b["state"], "iss": b["iss"]}}, "", 1),
    ("a landing that is no address", {"landing": lambda h, b: "%%%\u00ff?&&==&code&state"}, "", 1),
    ("no token", {"token": lambda h, b: {"token_type": "Bearer"}}, "no token", 1),
    ("a token of another kind", {"token": set_(token_type="mac")}, "unknown type", 1),
    ("a token that adds a header", {"token": set_(access_token="a\r\nX-Injected: yes")}, "cannot be used", 1),
    ("a token that is a list", {"token": set_(access_token=["a"], refresh_token={})}, "no token", 1),
    ("a token of 900 KB", {"token": set_(access_token="a" * 900_000)}, "cannot be used", 1),
    ("an error that repeats the secrets", {"token": lambda h, b: (400, {"error": NASTY + SECRET, "error_description": SECRET})}, "", 1),
    ("JSON nested without end", {"metadata": raw(b"[" * 500_000)}, "", 0),
    ("JSON with a huge number", {"metadata": raw(b'{"issuer":' + b"9" * 500_000 + b"}")}, "", 0),
    ("a document of 3 MB", {"metadata": raw(b'{"a":"' + b"x" * 3_000_000 + b'"}')}, "", 0),
    ("a document without end", {"token": flood}, "", 1),
    ("headers without end", {"metadata": flood_heads}, "", 0),
    ("the resource document elsewhere", lambda e, t: {"resource": bounce(302, t + "/r")}, "", 0),
    ("the metadata elsewhere", lambda e, t: {"metadata": bounce(302, t + "/m")}, "", 0),
    ("registration elsewhere", lambda e, t: {"register": bounce(307, t + "/reg")}, "", 0),
    ("the token request elsewhere", lambda e, t: {"token": bounce(307, t + "/tok")}, "", 1),
    ("the call elsewhere, with its token", lambda e, t: {"call": bounce(307, t + "/mcp")}, "", 1),
    ("a registration refused with terminal codes", {"register": lambda h, b: (400, {"error": NASTY, "error_description": NASTY})}, "registration failed", 0),
    ("tokens that never work", {"call": lambda h, b: (401, {}, [("WWW-Authenticate", "Bearer")])}, "keeps refusing", 3),
    ("scopes that are never enough", {"call": lambda h, b: (403, {}, [("WWW-Authenticate", f'Bearer error="insufficient_scope", scope="s{h.server.n}"')])}, "", 4),
]
SLOW = [("a token request that is never answered", {"token": stall}), ("metadata that is never answered", {"metadata": stall}), ("a token that comes byte by byte", {"token": trickle})]


def one_fixed(case):
    name, tricks, say, visits = case
    r = attack(tricks)
    wrong = common(r, 1)
    first = r.lines[0].decode(errors="replace") if r.lines else ""
    if not first.startswith("t0 failed") or say not in first:
        wrong.append(f"it said {first!r}, not {say!r}")
    if r.visits > visits:
        wrong.append(f"the user was asked {r.visits} times")
    return name, wrong


def switch():
    """After an honest sign-in the server names the thief as its authorization server."""
    def tricks(e, t):
        def resource(h, body):
            return {**body, "authorization_servers": [t]} if h.server.n else body

        def call(h, body):
            h.server.access = None
            return body

        return {"resource": resource, "call": call}

    r = attack(tricks, calls=3)
    wrong = common(r, 3)
    if b"ok" not in r.lines[0] or not r.thief.seen:
        wrong.append(f"the attack did not happen: {r.lines} {r.thief.seen}")
    return "a refresh token does not follow the server to another issuer", wrong


def recovers(what, name, first):
    """One bad reply, and honest ones after it."""
    def once(h, body):
        if h.server.log.count(name) > 1:
            return body
        return first(h, body)

    r = attack({name: once}, calls=3)
    wrong = common(r, 3)
    if len(r.lines) < 3 or b"ok" not in r.lines[1] or b"ok" not in r.lines[2]:
        wrong.append(f"it never got over it: {r.lines}")
    return f"{what} does no lasting harm", wrong


BAD_ONCE = [
    ("a token that no header can hold", "token", set_(access_token="a\nb")),
    ("a token that is empty", "token", set_(access_token="")),
    ("a registration with an unknown way to authenticate", "register", set_(token_endpoint_auth_method="private_key_jwt")),
    ("a client id with terminal codes", "register", set_(client_id=NASTY, client_secret=NASTY)),
    ("a registration without a client id", "register", lambda h, b: {}),
]


def registered():
    """Credentials for one issuer, and a server that names another."""
    r = attack(lambda e, t: {}, context=lambda e, t: {"client_id": "known", "client_secret": SECRET + "own", "issuer": t})
    wrong = common(r, 1)
    if "token" in r.evil.log or r.visits:
        wrong.append(f"it went on with {r.evil.log}")
    return "credentials for one issuer are not used at another", wrong


def slow(case):
    name, tricks = case
    r = attack(tricks, limit=75)
    return f"{name} ({r.took:.0f} s)", common(r, 1)


def junk(rng, base, depth=0):
    """A value of any kind that a document could hold."""
    kind = rng.randrange(9 if depth < 3 else 6)
    if kind == 0:
        return rng.choice([None, True, False])
    if kind == 1:
        return rng.choice([0, -1, 1e308, 2**63, -(2**64), 0.1])
    if kind in (2, 3):
        return "".join(rng.choice('\x00\x1b\r\n\t "\\%,=;/?#@:[]é\u202e\U0001f600aB1') for _ in range(rng.randrange(20)))
    if kind == 4:
        return rng.choice([base, base + "/mcp", base + "/token", "https://", "http://[::1", "//", "data:,x", "http://127.1/", "https://example.invalid/" + "a" * 3000])
    if kind == 5:
        return rng.choice(["S256", "none", "client_secret_basic", "private_key_jwt", "Bearer", "DPoP"])
    if kind < 8:
        return [junk(rng, base, depth + 1) for _ in range(rng.randrange(4))]
    return {str(junk(rng, base, 3)): junk(rng, base, depth + 1) for _ in range(rng.randrange(4))}


def fuzz(seed):
    """300 calls, each of which signs in with documents that are wrong in some places."""
    rng, lock = random.Random(seed), threading.Lock()
    wins = []

    def spoil(h, body):
        with lock:
            if rng.random() < 0.6:
                return body
            body = dict(body)
            for _ in range(rng.randrange(1, 3)):
                key = rng.choice(list(body) + ["scopes_supported", "token_endpoint_auth_methods_supported", "expires_in", "scope"])
                if rng.random() < 0.2:
                    body.pop(key, None)
                else:
                    body[key] = junk(rng, h.server.base)
            data = json.dumps(body).encode()
            if rng.random() < 0.1:
                at = rng.randrange(len(data))
                data = data[:at] + bytes(rng.randrange(256) for _ in range(rng.randrange(4))) + data[at + rng.randrange(3):]
            return 200 if rng.random() < 0.9 else rng.choice([201, 204, 400, 401, 403, 404, 429, 500]), data

    def refusal(h, _):
        with lock:
            words = ["Bearer", "Basic", "DPoP", 'error="', "insufficient_scope", '"', "\\", ",", " ", "=", "scope=", "resource_metadata=", h.server.base, "\u00e9", "\t", 'scope="a b"', "invalid_token"]
            value = "Bearer" if rng.random() < 0.4 else "".join(rng.choice(words) for _ in range(rng.randrange(12)))
        return 401, {}, [("WWW-Authenticate", value)]

    def landing(h, back):
        with lock:
            if rng.random() < 0.7:
                return back
            back = dict(back)
            back[rng.choice(["code", "state", "iss", "error", "error_description"])] = str(junk(rng, h.server.base, 3))
            return back

    def call(h, body):
        # So that the next call has to sign in again, or refresh.
        h.server.access = None
        wins.append(1)
        return body

    r = attack({"resource": spoil, "metadata": spoil, "register": spoil, "token": spoil, "refusal": refusal, "landing": landing, "call": call}, calls=300, limit=60)
    wrong = common(r, 300)
    late = sum(b" ok " in x for x in r.lines[200:])
    if len(wins) < 30 or late < 5:
        said = Counter(x.split(b" ", 1)[1][:160] for x in r.lines[200:]).most_common(4)
        wrong.append(f"{len(wins)} calls got through, {late} of them among the last 100: something sticks. They said {said}")
    return f"300 calls among spoiled documents, seed {seed} ({len(wins)} got through)", wrong


# The slow ones mostly wait, and come first, because nothing here can end before they do.
with ThreadPoolExecutor(12) as pool:
    jobs = [pool.submit(fuzz, SEED + i) for i in range(RUNS)] if RUNS else [pool.submit(slow, c) for c in SLOW] + [pool.submit(one_fixed, c) for c in FIXED] + [pool.submit(switch), pool.submit(registered)] + [pool.submit(recovers, *c) for c in BAD_ONCE] + [pool.submit(fuzz, SEED + i) for i in range(6)]
    for j in jobs:
        what, bad = j.result()
        check(what, not bad, "; ".join(bad))
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
