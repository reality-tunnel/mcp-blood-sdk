"""Build the standalone client from the README against the release tag in this checkout."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
readme = (root / "README.md").read_text()
packages = re.findall(r"```blood\n(Package \{.*?\n\})\n```", readme, re.S)
client = next((p for p in packages if 'entry: "tools.main"' in p), None)
assert client, "README needs a standalone package for examples/tools"
with tempfile.TemporaryDirectory() as tmp:
    shutil.copyfile(root / "examples/tools/main.blood", Path(tmp) / "main.blood")
    (Path(tmp) / "package.blood").write_text(client.replace("https://github.com/reality-tunnel/mcp-blood-sdk", root.as_uri()) + "\n")
    subprocess.run(["blood", "pkg", "lock"], cwd=tmp, check=True)
    subprocess.run(["blood", "check"], cwd=tmp, check=True)
