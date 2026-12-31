"""Check the published manifests against their tag and the derived example against the checkout, and send it the guide's
request."""
import os
from pathlib import Path
import re
import shutil
from socket import create_connection
import subprocess
import sys
import tempfile
import time

from servers import free_port

root = Path(__file__).resolve().parents[1]
readme = (root / "README.md").read_text()
packages = re.findall(r"```blood\n(Package \{.*?\n\})\n```", readme, re.S)
# A release stays with the Blood it was made for, which can be older than the one for this checkout. Blood fetches it
# if it is missing.
released_with = re.search(r"pin \*\*v[0-9.]+\*\* and use Blood ([0-9.]+[0-9])", readme).group(1)
RELEASED = os.environ | {"BLOOD_TOOLCHAIN": released_with, "BLOOD_TOOLCHAIN_AUTO": "1"}


def check(entry, source):
    manifest = next((p for p in packages if f'entry: "{entry}"' in p), None)
    assert manifest, f"README needs a package for {entry}"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "main.blood").write_text(source)
        local = manifest.replace("https://github.com/reality-tunnel/mcp-blood-sdk", root.as_uri())
        (Path(tmp) / "package.blood").write_text(local + "\n")
        subprocess.run(["blood", "pkg", "lock"], cwd=tmp, env=RELEASED, check=True)
        subprocess.run(["blood", "check"], cwd=tmp, env=RELEASED, check=True)


# The normal build compiles this complete stdio server. Both guides should
# remain usable when read on their own.
hello = (root / "examples/hello/main.blood").read_text()
hello = hello[hello.index("namespace hello"):].rstrip()
for page in ("README.md", "docs/guide.md"):
    assert f"```blood\n{hello}\n```" in (root / page).read_text(), f"{page} needs the complete hello example"

# The programs as they were released, because the examples of this checkout can need more.
tag = subprocess.check_output(["scripts/released.sh"], cwd=root, text=True).strip()
for name in ("hello", "tools"):
    source = f"examples/{name}/main.blood"
    assert f"/blob/{tag}/{source}" in readme, f"README needs a link to {source} of {tag}"
    check(f"{name}.main", subprocess.check_output(["git", "show", f"{tag}:{source}"], cwd=root, text=True))

# The derived server is built from this checkout. The normal build checks stdio.
auth, call = re.search(r"`(mcp\.http\.Auth\.\w+)`.*?`(mcp\.http\.[^`]+)`", readme).groups()
http = hello.replace("mcp.Local, Live", f"mcp.Local, {auth}, Live").replace("mcp.stdio.serve(mcp.stdio.Config {})", call)
assert call in http and auth in http
guide = (root / "docs/guide.md").read_text()
assert f"`{auth}`" in guide and f"`{call}?`" in guide
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    shutil.copytree(root / "mcp", folder / "mcp")
    shutil.copytree(root / "examples/hello", folder / "hello")
    port = free_port()
    assert "port: 3000" in http
    (folder / "hello/main.blood").write_text(http.replace("port: 3000", f"port: {port}") + "\n")
    workspace = re.sub(r"members: \[.*?\]", 'members: ["mcp", "hello"]', (root / "workspace.blood").read_text())
    (folder / "workspace.blood").write_text(workspace)
    subprocess.run(["blood", "pkg", "lock", "--offline"], cwd=tmp, check=True)
    subprocess.run(["blood", "build", "hello.main", "-o", "served"], cwd=tmp, check=True)
    with subprocess.Popen([folder / "served"]) as server:
        try:
            for _ in range(200):
                assert server.poll() is None, "the derived server ended"
                try:
                    create_connection(("127.0.0.1", port)).close()
                    break
                except ConnectionRefusedError:
                    time.sleep(0.05)
            subprocess.run([sys.executable, root / "scripts/guide.py", str(port)], check=True)
        finally:
            server.terminate()
