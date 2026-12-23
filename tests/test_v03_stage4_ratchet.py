"""Test the fixture runner and ledger with standard-library inputs."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))
import rgr_ratchet as ratchet
from rgr_check import _load_structured


def lint_fixture(**changes):
    return {
        "id": "lint-prohibition", "kind": "lint", "why": "An explicit prohibition.",
        "source": "test", "added_in": "R001", "request": "No red-eyes",
        "must_include": ["unmapped:prohibition"], **changes,
    }


def check_fixture(**changes):
    return {
        "id": "check-arrival", "kind": "check", "why": "An arrival at the deadline.",
        "source": "test", "added_in": "R001", "now": "2026-12-05T12:00:00Z",
        "human_confirmed": True, "action_overrides": {"arrival_time": "2026-12-10T14:00:00-04:00"},
        "expected_outcome": "blocked", "expected_failing_check": "arrival_before_deadline", **changes,
    }


class RatchetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for group in ("defect", "clean"):
            (self.root / group).mkdir()

    def put(self, group, data, name=None):
        path = self.root / group / (name or data["id"] + ".json")
        path.write_text(json.dumps(data), encoding="utf-8")

    def example_fixtures(self):
        self.put("defect", lint_fixture())
        self.put("defect", check_fixture())
        kwargs = {"id": "check-old-boundary", "expected_outcome": "allowed",
                  "grant_overrides": {"hard_limits.arrival_latest_operator": "<="}}
        legacy = check_fixture(**kwargs)
        del legacy["expected_failing_check"]
        self.put("clean", legacy)
        self.put("clean", lint_fixture(
            id="lint-covered", request="A round trip", must_include=[],
            must_record={"unmapped:round_trip": "gap-return-leg"},
        ))

    def run_examples(self):
        fixtures = ratchet.load_fixtures(self.root)
        return ratchet.replay(fixtures)

    def cli(self, *args):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = ratchet.main(list(args))
        return status, output.getvalue(), errors.getvalue()

    def test_rejects_bad_kinds_and_missing_fields(self):
        invalid = [
            (lint_fixture(kind=[]), "kind"),
            (lint_fixture(kind="other"), "kind"),
            ({k: v for k, v in lint_fixture().items() if k != "source"}, "source"),
            (lint_fixture(request=""), "request"),
            (lint_fixture(must_include=[]), "expectation"),
            (lint_fixture(must_include="unmapped:prohibition"), "must_include"),
            (lint_fixture(must_exclude=["unmapped:prohibition"]), "contradict"),
            (check_fixture(human_confirmed=1), "human_confirmed"),
            (check_fixture(now="2026-12-05"), "now"),
            (check_fixture(action={"action": "flights.book"}), "action"),
            (check_fixture(expected_outcome=[]), "expected_outcome"),
        ]
        for fixture, error in invalid:
            with self.subTest(fixture=fixture):
                self.put("defect", fixture, "bad.json")
                with self.assertRaisesRegex(ValueError, error):
                    ratchet.load_fixtures(self.root)

    def test_rejects_duplicate_ids_even_across_groups(self):
        self.put("defect", lint_fixture())
        self.put("clean", lint_fixture(), "other.json")
        with self.assertRaisesRegex(ValueError, "duplicate.*lint-prohibition"):
            ratchet.load_fixtures(self.root)

    def test_overrides_copy_nested_values_and_reject_invalid_paths(self):
        base = {"hard_limits": {"operator": "<", "airports": ["YHZ"]}}
        updates = {"hard_limits.operator": "<=", "hard_limits.airports": ["YUL"]}
        actual = ratchet.apply_overrides(base, updates)
        self.assertEqual(actual, {"hard_limits": {"operator": "<=", "airports": ["YUL"]}})
        self.assertEqual(base, {"hard_limits": {"operator": "<", "airports": ["YHZ"]}})
        actual["hard_limits"]["airports"].append("YTZ")
        self.assertEqual(updates["hard_limits.airports"], ["YUL"])
        for wrong in ({"hard_limits.typo": 1}, {"hard_limits..operator": 1},
                      {"hard_limits.operator.subkey": 1},
                      {"hard_limits.operator": "<=", "hard_limits": {}}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                ratchet.apply_overrides(base, wrong)

    def test_both_kinds_and_replay_counts_are_order_independent(self):
        self.example_fixtures()
        fixtures = ratchet.load_fixtures(self.root)
        report = ratchet.replay(fixtures)
        self.assertEqual(ratchet.replay(reversed(fixtures)), report)
        self.assertEqual(report["summary"], {
            "defect": {"passed": 2, "total": 2, "failures": []},
            "clean": {"passed": 2, "total": 2, "failures": []},
        })
        by_id = {result["id"]: result for result in report["results"]}
        self.assertEqual(by_id["check-arrival"]["observed"], {
            "outcome": "blocked", "failing_checks": ["arrival_before_deadline"],
        })
        self.assertEqual(by_id["lint-covered"]["observed"]["findings"][0]["covering_gap"], "gap-return-leg")

    def test_check_explicit_action_uses_confirmation_flag(self):
        explicit = check_fixture(
            human_confirmed=False,
            action={"action": "flights.book", "spend": 540, "currency": "CAD", "refundable": True,
                    "arrival_time": "2026-12-10T11:30:00-04:00", "airport": "YHZ"},
            expected_outcome="approval_missing", expected_failing_check="human_confirmation",
        )
        del explicit["action_overrides"]
        self.put("defect", explicit)
        self.assertTrue(self.run_examples()["results"][0]["passed"])

    def test_lint_unresolved_and_absent_expectations_treat_covered_findings_differently(self):
        for condition in ("must_include", "must_exclude"):
            self.put("defect", lint_fixture(request="A round trip", must_include=[]) | {condition: ["unmapped:round_trip"]})
            self.assertFalse(self.run_examples()["results"][0]["passed"])

    def test_compare_surfaces_clean_regression_first_and_distinguishes_new_cases(self):
        self.example_fixtures()
        self.put("defect", lint_fixture(id="fixed", request="Book it by phone"))
        old = self.run_examples()
        self.put("defect", lint_fixture(id="fixed"))
        self.put("defect", lint_fixture(id="new", request="Book it by phone"))
        self.put("clean", lint_fixture(
            id="lint-covered", must_include=[], must_exclude=["unmapped:prohibition"],
        ))
        new = self.run_examples()
        changes = ratchet.compare(old, new)
        self.assertEqual(changes["newly_failing"], ["lint-covered"])
        self.assertEqual(changes["newly_passing"], ["fixed"])
        self.assertEqual(changes["new_fixtures"], ["new"])
        self.assertEqual(new["summary"]["clean"]["failures"], ["lint-covered"])
        baseline = self.root / "baseline.json"
        baseline.write_text(json.dumps(old), encoding="utf-8")
        with (patch.object(ratchet, "FIXTURE_ROOT", self.root),
              patch.object(ratchet, "load_ledger", return_value=[])):
            status, output, errors = self.cli("compare", "--baseline", str(baseline))
            self.assertEqual(status, 1, errors)
            self.assertTrue(output.startswith("Newly failing (1): lint-covered"), output)
            status, output, errors = self.cli("compare", "--baseline", str(baseline), "--json")
            self.assertEqual(status, 1, errors)
            self.assertEqual(json.loads(output)["newly_failing"], ["lint-covered"])

    def test_cli_exit_codes_and_bad_baseline(self):
        self.example_fixtures()
        with (patch.object(ratchet, "FIXTURE_ROOT", self.root),
              patch.object(ratchet, "load_ledger", return_value=[])):
            status, output, _ = self.cli("replay", "--json")
            self.assertEqual(status, 0)
            baseline = self.root / "baseline.json"
            self.put("defect", lint_fixture(request="Book it by phone"))
            status, output, _ = self.cli("replay", "--json")
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(output)["summary"]["defect"]["failures"], ["lint-prohibition"])
            baseline.write_text(output, encoding="utf-8")
            self.assertEqual(self.cli("compare", "--baseline", str(baseline))[0], 0)
            baseline.write_text('{"results": []}', encoding="utf-8")
            self.assertEqual(self.cli("compare", "--baseline", str(baseline))[0], 2)
            self.put("clean", lint_fixture(kind="bad"))
            self.assertEqual(self.cli("replay")[0], 2)

    def test_ledger_required_fields_sequence_decision_and_fixture_references(self):
        self.put("defect", lint_fixture())
        fixtures = ratchet.load_fixtures(self.root)
        path = self.root / "LEDGER.jsonl"
        evidence = {"defect_caught": 1, "defect_total": 1, "clean_passing": 0, "clean_total": 0,
                    "baseline": "baselines/R001.json", "sha256": "0" * 64}
        entry = {
            "id": "R001", "date": "2026-12-21", "direction": "tighten", "rule_family": "lint",
            "rule": "unmapped:prohibition", "trigger": "test", "change": "test",
            "fixtures_added": {"defect": ["lint-prohibition"], "clean": []},
            "replay_before": evidence, "replay_after": evidence, "regressions": [],
            "decision": "adopted", "decided_by": "Example reviewer, 2026-12-21", "rationale": "test",
        }
        path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        self.assertEqual(ratchet.load_ledger(path, fixtures), [entry])
        invalid = [
            ({k: v for k, v in entry.items() if k != "trigger"}, fixtures, "trigger"),
            (entry | {"id": "R002"}, fixtures, "R001"),
            (entry | {"regressions": ["broken"]}, fixtures, "regressions"),
            (entry | {"decided_by": None}, fixtures, "decided_by"),
        ]
        self.put("defect", lint_fixture(added_in="R002"))
        invalid.append((entry, ratchet.load_fixtures(self.root), "added_in"))
        for bad, cases, message in invalid:
            with self.subTest(entry=bad, message=message):
                path.write_text(json.dumps(bad) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    ratchet.load_ledger(path, cases)

    def test_shipped_fixtures_replay_and_ledger_in_standard_library_only(self):
        cases = ratchet.load_fixtures(ratchet.FIXTURE_ROOT)
        self.assertTrue(cases)
        entries = ratchet.load_ledger(ROOT / "ratchet/LEDGER.jsonl", cases)
        self.assertEqual([entry["decision"] for entry in entries], ["adopted"] * 9)
        result = subprocess.run([sys.executable, "-B", "-S", "checks/rgr_ratchet.py", "replay", "--json"],
                                cwd=ROOT, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        data = json.loads(result.stdout)
        last = json.loads((ROOT / "ratchet/baselines/adopted-final.json").read_text(encoding="utf-8"))
        self.assertEqual(data, last)
        self.assertEqual(len(data["results"]), len(cases))
        adopted = json.loads((ROOT / "ratchet/baselines/adopted-2026-12-22.json").read_text(encoding="utf-8"))
        adopted_ids = {case["id"] for case in adopted["results"]}
        self.assertEqual([case for case in data["results"] if case["id"] in adopted_ids], adopted["results"])

    def test_ratchet_base_matches_halifax_grant(self):
        self.assertEqual(_load_structured(ratchet.BASE_GRANT), _load_structured(ROOT / "grant.yaml"))


if __name__ == "__main__":
    unittest.main()
