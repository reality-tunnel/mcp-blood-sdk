"""A derived tool and a health check on one port, with a restart during elicitation."""
from contextlib import contextmanager
from pathlib import Path
import select
import subprocess
import sys
import tempfile

from e2e import Http
from restart import create, request, status


@contextmanager
def example(directory):
    with subprocess.Popen([Path(sys.argv[1]).resolve(), "0"], cwd=directory,
                          stderr=subprocess.PIPE, text=True) as process:
        try:
            assert select.select([process.stderr], [], [], 5)[0], "no bound port announced"
            line = process.stderr.readline().strip()
            assert line.startswith("http://127.0.0.1:") and line.endswith("/mcp"), line
            port = int(line.split(":")[-1].split("/")[0])
            client = Http(port)
            try:
                code, _, data = client.raw(f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
                assert (code, data) == (200, b"ok"), (code, data)
                yield client
            finally:
                client.close()
            process.terminate()
            assert process.wait(timeout=5) == 0, process.stderr.read()
        finally:
            if process.poll() is None:
                process.kill()


with tempfile.TemporaryDirectory() as directory:
    with example(directory) as c:
        tool, = request(c, "tools/list")["tools"]
        assert tool["name"] == "ask" and tool["inputSchema"]["additionalProperties"] is False
        invalid = request(c, "tools/call", name="ask", arguments={"typo": True})
        assert invalid["isError"] and "/typo: unknown property" in invalid["content"][0]["text"], invalid
        task = create(c, "ask")
        status(c, task, "input_required")
    with example(directory) as c:
        status(c, task, "input_required")
        request(c, "tasks/update", taskId=task, inputResponses={
            "decision": {"action": "accept", "content": {"yes": True}}
        })
        result = status(c, task, "completed")["result"]
        assert result["structuredContent"] == {"yes": True} and result["content"][0]["text"] == "Yes", result
print("ok   derived task resumed after restart on a shared HTTP port")
