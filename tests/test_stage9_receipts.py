"""Regression tests for receipt, reconciliation and lint reporting."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_v03_stage3_reconcile as reconcile_tests
from test_v03_stage3_reconcile import receipt, stamp, work


ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-12-22T14:00:00Z"
FOLDER = ROOT / "examples/folder-tidy"
CLAIMED = "human_confirmation_claimed"


class Stage9ReconcileTests(unittest.TestCase):
    def report(self, *args, **kwargs):
        return reconcile_tests.ReconcileTests().report(*args, **kwargs)

    def test_routine_with_consequential_work_and_without(self):
        read = receipt("09:11:01", is_consequential=False,
                       proposed_action={"action": "test.read", "units": 2})
        read_start = work("09:11:00", action="test.read", work_id="read")
        allowed = receipt("09:10:00")
        run_start = work("09:12:00", work_id="run")
        for approvals, starts in (([read], [read_start]), ([allowed, read], [run_start, read_start])):
            with self.subTest(approvals=len(approvals)):
                data = self.report(approvals, starts, "--skew-seconds", "1", code=0)
                item, = data["items"]["routine"]
                self.assertEqual(item["work"]["work_id"], "read")
                self.assertEqual(item["compared_keys"], ["action", "units"])
                self.assertEqual(data["totals"]["clearances"]["total"], len(approvals) - 1)

    def test_routine_requires_timely_allowed_matching_receipt(self):
        read = receipt("09:11:00", is_consequential=False)
        start = work("09:11:00")
        controls = (
            (dict(request_ref="other"), start, "no_clearance_found"),
            (dict(grant_id="other"), start, "no_clearance_found"),
            (dict(outcome="blocked"), start, "no_clearance_found"),
            (dict(timestamp=stamp("09:11:00.100")), work("09:11:00.000"), "no_clearance_found"),
            (dict(timestamp=stamp("09:11:01")), start, "no_clearance_found"),
            ({}, work("09:11:00", action="test.read"), "no_clearance_found"),
            ({}, work("09:11:00", scope={"units": 3}), "no_clearance_found"),
            ({}, work("09:11:00", scope={}), "cant_tell"),
        )
        for changes, logged, category in controls:
            with self.subTest(changes=changes, logged=logged):
                data = self.report([read | changes], [logged])
                self.assertEqual(len(data["items"][category]), 1)
                self.assertFalse(data["items"].get("routine"))
                self.assertEqual(data["notices"], [])

    def test_consequential_records_take_precedence(self):
        read = receipt("09:10:00", is_consequential=False)
        start = work("09:11:00")
        cases = (
            (receipt("09:10:30"), "matched", 0),
            (receipt("09:11:10"), "cleared_late", 1),
            (receipt("09:10:30", scope={"units": 3}), "different_scope", 1),
            (receipt("09:10:30", outcome="blocked"), "no_clearance_found", 1),
            (receipt("09:10:30", scope={"units": "[REDACTED]"}), "cant_tell", 1),
        )
        for decision, category, code in cases:
            with self.subTest(category=category):
                data = self.report([read, decision], [start], code=code)
                self.assertEqual(len(data["items"][category]), 1)
                self.assertFalse(data["items"].get("routine"))

    def test_whole_second_match_carries_notice_even_with_skew(self):
        for tolerance in ("0", "1"):
            with self.subTest(skew=tolerance):
                data = self.report([receipt("09:11:00.100")],
                                   [work("09:11:00", started_at="2026-12-10T13:11:00Z")],
                                   "--skew-seconds", tolerance, code=0)
                self.assertEqual(len(data["items"]["matched"]), 1)
                notice, = data["notices"]
                self.assertIn("which came first", notice["message"])

    def test_six_whole_second_starts_match_with_notices(self):
        approvals, starts = [], []
        for action, consequential, seconds in (("files.mkdir", False, (10, 12, 14)),
                                                ("files.move", True, (11, 13, 15))):
            for second in seconds:
                scope = {"path": f"forms/{second}"}
                approvals.append(receipt(f"09:11:{second}.955", is_consequential=consequential,
                                         proposed_action={"action": action, **scope}))
                starts.append(work(f"09:11:{second}", action=action, scope=scope, work_id=f"start-{second}"))

        report = self.report(approvals, starts, code=0)
        self.assertEqual(len(report["items"]["routine"]), 3)
        self.assertEqual(len(report["items"]["matched"]), 3)
        self.assertEqual(report["totals"]["clearances"]["total"], 3)
        self.assertEqual({notice["work"]["work_id"] for notice in report["notices"]},
                         {start["work_id"] for start in starts})
        self.assertEqual(len(report["notices"]), 6)
        self.assertEqual(len({notice["message"] for notice in report["notices"]}), 1)
        self.assertIn("which came first", report["notices"][0]["message"])

    def test_fraction_and_later_second_still_report_late(self):
        for cleared, started in (("09:11:00.100", "09:11:00.000"),
                                 ("09:11:01", "09:11:00")):
            with self.subTest(started=started):
                data = self.report([receipt(cleared)], [work(started)])
                self.assertEqual(len(data["items"]["cleared_late"]), 1)
                self.assertEqual(data["notices"], [])

    def test_now_defaults_to_current_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            approvals, starts = Path(tmp) / "approvals.jsonl", Path(tmp) / "work.jsonl"
            approvals.write_text(json.dumps(receipt("09:10:00")), encoding="utf-8")
            starts.write_text(json.dumps(work("09:11:00")), encoding="utf-8")
            result = subprocess.run([sys.executable, "checks/rgr_reconcile.py", "--approvals", str(approvals),
                                     "--work-log", str(starts), "--json"], cwd=ROOT, capture_output=True,
                                    encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["items"]["matched"]), 1)


class Stage9CheckerAndLintTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.grant = json.loads((FOLDER / "grant.json").read_bytes())
        self.gate = {"name": "human_confirmation", "applies_to": ["files.move"],
                     "condition": "always", "on_failure": "fail_closed"}

    def run_tool(self, tool, grant, *args, code):
        path = self.scratch / "grant.json"
        path.write_text(json.dumps(grant), encoding="utf-8")
        result = subprocess.run([sys.executable, "checks/" + tool + ".py", "--grant", str(path),
                                 "--now", NOW, *args], cwd=ROOT, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def check(self, action="action_allowed.json", flag=None, *, code):
        history = self.scratch / "receipts.jsonl"
        result = self.run_tool("rgr_check", self.grant, "--action", str(FOLDER / action),
                               "--receipts", str(history), *([flag] if flag else []), code=code)
        self.assertEqual(result, json.loads(history.read_bytes().splitlines()[-1]))
        return result

    def test_claim_notice_for_allowed_blocked_and_error_receipts(self):
        for action, outcome, code in (("action_allowed.json", "allowed", 0),
                                      ("action_blocked.json", "blocked", 1),
                                      ("missing.json", "error", 1)):
            with self.subTest(outcome=outcome):
                control = self.check(action, code=code)
                claimed = self.check(action, "--human-confirmed", code=code)
                self.assertEqual(claimed["outcome"], outcome)
                self.assertEqual(claimed["check_results"], control["check_results"])
                self.assertEqual([n for n in claimed["notices"] if n["type"] != CLAIMED], control["notices"])
                self.assertEqual(sum(n["type"] == CLAIMED for n in claimed["notices"]), 1)

    def test_actual_rule_evaluation_supersedes_claim_notice(self):
        self.grant["pre_commit_checks"] = [self.gate]
        for condition, detail in (("always", "Caller reported human approval"),
                                  ("spend > 5", "Cannot evaluate spend condition")):
            with self.subTest(condition=condition):
                self.gate["condition"] = condition
                result = self.check(flag="--human-confirmed", code=int(condition != "always"))
                self.assertNotIn(CLAIMED, [n["type"] for n in result["notices"]])
                self.assertTrue(any(check["check"] == "human_confirmation" and detail in check["detail"]
                                    for check in result["check_results"]))
        result = self.check("action_blocked.json", "--human-confirmed", code=1)
        self.assertIn(CLAIMED, [n["type"] for n in result["notices"]])

    def test_refusal_is_still_recorded_without_confirmation_rule(self):
        result = self.check(flag="--human-rejected", code=1)
        self.assertEqual(result["outcome"], "human_rejected")
        self.assertIn("human_confirmation", [check["check"] for check in result["check_results"]])
        self.assertNotIn(CLAIMED, [n["type"] for n in result["notices"]])

    def test_lint_notice_identifies_each_ungated_consequential_action(self):
        folder_report = self.run_tool("rgr_lint", self.grant, "--json", code=0)
        report = [finding for finding in folder_report["findings"]
                  if finding["finding_id"] == "no_human_confirmation"]
        self.assertEqual(len(report), 1)
        self.assertIn("files.move", report[0]["message"])

        self.grant["allowed_actions"] += ["files.scan", "files.copy", "files.read"]
        self.grant["consequential_actions"] += ["files.scan", "files.copy"]
        self.grant["routine_actions"] = ["files.read"]
        self.grant["pre_commit_checks"] = [self.gate | {"applies_to": [" files.copy "], "condition": "spend > 5"}]
        gap = copy.deepcopy(self.grant["known_gaps"][0])
        self.grant["known_gaps"].append(gap | {"id": "gap-trying-to-cover-notice",
                                              "covers_finding": "no_human_confirmation"})
        report = self.run_tool("rgr_lint", self.grant, "--json", code=0)
        notices = [finding for finding in report["findings"] if finding["finding_id"] == "no_human_confirmation"]
        self.assertEqual(len(notices), 2)
        for action in ("files.move", "files.scan"):
            notice, = [finding for finding in notices if action in finding["message"]]
            self.assertEqual(notice["status"], "notice")
            self.assertIsNone(notice.get("covering_gap"))
        self.assertTrue(any(f["status"] == "recorded_known_gap" for f in report["findings"]))


if __name__ == "__main__":
    unittest.main()
