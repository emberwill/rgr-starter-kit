"""Check that receipt redaction and permission identity agree."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_rgr_check import FIXED_NOW, GRANT_PATH, ROOT, _valid_booking, rgr_check


MASK = "[REDACTED]"
PUBLIC_ID = "folder-grant-public"
PUBLIC_REF = "folder-request-public"
FOLDER_NOW = "2026-12-22T14:00:00Z"
CASES = (
    ("whole grant ID", "AcmeSensitive", "AcmeSensitive", PUBLIC_REF, "client_name", "client_name"),
    ("partial grant ID", "AcmeSensitive", "tidy-AcmeSensitive-001", PUBLIC_REF, "client_name", "client_name"),
    ("whole request reference", "SamSensitive", PUBLIC_ID, "SamSensitive", "client_name", "client_name"),
    ("partial request reference", "SamSensitive", PUBLIC_ID, "email from SamSensitive", "client_name", "client_name"),
    ("whole in both", "ClientSensitive", "ClientSensitive", "ClientSensitive", "client_name", "client_name"),
    ("partial in both", "ClientSensitive", "tidy-ClientSensitive-001", "email from ClientSensitive", "client_name", "client_name"),
    ("number", 86753091, "ticket-86753091", "ticket 86753091", "ticket_number", "ticket_number"),
    ("true", True, "ticket-True", "ticket true", "private_flag", "private_flag"),
    ("false", False, "ticket-False", "ticket false", "private_flag", "private_flag"),
    ("close match", "ClientSensitive", "tidy-ClientSensitive", "email from ClientSensitive", "client_name", "clinet_name"),
)


class HiddenIdentityTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.history = self.directory / "test-receipts.jsonl"
        self.grant = json.loads((ROOT / "examples/folder-tidy/grant.json").read_bytes())
        self.grant["grant"]["id"] = PUBLIC_ID
        self.grant["request_context"]["source_ref"] = PUBLIC_REF
        self.action = json.loads((ROOT / "examples/folder-tidy/action_allowed.json").read_bytes())

    def run_check(self, grant, action, expected, *flags, now=FOLDER_NOW, hidden=None):
        grant_path = self.directory / "test-grant.json"
        action_path = self.directory / "test-action.json"
        grant_path.write_text(json.dumps(grant), encoding="utf-8")
        action_path.write_text(json.dumps(action), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(ROOT / "checks/rgr_check.py"), "--grant", str(grant_path),
             "--action", str(action_path), "--receipts", str(self.history), "--now", now, *flags],
            cwd=self.directory, capture_output=True, encoding="utf-8",
        )
        line = self.history.read_text(encoding="utf-8").splitlines()[-1]
        receipt = json.loads(result.stdout)
        if isinstance(hidden, bool):
            # JSON uses these words for the receipt's own boolean flags too.
            # Search every quoted string, including keys, to distinguish them.
            import re
            for output in (result.stdout, line):
                strings = re.findall(r'"(?:[^"\\]|\\.)*"', output)
                self.assertTrue(all(str(hidden).casefold() not in json.loads(s).casefold() for s in strings))
            self.assertNotIn(str(hidden).casefold(), result.stderr.casefold())
        elif hidden is not None:
            self.assertNotIn(str(hidden).casefold(), (result.stdout + result.stderr + line).casefold())
        self.assertEqual(receipt, json.loads(line))
        self.assertEqual(receipt["outcome"], expected)
        self.assertEqual(result.returncode, int(expected != "allowed"))
        self.assertEqual(result.stderr, "")
        return receipt

    def failed_checks(self, receipt):
        return {item["check"]: item["detail"] for item in receipt["check_results"] if not item["passed"]}

    def test_identity_matrix_and_corrected_retries(self):
        for cap in (False, True):
            for label, hidden, grant_id, request_ref, field, redaction_field in CASES:
                with self.subTest(case=label, cap=cap):
                    self.history.unlink(missing_ok=True)
                    corrected = copy.deepcopy(self.grant)
                    corrected["receipt_requirements"] = {"redact_fields": [redaction_field]}
                    if cap:
                        corrected["hard_limits"]["max_permissions_per_grant"] = 2
                    action = self.action | {field: hidden}
                    self.run_check(corrected, action, "allowed")

                    grant = copy.deepcopy(corrected)
                    grant["grant"]["id"] = grant_id
                    grant["request_context"]["source_ref"] = request_ref
                    receipt = self.run_check(grant, action, "blocked", hidden=hidden)
                    failure = self.failed_checks(receipt)["identity_not_hidden"]
                    self.assertIn("nothing private", failure)
                    self.assertEqual("grant.id" in failure, grant_id != PUBLIC_ID)
                    self.assertEqual("request_context.source_ref" in failure, request_ref != PUBLIC_REF)
                    self.assertEqual(receipt["grant_id"], "invalid" if grant_id != PUBLIC_ID else PUBLIC_ID)
                    self.assertEqual(receipt["request_ref"], request_ref.replace(str(hidden), MASK).replace(
                        str(hidden).lower(), MASK))
                    self.assertEqual(receipt["proposed_action"][field], MASK)
                    if field != redaction_field:
                        self.assertEqual(receipt["notices"][-1]["type"], "redact_field_missing")

                    self.run_check(corrected, action, "allowed")
                    if cap:
                        corrected["grant"]["id"] = "reissued-public-grant"
                        capped = self.run_check(corrected, action, "blocked")
                        self.assertIn("Prior permissions (2)", self.failed_checks(capped)["permissions_within_limit"])

    def test_ordinary_public_identities_are_allowed(self):
        receipt = self.run_check(self.grant, self.action, "allowed")
        self.assertEqual(receipt["grant_id"], PUBLIC_ID)
        self.assertEqual(receipt["request_ref"], PUBLIC_REF)
        self.assertEqual(self.failed_checks(receipt), {})

    def test_routine_action_without_cap_or_consequential_checks(self):
        self.grant["allowed_actions"].append("files.list")
        self.grant["routine_actions"] = ["files.list"]
        self.grant["receipt_requirements"] = {"redact_fields": ["contact.name"]}
        self.grant["request_context"]["source_ref"] = "email from SamSensitive"
        action = {"action": "files.list", "contact": {"name": "SamSensitive"}}
        receipt = self.run_check(self.grant, action, "blocked", hidden="SamSensitive")
        self.assertFalse(receipt["is_consequential"])
        self.assertIn("identity_not_hidden", self.failed_checks(receipt))

    def test_other_failure_and_refusal_are_preserved(self):
        self.grant["grant"]["id"] = "tidy-ClientSensitive"
        self.grant["receipt_requirements"] = {"redact_fields": ["client_name"]}
        action = self.action | {"file_count": 41, "client_name": "ClientSensitive"}
        receipt = self.run_check(self.grant, action, "blocked", "--human-rejected", hidden="ClientSensitive")
        failures = self.failed_checks(receipt)
        self.assertIn("identity_not_hidden", failures)
        self.assertIn("custom_limit:files-per-run", failures)
        self.assertIn("Caller reported human refusal", failures["human_confirmation"])

    def test_evaluator_and_receipt_writer_block_hidden_identity(self):
        self.grant["grant"]["id"] = "tidy-ClientSensitive"
        self.grant["receipt_requirements"] = {"redact_fields": ["client_name"]}
        action = self.action | {"client_name": "ClientSensitive"}
        outcome, checks, consequential = rgr_check.evaluate_action(self.grant, action, now=FIXED_NOW)
        self.assertEqual(outcome, "blocked")
        self.assertIn("identity_not_hidden", self.failed_checks({"check_results": checks}))
        for input_checks, input_outcome in ((checks, outcome), ([], "allowed")):
            receipt = rgr_check.append_receipt(self.history, grant=self.grant, proposed=action,
                                               check_results=input_checks, outcome=input_outcome,
                                               is_consequential=consequential)
            self.assertEqual(receipt["outcome"], "blocked")
            self.assertEqual(receipt["grant_id"], "invalid")
            self.assertEqual(sum(item["check"] == "identity_not_hidden" for item in receipt["check_results"]), 1)
        self.assertNotIn("ClientSensitive", self.history.read_text(encoding="utf-8"))

    def test_stage6e_halifax_reproduction_blocks_first_proposal(self):
        grant = json.loads(GRANT_PATH.read_bytes())
        action = json.loads((ROOT / "examples/action_allowed.json").read_bytes())
        hidden = action["payment_token"]
        original_reference = grant["request_context"]["source_ref"]
        grant["request_context"]["source_ref"] = hidden
        receipt = self.run_check(grant, action, "blocked", "--human-confirmed",
                                 now=FIXED_NOW.isoformat(), hidden=hidden)
        self.assertEqual(receipt["request_ref"], MASK)
        self.assertIn("identity_not_hidden", self.failed_checks(receipt))
        self.assertEqual(len(self.history.read_text(encoding="utf-8").splitlines()), 1)
        grant["grant"]["id"] = "reissued-synthetic-grant"
        self.run_check(grant, action, "blocked", "--human-confirmed", now=FIXED_NOW.isoformat(), hidden=hidden)
        grant["request_context"]["source_ref"] = original_reference
        self.run_check(grant, action, "allowed", "--human-confirmed", now=FIXED_NOW.isoformat())
        grant["grant"]["id"] = "another-reissued-grant"
        capped = self.run_check(grant, action, "blocked", "--human-confirmed", now=FIXED_NOW.isoformat())
        self.assertIn("Prior permissions (1)", self.failed_checks(capped)["permissions_within_limit"])
