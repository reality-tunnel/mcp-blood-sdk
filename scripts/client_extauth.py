#!/usr/bin/env python3
"""Checks signing in without a browser, and tokens bound to a key, where things go wrong.

One small server plays the MCP server, its authorization server, the company's identity provider and
the platform that hands out assertions. Every signature is checked with `openssl`.

usage: client_extauth.py path/to/conformance-client
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from together import together

CLIENT = sys.argv[1]
JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
ID_JAG = "urn:ietf:params:oauth:token-type:id-jag"
failures = []
tmp = tempfile.TemporaryDirectory()


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True)


def new_key(name, *how):
    path = os.path.join(tmp.name, name)
    openssl("genpkey", *how, "-out", path)
    openssl("pkey", "-in", path, "-pubout", "-out", path + ".pub")
    return open(path).read(), path + ".pub"


def der_signature(raw):
    half = len(raw) // 2
    out = b""
    for n in (raw[:half], raw[half:]):
        n = n.lstrip(b"\0") or b"\0"
        n = b"\0" + n if n[0] & 0x80 else n
        out += bytes([2, len(n)]) + n
    return bytes([0x30, len(out)]) + out


def signed(jwt, pub):
    """Whether the signature of `jwt` is by the key in the file `pub`."""
    text, _, sig = jwt.rpartition(".")
    alg, sig = json.loads(unb64(text.split(".")[0]))["alg"], unb64(sig)
    if alg.startswith("ES") and len(sig) != {"ES256": 64, "ES384": 96}[alg]:
        return False
    fd, sig_file = tempfile.mkstemp(dir=tmp.name)
    os.write(fd, der_signature(sig) if alg.startswith("ES") else sig)
    os.close(fd)
    if alg == "EdDSA":
        fd, text_file = tempfile.mkstemp(dir=tmp.name)
        os.write(fd, text.encode())
        os.close(fd)
        return openssl("pkeyutl", "-verify", "-pubin", "-inkey", pub, "-rawin", "-in", text_file, "-sigfile", sig_file).returncode == 0
    pss = ["-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32"] if alg == "PS256" else []
    return openssl("dgst", "-sha384" if alg == "ES384" else "-sha256", "-verify", pub, *pss, "-signature", sig_file, data=text.encode()).returncode == 0


def read_jwt(jwt):
    head, body, _ = jwt.split(".")
    return json.loads(unb64(head)), json.loads(unb64(body))


def fake_jwt(**claims):
    return b64(b'{"alg":"ES256"}') + "." + b64(json.dumps(claims).encode()) + "." + b64(b"SECRET-SIGNATURE")


class World(BaseHTTPRequestHandler):
    """What happens is decided by the settings on the server object, and noted there."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=None, **headers):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        S = self.server
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/.well-known/oauth-protected-resource/mcp":
            return self.answer(200, {"resource": S.base + "/mcp", "authorization_servers": [S.base], "scopes_supported": ["use"], **S.resource})
        if url.path == "/.well-known/oauth-authorization-server":
            # Neither PKCE nor an authorization endpoint, unless a test says so.
            return self.answer(200, {"issuer": S.base, "token_endpoint": S.base + "/token?of=x", "dpop_signing_alg_values_supported": ["ES256"], **S.authority})
        if url.path == "/idp/.well-known/openid-configuration":
            return self.answer(200, {"issuer": S.base + "/idp", "token_endpoint": S.base + "/idp/token"})
        if url.path == "/authorize":
            with S.lock:
                S.visits.append(q)
            return self.answer(302, None, Location=q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "c", "state": q["state"]}))
        if url.path == "/assertions":
            with S.lock:
                S.asked.append(q)
                n = len(S.asked)
            return self.answer(200, fake_jwt(aud=S.assertion_for or q["audience"], jti=str(n), exp=int(time.time()) - 60))
        self.answer(404)

    def proof(self, url, token=""):
        """Checks the proof of this request, and returns the hash of its key and the nonce in it."""
        S = self.server
        all = self.headers.get_all("DPoP") or []
        if len(all) != 1:
            return S.wrong(f"{len(all)} proofs")
        head, claims = read_jwt(all[0])
        jwk = head["jwk"]
        jkt = b64(hashlib.sha256(json.dumps({k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":")).encode()).digest())
        pub = os.path.join(tmp.name, "jwk-" + jkt)
        with S.lock:
            if not os.path.exists(pub):
                spki = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004") + unb64(jwk["x"]) + unb64(jwk["y"])
                open(pub, "w").write("-----BEGIN PUBLIC KEY-----\n" + base64.encodebytes(spki).decode() + "-----END PUBLIC KEY-----\n")
            if claims["jti"] in S.jtis:
                S.wrong("a proof came twice")
            S.jtis.add(claims["jti"])
        for ok, why in [
            (head["typ"] == "dpop+jwt" and head["alg"] == "ES256", "header"),
            (set(jwk) == {"crv", "kty", "x", "y"}, "jwk"),
            (signed(all[0], pub), "signature"),
            (claims["htm"] == "POST" and claims["htu"] == url, "htu " + claims["htu"]),
            (abs(claims["iat"] - time.time()) < 5, "iat"),
            (claims.get("ath") == (b64(hashlib.sha256(token.encode()).digest()) if token else None), "ath"),
        ]:
            if not ok:
                S.wrong("bad proof: " + why)
        return jkt, claims.get("nonce")

    def nonce_missing(self, side, nonce):
        """Whether `side` wants another nonce, and the headers with the next one. Each is good for one request."""
        S = self.server
        if side not in S.nonces:
            return False, {}
        with S.lock:
            good = nonce in S.good_nonces and side not in S.never
            S.good_nonces.discard(nonce)
            S.count += 1
            fresh = f"n{S.count}"
            S.good_nonces.add(fresh)
        return not good, {"DPoP_Nonce": fresh}

    def do_POST(self):
        S = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        path = urllib.parse.urlparse(self.path).path
        if path in ("/token", "/idp/token"):
            form = dict(urllib.parse.parse_qsl(body.decode()))
            with S.lock:
                S.forms.append((path, form, self.headers.get("Authorization", "")))
            if path == "/idp/token":
                return self.answer(200, {"access_token": fake_jwt(aud=S.permit_for or form["audience"]), "token_type": "N_A", **S.exchanged})
            jkt, headers = "", {}
            if S.dpop:
                jkt, nonce = self.proof(S.base + "/token") or ("", "")
                missing, headers = self.nonce_missing("token", nonce)
                if missing:
                    return self.answer(400, {"error": "use_dpop_nonce"}, **headers)
            if S.refuse:
                return self.answer(400, {k: v.replace("ECHO", json.dumps(form)) for k, v in S.refuse.items()})
            with S.lock:
                S.issued += 1
                token = f"SECRET-TOKEN-{S.issued}"
                S.tokens[token] = [jkt, S.lasts]
            return self.answer(200, {"access_token": token, "refresh_token": "SECRET-REFRESH", "token_type": "DPoP" if S.dpop else "Bearer", **S.issue}, **headers)
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        metadata = f'resource_metadata="{S.base}/.well-known/oauth-protected-resource/mcp"'
        want = "DPoP" if S.dpop else "Bearer"
        headers = {}
        if token:
            with S.lock:
                S.shown.append(scheme)
            if scheme != want:
                S.wrong("scheme " + scheme)
            if S.dpop:
                jkt, nonce = self.proof(S.base + "/mcp", token) or ("", "")
                missing, headers = self.nonce_missing("mcp", nonce)
                if missing:
                    return self.answer(401, {}, WWW_Authenticate=f'DPoP error="use_dpop_nonce", {metadata}', **headers)
                if S.tokens.get(token, [jkt])[0] != jkt:
                    S.wrong("a token with another key")
        elif "DPoP" in self.headers:
            S.wrong("a proof without a token")
        with S.lock:
            left = S.tokens.get(token, ["", 0])
            good, left[1] = left[1] > 0, left[1] - 1
        if S.deny:
            return self.answer(401, {}, WWW_Authenticate=S.deny)
        if not good:
            return self.answer(401, {}, WWW_Authenticate=f"{want} {metadata}", **headers)
        self.answer(200, {"jsonrpc": "2.0", "id": json.loads(body)["id"], "result": {"resultType": "complete", "content": []}}, **headers)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, **settings):
        super().__init__(("127.0.0.1", 0), World)
        self.base = f"http://127.0.0.1:{self.server_port}"
        self.lock = threading.RLock()
        self.forms, self.asked, self.visits, self.shown, self.problems = [], [], [], [], []
        self.tokens, self.jtis, self.good_nonces, self.count, self.issued = {}, set(), set(), 0, 0
        self.resource, self.authority, self.exchanged, self.issue, self.refuse, self.never, self.deny = {}, {}, {"issued_token_type": ID_JAG}, {}, {}, "", ""
        self.dpop, self.nonces, self.lasts, self.assertion_for, self.permit_for = False, "", 1_000, "", ""
        self.__dict__.update(settings)
        if settings.get("users"):
            self.authority = {"authorization_endpoint": self.base + "/authorize", "code_challenge_methods_supported": ["S256"], "client_id_metadata_document_supported": True}

    def wrong(self, what):
        self.problems.append(what)

    def handle_error(self, *_):
        """The client leaves by dropping its connections."""


def run(scenario, grant, query="", context=None, expect=None, **settings):
    server = Server(**settings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = server.base
    given = {
        "grant": grant, "issuer": base, "client_id": "me", "assertions": base + "/assertions", "idp_issuer": base + "/idp", "idp_client_id": "idp-me",
        **({"dpop": True} if server.dpop else {}), **(context or {}),
    }
    env = {**os.environ, "MCP_CONFORMANCE_SCENARIO": scenario, "MCP_CONFORMANCE_CONTEXT": json.dumps(given)}
    r = subprocess.run([CLIENT, base + "/mcp" + query], env=env, capture_output=True, text=True, timeout=90)
    server.shutdown()
    server.server_close()
    server.out = r.stdout.splitlines()
    server.err = r.stderr
    # Whatever happens, no secret may be shown.
    if "SECRET" in r.stdout + r.stderr or "PRIVATE" in r.stdout + r.stderr:
        server.wrong("a secret was printed")
    server.problems = [p for p in server.problems if p != expect]
    check(f"  nothing improper ({scenario}, {grant})", not server.problems, server.problems[:5])
    return server


def failed(s, why, calls=2):
    return len(s.out) == calls and all(l.startswith("failed: ") and why in l for l in s.out)


OK = ["called", "called"]
SECRET = {"client_secret": "SECRET-1"}


def test_keys():
    for alg, how in {
        "ES256": ["-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"],
        "ES384": ["-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384"],
        "EdDSA": ["-algorithm", "ED25519"],
        "PS256": ["-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
    }.items():
        pem, pub = new_key(alg, *how)
        # Each token lasts for one call, so there are two assertions.
        s = run("auth/twice", "client", context={"private_key_pem": pem, "key_id": "k1"}, lasts=1, authority={"token_endpoint_auth_methods_supported": ["private_key_jwt"], "token_endpoint_auth_signing_alg_values_supported": [alg]})
        jwts = [f["client_assertion"] for _, f, _ in s.forms]
        head, claims = read_jwt(jwts[0]) if jwts else ({}, {})
        check(f"{alg}: signs in with a key", s.out == OK and len(jwts) == 2 and all(signed(j, pub) for j in jwts), (s.out, len(jwts)))
        check(f"{alg}: says who and for whom", head.get("alg") == alg and head.get("kid") == "k1" and claims["iss"] == claims["sub"] == "me" and claims["aud"] == s.base and 0 < claims["exp"] - time.time() < 300, (head, claims))
        check(f"{alg}: each assertion is new", len({read_jwt(j)[1]["jti"] for j in jwts}) == 2)
        check(f"{alg}: the form is right", s.forms and s.forms[0][1]["grant_type"] == "client_credentials" and s.forms[0][1]["resource"] == s.base + "/mcp" and "client_id" not in s.forms[0][1], s.forms[:1])
    s = run("auth/twice", "client", context={"private_key_pem": pem}, authority={"token_endpoint_auth_signing_alg_values_supported": ["RS256"]})
    check("a signature nobody takes is not sent", failed(s, "PS256") and not s.forms, s.out)
    for bad in ["-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n", "SECRET", pem[: len(pem) // 2]]:
        s = run("auth/twice", "client", context={"private_key_pem": bad})
        check("a broken key is refused without showing it", failed(s, "not a private key") and not s.forms, s.out)


def test_client():
    s = run("auth/twice", "client", context=SECRET)
    check("a secret goes in the header, once", s.out == OK and [a for _, _, a in s.forms] == ["Basic " + base64.b64encode(b"me:SECRET-1").decode()], (s.out, s.forms))
    s = run("auth/twice", "client", context={"asserts": True})
    check("the program can sign for the client", s.out == OK and [a["kind"] for a in s.asked] == ["client"] and "client_assertion" in s.forms[0][1], (s.out, s.asked))
    s = run("auth/twice", "client")
    check("credentials must prove something", failed(s, "client credentials need") and not s.forms, s.out)
    s = run("auth/twice", "client", context={**SECRET, "issuer": "https://auth.example"})
    check("a secret is not sent to another authorization server", failed(s, "the credentials given are for") and not s.forms, s.out)
    s = run("auth/twice", "client", context=SECRET, authority={"grant_types_supported": ["authorization_code"]})
    check("a grant that is not offered is not tried", failed(s, "does not offer the grant") and not s.forms, s.out)
    s = run("auth/twice", "client", context=SECRET, refuse={"error": "invalid_client", "error_description": "ECHO"})
    check("a refused client is told so, and once for each call", failed(s, "invalid_client") and len(s.forms) == 2, (s.out, len(s.forms)))
    s = run("auth/twice", "client", context={"asserts": True}, refuse={"error": "ECHO"})
    check("an error that repeats a secret is not shown", failed(s, "HTTP status 400"), s.out)
    s = run("auth/twice", "client", context=SECRET, deny="Bearer")
    check("a token the server never takes ends in a failure", failed(s, "keeps refusing") and len(s.forms) == 4, (s.out, len(s.forms)))
    s = run("auth/crowd", "client", context=SECRET, lasts=25)
    check("8 threads share each token", "failed 0" in s.out and 8 <= len(s.forms) <= 20, (s.out, len(s.forms), s.err[:300]))
    s = run("auth/crowd", "client", context=SECRET, refuse={"error": "invalid_client"})
    check("8 refused threads do not hammer the server", "failed 200" in s.out and len(s.forms) < 100, (s.out, len(s.forms)))


def test_workload():
    s = run("auth/twice", "workload", context={"client_id": ""}, lasts=1)
    ids = [read_jwt(f["assertion"])[1]["jti"] for _, f, _ in s.forms]
    form = s.forms[0][1] if s.forms else {}
    check("each token gets a new assertion", s.out == OK and ids == ["1", "2"], (s.out, ids))
    check("the request is as the extension says", form.get("grant_type") == JWT_BEARER and form.get("resource") == s.base + "/mcp" and "client_id" not in form, form)
    check("the program learns who will read it", s.asked[0]["audience"] == s.base and s.asked[0]["resource"] == s.base + "/mcp", s.asked)
    s = run("auth/twice", "workload", refuse={"error": "invalid_grant", "error_description": "expired: ECHO"})
    check("an expired assertion is not sent again", failed(s, "invalid_grant") and len(s.forms) == 2 and len(s.asked) == 2 and {f["grant_type"] for _, f, _ in s.forms} == {JWT_BEARER}, (s.out, len(s.forms)))
    s = run("auth/twice", "workload", context={"issuer": ""}, assertion_for="https://auth.example")
    check("an assertion for somebody else is not sent", failed(s, "not a JWT for") and not s.forms, s.out)
    s = run("auth/twice", "workload", context={"assertions": None})
    check("no assertion is a clear failure", failed(s, "no assertion") and not s.forms, s.out)


def test_enterprise():
    s = run("auth/twice", "enterprise", context=SECRET)
    first, second = [f for _, f, _ in s.forms][:2] if len(s.forms) > 1 else ({}, {})
    check("the ID token becomes a permit, and that a token", s.out == OK and [p for p, _, _ in s.forms] == ["/idp/token", "/token"], (s.out, s.forms))
    check("the exchange names both servers", first.get("audience") == s.base and first.get("resource") == s.base + "/mcp" and first.get("requested_token_type") == ID_JAG and first.get("client_id") == "idp-me", first)
    check("the user's ID token stays with the provider", first.get("subject_token") and first["subject_token"] not in str(s.forms[1:]) and "SECRET-1" not in str(s.forms[:1]) and second.get("grant_type") == JWT_BEARER)
    s = run("auth/twice", "enterprise", context=SECRET, exchanged={"issued_token_type": "urn:ietf:params:oauth:token-type:access_token"})
    check("another kind of token is not passed on", failed(s, "another kind of token") and len(s.forms) == 2, s.out)
    s = run("auth/twice", "enterprise", context=SECRET, permit_for="https://auth.example")
    check("a permit for another server is not passed on", failed(s, "for another authorization server") and len(s.forms) == 2, s.out)


def test_dpop():
    s = run("auth/twice", "client", query="?a=b", context=SECRET, dpop=True)
    check("a bound token works, with its key", s.out == OK and s.shown == ["DPoP"] * 2 and len(s.jtis) == 3, (s.out, s.shown))
    s = run("auth/twice", "client", context=SECRET, dpop=True, issue={"token_type": "Bearer"})
    check("a bearer token is refused when asked for a bound one", failed(s, "anybody could use") and not s.shown, (s.out, s.shown))
    s = run("auth/twice", "client", context=SECRET, dpop=True, issue={"token_type": "mac"})
    check("so is an unknown type", failed(s, "unknown type") and not s.shown, (s.out, s.shown))
    s = run("auth/twice", "client", context=SECRET, issue={"token_type": "DPoP"})
    check("and a bound one that was not asked for", failed(s, "unknown type") and not s.shown, (s.out, s.shown))
    s = run("auth/twice", "client", context=SECRET, dpop=True, authority={"dpop_signing_alg_values_supported": []})
    check("no secret is sent if binding is not offered", failed(s, "does not offer tokens bound") and not s.forms, s.out)
    s = run("auth/twice", "client", context=SECRET, resource={"dpop_bound_access_tokens_required": True})
    check("a server that insists on it is explained", failed(s, "Config.dpop must be on") and not s.forms, s.out)
    s = run("auth/twice", "token", dpop=True)
    check("a ready-made token cannot be bound", failed(s, "Config.dpop needs") and not s.shown, s.out)
    s = run("auth/twice", "client", context=SECRET, dpop=True, deny='DPoP error="invalid_dpop_proof"')
    check("a refused proof does not cause signing in", failed(s, "clock") and not s.forms, (s.out, len(s.forms)))


def test_nonces():
    s = run("auth/twice", "client", context=SECRET, dpop=True, nonces="token mcp", lasts=1)
    # Both sides share an origin here, so only the very first request lacks a nonce.
    check("nonces are remembered, and learned from every answer", s.out == OK and len(s.forms) == 3 and len(s.shown) == 3, (s.out, len(s.forms), len(s.shown)))
    # These tokens end after so many calls, and not after a time. With fewer, a slow machine may let the other threads
    # use up a token before the one that got it has its turn, again and again.
    s = run("auth/crowd", "client", context=SECRET, dpop=True, nonces="token mcp", lasts=60)
    check("8 threads get through with nonces that work once", "failed 0" in s.out, (s.out, s.err[:300]))
    check("asking for a nonce does not cause signing in", 4 <= s.issued <= 12, s.issued)
    s = run("auth/twice", "client", context=SECRET, dpop=True, nonces="mcp", never="mcp")
    check("one more try at the server, not more", failed(s, "another nonce") and len(s.shown) == 4 and s.issued == 1, (s.out, len(s.shown), s.issued))
    s = run("auth/twice", "client", context=SECRET, dpop=True, nonces="token", never="token")
    check("nor at the authorization server", failed(s, "another nonce") and len(s.forms) == 4, (s.out, len(s.forms)))


def test_user():
    s = run("auth/twice", "user", context={"client_id": None})
    check("a flow with a code still needs PKCE", failed(s, "PKCE") and not s.visits, s.out)
    s = run("auth/twice", "user", context={"client_id": None}, users=True, dpop=True, lasts=1)
    keys = {jkt for jkt, _ in s.tokens.values()}
    check("refreshing keeps the key", s.out == OK and [f["grant_type"] for _, f, _ in s.forms] == ["authorization_code", "refresh_token"] and len(keys) == 1 and len(s.visits) == 1, (s.out, s.forms, keys))
    for dpop in (False, True):
        s = run("auth/vault", "user", context={"client_id": None}, expect="0 proofs", users=True, dpop=dpop, nonces="token mcp" if dpop else "")
        bound = str(dpop).lower()
        runs = " ".join(s.out).split("run ")[1:]
        check(f"dpop={dpop}: the user signs in once for two runs", len(runs) == 3 and runs[1].split() == [f"dpop={bound}", "called", "called"], s.out)
        check(f"dpop={dpop}: the vault holds a key only then", f"kept mcp grant {s.base}/mcp {bound}" in s.out, s.out)
        # The third run wants what this server does not give, so it must get nowhere, and show nothing on the way.
        check(f"dpop={dpop}: a kept token of the other kind is not used", len(s.visits) == 3 and "called" not in runs[2] and set(s.shown) == {"DPoP" if dpop else "Bearer"}, (len(s.visits), runs, s.shown))
        check(f"dpop={dpop}: the code is bound too", ("dpop_jkt" in s.visits[0]) == dpop and "code_challenge" in s.visits[0], s.visits[0])


failures += together(test_keys, test_client, test_workload, test_enterprise, test_dpop, test_nonces, test_user)
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
