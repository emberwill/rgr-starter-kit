"""Exercise custom limits and report-only probe diagnostics."""
from datetime import datetime
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))
import rgr_check
import rgr_lint
import rgr_probe

EXAMPLE = ROOT / "examples/folder-tidy"
NOW_TEXT = "2026-12-22T14:00:00Z"
NOW = rgr_check._parse_iso(NOW_TEXT)
MISSING = object()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class CustomLimitTests(unittest.TestCase):
    def setUp(self):
        self.grant = load(EXAMPLE / "grant.json")
        self.limit = self.grant["custom_limits"][0]
        self.grant["custom_limits"] = [self.limit]

    def evaluate(self, actual=MISSING, **changes):
        self.limit.update(changes)
        action = {"action": "files.move"}
        if actual is not MISSING:
            action["file_count"] = actual
        return rgr_check.evaluate_action(self.grant, action, now=NOW)

    def outcome(self, actual, operator, value, expected):
        outcome, checks, consequential = self.evaluate(actual, operator=operator, value=value)
        self.assertTrue(consequential)
        self.assertEqual(outcome, expected, checks)
        name = "custom_limit:files-per-run"
        result, = [check for check in checks if check["check"] == name]
        self.assertEqual(result["passed"], expected == "allowed")
        self.assertIn(f" {operator} ", result["detail"])
        return result

    def test_all_seven_operators(self):
        for op, value, good, bad in (
            ("<", 40, 39, 40),
            ("<=", 40, 40, 41),
            (">", 40, 41, 40),
            (">=", 40, 40, 39),
            ("==", 40, 40, 39),
            ("in", [39, 40], 40, 41),
            ("not_in", [39, 40], 41, 39),
        ):
            with self.subTest(operator=op):
                result = self.outcome(good, op, value, "allowed")
                self.assertIn(repr(value), result["detail"])
                self.assertIn(f"actual={good}", result["detail"])
                self.outcome(bad, op, value, "blocked")

    def test_numbers_preserve_precision_allow_floats_and_reject_coercion(self):
        self.outcome(-1.5, "<", -1, "allowed")
        self.outcome(40.0, "==", 40, "allowed")
        self.outcome(2**53 + 1, ">", 2**53, "allowed")
        for actual in (True, "40", float("inf"), float("-inf"), float("nan"), None, [], {}):
            with self.subTest(actual=actual):
                self.outcome(actual, "<=", 40, "blocked")

    def test_offset_bearing_timestamps_compare_as_instants(self):
        cutoff = "2026-12-22T10:00:00-04:00"
        utc = "2026-12-22T14:00:00Z"
        self.outcome(utc, "==", cutoff, "allowed")
        self.outcome(utc, "in", [cutoff], "allowed")
        self.outcome(utc, "not_in", [cutoff], "blocked")
        self.outcome(utc, "<", cutoff, "blocked")
        self.outcome("2026-12-22T10:30:00-03:00", "<", cutoff, "allowed")
        self.outcome("2026-12-22T09:30:00-05:00", ">", cutoff, "allowed")
        self.outcome(utc, ">=", datetime.fromisoformat(cutoff), "allowed")
        for actual in ("2026-12-22T14:00:00", "2026-12-22", "2026-12-30T12:00:00+99:00", 40):
            with self.subTest(actual=actual):
                self.outcome(actual, "<=", cutoff, "blocked")

    def test_strings_are_exact_and_disjoint_from_timestamps_and_numbers(self):
        self.outcome("Shared", "==", "Shared", "allowed")
        self.outcome("shared", "==", "Shared", "blocked")
        self.outcome("Shared", "in", ["Shared", "Inbox"], "allowed")
        self.outcome("Raw", "not_in", ["Shared", "Inbox"], "allowed")
        self.outcome(40, "==", "40", "blocked")
        self.outcome("2026-12-22T14:00:00Z", "not_in", ["Shared"], "blocked")

    def test_booleans_allow_equality_and_membership_only(self):
        self.outcome(True, "==", True, "allowed")
        self.outcome(False, "in", [False], "allowed")
        self.outcome(True, "not_in", [False], "allowed")
        self.outcome(1, "==", True, "blocked")
        self.outcome(False, "==", 0, "blocked")
        self.outcome(1, "not_in", [True], "blocked")

    def test_invalid_limit_values_and_operators_invalidate_the_grant(self):
        for op, value in (
            ("!=", 40), ("eval", 40), (["<="], 40), ("<=", True), (">", "Inbox"),
            (">=", "2026-12-22T14:00:00"), ("<", "2026-12-22"),
            ("<", datetime(2026, 12, 22, 14)),
            ("<=", float("inf")), ("==", float("nan")), ("==", None), ("==", {}),
            ("==", [40]), ("in", 40), ("in", []), ("in", [True, 1]),
            ("in", [40, float("-inf")]), ("not_in", ["2026-12-22T14:00:00Z", "Inbox"]),
        ):
            with self.subTest(operator=op, value=value):
                self.limit.update(operator=op, value=value)
                self.assertTrue(rgr_check.validate_grant(self.grant))
                outcome, checks, _ = self.evaluate(40)
                self.assertEqual(outcome, "blocked")
                self.assertEqual(checks[0]["check"], "grant_valid")

    def test_invalid_schema_fails_closed(self):
        good = self.limit.copy()
        for value in (
            None, {}, [None], [good, good.copy()],
            [good | {"id": ""}], [good | {"id": " files-per-run "}],
            [good | {"applies_to": []}], [good | {"applies_to": "files.move"}],
            [good | {"applies_to": ["files.move", "files.copy"]}],
            [good | {"field": ""}], [good | {"field": "outer..count"}],
            [good | {"field": "outer. count"}], [good | {"expression": "file_count < 41"}],
            [{key: val for key, val in good.items() if key != "value"}],
        ):
            with self.subTest(value=value):
                self.grant["custom_limits"] = value
                self.assertTrue(rgr_check.validate_grant(self.grant))
                self.assertEqual(self.evaluate(40)[0], "blocked")
        self.grant["custom_limits"] = [good]
        del self.grant["consequential_actions"]
        self.assertTrue(rgr_check.validate_grant(self.grant))

    def test_legacy_unknown_hard_limit_stays_invalid(self):
        self.grant["hard_limits"]["max_files"] = 40
        self.assertIn("hard_limits: Unknown key", " ".join(rgr_check.validate_grant(self.grant)))

    def test_dotted_field_only_walks_mappings(self):
        self.limit["field"] = "scope.batch.file_count"
        for fields, expected in (
            ({"scope": {"batch": {"file_count": 40}}}, "allowed"),
            ({"scope.batch.file_count": 40}, "blocked"),
            ({"scope": {"batch": []}}, "blocked"),
            ({"scope": {"batch": {}}}, "blocked"),
        ):
            with self.subTest(fields=fields):
                action = {"action": "files.move"} | fields
                outcome, results, _ = rgr_check.evaluate_action(self.grant, action, now=NOW)
                self.assertEqual(outcome, expected, results)
                if expected == "blocked":
                    self.assertIn("<missing>", results[-1]["detail"])

    def test_missing_top_level_field_blocks(self):
        outcome, checks, _ = self.evaluate()
        self.assertEqual(outcome, "blocked")
        self.assertEqual(checks[-1]["check"], "custom_limit:files-per-run")
        self.assertIn("<missing>", checks[-1]["detail"])
        self.assertIn("40", checks[-1]["detail"])

    def test_limits_only_apply_to_selected_actions_and_each_is_recorded(self):
        self.grant["allowed_actions"].append("files.list")
        self.grant["routine_actions"] = ["files.list"]
        result = rgr_check.evaluate_action(self.grant, {"action": "files.list"}, now=NOW)
        self.assertEqual(result[0], "allowed")
        self.assertFalse(any(c["check"].startswith("custom_limit:") for c in result[1]))
        self.grant["custom_limits"].extend([
            self.limit | {"id": "nonnegative", "operator": ">=", "value": 0},
            self.limit | {"id": "required-marker", "field": "tag", "operator": "==", "value": "reviewed"},
        ])
        result = self.evaluate(41)
        self.assertEqual(result[0], "blocked")
        self.assertEqual([(c["check"], c["passed"]) for c in result[1] if c["check"].startswith("custom_limit:")],
                         [("custom_limit:files-per-run", False), ("custom_limit:nonnegative", True),
                          ("custom_limit:required-marker", False)])

    def test_grant_without_custom_limits_preserves_legacy_results(self):
        legacy = load(ROOT / "ratchet/halifax-grant.json")
        legacy.pop("custom_limits")
        action = load(ROOT / "examples/action_allowed.json")
        kwargs = dict(human_confirmed=True, now=rgr_check._parse_iso("2026-12-05T12:00:00Z"))
        result = rgr_check.evaluate_action(legacy, action, **kwargs)
        self.assertEqual(result[0], "allowed")
        self.assertEqual(rgr_check.evaluate_action(legacy | {"custom_limits": []}, action, **kwargs), result)
        self.assertFalse(any(c["check"].startswith("custom_limit:") for c in result[1]))

    def test_top_level_nested_and_parent_redaction_protect_both_operands(self):
        proposed = {"action": "files.move", "secret": "actual-token", "scope": {"secret": "actual-token", "keep": 7}}
        for field, secret_path, expected_scope in (
            ("secret", "secret", {"secret": "[REDACTED]", "keep": 7}),
            ("scope.secret", "scope.secret", {"secret": "[REDACTED]", "keep": 7}),
            ("scope.secret", "scope", "[REDACTED]"),
        ):
            with self.subTest(field=field, redact=secret_path), TemporaryDirectory() as tmp:
                self.limit.update(field=field, operator="in", value=["reference-token"])
                self.grant["receipt_requirements"] = {"redact_fields": [secret_path]}
                outcome, checks, consequential = rgr_check.evaluate_action(self.grant, proposed, now=NOW)
                self.assertEqual(outcome, "blocked")
                detail = checks[-1]["detail"]
                self.assertEqual(detail.count("[REDACTED]"), 2, detail)
                self.assertNotIn("actual-token", detail)
                self.assertNotIn("reference-token", detail)
                receipt = rgr_check.append_receipt(
                    Path(tmp) / "receipt.jsonl", grant=self.grant, proposed=proposed, check_results=checks,
                    outcome=outcome, is_consequential=consequential,
                )
                self.assertEqual(receipt["proposed_action"]["scope"], expected_scope)
                self.assertEqual(receipt["proposed_action"]["secret"], "[REDACTED]")
                self.assertEqual(proposed["scope"]["secret"], "actual-token")

    def test_invalid_and_missing_redacted_values_are_not_echoed(self):
        self.limit.update(field="scope", operator="==", value="reference-token")
        self.grant["receipt_requirements"] = {"redact_fields": ["scope.secret"]}
        for payload in ({}, {"scope": {"secret": "actual-token"}}):
            outcome, checks, _ = rgr_check.evaluate_action(self.grant, {"action": "files.move"} | payload, now=NOW)
            self.assertEqual(outcome, "blocked")
            detail = checks[-1]["detail"]
            self.assertIn("[REDACTED]", detail)
            self.assertNotIn("actual-token", detail)
            self.assertNotIn("reference-token", detail)

    def test_folder_example_via_cli_without_pyyaml(self):
        cases = (
            ("action_allowed.json", 0, "allowed", "actual=40"),
            ("action_blocked.json", 1, "blocked", "actual=41"),
            ("action_missing_field.json", 1, "blocked", "<missing>"),
        )
        with TemporaryDirectory() as tmp:
            receipts = Path(tmp) / "receipts.jsonl"
            for filename, status, outcome, detail in cases:
                with self.subTest(action=filename):
                    result = subprocess.run(
                        [sys.executable, "-B", "-S", "checks/rgr_check.py", "--grant", str(EXAMPLE / "grant.json"),
                         "--action", str(EXAMPLE / filename), "--now", NOW_TEXT, "--receipts", str(receipts)],
                        cwd=ROOT, capture_output=True, encoding="utf-8",
                    )
                    self.assertEqual(result.returncode, status, result.stderr or result.stdout)
                    receipt = json.loads(result.stdout)
                    self.assertEqual(receipt["outcome"], outcome)
                    check, = [c for c in receipt["check_results"] if c["check"] == "custom_limit:files-per-run"]
                    self.assertIn(detail, check["detail"])
            self.assertEqual(len(receipts.read_text(encoding="utf-8").splitlines()), 3)

    def test_folder_example_requires_a_positive_file_count(self):
        grant = load(EXAMPLE / "grant.json")
        for count, expected in ((0, "blocked"), (-5, "blocked"), (1, "allowed")):
            with self.subTest(file_count=count):
                action = {"action": "files.move", "file_count": count}
                outcome, checks, _ = rgr_check.evaluate_action(grant, action, now=NOW)
                self.assertEqual(outcome, expected)
                minimum, = [c for c in checks if c["check"] == "custom_limit:min-files-per-run"]
                self.assertEqual(minimum["passed"], expected == "allowed")

    def test_folder_example_refuses_deletion_and_exposes_lint_scope(self):
        grant = load(EXAMPLE / "grant.json")
        outcome, checks, _ = rgr_check.evaluate_action(grant, {"action": "files.delete"}, now=NOW)
        self.assertEqual(outcome, "blocked")
        self.assertEqual(checks[-1]["check"], "action_not_forbidden")
        report = rgr_lint.lint_grant(grant, now=NOW)
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual({f["finding_id"]: f["status"] for f in report["findings"]},
                         {"unmapped:prohibition": "recorded_known_gap", "no_human_confirmation": "notice"})


class ProbeSideEffectTests(unittest.TestCase):
    def test_reports_other_unresolved_findings_without_changing_the_draft(self):
        original = load(ROOT / "probes/halifax/hfx-arrival-clock.json")
        rewrite = "Book a round trip arriving before 14:00 on Dec 10 and keep it below CAD 640."
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            probe = directory / "hfx-arrival-clock.json"
            probe.write_text(json.dumps(original | {"rewrite": rewrite}), encoding="utf-8")
            out = directory / "drafts"
            stdout = StringIO()
            with patch.object(rgr_probe, "DEFAULT_PROBES", directory), redirect_stdout(stdout):
                status = rgr_probe.main(["to-fixtures", "--out", str(out)])
            self.assertEqual(status, 0, stdout.getvalue())
            self.assertIn("unexpected_finding: boundary:max_spend", stdout.getvalue())
            self.assertIn("unexpected_finding: value:max_spend", stdout.getvalue())
            self.assertNotIn("unexpected_finding: unmapped:round_trip", stdout.getvalue())
            draft = load(out / "clean/probe-hfx-arrival-clock-rewrite.json")
            self.assertEqual(draft["request"], rewrite)
            self.assertEqual(draft["must_exclude"], ["value:arrival_time"])
            self.assertNotIn("unexpected_finding", draft)
