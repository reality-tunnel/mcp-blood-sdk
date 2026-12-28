#!/usr/bin/env python3
"""Checks `Browser.With` and `Vault.File`: the real layers, against a small server that wants OAuth,
with this script in place of the user's browser.

usage: client_browser.py path/to/conformance-client
"""

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import AF_INET6, SHUT_WR, create_connection, socket

from servers import free_port
from together import together


# The fake browser: `client_browser.py --browse MODE LOG URL`.

def ask(host, port, request):
    """Sends raw bytes, and returns the whole answer."""
    with create_connection((host, port), timeout=60) as s:
        s.sendall(request)
        out = b""
        while part := s.recv(65536):
            out += part
        return out.decode()


def get(at, target, method="GET", host=None):
    return ask(at.hostname, at.port, f"{method} {target} HTTP/1.1\r\nHost: {host or at.netloc}\r\n\r\n".encode())


def browse(mode, log, url):
    with open(log, "a") as f:
        f.write(url + "\n")
    if mode == "broken":
        sys.exit(3)
    if mode == "closed":
        return
    page = urllib.parse.urlparse(url)
    c = HTTPConnection(page.hostname, page.port, timeout=60)
    c.request("GET", f"{page.path}?{page.query}")
    landing = c.getresponse().headers["Location"]
    at = urllib.parse.urlparse(landing)
    target = f"{at.path}?{at.query}"
    seen, held = {}, []
    if mode == "noise":
        seen["other path"] = get(at, "/favicon.ico")
        seen["other method"] = get(at, target, method="POST")
        seen["other host"] = get(at, "/callback?code=stolen", host=f"evil.example:{at.port}")
        seen["not http"] = ask(at.hostname, at.port, b"\x16\x03\x01\x02\x00\x01\r\n\r\n")
        try:
            seen["too long"] = ask(at.hostname, at.port, b"GET /callback?" + b"a" * 70_000)
        except (ConnectionResetError, BrokenPipeError):
            # Hung up on with bytes still under way, which can overtake the answer.
            seen["too long"] = "HTTP/1.1 400 "
        with create_connection((at.hostname, at.port)) as s:
            s.shutdown(SHUT_WR)
    if mode == "stalled":
        # More than are held at once, and one that has begun to speak.
        for i in range(40):
            s = create_connection((at.hostname, at.port))
            if i % 2:
                s.sendall(b"GET /callback?code=slow HTTP/1.1\r\nHost:")
            held.append(s)
    if mode == "forged":
        # What a web page could do while the user signs in.
        seen["guess"] = get(at, "/callback?code=c&state=guess")
        seen["bare"] = get(at, "/callback")
    if mode == "split":
        with create_connection((at.hostname, at.port), timeout=60) as s:
            for part in [f"GET {target} HT", f"TP/1.1\r\nHost: {at.netloc}\r", "\n\r", "\n"]:
                s.sendall(part.encode())
                time.sleep(0.05)
            seen["page"] = s.recv(65536).decode()
    else:
        seen["page"] = get(at, target)
    with open(log + ".seen", "w") as f:
        json.dump(seen, f)


if sys.argv[1:2] == ["--browse"]:
    browse(*sys.argv[2:])
    sys.exit()


class Guarded(BaseHTTPRequestHandler):
    """A server and its authorization server."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=None, **headers):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.server
        base = f"http://127.0.0.1:{s.server_port}"
        url = urllib.parse.urlparse(self.path)
        if url.path == "/.well-known/oauth-protected-resource/mcp":
            return self.answer(200, {"resource": base + "/mcp", "authorization_servers": [base]})
        if url.path == "/.well-known/oauth-authorization-server":
            return self.answer(200, {
                "issuer": base, "authorization_endpoint": base + s.authorize, "token_endpoint": base + "/token",
                "registration_endpoint": base + "/register", "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
            })
        if url.path == "/authorize":
            q = dict(urllib.parse.parse_qsl(url.query))
            s.challenge = q["code_challenge"]
            back = {"error": "access_denied", "error_description": "no thanks"} if s.deny else {"code": SECRETS[0]}
            to = q["redirect_uri"] + "?" + urllib.parse.urlencode({**back, "state": q["state"], "iss": base})
            return self.answer(302, None, Location=to)
        self.answer(404)

    def do_POST(self):
        s = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/register":
            s.registered += 1
            return self.answer(201, {"client_id": "me", "client_secret": SECRETS[1], "token_endpoint_auth_method": "none"})
        if self.path == "/token":
            form = dict(urllib.parse.parse_qsl(body.decode()))
            if form["grant_type"] == "refresh_token":
                s.refreshes += 1
                if form["refresh_token"] != SECRETS[3]:
                    return self.answer(400, {"error": "invalid_grant"})
            else:
                sum = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
                if sum != s.challenge or form["code"] != SECRETS[0]:
                    return self.answer(400, {"error": "invalid_grant"})
            return self.answer(200, {"access_token": s.token, "token_type": "bearer", "refresh_token": SECRETS[3]})
        if self.headers.get("Authorization") != f"Bearer {s.token}":
            return self.answer(401, {}, WWW_Authenticate="Bearer")
        self.answer(200, {"jsonrpc": "2.0", "id": json.loads(body)["id"], "result": {"resultType": "complete", "content": []}})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Guarded)
        self.registered = self.refreshes = 0
        self.challenge, self.token, self.deny, self.authorize = "", SECRETS[2], False, "/authorize"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *_):
        """The client leaves by dropping its connections."""


# The code, the client secret, the access token, the refresh token, and a newer access token.
SECRETS = ["c0de-5ecret", "client-5ecret", "access-5ecret", "refresh-5ecret", "newer-5ecret"]
CLIENT = sys.argv[1]
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


class Home:
    """What stays between runs of the client: its file, and the server it talks to."""

    def __init__(self, root, name):
        self.dir = os.path.join(root, name)
        os.mkdir(self.dir)
        self.vault = os.path.join(self.dir, "state", "secrets.json")
        self.log = os.path.join(self.dir, "opened")
        self.port = free_port()
        self.server = Server()

    def run(self, mode="follow", host="localhost", timeout_ms=60_000, opener=None, redirect=None):
        env = {
            **os.environ, "MCP_CONFORMANCE_SCENARIO": "own/sign-in", "SIGN_IN_VAULT": self.vault, "SIGN_IN_TIMEOUT_MS": str(timeout_ms),
            "SIGN_IN_REDIRECT": redirect or f"http://{host}:{self.port}/callback",
            "SIGN_IN_OPENER": json.dumps(opener or [sys.executable, os.path.abspath(__file__), "--browse", mode, self.log]),
        }
        start = time.monotonic()
        r = subprocess.run([CLIENT, f"http://127.0.0.1:{self.server.server_port}/mcp"], env=env, capture_output=True, text=True, timeout=120)
        r.took = time.monotonic() - start
        told = [s for s in SECRETS if s in r.stdout + r.stderr]
        if told:
            check(f"{mode}: no secret is printed", False, (told, r.stderr))
        return r

    def opened(self):
        return open(self.log).read().splitlines() if os.path.exists(self.log) else []

    def seen(self):
        for _ in range(1200):
            try:
                with open(self.log + ".seen") as f:
                    return json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                time.sleep(0.05)
        return {}


def ended_well(r):
    return r.returncode == 0 and r.stdout == "called\n"


def test_success(root):
    for host in ["localhost", "127.0.0.1", "[::1]"]:
        h = Home(root, "success" + host.strip("[]").replace(":", "_"))
        r = h.run(host=host)
        page = h.seen().get("page", "")
        check(f"signing in works with {host}", ended_well(r) and r.stderr == "" and len(h.opened()) == 1, (r.stdout, r.stderr))
        check(f"{host}: the user is told to close the page", page.startswith("HTTP/1.1 200 ") and "close this page" in page and SECRETS[0] not in page, page)
    h = Home(root, "split")
    check("a request may arrive in pieces", ended_well(h.run("split")))


def test_second_run(root):
    h = Home(root, "again")
    first = h.run()
    modes = {p: stat.S_IMODE(os.stat(p).st_mode) for p in [h.vault, h.vault + ".lock", os.path.dirname(h.vault)]}
    check("the file and its directory are private", list(modes.values()) == [0o600, 0o600, 0o700], modes)
    second = h.run("broken")
    check("a second run signs in without the browser", ended_well(first) and ended_well(second) and len(h.opened()) == 1 and h.server.registered == 1, second.stderr)
    h.server.token = SECRETS[4]
    third = h.run("broken")
    check("an old token is refreshed without the browser", ended_well(third) and len(h.opened()) == 1 and h.server.refreshes == 1, third.stderr)
    with open(h.vault) as f:
        kept = f.read()
    check("the new token is kept", SECRETS[4] in kept and SECRETS[2] not in kept)
    h.port = free_port()
    os.remove(h.vault + ".lock")
    h.server.token = SECRETS[2]
    check("the lock file can be deleted", ended_well(h.run("broken")) and len(h.opened()) == 1)


def test_refusal(root):
    h = Home(root, "refusal")
    h.server.deny = True
    r = h.run()
    check("the user's no is reported", r.returncode == 1 and "access_denied" in r.stderr, r.stderr)
    check("the page does not repeat what was said", "denied" not in h.seen().get("page", "denied") and "thanks" not in h.seen()["page"])


def test_forged(root):
    h = Home(root, "forged")
    r = h.run("forged")
    statuses = [h.seen().get(k, "")[9:12] for k in ("guess", "bare", "page")]
    check("an answer with the wrong state is turned away, and the right one still counts", ended_well(r) and statuses == ["400", "400", "200"], (statuses, r.stderr))


def test_noise(root):
    h = Home(root, "noise")
    r = h.run("noise")
    statuses = {k: v[9:12] for k, v in h.seen().items()}
    want = {"other path": "404", "other method": "405", "other host": "403", "not http": "400", "page": "200"}
    check("noise does not end the wait", ended_well(r), r.stderr)
    check("noise is turned away", {k: statuses.get(k) for k in want} == want and statuses.get("too long", "")[:1] == "4", statuses)


def test_stalled(root):
    h = Home(root, "stalled")
    r = h.run("stalled")
    # Each may be silent for ten seconds. One after another, they would outlast the minute that signing in may take.
    check("silent connections do not hold up the real one", ended_well(r), r.stderr)


def test_timeout(root):
    h = Home(root, "timeout")
    r = h.run("closed", timeout_ms=1500)
    check("waiting ends in time", r.returncode == 1 and "nobody signed in" in r.stderr and r.took > 1.4, (r.took, r.stderr))
    h.run()
    check("after that the client registers anew", h.server.registered == 2, h.server.registered)


def test_taken(root):
    h = Home(root, "taken")
    for family, host in [(None, "127.0.0.1"), (AF_INET6, "::1")]:
        with socket(family) if family else socket() as s:
            s.bind((host, h.port))
            s.listen()
            r = h.run()
        check(f"a port in use on {host} is reported, and no browser opens", r.returncode == 1 and "in use" in r.stderr and not h.opened(), r.stderr)
    for bad in ["http://localhost:0/cb", "http://example.com:3118/cb", "https://localhost:3118/cb"]:
        r = h.run(redirect=bad)
        check(f"{bad} is refused", r.returncode == 1 and "the redirect URI must" in r.stderr and not h.opened(), r.stderr)


def test_no_browser(root):
    h = Home(root, "broken")
    for name, opener in [("missing", ["/nonexistent/opener"]), ("failing", None)]:
        r = h.run("broken", opener=opener, timeout_ms=1500)
        lines = [l for l in r.stderr.splitlines() if l.startswith(f"http://127.0.0.1:{h.server.server_port}/authorize?")]
        check(f"with a {name} opener the user gets the address once", len(lines) == 1 and "nobody signed in" in r.stderr, r.stderr)
    # The user opens it by hand.
    h = Home(root, "by-hand")
    env = {
        **os.environ, "MCP_CONFORMANCE_SCENARIO": "own/sign-in", "SIGN_IN_VAULT": h.vault,
        "SIGN_IN_REDIRECT": f"http://localhost:{h.port}/callback", "SIGN_IN_OPENER": json.dumps(["/nonexistent/opener"]),
    }
    p = subprocess.Popen([CLIENT, f"http://127.0.0.1:{h.server.server_port}/mcp"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p.stderr.readline()
    browse("follow", h.log, p.stderr.readline().strip())
    check("and can sign in with it", p.communicate(timeout=20)[0] == "called\n" and p.returncode == 0)


def test_no_shell(root):
    h = Home(root, "shell")
    mark = os.path.join(h.dir, "mark")
    h.server.authorize = f"/authorize?x=$(touch${{IFS}}{mark});touch&y='"
    r = h.run()
    check("an address with shell characters outside a URL's is refused", r.returncode == 1 and not h.opened() and "safe" in r.stderr, r.stderr)
    h.server.authorize = f"/authorize?x=$(touch%20{mark});touch&y='"
    check("the others arrive as they are", ended_well(h.run()) and "$(touch%20" in h.opened()[0] and not os.path.exists(mark), h.opened())


def test_files(root):
    h = Home(root, "damaged")
    h.run()
    with open(h.vault, "w") as f:
        f.write('{"mcp grant')
    r = h.run()
    check("a damaged file means signing in again", ended_well(r) and "damaged" in r.stderr and len(h.opened()) == 2, r.stderr)
    r = h.run("broken")
    check("and is whole afterwards", ended_well(r) and r.stderr == "", r.stderr)

    os.chmod(h.vault, 0o644)
    before = open(h.vault).read()
    r = h.run()
    check("a file others can read is not used", ended_well(r) and "others can read" in r.stderr and len(h.opened()) == 3, r.stderr)
    check("nor written", open(h.vault).read() == before and stat.S_IMODE(os.stat(h.vault).st_mode) == 0o644)
    check("the warnings do not repeat themselves", r.stderr.count("warning:") <= 2, r.stderr)

    h = Home(root, "unwritable")
    os.mkdir(os.path.dirname(h.vault), 0o500)
    r = h.run()
    check("a directory that cannot be written costs only the memory", ended_well(r) and "could not save" in r.stderr, r.stderr)


def test_crash(root):
    """Kills the client over and over while it saves. The file must stay whole."""
    h = Home(root, "crash")
    h.run()
    broken = 0
    for i in range(40):
        h.server.token = f"access-{i}"
        env = {
            **os.environ, "MCP_CONFORMANCE_SCENARIO": "own/sign-in", "SIGN_IN_VAULT": h.vault,
            "SIGN_IN_REDIRECT": f"http://localhost:{h.port}/callback", "SIGN_IN_OPENER": json.dumps(["/usr/bin/false"]),
        }
        p = subprocess.Popen([CLIENT, f"http://127.0.0.1:{h.server.server_port}/mcp"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.004 * (i % 20))
        p.kill()
        p.wait()
        try:
            with open(h.vault) as f:
                broken += SECRETS[3] not in "".join(json.load(f).values())
        except ValueError:
            broken += 1
    check("a client that is killed leaves a whole file", broken == 0, broken)


with tempfile.TemporaryDirectory() as tmp:
    failures += together(*((test, tmp) for test in [
        test_success, test_second_run, test_refusal, test_forged, test_noise, test_stalled, test_timeout, test_taken, test_no_browser, test_no_shell,
        test_files, test_crash,
    ]))
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
