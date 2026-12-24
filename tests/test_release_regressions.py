import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import importlib.util
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from test_rgr_check import ROOT, rgr_check
import rgr_lint

FOLDER = "examples/folder-tidy/"
FOLDER_TIME = "2026-12-22T14:00:00Z"
FLIGHT_TIME = "2026-12-05T12:00:00Z"
SAMPLES = (
    (FOLDER + "grant.json", FOLDER + "action_allowed.json", FOLDER_TIME),
    ("grant.yaml", "examples/action_allowed.json", FLIGHT_TIME),
)


def load(path):
    return json.loads((ROOT / path).read_bytes())


def key_paths(value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            yield path, key
            # User metadata has no schema and may contain any keys.
            if not path and key == "metadata":
                continue
            yield from key_paths(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from key_paths(child, path + (index,))


def key_label(path):
    return "grant root" + "".join(f"[{key}]" if isinstance(key, int) else f".{key}" for key in path)


def cli(grant, action, now, *flags, path=None):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        grant_path = root / ("grant.json" if not isinstance(grant, str) else "grant.yaml")
        grant_path.write_text(grant if isinstance(grant, str) else json.dumps(grant), encoding="utf-8")
        action_path = root / "action.json"
        action_path.write_text(json.dumps(action), encoding="utf-8")
        receipt_path = path if path is not None else root / "receipts.jsonl"
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = rgr_check.main([
                "--grant", str(grant_path), "--action", str(action_path), "--receipts", str(receipt_path),
                "--now", now, *flags,
            ])
        saved = receipt_path.read_text(encoding="utf-8").splitlines()[-1]
        receipt = json.loads(stdout.getvalue())
        if receipt != json.loads(saved):
            raise AssertionError("CLI and saved receipts differ")
        if status != int(receipt["outcome"] != "allowed"):
            raise AssertionError("CLI exit and receipt outcome differ")
        return receipt, stdout.getvalue() + stderr.getvalue() + saved


def lint_file(raw, now):
    with TemporaryDirectory() as tmp:
        grant_path = Path(tmp) / "grant.yaml"
        grant_path.write_text(raw, encoding="utf-8")
        stdout = StringIO()
        with redirect_stdout(stdout):
            status = rgr_lint.main(["--grant", str(grant_path), "--now", now, "--json"])
        return status, json.loads(stdout.getvalue())


# (grant, action, now, field, allowed value, blocked value, malformed value)
REDACTION_CASES = (
    (*SAMPLES[0], "action", "files.move", "files.delete", ["invalid move"]),
    (*SAMPLES[0], "file_count", 34093, 34094, "34093 wrong type"),
    (*SAMPLES[1], "action", "flights.book", "flights.cancel_existing", ["invalid booking"]),
    (*SAMPLES[1], "spend", " 542.750 ", " 654.250 ", -57.25),
    (*SAMPLES[1], "currency", " cad-fixture ", " eur-fixture ", ["invalid currency"]),
    (*SAMPLES[1], "arrival_time", "2026-12-10T11:37:00-04:00", "2026-12-10T15:12:00-04:00", "2026-12-10"),
    (*SAMPLES[1], "airport", " yhz ", " yul ", ["invalid airport"]),
    (*SAMPLES[1], "refundable", True, False, ["invalid refund"]),
    (*SAMPLES[1], "payment_token", "sample-private-742", "sample-private-865", {"invalid": "private-object-923"}),
)


def configure_redaction_case(grant, field, allowed):
    if field == "file_count":
        # Keep the allowed and rejected values out of receipt clocks and dates.
        grant["custom_limits"][0]["value"] = allowed
    if field == "currency":
        # A hexadecimal run ID can contain the three letters in CAD.
        grant["hard_limits"]["currency"] = allowed.strip().upper()
    if field == "payment_token":
        grant["custom_limits"].append(
            {"id": "required-test-token", "applies_to": ["flights.book"],
             "field": field, "operator": "==", "value": allowed},
        )


def visible_forms(field, value):
    if isinstance(value, bool):
        # JSON also contains independent Boolean decision and check status flags.
        return [r"\b" + repr(value) + r"\b"]
    if isinstance(value, (list, dict)):
        children = value.values() if isinstance(value, dict) else value
        return [pattern for child in children for pattern in visible_forms(field, child)]
    variants = {str(value), repr(value), json.dumps(value, ensure_ascii=True)}
    if isinstance(value, str):
        variants.update((value.strip(), value.strip().upper(), value.strip().lower()))
    if field == "spend":
        variants.add(str(float(value)))
    if field == "arrival_time" and "T" in value:
        moment = datetime.fromisoformat(value)
        variants.update((moment.isoformat(), str(moment), moment.astimezone(timezone.utc).isoformat()))
    return [r"(?<![\w.])" + re.escape(token) + r"(?![\w.])" if re.fullmatch(r"-?\d+(?:\.\d+)?", token)
            else re.escape(token) for token in variants]


class ReleaseRegressionTests(unittest.TestCase):
    def test_refusal_overrides_approval_for_routine_and_consequential_work(self):
        folder, move, now = SAMPLES[0]
        for grant, action, expected in (
            (load(folder), load(move), "human_rejected"),
            (load(folder), dict(load(move), file_count=41), "blocked"),
            (load(folder), {"action": "files.delete"}, "blocked"),
            (dict(load(folder), known_gaps=[]), {"action": "unknown"}, "blocked"),
            (dict(load(folder), consequential_actions=[], routine_actions=["files.move"],
                  custom_limits=[], known_gaps=[]), load(move), "human_rejected"),
        ):
            with self.subTest(action=action, expected=expected, consequential=grant["consequential_actions"]):
                receipt, _ = cli(grant, action, now, "--human-rejected")
                self.assertEqual(receipt["outcome"], expected)
                self.assertTrue(any("Caller reported human refusal" in check["detail"]
                                    for check in receipt["check_results"]))

    def test_every_key_rename_is_rejected_by_both_tools(self):
        for grant_name, action_name, now in SAMPLES:
            original = load(grant_name)
            action = load(action_name)
            self.assertEqual(rgr_lint.lint_grant(original, now=now)["exit_code"], 0)
            for path, key in key_paths(original):
                with self.subTest(sample=grant_name, path=key_label(path), key=key):
                    grant = copy.deepcopy(original)
                    node = grant
                    for segment in path:
                        node = node[segment]
                    typo = key + "x"
                    node[typo] = node.pop(key)
                    lint = rgr_lint.lint_grant(grant, now=now)
                    receipt, _ = cli(grant, action, now, "--human-confirmed")
                    self.assertEqual(lint["exit_code"], 2)
                    self.assertEqual(receipt["outcome"], "blocked")
                    error = next(error for error in lint["errors"] if f"Unknown key {typo!r}" in error)
                    self.assertIn(key_label(path).removeprefix("grant root.") if path else "root", error)
                    self.assertIn(f"Did you mean {key!r}?", error)
                    self.assertIn(error, receipt["check_results"][-1]["detail"])

    def test_misspelled_redaction_key_fails_closed_without_leaking_action(self):
        grant = load("grant.yaml")
        action = load("examples/action_allowed.json")
        grant["receipt_requirements"]["redact_field"] = grant["receipt_requirements"].pop("redact_fields")
        receipt, text = cli(grant, action, FLIGHT_TIME, "--human-confirmed")
        self.assertEqual(receipt["outcome"], "blocked")
        self.assertNotIn(action["payment_token"], text)

    def test_only_metadata_is_open_and_every_action_is_classified(self):
        path, action, now = SAMPLES[0]
        grant = load(path)
        grant["metadata"] = {"nested": {"pre_commit_check": False}, "custom_limit": 100}
        self.assertEqual(cli(grant, load(action), now)[0]["outcome"], "allowed")
        grant["metadata"] = []
        self.assertEqual(cli(grant, load(action), now)[0]["outcome"], "blocked")
        grant["metadata"] = {}
        grant["allowed_actions"].append("files.list")
        self.assertEqual(cli(grant, {"action": "files.list"}, now)[0]["outcome"], "blocked")
        grant["routine_actions"] = ["files.list"]
        self.assertEqual(cli(grant, {"action": "files.list"}, now)[0]["outcome"], "allowed")

    def check_duplicates(self, raw):
        status, lint = lint_file(raw, FOLDER_TIME)
        receipt, _ = cli(raw, {"action": "files.move", "file_count": 40}, FOLDER_TIME)
        self.assertEqual(status, 2)
        self.assertNotEqual(receipt["outcome"], "allowed")
        self.assertIn("Duplicate key", " ".join(lint["errors"]))
        self.assertIn("Duplicate key", receipt["check_results"][-1]["detail"])

    def test_duplicate_json_keys_at_root_and_in_nested_metadata(self):
        for prefix in ('{"allowed_actions": [],', '{"metadata": {"one": 1, "one": 2},'):
            with self.subTest(prefix=prefix):
                self.check_duplicates(prefix + json.dumps(load(SAMPLES[0][0]))[1:])

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML is optional")
    def test_duplicate_yaml_keys_at_root_and_in_nested_metadata(self):
        import yaml
        raw = yaml.safe_dump(load(SAMPLES[0][0]))
        for prefix in ("allowed_actions: []\n", "metadata:\n  one: 1\n  one: 2\n"):
            with self.subTest(prefix=prefix):
                self.check_duplicates(prefix + raw)

    def test_redaction_matrix_with_blocked_allowed_and_malformed_values(self):
        for grant_name, action_name, now, field, allowed, blocked, malformed in REDACTION_CASES:
            for case, value in (("allowed", allowed), ("blocked", blocked), ("malformed", malformed)):
                with self.subTest(grant=grant_name, field=field, case=case):
                    grant, action = load(grant_name), load(action_name)
                    action[field] = value
                    configure_redaction_case(grant, field, allowed)
                    expected = "allowed" if case == "allowed" else "blocked"
                    original, _ = cli(grant, action, now, "--human-confirmed")
                    self.assertEqual(original["outcome"], expected)
                    fields = grant.setdefault("receipt_requirements", {}).setdefault("redact_fields", [])
                    if field not in fields:
                        fields.append(field)
                    receipt, text = cli(grant, action, now, "--human-confirmed")
                    self.assertEqual(receipt["outcome"], original["outcome"])
                    self.assertEqual(receipt["proposed_action"][field], "[REDACTED]")
                    for pattern in visible_forms(field, value):
                        self.assertIsNone(re.search(pattern, text), pattern)

    def test_redaction_covers_notices_and_runtime_errors(self):
        grant_name, action_name, now = SAMPLES[1]
        grant, action = load(grant_name), load(action_name)
        secret = action["payment_token"]
        grant["known_gaps"][0]["owner"] = secret
        _, text = cli(grant, action, now, "--human-confirmed")
        self.assertNotIn(secret, text)
        with TemporaryDirectory() as tmp:
            bad_history = Path(tmp) / secret
            bad_history.write_text("invalid receipt\n", encoding="utf-8")
            receipt, text = cli(grant, action, now, "--human-confirmed", path=bad_history)
            self.assertEqual(receipt["outcome"], "error")
            self.assertNotIn(secret, text)

    def test_prohibition_coverage_is_limited_to_quoted_words(self):
        path, _, now = SAMPLES[0]
        grant = load(path)
        context = grant["request_context"]
        original = context["verbatim_request"]
        for text, expected in ((original, ["recorded_known_gap"]),
                               (original + " Never move payroll files.", ["recorded_known_gap", "unresolved"]),
                               (original.replace("delete", "rename"), ["unresolved"])):
            with self.subTest(text=text):
                context["verbatim_request"] = text
                report = rgr_lint.lint_grant(grant, now=now)
                self.assertEqual([f["status"] for f in report["findings"]
                                  if f["finding_id"] == "unmapped:prohibition"], expected)
                if "rename" in text:
                    self.assertTrue(any(f["finding_id"] == "orphan_covers_text" for f in report["findings"]))
        context["verbatim_request"] = original
        gap = next(gap for gap in grant["known_gaps"] if "covers_finding" in gap)
        del gap["covers_text"]
        report = rgr_lint.lint_grant(grant, now=now)
        self.assertEqual(report["exit_code"], 1)
        self.assertIn("covers_text", report["findings"][0]["resolution_reason"])
        match = report["findings"][0]["matched_request"]["text"]
        gap["covers_text"] = ["unmatched quotation", "  " + match.upper().replace(" ", "   ") + "  "]
        report = rgr_lint.lint_grant(grant, now=now)
        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(any(f["finding_id"] == "orphan_covers_text" for f in report["findings"]))

    def test_non_prohibition_coverage_honors_optional_quote(self):
        grant = load("grant.yaml")
        grant["known_gaps"][0]["covers_text"] = "a different quotation"
        report = rgr_lint.lint_grant(grant, now=FLIGHT_TIME)
        self.assertEqual(report["exit_code"], 1)
        self.assertEqual(report["findings"][0]["status"], "unresolved")

    def test_one_more_is_allowed_in_same_history_with_named_notice(self):
        grant_name, action_name, now = SAMPLES[0]
        grant = load(grant_name)
        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "decisions.jsonl"
            for filename, expected_count in ((action_name, 40), (FOLDER + "action_one_more.json", 1)):
                with self.subTest(proposal=filename):
                    action = load(filename)
                    self.assertEqual(action["file_count"], expected_count)
                    receipt, _ = cli(grant, action, now, path=history)
                    self.assertEqual(receipt["outcome"], "allowed")
                    self.assertIn("gap-no-running-total", {g["id"] for g in receipt["conditional_on_gaps"]})
                    self.assertIn("gap-no-running-total", {g.get("gap_id") for g in receipt["notices"]})

    def test_actual_write_time_differs_from_the_decision_clock(self):
        grant_name, action_name, now = SAMPLES[1]
        receipt, _ = cli(load(grant_name), load(action_name), now, "--human-confirmed")
        self.assertEqual(receipt["outcome"], "allowed")
        self.assertEqual(datetime.fromisoformat(receipt["evaluated_at"]), datetime(2026, 12, 5, 12, tzinfo=timezone.utc))
        self.assertNotEqual(receipt["timestamp"], receipt["evaluated_at"])

    def test_arrival_must_be_on_the_requested_local_date(self):
        grant_name, action_name, now = SAMPLES[1]
        for value, expected in (("2026-12-09T23:59:59-04:00", "blocked"),
                                ("2026-12-10T00:00:00-04:00", "allowed")):
            with self.subTest(arrival=value):
                receipt, _ = cli(load(grant_name), dict(load(action_name), arrival_time=value),
                                 now, "--human-confirmed")
                self.assertEqual(receipt["outcome"], expected)

