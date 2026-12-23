"""Exercise reconciliation through the public CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-12-10T09:30:00-04:00"
SCOPE_STATEMENT = (
    "Reconciliation compares the two records supplied. It can't find work that appears in neither, "
    "and a missing record is reported as not found in what was searched, not as proof that something "
    "did or didn't happen."
)


def stamp(time):
    return f"2026-12-10T{time}-04:00"


def receipt(time, request="job", outcome="allowed", scope=None, **extra):
    return {
        "receipt_type": "permission_decision",
        "timestamp": stamp(time),
        "grant_id": "grant",
        "request_ref": request,
        "outcome": outcome,
        "is_consequential": True,
        "proposed_action": {"action": "test.run", **({"units": 2} if scope is None else scope)},
        **extra,
    }


def work(time, request="job", scope=None, **extra):
    return {
        "work_id": request,
        "started_at": stamp(time),
        "grant_id": "grant",
        "request_ref": request,
        "action": "test.run",
        "scope": {"units": 2} if scope is None else scope,
        **extra,
    }


class ReconcileTests(unittest.TestCase):
    def invoke(self, approvals, work_log, *args, now=NOW):
        return subprocess.run(
            [sys.executable, "-B", "-S", "checks/rgr_reconcile.py", "--approvals", str(approvals),
             "--work-log", str(work_log), "--now", now, *args],
            cwd=ROOT, capture_output=True, encoding="utf-8",
        )

    def run_records(self, approvals, work_log, *args, now=NOW):
        with tempfile.TemporaryDirectory() as tmp:
            def write(name, records):
                target = Path(tmp) / name
                target.write_text(
                    "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in records),
                    encoding="utf-8",
                )
                return target

            return self.invoke(write("approvals.jsonl", approvals), write("work_log.jsonl", work_log),
                               *args, now=now)

    def report(self, approvals, work_log, *args, code=1):
        result = self.run_records(approvals, work_log, "--json", *args)
        self.assertEqual(result.returncode, code, result.stderr)
        data = json.loads(result.stdout)
        self.assert_accounting(data)
        return data

    def assert_accounting(self, report):
        for source, identity in (("work", "work"), ("clearances", "clearances")):
            counts = report["totals"][source]
            self.assertEqual(counts["total"], sum(counts["by_category"].values()))
            lines = []
            for category, items in report["items"].items():
                found = [record["line"] for item in items
                         for record in ([item[identity]] if source == "work" and identity in item
                                        else item.get(identity, []))]
                self.assertEqual(counts["by_category"][category], len(found))
                lines.extend(found)
            self.assertEqual(len(lines), len(set(lines)))

    def assert_searched(self, item, source, path, read, usable, earliest, latest, fields, values):
        searched = item["searched"]
        self.assertEqual(searched["source"], source)
        self.assertEqual(Path(searched["path"]).name, path)
        self.assertEqual(searched["records_read"], read)
        self.assertEqual(searched["records_usable"], usable)
        self.assertEqual(searched["time_window"], {"earliest": earliest, "latest": latest})
        self.assertEqual(searched["key_fields"], fields)
        self.assertEqual(searched["values"], values)

    def test_matches_on_job_action_and_thin_scope_with_numeric_and_instant_equality(self):
        data = self.report(
            [receipt("09:10:00", scope={"units": 2.0, "arrival": stamp("09:25:00"), "extra": True})],
            [work("09:12:00", scope={"units": 2, "arrival": "2026-12-10T13:25:00Z"})], code=0,
        )
        item, = data["items"]["matched"]
        self.assertEqual(item["compared_keys"], ["action", "arrival", "units"])
        self.assertEqual(item["lag_seconds"], 120)

    def test_run_id_conflict_is_reported_without_changing_the_match(self):
        approvals = [receipt("09:10:00", run_id="receipt"), receipt("09:09:00", "other", run_id="work")]
        data = self.report(approvals, [work("09:12:00", run_id="work")])
        match, = data["items"]["matched"]
        self.assertEqual(match["run_id_conflict"], {"work_log": "work", "approvals": "receipt"})
        self.assertEqual(match["clearances"][0]["line"], 1)

    def test_run_id_conflict_alone_sets_exit_one(self):
        self.report([receipt("09:10:00", run_id="r")], [work("09:12:00", run_id="w")])

    def test_redacted_keys_are_excluded_and_all_redacted_scope_is_unresolved(self):
        approvals = [receipt("09:10:00", scope={"units": 2, "secret": "[REDACTED]"})]
        item, = self.report(approvals, [work("09:12:00", scope={"units": 2, "secret": "x"})],
                            code=0)["items"]["matched"]
        self.assertEqual(item["compared_keys"], ["action", "units"])
        self.assertEqual(item["not_comparable_redacted"], ["secret"])
        data = self.report(approvals, [work("09:12:00", scope={"secret": "[REDACTED]"})])
        self.assertEqual(len(data["items"]["cant_tell"]), 1)
        self.assertIn("redacted", data["items"]["cant_tell"][0]["reason"])
        self.assertEqual(data["items"]["matched"], [])
        self.assertEqual(data["items"]["cleared_not_started"], [])

    def test_late_and_skew_boundary(self):
        approvals = [receipt("09:20:10")]
        works = [work("09:20:00")]
        item, = self.report(approvals, works, "--skew-seconds", "9")["items"]["cleared_late"]
        self.assertEqual(item["lateness_seconds"], 10)
        data = self.report(approvals, works, "--skew-seconds", "10", code=0)
        self.assertEqual(data["items"]["matched"][0]["lag_seconds"], 0)
        self.assertEqual(data["items"]["matched"][0]["clock_delta_seconds"], -10)

    def test_different_scope_reports_values_for_action_missing_and_non_equal_keys(self):
        data = self.report(
            [receipt("09:10:00", scope={"units": 1, "limit": 4})],
            [work("09:12:00", scope={"units": True, "new": None, "limit": 5}, action="other.run")],
        )
        item, = data["items"]["different_scope"]
        differences = item["candidates"][0]["differences"]
        self.assertEqual(differences["action"], {"work_value": "other.run", "receipt_value": "test.run"})
        self.assertEqual(differences["limit"], {"work_value": 5, "receipt_value": 4})
        self.assertEqual(differences["new"], {"work_value": None, "receipt_missing": True})
        self.assertEqual(differences["units"], {"work_value": True, "receipt_value": 1})

    def test_no_clearance_lists_non_allowed_and_search_provenance(self):
        outcomes = ("blocked", "approval_missing", "human_rejected", "error")
        approvals = [receipt(f"09:0{i}:00", outcome=outcome) for i, outcome in enumerate(outcomes)]
        approvals.append(receipt("09:04:00", is_consequential=False))
        data = self.report(approvals, [work("09:12:00")])
        item, = data["items"]["no_clearance_found"]
        self.assertEqual([record["outcome"] for record in item["non_allowed_receipts"]], list(outcomes))
        self.assertEqual(item["reason"], "no clearance found in the approvals searched")
        self.assert_searched(item, "approvals", "approvals.jsonl", 5, 5, stamp("09:00:00"),
                             stamp("09:04:00"), ["grant_id", "request_ref", "outcome", "is_consequential"],
                             {"grant_id": "grant", "request_ref": "job", "outcome": "allowed",
                              "is_consequential": True})

    def test_stage_one_error_receipt_can_have_an_empty_proposed_action(self):
        data = self.report([receipt("09:10:00", outcome="error", proposed_action={})],
                           [work("09:12:00")])
        item, = data["items"]["no_clearance_found"]
        self.assertEqual(item["non_allowed_receipts"][0]["outcome"], "error")
        self.assertEqual(item["searched"]["records_usable"], 1)
        self.assertEqual(data["items"]["cant_tell"], [])

    def test_conflicting_action_in_work_scope_is_unresolved(self):
        data = self.report([receipt("09:10:00")],
                           [work("09:12:00", scope={"action": "other.run", "units": 2})])
        item = next(i for i in data["items"]["cant_tell"] if "work" in i)
        self.assertIn("scope.action", item["reason"])
        self.assertEqual(data["items"]["matched"], [])

    def test_unstarted_has_age_and_search_provenance(self):
        data = self.report([receipt("09:10:00")], [work("09:12:00", "elsewhere")])
        item, = data["items"]["cleared_not_started"]
        self.assertEqual(item["age_seconds"], 1200)
        self.assert_searched(item, "work_log", "work_log.jsonl", 1, 1, stamp("09:12:00"),
                             stamp("09:12:00"), ["grant_id", "request_ref", "action", "scope"],
                             {"grant_id": "grant", "request_ref": "job", "action": "test.run",
                              "scope": {"units": 2}})

    def test_equal_candidates_cannot_be_disambiguated_by_run_id(self):
        approvals = [receipt("09:10:00", run_id="one"), receipt("09:10:00", run_id="two")]
        data = self.report(approvals, [work("09:12:00", run_id="two")])
        item, = data["items"]["cant_tell"]
        self.assertIn("equally good", item["reason"])
        self.assertEqual([r["line"] for r in item["clearances"]], [1, 2])
        self.assertEqual(item["searched"]["values"]["scope"], {"units": 2})
        self.assertEqual(data["items"]["cleared_not_started"], [])

    def test_empty_scope_and_bad_lines_report_specific_reasons_and_provenance(self):
        approvals = [receipt("09:10:00", outcome="blocked"), "not JSON"]
        works = [
            work("09:12:00", scope={}),
            work("09:13:00", started_at="2026-12-10T09:13:00"),
            work("09:14:00", work_id=None),
            work("09:15:00", started_at=None),
        ]
        items = self.report(approvals, works)["items"]["cant_tell"]
        self.assertEqual(len(items), 5)
        for item in items:
            self.assertIn("searched", item)
        bad = next(item for item in items if "JSON" in item["reason"])
        self.assert_searched(bad, "approvals", "approvals.jsonl", 2, 1, stamp("09:10:00"),
                             stamp("09:10:00"), ["line"], {"line": 2})
        self.assertEqual(sorted(item["searched"]["records_usable"] for item in items), [1] * 5)
        self.assertTrue(any("empty scope" in item["reason"] for item in items))
        self.assertTrue(any("offset" in item["reason"] for item in items))
        self.assertTrue(any("work_id" in item["reason"] for item in items))
        self.assertTrue(any("started_at" in item["reason"] for item in items))

    def test_time_measures_are_separate_with_first_hold_and_per_item_values(self):
        approvals = [receipt("09:05:00", outcome="approval_missing"),
                     receipt("09:07:00", outcome="blocked"), receipt("09:18:00"),
                     receipt("09:10:00", "idle")]
        data = self.report(approvals, [work("09:20:00")])
        measures = data["time_lost"]
        expected = {"clearance_to_start_lag": 120, "hold_wait": 780, "unstarted_clearance_age": 1200}
        self.assertEqual(set(measures), set(expected))
        for name, seconds in expected.items():
            self.assertEqual(measures[name]["count"], 1)
            self.assertEqual(measures[name]["total_seconds"], seconds)
            self.assertEqual([i["seconds"] for i in measures[name]["items"]], [seconds])

        hold, = measures["hold_wait"]["items"]
        self.assertFalse(hold["scope_changed_during_hold"])
        self.assertEqual(hold["scope_differences"], {})
        self.assertEqual(hold["not_comparable_redacted"], [])

    def test_first_hold_and_first_later_clearance_are_per_job(self):
        approvals = [
            receipt("09:10:00", scope={"units": 2, "new": True, "secret": "undisclosed"}),
            receipt("09:00:00", outcome="approval_missing", is_consequential=False),
            receipt("09:00:30", outcome="human_rejected"),
            receipt("09:01:00", outcome="approval_missing",
                    scope={"units": 3, "old": None, "secret": "[REDACTED]"}),
            receipt("09:04:00", outcome="blocked"),
            receipt("09:08:00", is_consequential=False),
            receipt("09:09:00", grant_id="another-grant"),
            receipt("09:11:00", outcome="blocked"),
            receipt("09:12:00"),
        ]
        hold, = self.report(approvals, [work("09:20:00")])["time_lost"]["hold_wait"]["items"]
        self.assertEqual(hold["job"], {"grant_id": "grant", "request_ref": "job"})
        self.assertEqual(hold["first_hold"]["line"], 4)
        self.assertEqual(hold["allowed"]["line"], 1)
        self.assertEqual(hold["seconds"], 540)
        self.assertTrue(hold["scope_changed_during_hold"])
        self.assertEqual(hold["scope_differences"], {
            "units": {"first_hold_value": 3, "allowed_value": 2},
            "old": {"first_hold_value": None, "allowed_missing": True},
            "new": {"first_hold_missing": True, "allowed_value": True},
        })
        self.assertEqual(hold["not_comparable_redacted"], ["secret"])
        self.assertNotIn("undisclosed", json.dumps(hold))

    def test_prior_clearance_does_not_end_a_later_hold_with_redacted_scope(self):
        approvals = [receipt("09:00:00"),
                     receipt("09:01:00", outcome="blocked", scope={"units": "[REDACTED]"}),
                     receipt("09:10:00")]
        hold, = self.report(approvals, [work("09:20:00")])["time_lost"]["hold_wait"]["items"]
        self.assertEqual(hold["first_hold"]["line"], 2)
        self.assertEqual(hold["allowed"]["line"], 3)
        self.assertFalse(hold["scope_changed_during_hold"])
        self.assertEqual(hold["not_comparable_redacted"], ["units"])

    def test_candidate_preference_and_unselected_clearance_are_reported(self):
        approvals = [receipt("09:07:00"), receipt("09:10:00")]
        data = self.report(approvals, [work("09:12:00")])
        self.assertEqual(data["items"]["matched"][0]["clearances"][0]["line"], 2)
        self.assertEqual(data["items"]["cant_tell"][0]["clearances"][0]["line"], 1)

    def test_multiple_late_clearances_are_unresolved(self):
        data = self.report([receipt("09:23:00"), receipt("09:24:00")], [work("09:20:00")])
        self.assertEqual(len(data["items"]["cant_tell"]), 1)
        self.assertEqual(len(data["items"]["cant_tell"][0]["clearances"]), 2)

    def test_shared_clearance_is_counted_once(self):
        data = self.report([receipt("09:10:00")],
                           [work("09:12:00", work_id="one"), work("09:14:00", work_id="two")], code=0)
        self.assertEqual(data["totals"]["work"]["total"], 2)
        self.assertEqual(data["totals"]["clearances"]["total"], 1)

    def test_records_after_now_are_reported_as_unresolved(self):
        data = self.report([receipt("09:32:00")], [work("09:31:00")])
        self.assertEqual(len(data["items"]["cant_tell"]), 2)
        self.assertEqual(data["items"]["matched"], [])
        self.assertEqual(data["items"]["cleared_not_started"], [])

    def test_exit_two_for_unreadable_file_and_bad_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            absent = Path(tmp) / "absent.jsonl"
            self.assertEqual(self.invoke(absent, absent).returncode, 2)
        for options, now in [(("--skew-seconds", "-1"), NOW), ((), "2026-12-10T09:30:00")]:
            result = self.run_records([], [], *options, now=now)
            self.assertEqual(result.returncode, 2)
            self.assertIn("error:", result.stderr)

    def test_fixed_scope_statement_in_both_formats_and_text_provenance(self):
        text = self.run_records([receipt("09:10:00", outcome="blocked")], [work("09:12:00")])
        self.assertEqual(text.returncode, 1, text.stderr)
        self.assertTrue(text.stdout.rstrip().endswith(SCOPE_STATEMENT))
        self.assertRegex(text.stdout, r"Searched 1 receipt.*approvals.jsonl.*covering.*job")
        self.assertIn("no clearance found in the approvals searched", text.stdout)
        self.assertEqual(self.report([], [], code=0)["scope_statement"], SCOPE_STATEMENT)

    def test_halifax_sample(self):
        base = "examples/reconcile-halifax"
        result = self.invoke(f"{base}/approvals.jsonl", f"{base}/work_log.jsonl", "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assert_accounting(data)
        self.assertEqual({name: len(items) for name, items in data["items"].items()}, {
            "matched": 1, "routine": 0, "cleared_late": 1, "different_scope": 1,
            "no_clearance_found": 1, "cleared_not_started": 1, "cant_tell": 2,
        })
        self.assertIn("run_id_conflict", data["items"]["matched"][0])
        self.assertEqual(data["time_lost"]["hold_wait"]["count"], 1)
        non_allowed, = data["items"]["no_clearance_found"][0]["non_allowed_receipts"]
        self.assertEqual(non_allowed["outcome"], "blocked")
        for category in ("no_clearance_found", "cleared_not_started", "cant_tell"):
            for item in data["items"][category]:
                self.assertIn("searched", item)

    def test_day_eight_sample_versions(self):
        for version, exit_code, category in [
            ("incomplete", 1, "cant_tell"),
            ("cleared-0918", 0, "matched"),
            ("cleared-0924", 1, "cleared_late"),
        ]:
            with self.subTest(version=version):
                base = f"examples/day-eight/{version}"
                result = self.invoke(f"{base}/approvals.jsonl", f"{base}/work_log.jsonl", "--json")
                self.assertEqual(result.returncode, exit_code, result.stderr)
                data = json.loads(result.stdout)
                self.assert_accounting(data)
                self.assertTrue(any(item["job"]["request_ref"] == "job-B" for item in data["items"]["matched"]))
                item, = [item for item in data["items"][category] if item["job"]["request_ref"] == "job-A"]
                if version == "incomplete":
                    self.assertIn("empty scope", item["reason"])
                    searched = item["searched"]
                    self.assertEqual(searched["path"], f"{base}/approvals.jsonl")
                    self.assertEqual((searched["records_read"], searched["records_usable"]), (2, 2))
                    self.assertEqual(searched["time_window"],
                                     {"earliest": stamp("09:05:00"), "latest": stamp("09:10:00")})
                    self.assertEqual(searched["values"]["request_ref"], "job-A")
                    self.assertEqual(searched["values"]["scope"], {})
                elif version == "cleared-0918":
                    self.assertEqual(item["lag_seconds"], 120)
                    self.assertEqual(data["time_lost"]["hold_wait"]["total_seconds"], 780)
                else:
                    self.assertEqual(item["lateness_seconds"], 240)
                    self.assertEqual(data["time_lost"]["hold_wait"]["total_seconds"], 1140)
                if version != "incomplete":
                    hold, = data["time_lost"]["hold_wait"]["items"]
                    self.assertTrue(hold["scope_changed_during_hold"])
                    self.assertEqual(hold["scope_differences"], {
                        "purpose": {"first_hold_value": "monitor_test+training_method",
                                    "allowed_value": "monitor_test"},
                    })
                    text = self.invoke(f"{base}/approvals.jsonl", f"{base}/work_log.jsonl")
                    self.assertIn('"scope_changed_during_hold": true', text.stdout)
                    self.assertIn('"first_hold_value": "monitor_test+training_method"', text.stdout)


if __name__ == "__main__":
    unittest.main()
