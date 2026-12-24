#!/usr/bin/env python3
"""Kill a real HTTP server during task and event traffic. No graceful shutdown."""
import argparse
import contextlib
import http.server
import json
import os
import queue
import random
import signal
import subprocess
import tempfile
import threading
import time

from e2e import Http, message
from servers import free_port

META = {"io.modelcontextprotocol/clientCapabilities": {
    "elicitation": {"form": {}},
    "extensions": {"io.modelcontextprotocol/tasks": {}, "io.modelcontextprotocol/events": {}},
}}
TICK = "clock.tick"


def request(c, method, **params):
    headers = {"Mcp-Name": params["taskId"]} if "taskId" in params else {}
    code, reply = c.ask(message(1, method, meta=META, **params), **headers)
    assert code == 200 and reply and "result" in reply, (method, code, reply)
    return reply["result"]


def create(c, name, **args):
    return request(c, "tools/call", name=name, arguments=args)["taskId"]


def status(c, task, expected):
    for _ in range(200):
        t = request(c, "tasks/get", taskId=task)
        if t["status"] != "working" or expected == "working":
            break
        time.sleep(.005)
    assert t["status"] == expected, (expected, t)
    return t


def answer(c, task, field):
    request(c, "tasks/update", taskId=task, inputResponses={
        field: {"action": "accept", "content": {"name": field}}
    })


@contextlib.contextmanager
def server(exe, env):
    port = free_port()
    p = subprocess.Popen([exe, str(port)], env=env, stderr=subprocess.PIPE, text=True)
    try:
        first = p.stderr.readline()
        assert "listening" in first, (first, p.poll())
        for _ in range(500):
            try:
                c = Http(port)
                break
            except ConnectionRefusedError:
                time.sleep(.002)
        else:
            raise AssertionError("server did not start")
        try:
            yield c
            assert p.poll() is None, p.returncode
        finally:
            p.kill()
            c.close()
        assert p.wait(timeout=5) == -signal.SIGKILL
    finally:
        p.kill()
        p.wait(timeout=5)
        log = p.stderr.read()
        if log:
            print(log)
        p.stderr.close()


class Receiver(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        body = b""
        if "challenge" in data:
            body = json.dumps({"challenge": data["challenge"]}).encode()
        else:
            self.server.posts.put((self.headers["webhook-id"], data))
            if not self.server.release.wait(10):
                return
        with contextlib.suppress(OSError):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *_):
        pass


def webhook(exe, env, receiver):
    origin = f"http://127.0.0.1:{receiver.server_port}"
    env = dict(env, MCP_TEST_ORIGIN=origin, MCP_TICK_MS="40")
    delivery = {"mode": "webhook", "url": origin + "/hook",
                "secret": "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"}
    with server(exe, env) as c:
        request(c, "events/subscribe", name=TICK, delivery=delivery)
        message_id, event = receiver.posts.get(timeout=5)
        # The receiver has read the POST but will not answer until after SIGKILL.
    receiver.release.set()
    with server(exe, env) as c:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                key, data = receiver.posts.get(timeout=5)
            except queue.Empty as error:
                raise AssertionError("unacknowledged delivery was lost") from error
            if key == message_id:
                assert event["eventId"] == data["eventId"]
                break
        else:
            raise AssertionError("unacknowledged delivery was lost")
        request(c, "events/unsubscribe", name=TICK, delivery=delivery)


def exercise(exe, env, rounds, rng):
    with server(exe, env) as c:
        cursor = request(c, "events/poll", name=TICK)["cursor"]
        done = create(c, "slow_compute", seconds=0, label="kept")
        expected = status(c, done, "completed")["result"]
        waiting = create(c, "multi_input")
        status(c, waiting, "input_required")
        answer(c, waiting, "first")
        busy = create(c, "slow_compute", seconds=60)
        status(c, busy, "working")
        for _ in range(100):
            time.sleep(.01)
            page = request(c, "events/poll", name=TICK, cursor=cursor)
            if page["events"]:
                break
        assert page["events"]
    for i in range(rounds):
        with server(exe, env) as c:
            assert status(c, done, "completed")["result"] == expected
            assert "restart" in status(c, busy, "failed")["error"]["message"]
            replay = request(c, "events/poll", name=TICK, cursor=cursor)
            assert not replay["truncated"], (i, replay)
            assert replay["events"][:len(page["events"])] == page["events"], (i, replay, page)
            if i == 0:
                t = status(c, waiting, "input_required")
                assert list(t["inputRequests"]) == ["second"], t
                answer(c, waiting, "second")
                assert "Both answered" in str(status(c, waiting, "completed"))
            else:
                status(c, waiting, "completed")
            cursor = replay["cursor"]
            # Keep a known committed result and an unfinished task across each cut.
            done = create(c, "slow_compute", seconds=0, label=str(i))
            expected = status(c, done, "completed")["result"]
            busy = create(c, "slow_compute", seconds=60)
            time.sleep(rng.uniform(.015, .045))
            page = request(c, "events/poll", name=TICK, cursor=cursor)
            # Leave calls in the socket so the cut can hit a write or a reply.
            for j in range(rng.randrange(1, 3)):
                c.send(message(j + 10, "tools/call", meta=META, name="slow_compute", arguments={"seconds": 0}))
            time.sleep(rng.uniform(0, .0007))
    with server(exe, env) as c:
        assert status(c, done, "completed")["result"] == expected
        status(c, busy, "failed")
        replay = request(c, "events/poll", name=TICK, cursor=cursor)
        assert not replay["truncated"] and replay["events"][:len(page["events"])] == page["events"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server")
    parser.add_argument("--rounds", type=int, default=250)
    parser.add_argument("--seed", type=int, default=47)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("choose at least one restart")
    with tempfile.TemporaryDirectory() as root:
        env = dict(os.environ, MCP_STORE=root + "/data", MCP_TICK_MS="15")
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as receiver:
            receiver.posts = queue.Queue()
            receiver.release = threading.Event()
            threading.Thread(target=receiver.serve_forever, daemon=True).start()
            try:
                webhook(args.server, env, receiver)
            finally:
                receiver.release.set()
                receiver.shutdown()
        rng = random.Random(args.seed)
        # At most four new tasks per cut. Start a fresh series before the
        # fixture reaches its per-caller limit of 1,000 tasks.
        for start in range(0, args.rounds, 200):
            env["MCP_STORE"] = f"{root}/series-{start}"
            exercise(args.server, env, min(args.rounds - start, 200), rng)
    print(f"{args.rounds} randomized SIGKILL rounds passed, seed {args.seed}, plus in-flight webhook replay")


if __name__ == "__main__":
    main()
