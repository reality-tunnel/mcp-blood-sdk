"""Check both README manifests and the HTTP instructions against the tag they name."""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
readme = (root / "README.md").read_text()
packages = re.findall(r"```blood\n(Package \{.*?\n\})\n```", readme, re.S)


def check(entry, source):
    manifest = next((p for p in packages if f'entry: "{entry}"' in p), None)
    assert manifest, f"README needs a package for {entry}"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "main.blood").write_text(source)
        local = manifest.replace("https://github.com/reality-tunnel/mcp-blood-sdk", root.as_uri())
        (Path(tmp) / "package.blood").write_text(local + "\n")
        subprocess.run(["blood", "pkg", "lock"], cwd=tmp, check=True)
        subprocess.run(["blood", "check"], cwd=tmp, check=True)


check("tools.main", (root / "examples/tools/main.blood").read_text())
hello = re.search(r"```blood\n(namespace hello\n.*?)\n```", readme, re.S).group(1)
check("hello.main", hello)
auth, call = re.search(r"`(mcp\.http\.Auth\.\w+)`[^`]*`(mcp\.http\.[^`]+)`", readme).groups()
http = hello.replace("mcp.Local, Hello", f"mcp.Local, Hello, {auth}").replace("mcp.stdio.serve(mcp.stdio.Config {})", call)
assert call in http and auth in http
check("hello.main", http)
