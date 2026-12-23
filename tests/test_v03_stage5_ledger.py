"""Exercise append-only decisions and fixture retirements."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_v03_stage4_ratchet import lint_fixture, ratchet


class RetirementTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = self.root / "LEDGER.jsonl"
        self.catalogue = self.root / "fixtures"
        for directory in (self.catalogue / "defect", self.catalogue / "clean", self.root / "history"):
            directory.mkdir(parents=True)
        self.original = lint_fixture(id="old-fixture")
        self.remaining = lint_fixture(id="remaining")
        self.history_path = "history/old-fixture.json"
        (self.root / self.history_path).write_text(json.dumps(self.original), encoding="utf-8")
        self.active_path = self.catalogue / "defect/old-fixture.json"
        self.restore_fixture()
        (self.catalogue / "defect/remaining.json").write_text(json.dumps(self.remaining), encoding="utf-8")
        evidence = {"defect_caught": 2, "defect_total": 2, "clean_passing": 0, "clean_total": 0,
                    "baseline": "baselines/R001.json", "sha256": "a" * 64}
        self.initial = {
            "id": "R001", "date": "2026-12-21", "direction": "tighten", "rule_family": "lint",
            "rule": "unmapped:prohibition", "trigger": "Test", "change": "Test",
            "fixtures_added": {"defect": ["old-fixture", "remaining"], "clean": []},
            "replay_before": evidence, "replay_after": evidence, "regressions": [],
            "decision": "adopted", "decided_by": "Reviewer", "rationale": "Test",
        }
        self.retirement = self.initial | {
            "id": "R002", "fixtures_added": {"defect": [], "clean": []},
            "fixtures_retired": {"old-fixture": self.history_path},
            "decision": "proposed", "decided_by": None,
        }
        self.regression = {"fixture": "old-fixture", "reason": "The old assertion enforced a false positive."}
        self.note = {"id": "N001", "proposal": "R002", "date": "2026-12-21",
                     "regressions": [self.regression]}
        self.decision = {"id": "D001", "proposal": "R002", "date": "2026-12-21",
                         "decision": "adopted", "decided_by": "Reviewer", "baseline_sha256": "a" * 64}

    def restore_fixture(self):
        self.active_path.write_text(json.dumps(self.original), encoding="utf-8")

    def write_ledger(self, *entries):
        self.ledger.write_text("".join(json.dumps(entry) + "\n" for entry in (self.initial, *entries)),
                               encoding="utf-8")

    def load(self):
        return ratchet.load_ledger(self.ledger, ratchet.load_fixtures(self.catalogue))

    def cli(self, *args):
        output, errors = StringIO(), StringIO()
        with (patch.object(ratchet, "FIXTURE_ROOT", self.catalogue),
              patch.object(ratchet, "LEDGER_PATH", self.ledger),
              redirect_stdout(output), redirect_stderr(errors)):
            status = ratchet.main(list(args))
        return status, output.getvalue(), errors.getvalue()

    def test_retirement_requires_named_regression_with_reason(self):
        for regressions in ([], [{"fixture": "other", "reason": "A reason."}],
                            [{"fixture": "old-fixture", "reason": " "}]):
            with self.subTest(regressions=regressions):
                self.write_ledger(self.retirement | {"regressions": regressions})
                with self.assertRaisesRegex(ValueError, "regression"):
                    self.load()

    def test_adoption_enables_retirement_after_corrective_note(self):
        self.write_ledger(self.retirement, self.note)
        self.assertEqual(self.load()[-1]["decision"], "proposed")
        self.active_path.unlink()
        with self.assertRaisesRegex(ValueError, "old-fixture.*adopt"):
            self.load()
        self.write_ledger(self.retirement, self.note, self.decision)
        effective = self.load()[-1]
        self.assertEqual(effective["decision"], "adopted")
        self.assertEqual(effective["decided_by"], "Reviewer")
        self.assertEqual(effective["regressions"], [self.regression])

    def test_inline_adoption_cannot_retire_fixture(self):
        self.active_path.unlink()
        self.write_ledger(self.retirement | {"decision": "adopted", "decided_by": "Reviewer",
                                            "regressions": [self.regression]})
        with self.assertRaisesRegex(ValueError, "decision entry"):
            self.load()

    def test_decision_requires_attribution_and_reviewed_digest(self):
        for changes, message in (({"decided_by": ""}, "decided_by"),
                                 ({"baseline_sha256": "b" * 64}, "baseline_sha256")):
            with self.subTest(changes=changes):
                self.write_ledger(self.retirement, self.note, self.decision | changes)
                with self.assertRaisesRegex(ValueError, message):
                    self.load()

    def test_amendment_requires_decision_against_amended_replay(self):
        proposal = {key: value for key, value in self.retirement.items() if key != "fixtures_retired"}
        old_replay = proposal["replay_after"]
        new_replay = old_replay | {"sha256": "b" * 64}
        amendment = {
            "id": "A001", "proposal": "R002", "date": "2026-12-21",
            "change": "Narrow the rule.", "rationale": "Preserve the clean case.",
            "fixtures_added": {"defect": [], "clean": ["amended-clean"]}, "regressions": [],
            "replay_before": old_replay, "replay_after": new_replay,
        }
        fixture = lint_fixture(id="amended-clean", added_in="A001")
        (self.catalogue / "clean/amended-clean.json").write_text(json.dumps(fixture), encoding="utf-8")
        self.write_ledger(proposal, amendment, self.decision)
        with self.assertRaisesRegex(ValueError, "baseline_sha256"):
            self.load()
        decision = self.decision | {"baseline_sha256": new_replay["sha256"]}
        self.write_ledger(proposal, amendment, decision)
        revised = self.load()[-1]
        self.assertEqual(revised["decision"], "adopted")
        self.assertEqual(revised["replay_after"], new_replay)

    def test_adoption_does_not_waive_other_regressions(self):
        unrelated = {"fixture": "remaining", "reason": "A still-active assertion now fails."}
        proposal = self.retirement | {"regressions": [self.regression, unrelated]}
        self.active_path.unlink()
        self.write_ledger(proposal, self.decision)
        with self.assertRaisesRegex(ValueError, "non-retirement regressions"):
            self.load()

    def test_latest_decision_controls_retirement(self):
        rejection = self.decision | {"id": "D002", "decision": "rejected", "decided_by": "Later reviewer"}
        self.write_ledger(self.retirement, self.note, self.decision, rejection)
        self.active_path.unlink()
        with self.assertRaisesRegex(ValueError, "old-fixture.*adopt"):
            self.load()
        self.restore_fixture()
        effective = self.load()[-1]
        self.assertEqual(effective["decision"], "rejected")
        self.assertEqual(effective["decided_by"], "Later reviewer")

    def test_missing_fixture_without_retirement_fails_validation_and_replay(self):
        self.active_path.unlink()
        self.write_ledger()
        with self.assertRaisesRegex(ValueError, "old-fixture.*adopt"):
            self.load()
        status, _, errors = self.cli("replay")
        self.assertEqual(status, 2)
        self.assertIn("old-fixture", errors)

    def test_compare_lists_retirement_with_history_even_after_it_is_adopted(self):
        before = self.root / "before.json"
        before.write_text(json.dumps(ratchet.replay(ratchet.load_fixtures(self.catalogue))), encoding="utf-8")
        self.active_path.unlink()
        self.write_ledger(self.retirement | {"regressions": [self.regression]}, self.decision)
        status, output, errors = self.cli("compare", "--baseline", str(before))
        self.assertEqual(status, 1, errors)
        self.assertTrue(output.startswith("Newly failing (0): (none)\nRetired fixtures (1):"), output)
        self.assertIn(f"old-fixture: {self.history_path}", output)
        after = self.root / "after.json"
        after.write_text(json.dumps(ratchet.replay(ratchet.load_fixtures(self.catalogue))), encoding="utf-8")
        status, output, errors = self.cli("compare", "--baseline", str(after), "--json")
        self.assertEqual(status, 0, errors)
        self.assertEqual(json.loads(output)["retired_fixtures"], [{
            "id": "old-fixture", "history_path": self.history_path, "removed_since_baseline": False,
        }])
