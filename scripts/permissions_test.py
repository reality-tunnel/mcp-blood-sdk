"""Check the CLI against derived providers and generated copies under build/."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Permissions(unittest.TestCase):
    def report(self, source, generated=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.blood").write_text('Package { name: "app" }')
            (root / "package.lock").touch()
            (root / "main.blood").write_text(source)
            if generated:
                sdk = root / "build/sdk"
                sdk.mkdir(parents=True)
                (sdk / "server.blood").write_text("provide { std.sys.Host } {}")
            result = subprocess.run([sys.executable, Path(__file__).with_name("permissions.py"),
                                     root, "--only", "Clock,Random,Scheduler,Stdio"],
                                    text=True, stdout=subprocess.PIPE)
            self.assertIn("this server's own code", result.stdout)
            return result

    def test_nested_implementation(self):
        report = self.report('''provide {
            std.sys.Host, Sums.Server(mcp.Implementation { name: "hello", version: "1" })
        } {}''')
        self.assertEqual(report.returncode, 1, report.stdout)
        self.assertIn("Env Fs Net Process Tty", report.stdout)

    def test_nested_literals_and_generated_files(self):
        report = self.report('''provide
        {
            Sums.Server(mcp.Implementation { name: "}", version: "1" }), // std.sys.Host
            std.sys.SystemStdio, std.sys.Clock.Live, std.sys.Random.Live, std.tasks.PoolTasks
        } {}''', generated=True)
        self.assertEqual(report.returncode, 0, report.stdout)
        self.assertIn("Clock Random Scheduler Stdio", report.stdout)


if __name__ == "__main__":
    unittest.main()
