"""Check the published manifests against their tag and the derived example against the checkout."""
from pathlib import Path
import re
import shutil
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


# The normal build compiles this complete stdio server. Both guides should
# remain usable when read on their own.
hello = (root / "examples/hello/main.blood").read_text()
hello = hello[hello.index("namespace hello"):].rstrip()
for page in ("README.md", "docs/guide.md"):
    assert f"```blood\n{hello}\n```" in (root / page).read_text(), f"{page} needs the complete hello example"

check("tools.main", (root / "examples/tools/main.blood").read_text())
tag = re.search(r'tag: "(v[0-9.]+)"', readme).group(1)
assert f"/blob/{tag}/examples/hello/main.blood" in readme
check("hello.main", subprocess.check_output(["git", "show", f"{tag}:examples/hello/main.blood"], cwd=root, text=True))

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
    (folder / "hello/main.blood").write_text(http + "\n")
    workspace = re.sub(r"members: \[.*?\]", 'members: ["mcp", "hello"]', (root / "workspace.blood").read_text())
    (folder / "workspace.blood").write_text(workspace)
    subprocess.run(["blood", "pkg", "lock", "--offline"], cwd=tmp, check=True)
    subprocess.run(["blood", "check"], cwd=tmp, check=True)
