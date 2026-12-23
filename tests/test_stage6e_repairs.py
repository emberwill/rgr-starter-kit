from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_receipt_and_lint_repairs import folder_grant, lint_cli
from test_release_regressions import ROOT, SAMPLES, cli, lint_file, load
from test_stage6e_action_mutations import CONFIRMED, replace_at
from test_v03_stage3_reconcile import receipt, stamp, work


def fields(value, path=()):
    if path:
        yield path, value
    if isinstance(value, dict):
        children = value.items()
    elif isinstance(value, list):
        children = enumerate(value)
    else:
        return
    for key, child in children:
        yield from fields(child, (*path, key))


class GrantRepairs(unittest.TestCase):
    def test_checker_and_linter_reject_unsupported_requirements(self):
        grant_name, action_name, now = SAMPLES[1]
        grant, action = load(grant_name), load(action_name)
        replacements = [
            (("rgr_version",), "0.2"),
            (("receipt_requirements", "format"), "csv"),
            (("receipt_requirements", "required_fields"), "outcome"),
            (("receipt_requirements", "required_fields"), ["mystery"]),
            (("receipt_requirements", "required_fields"), [8]),
            (("pre_commit_checks", 0, "condition"), "always"),
        ]
        required = [("grant", "version"), ("grant", "issued_by"), ("request_context", "source_ref")]
        replacements.extend((path, value) for path in required for value in ("", 55))
        for path, value in replacements + [(path, None) for path in required]:
            with self.subTest(path=path, value=value):
                changed = deepcopy(grant)
                if value is None:
                    del changed[path[0]][path[1]]
                else:
                    replace_at(changed, path, value)
                code, report = lint_file(json.dumps(changed), now)
                decision, _ = cli(changed, action, now, *CONFIRMED)
                self.assertEqual((code, decision["outcome"]), (2, "blocked"))
                detail = decision["check_results"][0]["detail"]
                self.assertEqual(detail, "; ".join(report["errors"]))
                self.assertIn(path[-1], detail)

    def test_stale_classifications_and_allow_forbid_conflicts_are_invalid(self):
        name, action_name, now = SAMPLES[0]
        for section in ("consequential_actions", "routine_actions", "forbidden_actions"):
            with self.subTest(section=section):
                grant, action = load(name), load(action_name)
                stale = "files.mve" if section != "forbidden_actions" else "files.move"
                grant.setdefault(section, []).append(stale)
                code, report = lint_file(json.dumps(grant), now)
                decision, _ = cli(grant, action, now)
                self.assertEqual((code, decision["outcome"]), (2, "blocked"))
                self.assertIn(stale, report["errors"][0])
                self.assertIn("files.move", report["errors"][0])

    def test_malformed_grant_fields_leave_reusable_history(self):
        for grant_name, action_name, now in SAMPLES:
            grant, action = load(grant_name), load(action_name)
            grant["hard_limits"]["max_permissions_per_grant"] = 2
            outcomes = Counter()
            with TemporaryDirectory() as directory:
                history = Path(directory) / "history.jsonl"
                first, _ = cli(grant, action, now, *CONFIRMED, path=history)
                self.assertEqual(first["outcome"], "allowed")
                seed = history.read_bytes()
                for path, current in fields(grant):
                    for wrong in (29, [29], {"bad": 29}, None, True):
                        if type(wrong) is type(current) or (type(current) is float and type(wrong) is int):
                            continue
                        with self.subTest(sample=grant_name, field=path, wrong=wrong):
                            history.write_bytes(seed)
                            changed = deepcopy(grant)
                            replace_at(changed, path, wrong)
                            bad, _ = cli(changed, action, now, *CONFIRMED, path=history)
                            retry, _ = cli(grant, action, now, *CONFIRMED, path=history)
                            capped, _ = cli(grant, action, now, *CONFIRMED, path=history)
                            counts = (bad["outcome"], retry["outcome"], capped["outcome"])
                            outcomes[counts] += 1
                            self.assertEqual(counts, ("blocked", "allowed", "blocked"))
                            self.assertIn("Prior permissions (2)", capped["check_results"][-1]["detail"])
                            if path == ("grant", "id"):
                                self.assertEqual(bad["grant_id"], "invalid")
                            self.assertTrue(history.read_bytes().startswith(seed))
            print(f"Wrong types, {grant_name}: {sum(outcomes.values())} cases "
                  f"{dict(sorted(outcomes.items()))}")

    def test_reserved_and_empty_grant_ids_are_rejected_with_readable_receipts(self):
        name, action_name, now = SAMPLES[0]
        for identifier in ("unknown", "invalid", "", " "):
            with self.subTest(identifier=identifier):
                grant = load(name)
                grant["grant"]["id"] = identifier
                decision, _ = cli(grant, load(action_name), now)
                self.assertEqual((decision["outcome"], decision["grant_id"]), ("blocked", "invalid"))
                self.assertIn("grant.id", decision["check_results"][0]["detail"])


class LintRepairs(unittest.TestCase):
    def test_quote_includes_wrapped_match_and_ends_at_sentence_or_paragraph(self):
        for request, quote in (
            ("Don't\ndelete anything. Move files.", "Don't\ndelete anything"),
            ("Don't delete anything\nMove files.", "Don't delete anything\nMove files"),
            ("Don't delete anything\r\n \r\nMove files.", "Don't delete anything"),
            ("Don't delete anything:\n\nkeep each copy. Move files.", "Don't delete anything:\n\nkeep each copy"),
        ):
            with self.subTest(request=request):
                grant, gap = folder_grant(request)
                _, output = lint_cli(grant, structured=True)
                finding = next(f for f in json.loads(output)["findings"]
                               if f["finding_id"] == "unmapped:prohibition")
                self.assertEqual(finding["coverage_quote"], quote)
                gap["covers_text"] = " ".join(quote.lower().split())
                self.assertEqual(lint_cli(grant)[0], 0)

    def test_unquoted_gap_cannot_cover_distinct_deadlines(self):
        grant, gap = folder_grant("Start at 11:00.")
        gap["covers_finding"] = "unmapped:deadline"
        del gap["covers_text"]
        for request, outcome, unresolved in (
            ("Start at 11:00.", 0, []),
            ("Start at 11:00 or 11:00.", 0, []),
            ("Start at 11:00 or 13:00.", 1, ["11:00", "13:00"]),
        ):
            with self.subTest(request=request):
                grant["request_context"]["verbatim_request"] = request
                code, output = lint_cli(grant, structured=True)
                self.assertEqual(code, outcome, output)
                findings = [f for f in json.loads(output)["findings"] if f["status"] == "unresolved"]
                self.assertEqual([f["matched_request"]["text"] for f in findings], unresolved)
                for finding in findings:
                    self.assertIn("quote each", finding["resolution_reason"].lower())
        gap["covers_text"] = ["11:00", "13:00"]
        self.assertEqual(lint_cli(grant)[0], 0)

    def test_expired_grant_and_stale_gap_are_notices(self):
        name, _, _ = SAMPLES[0]
        grant = load(name)
        grant["grant"]["expires_at"] = "2026-12-23T00:00:00Z"
        grant["known_gaps"][0]["review_date"] = "2026-12-23"
        code, report = lint_file(json.dumps(grant), "2026-12-25T00:00:00Z")
        self.assertEqual(code, 0)
        ids = {f["finding_id"] for f in report["findings"] if f["status"] == "notice"}
        self.assertTrue({"grant_expired", "gap_review_expired"} <= ids)


class ReconcileRepairs(unittest.TestCase):
    def run_records(self, approvals, starts, *args):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("approvals.jsonl", "work.jsonl")]
            for path, records in zip(paths, (approvals, starts)):
                path.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", "-S", "checks/rgr_reconcile.py", "--approvals", str(paths[0]),
                 "--work-log", str(paths[1]), "--now", stamp("09:30:00"), *args],
                cwd=ROOT, capture_output=True, encoding="utf-8",
            )

    def test_nested_redaction_preserves_visible_differences_without_leaking(self):
        secret = "a-private-work-label"
        for work_units, rec_units, category in (
            (None, None, "cant_tell"), (4, 4, "matched"), (4, 7, "different_scope"),
        ):
            with self.subTest(category=category):
                actual = {"private": {"label": secret}}
                approved = {"private": {"label": "[REDACTED]"}}
                if work_units is not None:
                    actual["private"]["units"] = work_units
                    approved["private"]["units"] = rec_units
                approvals = [receipt("09:10:00", scope=approved)]
                starts = [work("09:12:00", scope=actual)]
                result = self.run_records(approvals, starts, "--json")
                self.assertEqual(result.returncode, int(category != "matched"), result.stdout)
                item, = json.loads(result.stdout)["items"][category]
                detail = item if category == "matched" else item["candidates"][0]
                self.assertEqual(detail["not_comparable_redacted"], ["private.label"])
                if category == "different_scope":
                    self.assertEqual(detail["differences"]["private.units"], {"work_value": 4, "receipt_value": 7})
                self.assertNotIn(secret, result.stdout)
                self.assertNotIn(secret, self.run_records(approvals, starts).stdout)

    def test_clearance_reused_for_two_starts_has_notice(self):
        approvals = [receipt("09:10:00")]
        starts = [work("09:12:00"), work("09:13:00")]
        result = self.run_records(approvals, starts, "--json")
        self.assertEqual(result.returncode, 0)
        notice, = json.loads(result.stdout)["notices"]
        self.assertEqual(notice["matched_starts"], 2)
        self.assertIn("2 starts", self.run_records(approvals, starts).stdout)

    def test_other_candidate_cannot_echo_a_masked_work_value(self):
        secret = "payroll-privacy-sample"
        approvals = [
            receipt("09:08:00", scope={"units": 2, "private": {"label": "[REDACTED]"}}),
            receipt("09:10:00", scope={"units": 2, "private": {"label": "another-label"}}),
        ]
        starts = [work("09:12:00", scope={"units": 4, "private": {"label": secret}})]
        result = self.run_records(approvals, starts, "--json")
        self.assertEqual(result.returncode, 1)
        item, = json.loads(result.stdout)["items"]["different_scope"]
        self.assertEqual(item["candidates"][1]["differences"]["units"], {"work_value": 4, "receipt_value": 2})
        self.assertNotIn(secret, result.stdout)
        self.assertNotIn(secret, self.run_records(approvals, starts).stdout)

    def test_action_alone_does_not_resolve_scope(self):
        approvals = [receipt("09:10:00", scope={"private": {"label": "[REDACTED]"}})]
        starts = [work("09:12:00", scope={"private": {"label": "private-sample"}}, action="other.run")]
        result = self.run_records(approvals, starts, "--json")
        self.assertEqual(result.returncode, 1)
        item, = (row for row in json.loads(result.stdout)["items"]["cant_tell"] if "work" in row)
        self.assertEqual(item["candidates"][0]["compared_keys"], ["action"])

    def test_parent_mask_also_protects_nested_diagnostics(self):
        secret = "private-value-inside-masked-parent"
        approvals = [
            receipt("09:08:00", scope={"units": 2, "private": "[REDACTED]"}),
            receipt("09:10:00", scope={"units": 2, "private": {"label": "another-label"}}),
        ]
        starts = [work("09:12:00", scope={"units": 4, "private": {"label": secret}})]
        self.assertNotIn(secret, self.run_records(approvals, starts, "--json").stdout)

    def test_unselected_clearance_search_respects_masks_from_same_job(self):
        secret = "shared-private-sample"
        approvals = [
            receipt("09:08:00", scope={"units": 2, "private": {"label": secret}}),
            receipt("09:10:00", scope={"units": 2, "private": {"label": "[REDACTED]"}}),
        ]
        starts = [work("09:12:00", scope={"units": 2, "private": {"label": secret}})]
        for flags in ((), ("--json",)):
            self.assertNotIn(secret, self.run_records(approvals, starts, *flags).stdout)

    def test_list_with_a_masked_value_is_not_comparable_as_a_whole(self):
        secret = "private-list-member"
        approvals = [receipt("09:10:00", scope={"labels": ["[REDACTED]"]})]
        starts = [work("09:12:00", scope={"labels": [secret]})]
        result = self.run_records(approvals, starts, "--json")
        self.assertNotIn(secret, result.stdout)
        item, = json.loads(result.stdout)["items"]["cant_tell"]
        self.assertEqual(item["candidates"][0]["not_comparable_redacted"], ["labels"])


class DraftReplay(unittest.TestCase):
    def test_draft_runs_without_ledger_adoption(self):
        ledger = ROOT / "ratchet/LEDGER.jsonl"
        before = ledger.read_bytes()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for group in ("defect", "clean"):
                (root / group).mkdir()
            fixture = {"id": "draft-files", "kind": "lint", "source": "synthetic", "why": "Test a draft.",
                       "request": "Never delete the reports.", "must_include": ["unmapped:prohibition"]}
            path = root / "defect/case.json"
            draft = [sys.executable, "-B", "-S", "checks/rgr_ratchet.py", "replay", "--draft", str(root)]
            for expected in (0, 1, 2):
                if expected == 1:
                    fixture["request"] = "Move the reports."
                elif expected == 2:
                    del fixture["request"]
                path.write_text(json.dumps(fixture), encoding="utf-8")
                result = subprocess.run(draft, cwd=ROOT, capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected != 2:
                    self.assertIn("draft", result.stdout.lower())
            fixture["request"] = "Never delete the reports."
            path.write_text(json.dumps(fixture), encoding="utf-8")
            result = subprocess.run(draft + ["--json"], cwd=ROOT, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["draft"])
        self.assertEqual(ledger.read_bytes(), before)
