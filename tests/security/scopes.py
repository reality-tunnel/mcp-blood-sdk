#!/usr/bin/env python3
"""A tool that needs more than the caller's token allows says so in the way that OAuth clients understand.

usage: scopes.py path/to/gate
"""

import sys

from probe import Server, body_of, json_of, post, status_of

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def challenge(reply):
    for line in reply.split(b"\r\n\r\n")[0].decode().split("\r\n"):
        if line.lower().startswith("www-authenticate:"):
            return line.split(":", 1)[1].strip()
    return None


def main():
    server = Server(sys.argv[1])
    want = 'Bearer error="insufficient_scope", scope="notes:read notes:write", resource_metadata="https://gate.example/.well-known/oauth-protected-resource/mcp"'
    try:

        def write(token):
            return post(server.port, body_of(1, "tools/call", name="write", arguments={}), authorization=f"Bearer {token}")

        for token in ("alice", "alice+notes:read", "alice+notes:writer+notes:read", "alice+NOTES:READ+notes:write"):
            got = write(token)
            check(f"{token} is told which scopes it takes", status_of(got) == 403 and challenge(got) == want, got[:400])
            check("  and the body is still a JSON-RPC error", json_of(got)["error"]["code"] == -32024 and json_of(got)["id"] == 1, got[-300:])
        got = write("alice+notes:write+notes:read+more")
        check("a token with both is enough", status_of(got) == 200 and "written" in str(json_of(got)) and challenge(got) is None, got[:300])
        got = post(server.port, body_of(1, "tools/call", name="whoami", arguments={}), authorization="Bearer alice+x")
        check("scopes are not part of the name", '"alice"' in got.decode(), got[-200:])
        check("the server is still running", server.alive())
    finally:
        server.stop()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
