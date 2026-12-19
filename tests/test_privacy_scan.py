"""Regression tests for the changed-line privacy scan."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = ROOT / "tools" / "privacy_scan.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")


@unittest.skipUnless(PWSH, "PowerShell is required")
class PrivacyScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Privacy Test")
        self.git("config", "user.email", "privacy@example.invalid")
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, text=True, capture_output=True, check=True
        ).stdout.strip()

    def commit(self, name, content):
        (self.repo / name).write_text(content, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", f"add {name}")
        return self.git("rev-parse", "HEAD")

    def scan(self, base, head, cwd=None):
        env = dict(os.environ, EVENT_NAME="push", BASE_SHA=base, HEAD_SHA=head)
        return subprocess.run(
            [PWSH, "-NoProfile", "-File", str(SCAN)],
            cwd=cwd or self.repo,
            env=env,
            text=True,
            capture_output=True,
        )

    def test_personal_windows_path_fails(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit("bad.txt", "C:" + "\\Users\\" + "ExamplePerson\\file.txt\n")
        result = self.scan(base, head)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Personal paths", result.stdout + result.stderr)

    def test_personal_unix_home_fails(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit("bad.txt", "/" + "home/" + "ExamplePerson/file.txt\n")
        self.assertNotEqual(self.scan(base, head).returncode, 0)

    def test_personal_macos_home_fails(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit("bad.txt", "/" + "Users/" + "ExamplePerson/file.txt\n")
        self.assertNotEqual(self.scan(base, head).returncode, 0)

    def test_placeholders_pass(self):
        base = self.git("rev-parse", "HEAD")
        content = (
            "C:" + "\\Users\\" + "<user>\\file.txt\n"
            "/" + "home/" + "<user>/file.txt\n"
            "/" + "Users/" + "{user}/file.txt\n"
        )
        head = self.commit("placeholders.txt", content)
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_removed_personal_path_passes(self):
        bad = self.commit("bad.txt", "C:" + "\\Users\\" + "ExamplePerson\\file.txt\n")
        self.git("rm", "-q", "bad.txt")
        self.git("commit", "-q", "-m", "remove personal path")
        removed = self.git("rev-parse", "HEAD")
        result = self.scan(bad, removed)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_actual_workflow_diff_passes(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a Git checkout")
        merge_base = subprocess.run(
            ["git", "merge-base", "origin/main", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        if merge_base.returncode != 0:
            self.skipTest("origin/main is not available")
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True, check=True
        ).stdout.strip()
        env = dict(
            os.environ,
            EVENT_NAME="pull_request",
            BASE_SHA=merge_base.stdout.strip(),
            HEAD_SHA=head,
        )
        result = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(SCAN)],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
