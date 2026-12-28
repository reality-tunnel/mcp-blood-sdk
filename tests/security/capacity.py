"""Start gate with a small file budget and make sure excess requests get a readable refusal."""
import http.client
import resource
import select
import subprocess
import sys
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from probe import body_of, json_of, post

LIMIT = 96


def limit_files():
    resource.setrlimit(resource.RLIMIT_NOFILE, (LIMIT, LIMIT))


class Target(ThreadingHTTPServer):
    request_queue_size = 64


class Local(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def check_fetches(port):
    with Target(("127.0.0.1", 0), Local) as httpd:
        thread = Thread(target=httpd.serve_forever)
        thread.start()
        try:
            def fetch(count):
                urls = [f"http://127.0.0.1:{httpd.server_port}/"] * count
                call = body_of(1, "tools/call", name="fetch", arguments={"urls": urls})
                reply = json_of(post(port, call, authorization="Bearer alice"))
                return reply["result"]["content"][0]["text"].splitlines()

            # A single Wait can open many sockets. It must fail the excess fetches
            # individually and return the budget to the next call.
            result = fetch(36)
            assert len(result) == 36 and "fetched 200" in result, result
            assert "failed No file handles left for another fetch" in result, result
            assert fetch(1) == ["fetched 200"]
        finally:
            httpd.shutdown()
            thread.join()


def check(binary, mode):
    with ExitStack() as stack:
        server = stack.enter_context(subprocess.Popen(
            [binary, "0", mode, str(LIMIT)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, preexec_fn=limit_files))
        stack.callback(server.terminate)
        assert select.select([server.stdout], [], [], 60)[0], "no bound port"
        port = int(server.stdout.readline())

        def connect():
            for _ in range(100):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                stack.callback(c.close)
                try:
                    c.request("GET", "/mcp")
                    r = c.getresponse()
                    r.read()
                    return c, r.status, r.getheader("Retry-After")
                except (ConnectionResetError, BrokenPipeError):
                    # A full server answers before it has read the request, and hangs up. That can overtake the answer.
                    c.close()
            raise AssertionError("no answer in 100 tries")

        held = []
        for _ in range(LIMIT + 1):
            c, status, retry = connect()
            if status == 503:
                assert retry == "1"
                break
            assert status == 405, status
            held.append(c)
        else:
            raise AssertionError("no refusal")
        assert held
        # Told or not, the server knows its limit, and callers get their share of it and no more.
        if mode != "--unbudgeted":
            assert len(held) <= LIMIT // 2, len(held)
        for c in held:
            c.close()
        for _ in range(1200):
            c, status, _ = connect()
            c.close()
            if status == 405:
                break
            time.sleep(.05)
        assert status == 405, "did not recover"
        if mode != "--unbudgeted":
            check_fetches(port)
        server.terminate()
        assert server.wait(60) == 0
        log = server.stderr.read()
        assert "open files" in log and "max_connections" in log, log
        print(f"ok   {mode} held {len(held)}, then HTTP 503, Retry-After 1, then recovered")


if __name__ == "__main__":
    check(sys.argv[1], "--unbudgeted")
    check(sys.argv[1], "--budget")
    check(sys.argv[1], "--measured")
