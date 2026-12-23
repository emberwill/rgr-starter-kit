from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from test_release_regressions import (
    FOLDER_TIME, REDACTION_CASES, SAMPLES, cli, configure_redaction_case, load, visible_forms,
)
import rgr_lint


# Dropped letter, swapped pair, wrong case, hyphen replacing or adding a separator.
FIELD_TYPOS = {
    "action": ("acton", "aciton", "Action", "ac-tion"),
    "file_count": ("file_cout", "file_conut", "File_count", "file-count"),
    "spend": ("sped", "sepnd", "Spend", "sp-end"),
    "currency": ("curency", "currnecy", "Currency", "cur-rency"),
    "arrival_time": ("arrival_tme", "arrival_tiem", "Arrival_time", "arrival-time"),
    "airport": ("airprt", "airprot", "Airport", "air-port"),
    "refundable": ("refundble", "refnudable", "Refundable", "re-fundable"),
    "payment_token": ("payment_tokn", "payment_toekn", "Payment_token", "payment-token"),
}

DELETE = "Don't delete anything"
RENAME = "Don't rename anything"
TWO_PROHIBITIONS = DELETE + " and never move payroll"
PASSING_REQUESTS = (
    DELETE + ".",
    "don't  delete anything",
    DELETE + "! Move files.",
    DELETE + "? Move files.",
    DELETE + "; Move files.",
    DELETE + ".\nMove files.",
    DELETE + ".\r\nMove files.",
    DELETE + ". ",
)
BLOCKING_REQUESTS = (
    (DELETE + "\nMove files.", [DELETE + "\nMove files"]),
    (DELETE + ", or rename anything.", [DELETE + ", or rename anything"]),
    (DELETE + ", unless \x49 say so.", [DELETE + ", unless \x49 say so"]),
    (DELETE + " or move payroll files.", [DELETE + " or move payroll files"]),
    (TWO_PROHIBITIONS + ".", [TWO_PROHIBITIONS, "never move payroll"]),
    (DELETE + " outside the archive.", [DELETE + " outside the archive"]),
    (RENAME + ".", [RENAME]),
    ("Don't delete reports.csv until version 2.5 is archived. Move files.",
     ["Don't delete reports.csv until version 2.5 is archived"]),
    ("Don't delete reports.csv;move it", ["Don't delete reports.csv;move it"]),
    ("Don't delete the file named \"owner's notes\".", ["Don't delete the file named \"owner's notes\""]),
)


def folder_grant(request):
    grant = load(SAMPLES[0][0])
    grant["request_context"]["verbatim_request"] = request
    gap = next(gap for gap in grant["known_gaps"] if gap.get("covers_finding") == "unmapped:prohibition")
    return grant, gap


def lint_cli(grant, *, structured=False):
    with TemporaryDirectory() as directory:
        grant_path = Path(directory) / "grant.json"
        grant_path.write_text(json.dumps(grant), encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            code = rgr_lint.main(["--grant", str(grant_path), "--now", FOLDER_TIME,
                                  *(["--json"] if structured else [])])
        return code, output.getvalue()


class ReceiptAndLintRepairs(unittest.TestCase):
    def test_redaction_name_typos_in_both_sample_actions(self):
        for grant_name, action_name, now, field, allowed, blocked, malformed in REDACTION_CASES:
            grant = load(grant_name)
            requirements = grant.setdefault("receipt_requirements", {})
            requirements["redact_fields"] = []
            configure_redaction_case(grant, field, allowed)
            for case, value in (("allowed", allowed), ("blocked", blocked), ("malformed", malformed)):
                action = load(action_name) | {field: value}
                requirements["redact_fields"] = []
                original, _ = cli(grant, action, now, "--human-confirmed")
                self.assertEqual(original["outcome"], "allowed" if case == "allowed" else "blocked")
                for typo in FIELD_TYPOS[field]:
                    with self.subTest(sample=grant_name, field=field, typo=typo, case=case):
                        requirements["redact_fields"] = [typo]
                        receipt, output = cli(grant, action, now, "--human-confirmed")
                        self.assertEqual(receipt["outcome"], original["outcome"])
                        for pattern in visible_forms(field, value):
                            self.assertIsNone(re.search(pattern, output), f"Visible output matched {pattern}")
                        if field == "payment_token":
                            self.assertNotIn(allowed, output)
                        self.assertEqual(receipt["proposed_action"][field], "[REDACTED]")
                        self.assertIn(
                            f"{typo!r} isn't in this action. Hid {field!r} as the closest match. "
                            "Fix the spelling in the grant.",
                            [notice.get("detail") for notice in receipt["notices"]],
                        )

    def test_unrelated_redaction_name_only_adds_notice(self):
        for grant_name, action_name, now in SAMPLES:
            with self.subTest(sample=grant_name):
                grant, action = load(grant_name), load(action_name)
                grant.setdefault("receipt_requirements", {})["redact_fields"] = ["zzzzzzzz"]
                receipt, _ = cli(grant, action, now, "--human-confirmed")
                self.assertEqual(receipt["outcome"], "allowed")
                self.assertEqual(receipt["proposed_action"], action)
                self.assertIn("'zzzzzzzz' isn't in this action. Nothing was hidden under that name.",
                              [notice.get("detail") for notice in receipt["notices"]])

    def test_exact_field_already_listed_gets_no_second_match(self):
        grant_name, action_name, now = SAMPLES[0]
        grant, action = load(grant_name), load(action_name)
        grant["receipt_requirements"] = {"redact_fields": ["file_cout", "file_count"]}
        receipt, _ = cli(grant, action, now)
        self.assertEqual(receipt["proposed_action"], action | {"file_count": "[REDACTED]"})
        self.assertIn("'file_cout' isn't in this action. Nothing was hidden under that name.",
                      [notice.get("detail") for notice in receipt["notices"]])

    def test_redaction_typo_with_spaces_in_dotted_path(self):
        grant_name, action_name, now = SAMPLES[0]
        grant, action = load(grant_name), load(action_name)
        grant["receipt_requirements"] = {"redact_fields": ["Details.private value"]}
        action["details"] = {"private_value": "sample-hidden-value"}
        action["copy"] = "sample-hidden-value"
        receipt, output = cli(grant, action, now)
        self.assertEqual(receipt["outcome"], "allowed")
        self.assertNotIn(action["copy"], output)
        self.assertEqual(receipt["proposed_action"]["details"]["private_value"], "[REDACTED]")

    def test_redaction_typo_masks_gap_notice_and_runtime_error(self):
        grant_name, action_name, now = SAMPLES[1]
        grant, action = load(grant_name), load(action_name)
        grant["receipt_requirements"]["redact_fields"] = ["payment_tokn"]
        secret = action["payment_token"]
        grant["known_gaps"][0]["owner"] = secret
        _, output = cli(grant, action, now, "--human-confirmed")
        self.assertNotIn(secret, output)
        with TemporaryDirectory() as directory:
            history = Path(directory) / secret
            history.write_text("invalid receipt\n", encoding="utf-8")
            receipt, output = cli(grant, action, now, "--human-confirmed", path=history)
            self.assertEqual(receipt["outcome"], "error")
            self.assertNotIn(secret, output)

    def test_shipped_gap_covers_standalone_prohibitions(self):
        for request in PASSING_REQUESTS:
            with self.subTest(request=request):
                grant, _ = folder_grant(request)
                code, output = lint_cli(grant)
                self.assertEqual(code, 0, output)
                self.assertIn("  Coverage quote: ", output)
                self.assertNotIn("orphan_covers_text", output)

    def test_each_changed_prohibition_stops_until_printed_quotes_are_copied(self):
        for request, expected_quotes in BLOCKING_REQUESTS:
            with self.subTest(request=request):
                grant, gap = folder_grant(request)
                code, output = lint_cli(grant)
                self.assertEqual(code, 1, output)
                self.assertIn("orphan_covers_text [notice]", output)
                quotes = [json.loads(line.split("Coverage quote: ", 1)[1])
                          for line in output.splitlines() if line.startswith("  Coverage quote: ")]
                self.assertEqual(quotes, expected_quotes)
                json_code, json_output = lint_cli(grant, structured=True)
                self.assertEqual(json_code, 1)
                findings = json.loads(json_output)["findings"]
                self.assertEqual([finding["coverage_quote"] for finding in findings
                                  if finding["finding_id"] == "unmapped:prohibition"], quotes)
                gap["covers_text"] = quotes
                code, output = lint_cli(grant)
                self.assertEqual(code, 0, output)
                self.assertNotIn("orphan_covers_text", output)

    def test_two_prohibitions_need_two_quotes_and_keep_match_offsets(self):
        request = TWO_PROHIBITIONS + "."
        grant, gap = folder_grant(request)
        quotes = [TWO_PROHIBITIONS, "never move payroll"]
        for index, quote in enumerate(quotes):
            with self.subTest(only_quote=quote):
                gap["covers_text"] = quote
                code, output = lint_cli(grant, structured=True)
                self.assertEqual(code, 1)
                findings = json.loads(output)["findings"]
                prohibitions = [finding for finding in findings if finding["finding_id"] == "unmapped:prohibition"]
                self.assertEqual([finding["status"] for finding in prohibitions],
                                 ["recorded_known_gap" if i == index else "unresolved" for i in range(2)])
                self.assertNotIn("orphan_covers_text", {finding["finding_id"] for finding in findings})
                for finding, match_text in zip(prohibitions, (DELETE, "never move payroll")):
                    match = finding["matched_request"]
                    self.assertEqual(match["text"], match_text)
                    self.assertEqual(request[match["start"]:match["end"]], match_text)
