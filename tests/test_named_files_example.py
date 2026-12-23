"""Exercise the shipped named-files walkthrough with its fixed dates."""

from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path("examples/named-files")


class NamedFilesExampleTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.kit = Path(scratch.name)
        shutil.copytree(ROOT / "checks", self.kit / "checks", ignore=shutil.ignore_patterns("__pycache__"))
        self.example = self.kit / EXAMPLE
        shutil.copytree(ROOT / EXAMPLE, self.example)
        self.commands = [shlex.split(line)[1:] for line in
                         (self.example / "README.md").read_text(encoding="utf-8").splitlines()
                         if line.startswith("python ")]
        self.assertEqual(len(self.commands), 4)

    def execute(self, args, code):
        run = subprocess.run([sys.executable, *args], cwd=self.kit, capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return run.stdout

    def test_readme_commands(self):
        lint, allowed, blocked, reconcile = [self.execute(cmd, status) for cmd, status in
                                             zip(self.commands, (0, 0, 1, 0))]
        self.assertIn("unmapped:prohibition [recorded_known_gap]", lint)
        self.assertEqual(json.loads(allowed)["outcome"], "allowed")
        blocked = json.loads(blocked)
        self.assertEqual(blocked["outcome"], "blocked")
        self.assertTrue(any(check["check"] == "custom_limit:listed-move" and not check["passed"]
                            for check in blocked["check_results"]))
        self.assertIn("\nmatched (3)\n", reconcile)

    def test_approval_note_identifies_the_grant_bytes(self):
        grant = (self.example / "grant.json").read_bytes()
        note = (self.example / "approval-note.md").read_text(encoding="utf-8")
        digest, = re.findall(r"SHA-256 `([a-f0-9]{64})`", note)
        self.assertEqual(digest, sha256(grant).hexdigest())
        self.assertIn(json.loads(grant)["grant"]["id"], note)

    def test_reusing_the_example_history_stops_at_three(self):
        history = self.kit / "my-cap-test.jsonl"
        shutil.copyfile(self.example / "approvals.jsonl", history)
        check = self.commands[1].copy()
        check[check.index("--receipts") + 1] = history.name
        check[check.index("--now") + 1] = "2026-12-22T14:01:00Z"
        result = json.loads(self.execute(check, 1))
        self.assertEqual(result["outcome"], "blocked")
        failed = [item for item in result["check_results"] if not item["passed"]]
        self.assertEqual([item["check"] for item in failed], ["permissions_within_limit"])
        confirmed = [json.loads(line) for line in history.read_bytes().splitlines()]
        self.assertEqual([row["outcome"] for row in confirmed], ["allowed", "allowed", "allowed", "blocked"])
        self.assertEqual(confirmed[-1], result)


if __name__ == "__main__":
    unittest.main()
