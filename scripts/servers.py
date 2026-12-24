"""Ports and servers for tests, so that any number of suites can run on one machine."""

import os
import random
import re
import socket
import subprocess
import threading

_held = []


def free_port():
    """A port for a program that cannot choose one itself. Nobody else who asks here gets it while this process runs.

    The system gives out ports from 32768 (Linux) or 49152 (macOS) to every outgoing connection, so one of those can be
    gone by the time the program wants it. These are below. The UDP socket of the same number stays open as the sign that
    the port is taken: it is in nobody's way, and it goes away with this process however that ends.
    """
    while True:
        port = random.randrange(20_000, 32_000)
        sign = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sign.bind(("127.0.0.1", port))
            with socket.socket() as s:
                s.bind(("127.0.0.1", port))
        except OSError:
            sign.close()
            continue
        _held.append(sign)
        return port


def start(binary, **env):
    """Starts the conformance server, and returns the process and its port.

    It gets port 0 and says which one the system gave it, once it is bound. So nobody can take it in between, and no test
    can end up talking to the server of another.
    """
    p = subprocess.Popen([binary, "0"], stderr=subprocess.PIPE, env={**os.environ, **env})
    said = p.stderr.readline().decode(errors="replace")
    port = re.search(r"listening on http://127\.0\.0\.1:([1-9]\d*)/", said)
    if not port:
        p.kill()
        raise RuntimeError(f"the server did not start: {said!r}")
    # Whatever else it says must not fill the pipe.
    threading.Thread(target=p.stderr.read, daemon=True).start()
    return p, int(port[1])
