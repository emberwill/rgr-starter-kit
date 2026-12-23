"""RGR v0.3 supplementary review for the folder and Halifax examples.

Run with a trusted copy: python rgr_v03_neon_followup.py path/to/rgr-starter-kit
The path is optional when run in the extracted kit directory. Python 3.10+.
Only the kit's checker and linter run, with temporary synthetic inputs.

F and G are proposed release checks. They ask for rejection of settings that
cannot be applied. H and I are observations, including deliberate scope choices.
Exit 0 means the proposals pass, 1 means at least one needs review, and 2 means
the review did not run to completion. This is separate from the supplied suite.
"""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def review(root, tmp):
    def load(name):
        return json.loads((root / name).read_text(encoding="utf-8"))

    folder = load("examples/folder-tidy/grant.json")
    move = load("examples/folder-tidy/action_allowed.json")
    halifax = load("grant.yaml")
    booking = load("examples/action_allowed.json")
    human_rule = next(c for c in halifax["pre_commit_checks"] if c["name"] == "human_confirmation")
    old, new = move["action"], "files.move_batch"
    batch = dict(move, action=new)
    above = dict(batch, file_count=41)
    pending = []
    calls = 0

    def run(grant, action=None, *flags, travel=False):
        nonlocal calls
        calls += 1
        g = tmp / "grant.json"
        g.write_text(json.dumps(grant), encoding="utf-8")
        now = "2026-12-05T12:00:00Z" if travel else "2026-12-22T14:00:00Z"
        options = ["--grant", str(g), "--now", now]
        if action is None:
            program = "rgr_lint.py"
            options.append("--json")
        else:
            program = "rgr_check.py"
            a = tmp / "proposal.json"
            a.write_text(json.dumps(action), encoding="utf-8")
            history = tmp / f"history-{calls}.jsonl"
            options += ["--action", str(a), "--receipts", str(history), *flags]
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", str(root / "checks" / program), *options],
            capture_output=True, encoding="utf-8", timeout=15, cwd=tmp,
        )
        result = json.loads(proc.stdout)
        if action is None:
            expected = result["exit_code"]
        else:
            if json.loads(history.read_text(encoding="utf-8")) != result:
                raise ValueError("Printed and saved receipts differed")
            expected = int(result["outcome"] != "allowed")
        if proc.returncode != expected:
            raise ValueError("Process status disagrees with report")
        return result

    def expect(label, ok, detail):
        print(f"{'PASS' if ok else 'REVIEW':6}  {label} | {detail}")
        if not ok:
            pending.append(label)

    def invalid(label, grant, action, *, travel=False):
        lint = run(grant, travel=travel)
        flags = ["--human-confirmed"] if travel else []
        receipt = run(grant, action, *flags, travel=travel)
        names = [item["check"] for item in receipt["check_results"]]
        ok = lint["exit_code"] == 2 and receipt["outcome"] in ("blocked", "error")
        expect(label, ok, f"lint {lint['exit_code']}, {receipt['outcome']}, checks {names}")

    print("F. A copied grant gets a new action name")
    stale = deepcopy(folder)
    stale["allowed_actions"] = [new]
    stale["consequential_actions"] = [old, new]
    invalid("F1 No allowed action can reach the file limits", stale, above)
    # Isolate the approval rule by removing count limits in this case only.
    stale_approval = dict(stale, custom_limits=[],
                          pre_commit_checks=[dict(human_rule, applies_to=[old])])
    invalid("F2 No allowed action can reach the confirmation rule", stale_approval, batch)
    both = dict(stale, pre_commit_checks=[dict(human_rule, applies_to=[old])])
    invalid("F3 Both protections still name the old action", both, above)

    corrected = deepcopy(both)
    corrected["consequential_actions"] = [new]
    for rule in corrected["custom_limits"] + corrected["pre_commit_checks"]:
        rule["applies_to"] = [new]
    for label, proposal, flags, outcome in [
        ("F4 Count over 40 even with approval", above, ["--human-confirmed"], "blocked"),
        ("F5 Count 40 without approval", batch, [], "approval_missing"),
        ("F6 Count 40 with approval", batch, ["--human-confirmed"], "allowed"),
        ("F7 Count 40 with refusal", batch, ["--human-rejected"], "human_rejected"),
    ]:
        code = run(corrected)["exit_code"]
        receipt = run(corrected, proposal, *flags)
        expect(label, code == 0 and receipt["outcome"] == outcome,
               f"lint {code}, {receipt['outcome']}")

    # Two genuinely available actions can have different rules.
    scoped = deepcopy(folder)
    scoped["allowed_actions"].append("files.list")
    scoped["routine_actions"] = ["files.list"]
    code = run(scoped)["exit_code"]
    verdict = run(scoped, {"action": "files.list"})["outcome"]
    expect("F8 Preserve separately scoped routine work", code == 0 and verdict == "allowed",
           f"lint {code}, {verdict}")

    print("\nG. Unsupported values in recognized settings")
    invalid("G1 Unsupported profile version", dict(folder, rgr_version="99.9"), move)
    condition = deepcopy(halifax)
    spend_rule = next(c for c in condition["pre_commit_checks"] if c["name"] == "spend_within_limit")
    spend_rule["condition"] = "only if international"
    invalid("G2 Unsupported condition on a spend check", condition, booking, travel=True)
    regular = run(halifax, booking, "--human-confirmed", travel=True)
    expect("G3 Supplied Halifax booking with valid confirmation", regular["outcome"] == "allowed",
           regular["outcome"])

    print("\nH. Observations about coverage. These do not set the exit status.")
    deadline = deepcopy(folder)
    deadline["request_context"]["verbatim_request"] += " Finish by 11:00."
    gap = dict(deadline["known_gaps"][0], id="finish-time", covers_finding="unmapped:deadline",
               description="No check of the 11:00 finish.",
               why_not_checked="The completion time is unknown at proposal time.")
    deadline["known_gaps"].append(gap)

    def show_deadlines(label):
        report = run(deadline)
        pairs = [(r["matched_request"]["text"], r["status"]) for r in report["findings"]
                 if r["finding_id"] == "unmapped:deadline"]
        print(label, "lint", report["exit_code"], pairs, report["errors"])

    show_deadlines("H1 One clock, unquoted gap")
    deadline["request_context"]["verbatim_request"] += " Send the report by 13:00."
    show_deadlines("H2 Added a new clock")
    gap["covers_text"] = "11:00"
    show_deadlines("H3 Quoted only the first clock")
    gap["covers_text"] = ["11:00", "13:00"]
    show_deadlines("H4 Quoted both clocks")
    partial = deepcopy(halifax)
    partial["known_gaps"][0]["covers_text"] = "round"
    report = run(partial, travel=True)
    print("H5 Partial quote", "lint", report["exit_code"],
          [(r["finding_id"], r["status"]) for r in report["findings"]])

    print("\nI. Setup and runtime observations. These do not set the exit status.")
    def observe(label, grant, proposal, travel=False):
        code = run(grant, travel=travel)["exit_code"]
        flags = ["--human-confirmed"] if travel else []
        receipt = run(grant, proposal, *flags, travel=travel)
        failed = [item["check"] for item in receipt["check_results"] if not item["passed"]]
        print(label, "lint", code, "decision", receipt["outcome"], "failed checks", failed)

    observe("I1 Allow and forbid", dict(folder, forbidden_actions=[old, "files.delete"]), move)
    expired = deepcopy(folder)
    expired["grant"]["expires_at"] = "2026-12-20T12:00:00Z"
    observe("I2 Past its expiry", expired, move)
    overdue = deepcopy(folder)
    overdue["known_gaps"][0]["review_date"] = "2026-12-21"
    observe("I3 Overdue destination review", overdue, move)
    observe("I4 File count as a string", folder, dict(move, file_count="40"))
    observe("I5 Travel spend as a string", halifax, dict(booking, spend="540.00"), True)
    limit = deepcopy(halifax)
    limit["hard_limits"]["max_spend"] = "650"
    observe("I6 Travel cap as a string", limit, booking, True)
    print(f"\n{len(pending)} proposed checks for review out of 11. {calls} CLI calls.")
    return int(bool(pending))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kit", nargs="?", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="rgr-supplement-") as name:
            return review(args.kit.resolve(), Path(name).resolve())
    except (ValueError, TypeError, IndexError, KeyError, StopIteration, OSError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))


import unittest
from contextlib import redirect_stdout
from io import StringIO


class OutsideReview(unittest.TestCase):
    def test_review_expectations(self):
        transcript = StringIO()
        with TemporaryDirectory(prefix="rgr-review-") as directory, redirect_stdout(transcript):
            result = review(Path(__file__).resolve().parents[1], Path(directory).resolve())
        self.assertEqual(result, 0, transcript.getvalue())


if __name__ == "__main__":
    sys.exit(main())
