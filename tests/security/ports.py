#!/usr/bin/env python3
"""The bound port is known before serving, and both signals stop the server cleanly."""
import select
import signal
import subprocess
import sys

from probe import body_of, post, status_of

for sig in (signal.SIGINT, signal.SIGTERM):
    with subprocess.Popen([sys.argv[1], "0"], stdout=subprocess.PIPE) as server:
        try:
            assert select.select([server.stdout], [], [], 60)[0], "no bound port reported"
            port = int(server.stdout.readline())
            assert port > 0
            assert status_of(post(port, body_of(1, "tools/list"), authorization="Bearer alice")) == 200
            server.send_signal(sig)
            assert server.wait(60) == 0
        finally:
            if server.poll() is None:
                server.kill()
print("ok   port zero and graceful shutdown")
