"""Paired checks for the RGR v0.3 release candidate. Python 3.10+, standard library.

Run from the extracted kit folder, or supply that folder as the sole argument.
    python rgr_v03_release_checks.py path/to/rgr-starter-kit

Uses the kit's two command-line programs with synthetic examples in a temporary
directory. Leaves the kit and its receipt history alone. Exit 1 means at least
one proposed expectation was missed. Exit 2 means the review could not run.
The final observations describe scope choices and do not affect the exit code.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

FOLDER_TIME = "2026-12-22T14:00:00Z"
FLIGHT_TIME = "2026-12-05T12:00:00Z"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def review(root, tmp):
    folder = load(root / "examples/folder-tidy/grant.json")
    move = load(root / "examples/folder-tidy/action_allowed.json")
    booking = load(root / "examples/action_allowed.json")
    flight = load(root / "grant.yaml")  # Bundled file uses JSON syntax.
    failures = []
    count = 0

    def run(grant, action=None, *flags, now=FOLDER_TIME, history=None):
        nonlocal count
        count += 1
        g = tmp / "grant.json"
        g.write_text(json.dumps(grant), encoding="utf-8")
        check = action is not None
        tool = "rgr_check.py" if check else "rgr_lint.py"
        cmd = [sys.executable, "-B", "-S", str(root / "checks" / tool),
               "--grant", str(g), "--now", now, *flags]
        if check:
            a = tmp / "action.json"
            a.write_text(json.dumps(action), encoding="utf-8")
            log = tmp / f"{history or count}.jsonl"
            cmd.extend(["--action", str(a), "--receipts", str(log)])
        else:
            cmd.append("--json")
        proc = subprocess.run(cmd, cwd=tmp, text=True, encoding="utf-8",
                              capture_output=True, timeout=20)
        if proc.returncode not in (0, 1, 2) or not proc.stdout.strip():
            raise ValueError(f"{tool} returned {proc.returncode} without usable output. {proc.stderr}")
        result = json.loads(proc.stdout)
        if check:
            last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
            if last != result:
                raise ValueError(f"{tool} wrote a different receipt to the file")
            if proc.returncode != int(result["outcome"] != "allowed"):
                raise ValueError(f"{tool} exit status disagrees with its receipt")
        elif proc.returncode != result["exit_code"]:
            raise ValueError(f"{tool} exit status disagrees with its report")
        return result

    def expect(case, actual, expected):
        ok = actual == expected
        if not ok:
            failures.append(case)
        print(f"{'PASS' if ok else 'REVIEW':6}  {case} | got {actual!r}, expected {expected!r}")

    print("Proposed release checks")
    expect("A1  Ordinary folder move", run(folder, move)["outcome"], "allowed")
    expect("A2  Same move with an explicit refusal",
           run(folder, move, "--human-rejected")["outcome"], "human_rejected")
    expect("A3  Explicit refusal with a confirmation rule",
           run(flight, booking, "--human-rejected", now=FLIGHT_TIME)["outcome"], "human_rejected")

    over = dict(move, file_count=41)
    expect("B1  41 files with custom_limits", run(folder, over)["outcome"], "blocked")
    typo = deepcopy(folder)
    typo["custom_limit"] = typo.pop("custom_limits")
    expect("B2  41 files with the misspelled custom_limit",
           run(typo, over)["outcome"], "blocked")

    # The synthetic payment token is already on the sample's redaction list.
    # The extra amount and arrival do not occur in the grant or check bounds.
    sample = dict(booking, spend=542.75, arrival_time="2026-12-10T11:37:00-04:00")
    private = deepcopy(flight)
    private["receipt_requirements"]["redact_fields"].extend(["spend", "arrival_time"])
    rec = run(private, sample, "--human-confirmed", now=FLIGHT_TIME)
    expect("C1  Eligible flight remains eligible", rec["outcome"], "allowed")
    expect("C2  Payment token absent from the whole receipt",
           sample["payment_token"] not in json.dumps(rec), True)
    exposed = [k for k in ("spend", "arrival_time") if str(sample[k]) in json.dumps(rec)]
    expect("C3  Named travel values still visible anywhere in the receipt", exposed, [])

    def prohibitions(grant):
        report = run(grant)
        return (report["exit_code"], [f["status"] for f in report["findings"]
                                      if f["finding_id"] == "unmapped:prohibition"])

    covered = "recorded_known_gap"
    expect("D1  Deletion wording with its own gap", prohibitions(folder), (0, [covered]))
    payroll = deepcopy(folder)
    payroll["request_context"]["verbatim_request"] += " Never move payroll files."
    expect("D2  Unreviewed payroll clause added to the request",
           prohibitions(payroll), (1, [covered, "unresolved"]))

    print("\nScope observations, excluded from the verdict")
    for n in (40, 1):
        r = run(folder, dict(move, file_count=n), history="shared")
        print(f"  One shared receipt history, next proposal for {n} file(s)  {r['outcome']}")
    four = deepcopy(folder)
    ctx = four["request_context"]
    ctx["verbatim_request"] = ctx["verbatim_request"].replace("40 files", "4 files")
    print(f"  Request says 4, grant says 40  lint exit {run(four)['exit_code']}, "
          f"proposal for 40 {run(four, move)['outcome']}")
    early = dict(booking, arrival_time="2026-12-09T11:30:00-04:00")
    early_rec = run(flight, early, "--human-confirmed", now=FLIGHT_TIME)
    print(f"  Arrival on Dec 9 for a Dec 10 request  {early_rec['outcome']}")
    print(f"  Simulated decision time {FLIGHT_TIME}  receipt timestamp {early_rec['timestamp']}")
    print(f"\n{len(failures)} proposed expectation(s) need review.")
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kit", type=Path, nargs="?", default=Path.cwd(),
                        help="Extracted folder containing checks/ and examples/")
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="rgr-review-") as temp:
            return review(args.kit.resolve(), Path(temp).resolve())
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as exc:
        parser.error(f"Review could not run. {exc}")


import unittest


class OutsideReleaseReview(unittest.TestCase):
    def test_all_paired_release_checks(self):
        from contextlib import redirect_stdout
        from io import StringIO

        transcript = StringIO()
        with TemporaryDirectory(prefix="rgr-review-") as temp, redirect_stdout(transcript):
            result = review(Path(__file__).resolve().parents[1], Path(temp).resolve())
        self.assertEqual(result, 0, transcript.getvalue())

if __name__ == "__main__":
    sys.exit(main())

