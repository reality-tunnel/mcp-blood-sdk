#!/usr/bin/env python3
"""Helpers for the security checks: start a built server, send raw HTTP, see whether it survives.

Every server gets a time limit and is stopped by pid.
"""

import json
import socket
import subprocess
import time

VERSION = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": VERSION,
    "io.modelcontextprotocol/clientCapabilities": {},
}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, binary, args=None, env=None, extra=()):
        self.port = free_port()
        argv = [binary] + (args if args is not None else [str(self.port), *extra])
        self.proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        self.stop()
        raise RuntimeError("server did not start")

    def alive(self):
        return self.proc.poll() is None

    def rss_mb(self):
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(self.proc.pid)], capture_output=True, text=True).stdout.strip()
        return int(out) / 1024 if out else 0.0

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        err = self.proc.stderr.read().decode(errors="replace")
        self.proc.stderr.close()
        return self.proc.returncode, err


def body_of(id, method, **params):
    meta = {**META, **params.pop("meta", {})}
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": {**params, "_meta": meta}}


def raw(port, data, wait=5.0, limit=1 << 20):
    """Sends bytes on a new connection and returns what comes back until close or timeout."""
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        try:
            s.sendall(data)
        except OSError:
            pass
        end = time.time() + wait
        while time.time() < end and len(out) < limit:
            try:
                s.settimeout(max(0.05, end - time.time()))
                more = s.recv(65536)
            except OSError:
                break
            if not more:
                break
            out += more
            if b"\r\n\r\n" in out:
                head, _, rest = out.partition(b"\r\n\r\n")
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:") and len(rest) >= int(line.split(b":")[1]):
                        return out
    return out


def post(port, body, headers=None, raw_body=None, wait=5.0, path="/mcp", authorization=None):
    data = raw_body if raw_body is not None else json.dumps(body).encode()
    lines = {
        "Host": f"127.0.0.1:{port}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": VERSION,
    }
    if body is not None:
        lines["Mcp-Method"] = body["method"]
        if "name" in body["params"]:
            lines["Mcp-Name"] = body["params"]["name"]
        elif "taskId" in body["params"]:
            lines["Mcp-Name"] = body["params"]["taskId"]
    if authorization:
        lines["Authorization"] = authorization
    lines.update(headers or {})
    head = f"POST {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in lines.items() if v is not None)
    return raw(port, head.encode() + b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(data) + data, wait)


def status_of(reply):
    try:
        return int(reply.split(b" ", 2)[1])
    except (IndexError, ValueError):
        return 0


def json_of(reply):
    _, _, rest = reply.partition(b"\r\n\r\n")
    try:
        return json.loads(rest)
    except ValueError:
        for line in rest.split(b"\n"):
            if line.startswith(b"data:"):
                try:
                    return json.loads(line[5:])
                except ValueError:
                    pass
    return None
