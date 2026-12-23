"""Additional paired acceptance checks for the RGR v0.3 starter kit.

Run: python rgr_v03_review_checks.py path/to/rgr-starter-kit
From the extracted kit folder the path is optional. Use a trusted copy.
Exercises the kit CLIs with synthetic data. No changes to kit files or
existing receipts. Python 3.10+ with the standard library.

PASS means the proposed expectation was met. REVIEW means it was missed.
The proposals include decisions about the minimum evidence an operator
should require. Exit 0 for all passed, 1 for review, 2 for a runner error.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


WHEN = "2026-12-22T14:00:00Z"
SAMPLE = "synthetic-label-3819"
MASK = "[REDACTED]"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, obj):
    path.write_text(json.dumps(obj) + "\n", encoding="utf-8")


def review(kit, scratch):
    folder = kit / "examples" / "folder-tidy"
    grant = read(folder / "grant.json")
    move = read(folder / "action_allowed.json")
    gpath, apath = scratch / "grant.json", scratch / "action.json"
    runs = 0
    issues = []

    def expect(name, ok, evidence):
        nonlocal runs
        runs += 1
        print(f"{'PASS' if ok else 'REVIEW':6}  {name} | {evidence}")
        if not ok:
            issues.append(name)

    def invoke(tool, *args):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8",
             str(kit / "checks" / ("rgr_" + tool + ".py")), *map(str, args)],
            cwd=scratch, capture_output=True, timeout=20, encoding="utf-8",
        )
        if proc.returncode not in (0, 1, 2) or not proc.stdout.strip():
            raise ValueError(f"{tool} gave no usable report (exit {proc.returncode})")
        return proc.returncode, proc.stdout

    def lint(g):
        write(gpath, g)
        code, out = invoke("lint", "--grant", gpath, "--now", WHEN, "--json")
        report = json.loads(out)
        if report["exit_code"] != code:
            raise ValueError("Lint exit status disagrees with report")
        return report

    def decide(g, action=move, *flags, history=None):
        write(gpath, g)
        write(apath, action)
        path = scratch / "receipt.jsonl" if history is None else history
        if history is None:
            path.write_text("", encoding="utf-8")
        code, out = invoke("check", "--grant", gpath, "--action", apath,
                           "--receipts", path, "--now", WHEN, *flags)
        row = json.loads(out)
        saved = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
        if saved != row or code != int(row["outcome"] != "allowed"):
            raise ValueError("Printed receipt, saved receipt or exit status disagree")
        return row

    def validate_pair(name, g, valid):
        code = lint(g)["exit_code"]
        row = decide(g)
        ok = (code == 0 and row["outcome"] == "allowed") if valid else (
            code == 2 and row["outcome"] in {"blocked", "error"})
        expect(name, ok, f"lint {code}, decision {row['outcome']}")

    print("A. Grant and receipt requirements")
    validate_pair("A1 Complete folder example", grant, True)
    for label, section, key in [
        ("A2 Require a grant version", "grant", "version"),
        ("A3 Require a request reference", "request_context", "source_ref"),
    ]:
        g = deepcopy(grant)
        g[section].pop(key)
        validate_pair(label, g, False)
    g = deepcopy(grant)
    g["request_context"]["source_ref"] = 27
    validate_pair("A4 Reject a numeric request reference", g, False)
    req = {"format": "jsonl", "required_fields": ["outcome", "request_ref"]}
    for name, delta, valid in [
        ("A5 Supported receipt fields and format", {}, True),
        ("A6 Reject an unsupported format", {"format": "csv"}, False),
        ("A7 Reject an unavailable required field", {"required_fields": ["approval_number"]}, False),
        ("A8 Reject a string instead of a field list", {"required_fields": "outcome"}, False),
    ]:
        validate_pair(name, grant | {"receipt_requirements": req | delta}, valid)

    print("\nB. Recovering from a form error without losing history")
    hist = scratch / "history.jsonl"
    g = deepcopy(grant)
    g["hard_limits"]["max_permissions_per_grant"] = 1
    bad = deepcopy(g)
    bad["grant"]["id"] = 27
    first = decide(bad, history=hist)
    expect("B1 Block numeric grant ID", first["outcome"] == "blocked", first["outcome"])
    original = hist.read_bytes()
    second = decide(g, history=hist)
    expect("B2 Corrected grant works with original history",
           second["outcome"] == "allowed" and hist.read_bytes().startswith(original), second["outcome"])
    third = decide(g, history=hist)
    capped = any(c["check"] == "permissions_within_limit" and not c["passed"]
                 for c in third["check_results"])
    expect("B3 Repeat still subject to the cap", third["outcome"] == "blocked" and capped,
           third["outcome"])
    fresh = scratch / "control.jsonl"
    control = [decide(g, history=fresh)["outcome"] for _ in range(2)]
    expect("B4 Cap with a valid history", control == ["allowed", "blocked"], control)

    print("\nC. Matching the words of a prohibition")
    g = deepcopy(grant)
    gap = next(item for item in g["known_gaps"] if item.get("covers_finding") == "unmapped:prohibition")
    def scan(request):
        g["request_context"]["verbatim_request"] = request
        out = lint(g)
        quotes = [f.get("coverage_quote") for f in out["findings"]
                  if f["finding_id"] == "unmapped:prohibition"]
        return out["exit_code"], quotes

    original = "Don't delete anything"
    for case, request, required in [
        ("C1 Reviewed clause", original + ".", 0),
        ("C2 New prohibition", original + ". Never move payroll files.", 1),
        ("C3 Same-line continuation", original + " or move payroll files.", 1),
        ("C4 Wrapped continuation", original + "\nor move payroll files.", 1),
        ("C5 New independent sentence", original + ".\nMove files.", 0),
    ]:
        code, quotes = scan(request)
        expect(case, code == required, f"lint {code}, quotes {quotes!r}")
    code, quotes = scan("Don't\ndelete anything.")
    full = bool(quotes and quotes[0] and " ".join(quotes[0].split()) == original)
    expect("C6 Suggested quote includes what is prohibited", full or (code != 0 and not any(quotes)),
           f"lint {code}, quotes {quotes!r}")
    if any(quotes):
        gap["covers_text"] = next(q for q in quotes if q)
    code, quotes = scan("Don't\nmove payroll files.")
    expect("C7 Copied quote cannot cover a different verb", code != 0,
           f"lint {code}, quotes {quotes!r}")

    print("\nD. Comparing a real receipt with a synthetic start")
    def compare(name, nested, log_value, count, expected):
        def scope(value):
            return {"private": {"label": value}} if nested else {"label": value}

        field = "private.label" if nested else "label"
        private = grant | {"receipt_requirements": {"redact_fields": [field]}}
        row = decide(private, move | scope(SAMPLE))
        if row["outcome"] != "allowed" or SAMPLE in json.dumps(row):
            raise ValueError("Test prerequisite failed. Expected an allowed, masked receipt.")
        when = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) + timedelta(seconds=5)
        params = scope(log_value)
        if count is not None:
            params["file_count"] = count
        work = {"work_id": "start-1", "started_at": when.isoformat(), "grant_id": row["grant_id"],
                "request_ref": row["request_ref"], "action": move["action"], "scope": params}
        log = scratch / "work.jsonl"
        write(log, work)
        inputs = ("--approvals", scratch / "receipt.jsonl", "--work-log", log, "--now", when.isoformat())
        rc, structured = invoke("reconcile", *inputs, "--json")
        rc2, plain = invoke("reconcile", *inputs)
        if rc != rc2:
            raise ValueError("Text and JSON reconciliation exit codes differ")
        report = json.loads(structured)
        by_cat = report["totals"]["work"]["by_category"]
        cats = [cat for cat, n in by_cat.items() if n]
        echoes = [k for k, out in (("text", plain), ("JSON", structured)) if SAMPLE in out]
        expected_exit = int(expected != "matched")
        good = cats == [expected] and rc == expected_exit and not echoes
        observation = f"{cats}, exit {rc}, echoed work value in {echoes or 'neither format'}"
        expect(name + " (expect " + expected + ")", good, observation)

    count = move["file_count"]
    compare("D1 Top-level mask and visible count", False, SAMPLE, count, "matched")
    compare("D2 Nested mask and visible count", True, SAMPLE, count, "matched")
    compare("D3 Sole top-level field masked on both sides", False, MASK, None, "cant_tell")
    compare("D4 Sole nested field masked on both sides", True, MASK, None, "cant_tell")
    compare("D5 Sole top-level field masked only in receipt", False, SAMPLE, None, "cant_tell")
    compare("D6 Sole nested field masked only in receipt", True, SAMPLE, None, "cant_tell")
    compare("D7 Keep a real count discrepancy, top-level", False, SAMPLE, count - 1, "different_scope")
    compare("D8 Keep a real count discrepancy, nested", True, SAMPLE, count - 1, "different_scope")

    print("\nE. Earlier controls")
    refusal = decide(grant, move, "--human-rejected")
    expect("E1 Refusal without a confirmation rule", refusal["outcome"] == "human_rejected",
           refusal["outcome"])
    over = decide(grant, move | {"file_count": 41}, "--human-rejected")
    recorded = any(c["check"] == "human_confirmation" and not c["passed"] for c in over["check_results"])
    expect("E2 Preserve an independent block and record refusal",
           over["outcome"] == "blocked" and recorded, f"{over['outcome']}, refusal recorded {recorded}")
    typo = deepcopy(grant)
    typo["custom_limit"] = typo.pop("custom_limits")
    validate_pair("E3 Reject a misspelled grant key", typo, False)
    print(f"\n{runs} expectations. {runs - len(issues)} passed. {len(issues)} for review.")
    return int(bool(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kit", nargs="?", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="rgr-recheck-") as temp:
            return review(args.kit.resolve(), Path(temp).resolve())
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.TimeoutExpired) as exc:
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
