#!/usr/bin/env python3
"""Access tokens: which ones let a caller in, how the keys behind them are fetched, and how often callers may call.
Tokens are signed with `openssl`.

usage: tokens.py path/to/gate
"""

import base64
import itertools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from probe import Server, body_of, json_of, post, raw, status_of, together

GATE = sys.argv[1]
HERE = "https://gate.example/mcp"
failures = []
tmp = tempfile.TemporaryDirectory()


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def openssl(*args, data=None):
    r = subprocess.run(["openssl", *args], input=data, capture_output=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


class Key:
    HOW = {
        "ES256": ["-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"],
        "ES384": ["-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384"],
        "EdDSA": ["-algorithm", "ED25519"],
        "RS256": ["-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
    }
    made = itertools.count(1)

    def __init__(self, alg, bits=None):
        self.alg, self.kid = alg, f"k{next(Key.made)}"
        self.path = os.path.join(tmp.name, self.kid)
        how = Key.HOW["RS256" if alg == "PS256" else alg]
        openssl("genpkey", *(how if bits is None else [*how[:-1], f"rsa_keygen_bits:{bits}"]), "-out", self.path)
        der = openssl("pkey", "-in", self.path, "-pubout", "-outform", "DER")
        if alg.startswith("ES"):
            size = 32 if alg == "ES256" else 48
            self.jwk = {"kty": "EC", "crv": "P-256" if alg == "ES256" else "P-384", "x": b64(der[-2 * size : -size]), "y": b64(der[-size:])}
        elif alg == "EdDSA":
            self.jwk = {"kty": "OKP", "crv": "Ed25519", "x": b64(der[-32:])}
        else:
            n = re.search(rb"Modulus=([0-9A-F]+)", openssl("rsa", "-in", self.path, "-noout", "-modulus")).group(1)
            self.jwk = {"kty": "RSA", "n": b64(bytes.fromhex(n.decode())), "e": "AQAB"}
        self.jwk.update(kid=self.kid, use="sig", alg=alg)

    def sign(self, text, alg=None):
        alg = alg or self.alg
        if alg == "EdDSA":
            path = f"{self.path}-text"
            open(path, "wb").write(text)
            return openssl("pkeyutl", "-sign", "-inkey", self.path, "-rawin", "-in", path)
        pss = ["-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32"] if alg == "PS256" else []
        sig = openssl("dgst", "-sha384" if alg == "ES384" else "-sha256", "-sign", self.path, *pss, data=text)
        if not alg.startswith("ES"):
            return sig
        size, at, out = (32 if alg == "ES256" else 48), 2, b""
        for _ in range(2):
            n = sig[at + 2 : at + 2 + sig[at + 1]]
            out += n.lstrip(b"\0").rjust(size, b"\0")
            at += 2 + sig[at + 1]
        return out


class Issuer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *keys, **change):
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server_port}"
        self.jwks, self.asked, self.down, self.free = [k.jwk for k in keys], [], False, threading.Event()
        self.free.set()
        self.about = {"issuer": self.base, "jwks_uri": self.base + "/keys", **change}
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def token(self, key, head=None, sig=None, **claims):
        now = int(time.time())
        body = {"iss": self.base, "aud": HERE, "sub": "alice", "exp": now + 300, "iat": now, "scope": "gate notes:read", **claims}
        text = b64(json.dumps({k: v for k, v in {"typ": "at+jwt", "alg": key.alg, "kid": key.kid, **(head or {})}.items() if v is not None}).encode()) + "." + b64(json.dumps({k: v for k, v in body.items() if v is not None}).encode())
        return text + "." + b64(sig if sig is not None else key.sign(text.encode(), (head or {}).get("alg") if (head or {}).get("alg") in ("RS256", "PS256") else None))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        s = self.server
        s.asked.append(self.path)
        s.free.wait(60)
        v = {"/.well-known/oauth-authorization-server": s.about, "/keys": {"keys": s.jwks}}.get(self.path)
        data = json.dumps(v).encode()
        self.send_response(503 if s.down else 200 if v else 404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def ask(port, token, tool="whoami", scheme="Bearer"):
    return post(port, body_of(1, "tools/call", name=tool, arguments={}), authorization=f"{scheme} {token}" if token is not None else None)


def head_of(reply, name):
    for line in reply.split(b"\r\n\r\n")[0].decode().split("\r\n")[1:]:
        k, _, v = line.partition(":")
        if k.lower() == name:
            return v.strip()


def test_tokens():
    keys = [Key(a) for a in ("ES256", "ES384", "EdDSA", "RS256", "PS256")]
    es, _, ed, rs, _ = keys
    weak, stranger = Key("RS256", 1024), Key("ES256")
    issuer = Issuer(*keys, weak)
    server = Server(GATE, extra=["--tokens", issuer.base])
    port, now = server.port, int(time.time())
    try:
        for k in keys:
            got = ask(port, issuer.token(k))
            check(f"a token signed with {k.alg} is good", status_of(got) == 200 and "alice" in got.decode(), got[-300:])
        for what, token in {
            "a list of audiences": issuer.token(es, aud=["other", HERE]),
            "another name for this server": issuer.token(es, aud="gate"),
            "no key id": issuer.token(es, head={"kid": None}),
            "the older type": issuer.token(es, head={"typ": "JWT"}),
            "no type": issuer.token(es, head={"typ": None}),
            "scopes in a list": issuer.token(es, scope=None, scp=["gate"]),
            "a clock that is a little ahead": issuer.token(es, nbf=now + 3, exp=now + 60),
        }.items():
            got = ask(port, token)
            check(f"{what} is fine", status_of(got) == 200, got[:300])
        check("the scheme may be written in small letters", status_of(ask(port, issuer.token(es), scheme="bearer")) == 200)

        good = issuer.token(es)
        text, _, sig = good.rpartition(".")
        head, _, body = text.partition(".")
        public = open(rs.path, "rb").read()
        import hashlib
        import hmac

        hs_text = b64(json.dumps({"alg": "HS256", "kid": rs.kid}).encode()) + "." + body
        bad = {
            "no token": None,
            "an empty one": "",
            "nonsense": "abc",
            "a token of a stranger's key": issuer.token(stranger, head={"kid": es.kid}),
            "a token of an unknown key": issuer.token(stranger),
            "a changed body": head + "." + b64(json.dumps({"iss": issuer.base, "aud": HERE, "sub": "bob", "exp": now + 300, "scope": "gate"}).encode()) + "." + sig,
            "no signature": text + ".",
            "alg none": b64(b'{"alg":"none"}') + "." + body + ".",
            "a public key used as a secret": hs_text + "." + b64(hmac.new(public, hs_text.encode(), hashlib.sha256).digest()),
            "a signature of zeros": issuer.token(es, sig=b"\0" * 64),
            "an ECDSA signature in the form of X.509": issuer.token(es, sig=openssl("dgst", "-sha256", "-sign", es.path, data=text.encode())),
            "RS256 with a key for PS256": issuer.token(keys[4], head={"alg": "RS256"}),
            "PS256 with a key for RS256": issuer.token(rs, head={"alg": "PS256"}),
            "a key that is too short": issuer.token(weak),
            "a token for another service": issuer.token(es, aud="https://other.example/mcp"),
            "a token for this server's whole site": issuer.token(es, aud="https://gate.example"),
            "a token for nobody": issuer.token(es, aud=None),
            "a token of another issuer": issuer.token(es, iss="https://auth.example"),
            "one with a slash more": issuer.token(es, iss=issuer.base + "/"),
            "an expired one": issuer.token(es, exp=now - 60),
            "one without an end": issuer.token(es, exp=None),
            "one that is not valid yet": issuer.token(es, nbf=now + 60),
            "one without a subject": issuer.token(es, sub=None),
            "one with an empty subject": issuer.token(es, sub=""),
            "an ID token by its type": issuer.token(es, head={"typ": "id_token+jwt"}),
            "a proof instead of a token": issuer.token(es, head={"typ": "dpop+jwt"}),
            "a token that is bound to a key": issuer.token(es, cnf={"jkt": "x"}),
            "a critical header": issuer.token(es, head={"crit": ["x"], "x": 1}),
        }
        for what, token in bad.items():
            got = ask(port, token)
            check(f"refused: {what}", status_of(got) == 401 and "resource_metadata=" in (head_of(got, "www-authenticate") or ""), got[:300])
        check("refused: another scheme", status_of(ask(port, good, scheme="Basic")) == 401)
        # Cutting a text inside a character ends a Blood program, so no header may lead to that.
        rng = random.Random(1)
        odd = ["Beareré x", "Beareé x", "éBearer x", "Bearer é", "Bearer", "Bearer ", "\U0001f600" * 3] + ["".join(rng.choice("Bearer .é€\U0001f600\t=") for _ in range(rng.randrange(1, 14))) for _ in range(200)]
        codes = set()
        for h in odd:
            codes.add(status_of(raw(port, f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nAuthorization: {h}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())))
            if not server.alive():
                break
        check("207 odd headers are refused, and the server lives", codes <= {400, 401} and server.alive(), (h, codes))
        got = ask(port, issuer.token(es, scope="notes:read"))
        check("a token without the scope that everybody needs gets a 403", status_of(got) == 403 and 'error="insufficient_scope"' in head_of(got, "www-authenticate") and 'scope="gate"' in head_of(got, "www-authenticate"), got[:300])
        got = ask(port, good, tool="write")
        check("a tool can want more", status_of(got) == 403 and 'scope="notes:read notes:write"' in head_of(got, "www-authenticate"), got[:400])
        check("and get it", status_of(ask(port, issuer.token(es, scope="gate notes:read notes:write"), tool="write")) == 200)
        got = raw(port, f"GET /.well-known/oauth-protected-resource/mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode())
        doc = json_of(got)
        check("clients learn where to sign in", doc["resource"] == HERE and doc["authorization_servers"] == [issuer.base] and "notes:write" in doc["scopes_supported"], got)
        check("unknown keys do not make it fetch again and again", issuer.asked.count("/keys") <= 2, issuer.asked)

        # Five seconds of leeway, and however long it takes to ask.
        for life in (0, 5, 20):
            short = issuer.token(es, exp=int(time.time()) + life)
            first = status_of(ask(port, short))
            if first == 200:
                break
        end = time.time() + 60
        while (then := status_of(ask(port, short))) == 200 and time.time() < end:
            time.sleep(0.2)
        check("a token that was good once still ends", first == 200 and then == 401, (first, then))
        check("the server is still running", server.alive())
    finally:
        server.stop()


def test_keys():
    key = Key("ES256")
    issuer = Issuer(key)
    server = Server(GATE, extra=["--tokens", issuer.base])
    try:
        token = issuer.token(key)
        got = []
        threads = [threading.Thread(target=lambda: got.append(status_of(ask(server.port, token)))) for _ in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        check("20 first callers make it fetch the keys once", got == [200] * 20 and issuer.asked.count("/keys") == 1, (got, issuer.asked))
        issuer.down = True
        check("it needs no authorization server afterwards", status_of(ask(server.port, issuer.token(key, sub="bob"))) == 200)
    finally:
        server.stop()


def test_made_up_keys():
    key = Key("ES256")
    # Everybody can make up a token with the name of a key that is not known yet, and that must not cost a thread.
    issuer = Issuer(key)
    server = Server(GATE, extra=["--tokens", issuer.base])
    try:
        good = issuer.token(key)
        first = status_of(ask(server.port, good))
        time.sleep(31)
        # From here on the keys do not come before the test says so.
        issuer.free.clear()
        made_up = issuer.token(key, head={"kid": "made up"})
        done = []

        def call(token):
            done.append(status_of(ask(server.port, token, scheme="Bearer")))

        threads = [threading.Thread(target=call, args=(made_up,)) for _ in range(30)]
        [t.start() for t in threads]
        end = time.time() + 60
        while len(done) < 29 and time.time() < end:
            time.sleep(0.01)
        ok = status_of(ask(server.port, issuer.token(key, sub="carol")))
        early = len(done)
        issuer.free.set()
        [t.join() for t in threads]
        check("made-up tokens hold up one thread at most", first == 200 and early >= 29 and ok == 200, (first, early, ok))
    finally:
        issuer.free.set()
        server.stop()


def test_no_keys():
    key = Key("ES256")
    # Callers do not cost a thread each when there are no keys at all, after the first try.
    issuer = Issuer(key, jwks_uri=None)
    server = Server(GATE, extra=["--tokens", issuer.base])
    try:
        first = status_of(ask(server.port, issuer.token(key)))
        check("without keys, callers are told at once", first == 503 and all(status_of(ask(server.port, issuer.token(key, sub=str(i)))) == 503 for i in range(5)) and len(issuer.asked) <= 3, (first, issuer.asked))
    finally:
        server.stop()
    for what, change in {"metadata about another server": {"issuer": "https://auth.example"}, "keys that anybody could change on the way": {"jwks_uri": "http://auth.example/keys"}, "no keys": {"jwks_uri": None}}.items():
        issuer = Issuer(key, **change)
        server = Server(GATE, extra=["--tokens", issuer.base])
        try:
            got = ask(server.port, issuer.token(key))
            check(f"{what}: nobody gets in", status_of(got) == 503 and "/keys" not in issuer.asked, (got[:200], issuer.asked))
        finally:
            server.stop()


def test_rate():
    server = Server(GATE, extra=["--rate", "3"])
    port = server.port
    try:
        got = [ask(port, "alice") for _ in range(5)]
        check("a caller may call so often, and no more", [status_of(g) for g in got][:3] == [200] * 3 and status_of(got[4]) == 429, [status_of(g) for g in got])
        error = json_of(got[4])["error"]
        check("and is told when to try again", head_of(got[4], "retry-after") == "1" and 0 < error["data"]["retryAfterMs"] <= 1000 and json_of(got[4])["id"] == 1, got[4])
        check("others are not held up", status_of(ask(port, "bob")) == 200)
        check("lists are free", all(status_of(post(port, body_of(i, "tools/list"), authorization="Bearer alice")) == 200 for i in range(10)))
        time.sleep(1.1)
        check("and it passes", status_of(ask(port, "alice")) == 200)
    finally:
        server.stop()

    server = Server(GATE, extra=["--rate", "0"])
    try:
        check("a limit of zero is not the same as none", status_of(ask(server.port, "alice")) == 429)
    finally:
        server.stop()


failures += together(test_made_up_keys, test_tokens, test_keys, test_no_keys, test_rate)
sys.exit(f"{len(failures)} failed" if failures else 0)
