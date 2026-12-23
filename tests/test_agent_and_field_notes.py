"""Verify the shipped agent guide, README, and field note form."""

from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "AGENTS.md"
NOTES = ROOT / "docs/field-notes.md"
README = ROOT / "README.md"
FORM = ROOT / ".github/ISSUE_TEMPLATE/field-note.yml"
NAMED_FILES = ROOT / "examples/named-files"


class AgentAndFieldNoteTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)

    def run_python(self, args, expected=0):
        result = subprocess.run([sys.executable, *args], cwd=self.directory,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout

    def practice_files(self):
        shutil.copytree(ROOT / "checks", self.directory / "checks", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(NAMED_FILES / "action.json", self.directory / "my-practice-action.json")
        grant_path = self.directory / "my-grant.json"
        grant = json.loads((NAMED_FILES / "grant.json").read_bytes())
        # The documented commands use the current date. Keep the copy active
        # for those commands when the sample dates are in the past or future.
        grant["grant"].update(issued_at="2000-01-01T00:00:00Z", expires_at="2099-12-31T23:59:59Z")
        for gap in grant["known_gaps"]:
            gap["review_date"] = "2099-12-31"
        grant_path.write_text(json.dumps(grant), encoding="utf-8")
        return grant_path

    def test_relative_links_exist(self):
        for document in (GUIDE, NOTES, README):
            targets = re.findall(r"\[[^\]\n]+\]\((?:<([^>\n]+)>|([^\s)]+))(?:\s+\"[^\"]*\")?\)",
                                 document.read_text(encoding="utf-8"))
            self.assertTrue(targets)
            for quoted, plain in targets:
                target = quoted or plain
                url = urlsplit(target)
                if url.scheme or url.netloc or url.path.startswith("REPO_" + "URL/"):
                    continue
                path = (document.parent / unquote(url.path)).resolve() if url.path else document
                with self.subTest(document=document.name, link=target):
                    self.assertTrue(path.is_relative_to(ROOT) and path.is_file())

    def test_all_documented_commands_run_with_the_shown_arguments(self):
        self.practice_files()
        shutil.copytree(ROOT / "ratchet", self.directory / "ratchet")
        shutil.copytree(ROOT / "examples", self.directory / "examples")
        (self.directory / "tests").mkdir()
        shutil.copyfile(ROOT / "tests/test_rgr_check.py", self.directory / "tests/test_rgr_check.py")
        shutil.copyfile(ROOT / "grant.yaml", self.directory / "grant.yaml")
        text = GUIDE.read_text(encoding="utf-8")
        shell_blocks = re.findall(r"```sh\n(.*?)```", text, re.DOTALL)
        commands = [line for block in shell_blocks for line in block.splitlines() if line.strip()]
        commands += re.findall(r"`(python [^`]+)`", text)
        self.assertEqual(len(commands), 4)
        for command in commands:
            with self.subTest(command=command):
                python, *args = shlex.split(command)
                self.assertEqual(python, "python")
                self.run_python(args, expected=int(args[0] == "checks/rgr_check.py"))
        receipt = json.loads((self.directory / "my-practice-receipts.jsonl").read_bytes())
        self.assertEqual(receipt["outcome"], "approval_missing")

    def test_human_confirmation_flags(self):
        path = self.practice_files()
        command = ["checks/rgr_check.py", "--grant", path.name, "--action", "my-practice-action.json",
                   "--receipts", "my-practice-receipts.jsonl"]
        for flags, outcome in (([], "approval_missing"), (["--human-confirmed"], "allowed"),
                               (["--human-rejected"], "human_rejected")):
            with self.subTest(flags=flags):
                receipt = json.loads(self.run_python(command + flags, expected=int(outcome != "allowed")))
                self.assertEqual(receipt["outcome"], outcome)

    def test_issue_form_yaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is optional")
        form = yaml.safe_load(FORM.read_bytes())
        fields = [item for item in form["body"] if item["type"] != "markdown"]
        ids = [item["id"] for item in fields]
        self.assertEqual(len(ids), len(set(ids)))
        required = set()
        for item in fields:
            options = item["attributes"].get("options", [])
            if item["type"] == "dropdown":
                self.assertTrue(options)
                self.assertTrue(all(isinstance(option, str) for option in options))
            elif item["type"] == "checkboxes":
                if any(option.get("required") is True for option in options):
                    required.add(item["id"])
            if item.get("validations", {}).get("required") is True:
                required.add(item["id"])
        self.assertEqual(required, {"job", "result", "consent"})
        self.assertEqual(ids[-1], "consent")

    def test_public_warning_privacy_and_model_in_guide_and_form(self):
        for document in (NOTES, FORM):
            with self.subTest(document=document.name):
                text = document.read_text(encoding="utf-8").casefold()
                for phrase in ("public", "github", "leave out", "people", "organizations", "contact details",
                               "account numbers", "links", "file names", "request", "grant", "receipts",
                               "amounts", "dates", "places", "confidential", "which ai model", "company and model name"):
                    self.assertIn(phrase, text)

    def test_gitignore_covers_documented_private_files(self):
        patterns = [line for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
                    if line and not line.startswith("#")]
        private_names = {"receipts.jsonl"}
        for document in (GUIDE, README):
            private_names.update(re.findall(r"\bmy-[\w.-]+\.(?:jsonl?|ya?ml|md)\b", document.read_text(encoding="utf-8")))
        self.assertEqual(private_names, {"receipts.jsonl", "my-grant.json", "my-action.json", "my-receipts.jsonl",
                                         "my-practice-action.json", "my-practice-receipts.jsonl", "my-approval.md"})
        for name in sorted(private_names):
            with self.subTest(name=name):
                matches = [pattern for pattern in patterns if fnmatchcase(name, pattern.removeprefix("!"))]
                self.assertTrue(matches and not matches[-1].startswith("!"))

    @unittest.skipUnless(shutil.which("git"), "Git is not installed")
    def test_plain_git_add_tracks_every_shipped_file(self):
        def ignore(directory, names):
            omitted = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv"}
            if Path(directory) == ROOT:
                # The build workspace also contains past-stage evidence.
                omitted.update({"notes", "release", "tmp", "trial-records"})
                omitted.update(name for name in names if name.startswith(("STAGE", "DIFF-", "verification")))
            return omitted.intersection(names) | {name for name in names if name.endswith((".pyc", ".pyo"))}

        kit = self.directory / "kit"
        shutil.copytree(ROOT, kit, ignore=ignore)
        shipped = {path.relative_to(kit).as_posix() for path in kit.rglob("*") if path.is_file()}
        for args in (["init", "--quiet"], ["add", "."], ["ls-files", "-z"]):
            result = subprocess.run(["git", *args], cwd=kit, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertSetEqual(set(result.stdout.removesuffix("\0").split("\0")), shipped)
