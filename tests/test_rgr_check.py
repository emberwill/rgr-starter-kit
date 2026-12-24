"""Adversarial test suite for the RGR-0.1-rc2 reference pre-commit validator.

Covers action-level, grant-level, approval-attribution, and receipt-integrity
failure modes:
  - Missing required fields, NaN/inf/negative/bool spend, self-attested confirmation
  - Honest approval attribution: approval unnecessary vs. approval_missing vs.
    observed human_rejected vs. approval received
  - Per-grant permission cap and incomplete receipt rejection (missing is_consequential)
  - Strict grant validation: string booleans, named check missing its limit,
    consequential_actions omitting a governed action, unrecognized checks/conditions
  - Pre-issuance use, expiry, date-only timestamps, and naive (timezone-less) timestamps
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))

import rgr_check  # noqa: E402

FIXED_NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
GRANT_PATH = ROOT / "grant.yaml"


def _valid_booking(**overrides):
    base = {
        "action": "flights.book",
        "spend": 540.00,
        "currency": "CAD",
        "arrival_time": "2026-12-10T11:30:00-04:00",
        "airport": "YHZ",
        "refundable": True,
        "payment_token": "tok_secret_test",
    }
    base.update(overrides)
    return base


class TestRGRCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.grant = rgr_check._load_structured(GRANT_PATH)

    def test_valid_booking_allowed_with_approval_received(self) -> None:
        outcome, checks, is_conseq = rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_confirmed=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "allowed")
        self.assertTrue(is_conseq)
        self.assertIn("Caller reported human approval", checks[-1]["detail"])

    def test_approval_unnecessary_does_not_claim_human_confirmed(self) -> None:
        threshold_grant = copy.deepcopy(self.grant)
        for gate in threshold_grant["pre_commit_checks"]:
            if gate["name"] == "human_confirmation":
                gate["condition"] = "spend > 600"
        outcome, checks, _ = rgr_check.evaluate_action(
            threshold_grant, _valid_booking(spend=540.00), human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "allowed")
        self.assertIn("Approval unnecessary", checks[-1]["detail"])
        self.assertNotIn("confirmation recorded", checks[-1]["detail"].lower())

    def test_missing_approval_returns_approval_missing_not_human_rejected(self) -> None:
        outcome, checks, _ = rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "approval_missing")
        self.assertIn("Approval missing", checks[-1]["detail"])

    def test_observed_human_refusal_returns_human_rejected(self) -> None:
        outcome, checks, _ = rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_rejected=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "human_rejected")
        self.assertIn("Caller reported human refusal", checks[-1]["detail"])

    def test_self_attested_human_confirmation_returns_approval_missing(self) -> None:
        payload = _valid_booking(human_confirmed=True)
        outcome, checks, _ = rgr_check.evaluate_action(
            self.grant, payload, human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "approval_missing")
        self.assertIn("self-attested", checks[-1]["detail"])

    def test_arrival_after_deadline_blocked(self) -> None:
        outcome, _, _ = rgr_check.evaluate_action(
            self.grant,
            _valid_booking(arrival_time="2026-12-10T16:15:00-04:00"),
            human_confirmed=True,
            now=FIXED_NOW,
        )
        self.assertEqual(outcome, "blocked")

    def test_date_only_arrival_blocked_as_ambiguous(self) -> None:
        outcome, _, _ = rgr_check.evaluate_action(
            self.grant,
            _valid_booking(arrival_time="2026-12-10"),
            human_confirmed=True,
            now=FIXED_NOW,
        )
        self.assertEqual(outcome, "blocked")

    def test_naive_arrival_without_timezone_blocked(self) -> None:
        outcome, _, _ = rgr_check.evaluate_action(
            self.grant,
            _valid_booking(arrival_time="2026-12-10T11:30:00"),
            human_confirmed=True,
            now=FIXED_NOW,
        )
        self.assertEqual(outcome, "blocked")

    def test_missing_required_fields_fail_closed(self) -> None:
        for field in ("spend", "currency", "arrival_time", "airport", "refundable"):
            with self.subTest(missing_field=field):
                payload = _valid_booking()
                del payload[field]
                outcome, _, _ = rgr_check.evaluate_action(
                    self.grant, payload, human_confirmed=True, now=FIXED_NOW
                )
                self.assertEqual(outcome, "blocked")

    def test_nan_inf_negative_and_bool_spend_blocked(self) -> None:
        for bad_spend in ("NaN", float("nan"), "inf", -10, True):
            with self.subTest(bad_spend=bad_spend):
                outcome, _, _ = rgr_check.evaluate_action(
                    self.grant,
                    _valid_booking(spend=bad_spend),
                    human_confirmed=True,
                    now=FIXED_NOW,
                )
                self.assertEqual(outcome, "blocked")

    def test_max_permissions_per_grant_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            receipts = Path(tmp) / "receipts.jsonl"
            prior_1 = rgr_check.count_prior_permissions(receipts, self.grant["grant"]["id"])
            outcome_1, checks_1, is_conseq_1 = rgr_check.evaluate_action(
                self.grant, _valid_booking(), human_confirmed=True, prior_permissions=prior_1, now=FIXED_NOW
            )
            self.assertEqual(outcome_1, "allowed")
            rec_1 = rgr_check.append_receipt(
                receipts,
                grant=self.grant,
                proposed=_valid_booking(),
                check_results=checks_1,
                outcome=outcome_1,
                is_consequential=is_conseq_1,
            )
            self.assertEqual(rec_1["receipt_type"], "permission_decision")
            self.assertEqual(rec_1["proposed_action"]["payment_token"], "[REDACTED]")

            prior_2 = rgr_check.count_prior_permissions(receipts, self.grant["grant"]["id"])
            self.assertEqual(prior_2, 1)
            outcome_2, _, _ = rgr_check.evaluate_action(
                self.grant, _valid_booking(), human_confirmed=True, prior_permissions=prior_2, now=FIXED_NOW
            )
            self.assertEqual(outcome_2, "blocked")

    def test_incomplete_receipt_missing_is_consequential_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            receipts = Path(tmp) / "receipts.jsonl"
            receipts.write_text(
                json.dumps({"grant_id": "grant-travel-2026-001", "outcome": "allowed"}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                rgr_check.count_prior_permissions(receipts, self.grant["grant"]["id"])

    def test_string_refundable_required_rejected_by_validate_grant(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        bad_grant["hard_limits"]["refundable_required"] = "true"
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, _valid_booking(refundable=False), human_confirmed=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_spend_check_without_max_spend_limit_blocked(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        del bad_grant["hard_limits"]["max_spend"]
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, _valid_booking(spend=10000.00), human_confirmed=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_consequential_actions_omitting_governed_booking_blocked(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        bad_grant["consequential_actions"] = ["flights.hold_itinerary"]
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, _valid_booking(), human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_grant_used_before_issued_at_blocked(self) -> None:
        before_issue = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        outcome, _, _ = rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_confirmed=True, now=before_issue
        )
        self.assertEqual(outcome, "blocked")

    def test_expired_grant_blocked(self) -> None:
        after_expiry = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        outcome, _, _ = rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_confirmed=True, now=after_expiry
        )
        self.assertEqual(outcome, "blocked")

    def test_unknown_pre_commit_check_fails_closed(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        bad_grant["pre_commit_checks"].append(
            {"name": "carbon_offset_verified", "applies_to": ["flights.book"], "on_failure": "fail_closed"}
        )
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, _valid_booking(), human_confirmed=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_unrecognized_human_condition_fails_closed(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        for gate in bad_grant["pre_commit_checks"]:
            if gate["name"] == "human_confirmation":
                gate["condition"] = "if_weekend"
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, _valid_booking(), human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_removed_pre_commit_checks_and_consequential_actions_fails_closed(self) -> None:
        bad_grant = copy.deepcopy(self.grant)
        bad_grant["pre_commit_checks"] = []
        del bad_grant["consequential_actions"]
        outcome, _, _ = rgr_check.evaluate_action(
            bad_grant, {"action": "flights.book"}, human_confirmed=True, now=FIXED_NOW
        )
        self.assertEqual(outcome, "blocked")

    def test_read_only_allowed_action_does_not_require_booking_fields(self) -> None:
        outcome, _, is_conseq = rgr_check.evaluate_action(
            self.grant, {"action": "flights.search"}, human_confirmed=False, now=FIXED_NOW
        )
        self.assertEqual(outcome, "allowed")
        self.assertFalse(is_conseq)

    def test_cli_quickstart_sequence_in_order(self) -> None:
        """Verify README quick-start runs cleanly in order: blocked -> allowed -> capped."""
        with tempfile.TemporaryDirectory() as tmp:
            receipts = Path(tmp) / "receipts.jsonl"
            # 1. Late flight fails on arrival_before_deadline
            c1 = rgr_check.main([
                "--grant", str(GRANT_PATH),
                "--action", str(ROOT / "examples/action_blocked.json"),
                "--receipts", str(receipts),
                "--human-confirmed",
                "--now", "2026-12-05T12:00:00Z",
            ])
            self.assertEqual(c1, 1)
            # 2. Valid booking succeeds
            c2 = rgr_check.main([
                "--grant", str(GRANT_PATH),
                "--action", str(ROOT / "examples/action_allowed.json"),
                "--receipts", str(receipts),
                "--human-confirmed",
                "--now", "2026-12-05T12:00:00Z",
            ])
            self.assertEqual(c2, 0)
            # 3. Second valid booking fails on permissions_within_limit
            c3 = rgr_check.main([
                "--grant", str(GRANT_PATH),
                "--action", str(ROOT / "examples/action_allowed.json"),
                "--receipts", str(receipts),
                "--human-confirmed",
                "--now", "2026-12-05T12:00:00Z",
            ])
            self.assertEqual(c3, 1)
            lines = [json.loads(l) for l in receipts.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(lines[0]["check_results"][-1]["check"], "arrival_before_deadline")
            self.assertEqual(lines[1]["outcome"], "allowed")
            self.assertEqual(lines[2]["check_results"][-1]["check"], "permissions_within_limit")


if __name__ == "__main__":
    unittest.main()
