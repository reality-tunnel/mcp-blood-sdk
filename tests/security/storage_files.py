#!/usr/bin/env python3
"""A caller without credentials must not be able to stop a server that keeps its state on disk.

Idle connections can use up the file descriptors of a process. A store that cannot open its next
table and log rejects the commit, and a commit that fails stops the server.

  storage_files.py DURABLE_SERVER [first | second]

first:  the server was not told its limit. It has to find it out, and keep callers to their share.
second: the server was told a wrong limit, so it does run out. The store has to wait for the
        shortage to pass, and say so.
"""
import os
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
from e2e import Http, message  # noqa: E402
from servers import free_port  # noqa: E402

LIMIT = 64
META = {"io.modelcontextprotocol/clientCapabilities": {"extensions": {"io.modelcontextprotocol/tasks": {}}}}
# More than the 16 MiB after which the store starts a new table and a new log.
CALLS, SIZE = 320, 60_000


def limit_files():
    resource.setrlimit(resource.RLIMIT_NOFILE, (LIMIT, LIMIT))


def check(binary, line):
    with tempfile.TemporaryDirectory() as root:
        port = free_port()
        env = dict(os.environ, MCP_STORE=root + "/data", MCP_TICK_MS="1000")
        if line == "second":
            env["MCP_FILE_LIMIT"] = "1000000"
        server = subprocess.Popen([binary, str(port)], env=env, stderr=subprocess.PIPE, text=True, preexec_fn=limit_files)
        held, log, short = [], [], threading.Event()

        def listen():
            for said in server.stderr:
                log.append(said)
                if "no room for a commit" in said:
                    short.set()

        def let_go():
            # The shortage passes: the callers leave.
            short.wait()
            for s in held:
                s.close()

        try:
            assert "listening" in server.stderr.readline()
            threading.Thread(target=listen, daemon=True).start()
            threading.Thread(target=let_go, daemon=True).start()
            for _ in range(500):
                try:
                    c = Http(port)
                    break
                except ConnectionRefusedError:
                    time.sleep(.005)
            else:
                raise AssertionError("server did not start")

            def call(i):
                code, reply = c.ask(message(i, "tools/call", meta=META, name="slow_compute", arguments={"seconds": 0, "label": "x" * SIZE}))
                assert code == 200 and reply and "result" in reply, (i, code, reply)

            call(1)
            # They send nothing, so nobody has asked who they are.
            for _ in range(LIMIT * 2):
                held.append(socket.create_connection(("127.0.0.1", port), timeout=2))
            time.sleep(.3)
            for i in range(CALLS):
                try:
                    call(2 + i)
                except (OSError, EOFError) as error:
                    time.sleep(.5)
                    raise AssertionError(f"the server stopped after {i} calls, exit {server.poll()}: {''.join(log)[-300:]}") from error
            assert server.poll() is None, server.returncode
            tables = [f for f in os.listdir(root + "/data") if f.endswith(".sst")]
            assert tables, "the store never had to open a new table, so this checked nothing"
            c.close()
            said = "".join(log)
            if line == "second":
                assert short.is_set() and "the commit went through" in said, f"the store never ran short, so this checked nothing: {said[-300:]}"
                print(f"ok   told a wrong limit, the store ran short, waited and went on: {len(tables)} new table(s)")
            else:
                assert not short.is_set(), f"callers got descriptors that the store needed: {said[-300:]}"
                print(f"ok   {len(held)} idle connections against {LIMIT} descriptors, and the store started {len(tables)} new table(s)")
        finally:
            short.set()
            server.kill()
            server.wait(5)


if __name__ == "__main__":
    for which in sys.argv[2:] or ["first", "second"]:
        check(sys.argv[1], which)
