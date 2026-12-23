"""Check that reserved request references are refused before approval."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/folder-tidy"
NOW = "2026-12-22T14:00:00Z"
RESERVED_REFERENCES = ("unknown", "invalid", " unknown ", " invalid ")
REFERENCE_ERROR = (
    "Set request_context.source_ref to a non-empty string identifying the original request "
    "other than 'invalid' or 'unknown'"
)


class ReservedRequestReferenceTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.history = self.directory / "receipts.jsonl"
        self.grant = json.loads((EXAMPLE / "grant.json").read_bytes())

    def run_cli(self, script, *arguments):
        grant_path = self.directory / "test-grant.json"
        grant_path.write_text(json.dumps(self.grant), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(ROOT / "checks" / script), "--grant", str(grant_path),
             "--now", NOW, *arguments],
            cwd=self.directory, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.stderr, "")
        return result.returncode, json.loads(result.stdout)

    def propose(self):
        code, receipt = self.run_cli(
            "rgr_check.py", "--action", str(EXAMPLE / "action_allowed.json"),
            "--receipts", str(self.history),
        )
        saved = self.history.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(saved[-1]), receipt)
        return code, receipt

    def assert_invalid_reference(self, code, receipt):
        self.assertEqual((code, receipt["outcome"]), (1, "blocked"))
        self.assertEqual(receipt["check_results"], [
            {"check": "grant_valid", "passed": False, "detail": REFERENCE_ERROR},
        ])

    def test_reserved_references_block_first_proposal_with_or_without_cap(self):
        for limits in ({}, {"max_permissions_per_grant": 1}):
            self.grant["hard_limits"] = limits
            for reference in RESERVED_REFERENCES:
                with self.subTest(reference=reference, capped=bool(limits)):
                    self.history.unlink(missing_ok=True)
                    self.grant["request_context"]["source_ref"] = reference
                    self.assert_invalid_reference(*self.propose())
                    self.assertEqual(len(self.history.read_bytes().splitlines()), 1)

    def test_linter_exits_two_for_reserved_references(self):
        for limits in ({}, {"max_permissions_per_grant": 1}):
            self.grant["hard_limits"] = limits
            for reference in RESERVED_REFERENCES:
                with self.subTest(reference=reference, capped=bool(limits)):
                    self.grant["request_context"]["source_ref"] = reference
                    code, report = self.run_cli("rgr_lint.py", "--json")
                    self.assertEqual((code, report["exit_code"], report["errors"]),
                                     (2, 2, [REFERENCE_ERROR]))

    def test_original_reserved_reference_regression(self):
        self.grant["hard_limits"]["max_permissions_per_grant"] = 1
        self.grant["request_context"]["source_ref"] = "unknown"
        for grant_id in ("folder-job-one", "folder-job-one", "folder-job-two"):
            self.grant["grant"]["id"] = grant_id
            self.assert_invalid_reference(*self.propose())
        self.assertEqual(len(self.history.read_bytes().splitlines()), 3)

    def test_ordinary_reference_preserves_approvals_after_id_changes(self):
        self.grant["hard_limits"]["max_permissions_per_grant"] = 1
        code, report = self.run_cli("rgr_lint.py", "--json")
        self.assertEqual((code, report["errors"]), (0, []))
        code, receipt = self.propose()
        self.assertEqual((code, receipt["outcome"]), (0, "allowed"))
        self.assertEqual(receipt["request_ref"], "folder-tidy-example")

        self.grant["grant"]["id"] = "folder-job-reissued"
        code, receipt = self.propose()
        self.assertEqual((code, receipt["outcome"]), (1, "blocked"))
        failures = {item["check"]: item["detail"] for item in receipt["check_results"] if not item["passed"]}
        self.assertEqual(set(failures), {"permissions_within_limit"})
        self.assertIn("Prior permissions (1)", failures["permissions_within_limit"])


if __name__ == "__main__":
    unittest.main()
