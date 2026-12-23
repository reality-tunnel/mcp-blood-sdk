#!/usr/bin/env python3
"""Does anything a stranger can send end the server? Chunk sizes, broken requests, noise.

usage: framing.py path/to/gate [SEED]

Nothing here needs credentials: all of it is read before they are looked at.
"""

import json
import random
import socket
import sys

from probe import Server, body_of, post, raw, status_of

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        failures.append(name)


def main():
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    rng = random.Random(seed)
    server = Server(sys.argv[1])
    port = server.port
    good = json.dumps(body_of(1, "tools/list")).encode()
    head = (
        f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nAuthorization: Bearer alice\r\n"
        "MCP-Protocol-Version: 2026-07-28\r\nMcp-Method: tools/list\r\nConnection: close\r\n"
    ).encode()
    chunked = head + b"Transfer-Encoding: chunked\r\n\r\n"

    def well():
        return server.alive() and status_of(post(port, body_of(1, "tools/list"), authorization="Bearer alice")) == 200

    try:
        whole = chunked + b"%x\r\n" % len(good) + good + b"\r\n0\r\n\r\n"
        check("a chunked request works", status_of(raw(port, whole)) == 200)
        cases = {
            "a chunk size of 2^64-1": b"FFFFFFFFFFFFFFFF\r\nx",
            "a chunk size of 2^64": b"10000000000000000\r\nx",
            "a chunk size of 2^63": b"8000000000000000\r\nx",
            "a chunk size that grows past any number": b"F" * 5000 + b"\r\nx",
            "a negative chunk size": b"-1\r\nx\r\n0\r\n\r\n",
            "a chunk size with a sign": b"+5\r\nhello\r\n0\r\n\r\n",
            "a chunk size in 0x form": b"0x5\r\nhello\r\n0\r\n\r\n",
            "an endless chunk extension": b"5;" + b"a" * 200_000,
            "many empty extensions": b"1;a\r\nx\r\n" * 50_000,
            "one byte to a chunk, for a megabyte": b"1\r\n \r\n" * 1_000_000,
            "endless trailers": b"0\r\n" + b"X-T: 1\r\n" * 100_000,
            "a chunk without its line end": b"5\r\nhelloXX0\r\n\r\n",
        }
        for name, tail in cases.items():
            got = raw(port, chunked + tail, wait=3)
            check(f"{name} is refused, and the server lives", status_of(got) in (0, 400, 413, 431) and well(), got[:50])

        noise = 0
        for _ in range(300):
            kind = rng.randrange(4)
            if kind == 0:
                data = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 400)))
            elif kind == 1:
                cut = bytearray(whole)
                for _ in range(rng.randrange(1, 6)):
                    cut[rng.randrange(len(cut))] = rng.randrange(256)
                data = bytes(cut)
            elif kind == 2:
                data = whole[: rng.randrange(1, len(whole))]
            else:
                at = rng.randrange(len(whole))
                data = whole[:at] + bytes(rng.randrange(256) for _ in range(rng.randrange(1, 30))) + whole[at:]
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
                    s.sendall(data)
                    s.settimeout(0.05)
                    try:
                        s.recv(4096)
                    except OSError:
                        pass
            except OSError:
                pass
            noise += 1
            if not server.alive():
                break
        check(f"{noise} broken requests later the server still answers (seed {seed})", well())
    finally:
        code, err = server.stop()
        if code not in (0, -15):
            print("server exit", code, err[-800:])
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
