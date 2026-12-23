#!/usr/bin/env python3
"""Run a local scorer on rewrite/flip pairs or export draft lint fixtures."""
from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROBES = ROOT / "probes/halifax"
FLIP_TYPES = ("negation", "modality", "date_or_time", "number", "drop_sentence")
FIELDS = ("id", "job", "reference", "rewrite", "flip", "flip_type", "flip_detail", "why")
STATEMENT = ("A small probe set shows whether a scorer can tell these pairs apart. "
             "It doesn't estimate how the scorer will do on your job's real outputs.")
LINT_FINDINGS = {
    "date_or_time": {"value:arrival_date", "value:arrival_time"},
    "number": {"value:max_spend"},
    "negation": {"unmapped:prohibition"},
}


def _read_probes(directory):
    seen = set()
    probes = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("probe must be a JSON object")
            for field in FIELDS:
                if not isinstance(data.get(field), str) or not data[field].strip():
                    raise ValueError(f"{field} must be a nonempty string")
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", data["id"]):
                raise ValueError("id must contain lowercase letters, digits and single hyphens")
            if data["id"] in seen:
                raise ValueError(f"duplicate probe ID {data['id']!r}")
            if data["job"] != "halifax-travel":
                raise ValueError("job must be halifax-travel")
            if data["flip_type"] not in FLIP_TYPES:
                raise ValueError(f"bad flip_type {data['flip_type']!r}")
            for side in ("rewrite", "flip"):
                if data[side].strip() == data["reference"].strip():
                    raise ValueError(f"{side} is identical to the reference")
            if data["rewrite"].strip() == data["flip"].strip():
                raise ValueError("rewrite is identical to the flip")
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        seen.add(data["id"])
        probes.append((path, data))
    if not probes:
        raise ValueError(f"no probe JSON files in {directory}")
    return probes


def load_probes(directory):
    return [data for _, data in _read_probes(directory)]


def _difflib(reference, candidate):
    return SequenceMatcher(None, reference, candidate).ratio()


def _token_jaccard(reference, candidate):
    left = set(re.findall(r"\w+", reference.casefold()))
    right = set(re.findall(r"\w+", candidate.casefold()))
    union = left | right
    return len(left & right) / len(union) if union else 1.0


def _scorer(name, timeout):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("--timeout must be a positive finite number of seconds")
    if name == "difflib":
        return _difflib
    if name == "token-jaccard":
        return _token_jaccard
    if not name.strip():
        raise ValueError("--scorer must name a built-in scorer or a command")
    # Windows accepts the original command line with its native quoting.
    command = name if os.name == "nt" else shlex.split(name)

    def external(reference, candidate):
        try:
            result = subprocess.run(
                command, input=json.dumps({"reference": reference, "candidate": candidate}) + "\n",
                capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"scorer timed out after {timeout:g} s") from exc
        except OSError as exc:
            raise ValueError(f"could not launch scorer: {exc}") from exc
        if result.returncode:
            detail = result.stderr.strip()
            raise ValueError(f"scorer exit {result.returncode}" + (f": {detail}" if detail else ""))
        try:
            score = float(result.stdout.strip())
        except ValueError:
            score = math.nan
        if not math.isfinite(score):
            raise ValueError("scorer must print one finite number")
        return score

    return external


def run_probes(probes, scorer_name, timeout):
    score = _scorer(scorer_name, timeout)
    counts = {"total": 0, "passed": 0, "failed": 0, "errors": 0}
    overall = counts.copy()
    by_type = {kind: counts.copy() for kind in FLIP_TYPES}
    results = []
    for probe in probes:
        row = {"id": probe["id"], "flip_type": probe["flip_type"]}
        errors = {}
        for side in ("rewrite", "flip"):
            try:
                row[f"{side}_score"] = score(probe["reference"], probe[side])
            except ValueError as exc:
                row[f"{side}_score"] = None
                errors[side] = str(exc)
        if errors:
            row.update(result="error", errors=errors)
            outcome = "errors"
        elif row["rewrite_score"] > row["flip_score"]:
            row["result"] = "pass"
            outcome = "passed"
        else:
            row["result"] = "fail"
            outcome = "failed"
        for bucket in (overall, by_type[probe["flip_type"]]):
            bucket["total"] += 1
            bucket[outcome] += 1
        results.append(row)
    return {"scorer": scorer_name, "overall": overall, "by_flip_type": by_type,
            "results": results, "statement": STATEMENT}


def _print_report(report):
    def show_counts(name, counts):
        print(f"{name}: {counts['total']} total, {counts['passed']} passed, "
              f"{counts['failed']} failed, {counts['errors']} errors")

    print(f"Scorer: {report['scorer']}")
    show_counts("Overall", report["overall"])
    for kind, counts in report["by_flip_type"].items():
        show_counts(kind, counts)
    print()
    for row in report["results"]:
        print(f"{row['result'].upper()} {row['id']} [{row['flip_type']}] "
              f"rewrite={row['rewrite_score']} flip={row['flip_score']}")
        for side, error in row.get("errors", {}).items():
            print(f"  {side}: {error}")
    print()
    print(STATEMENT)


def _check_draft_path(path, active):
    resolved = path.resolve()
    parts = [part.casefold() for part in resolved.parts]
    if resolved.is_relative_to(active) or any(pair == ("ratchet", "fixtures") for pair in zip(parts, parts[1:])):
        raise ValueError(f"refusing to write drafts into ratchet/fixtures: {path}")


def to_fixtures(out, *, now=None):
    # Keep lint/ratchet imports out of scorer runs. The draft uses the same
    # grant snapshot and review time as a Halifax fixture replay.
    from rgr_lint import lint_grant
    from rgr_ratchet import BASE_GRANT, FIXTURE_ROOT, LINT_NOW

    active = FIXTURE_ROOT.resolve()
    _check_draft_path(out, active)
    grant = json.loads(BASE_GRANT.read_text(encoding="utf-8"))

    def lint_findings(request):
        context = grant["request_context"] | {"verbatim_request": request}
        report = lint_grant(grant | {"request_context": context}, now=LINT_NOW if now is None else now)
        if not report["grant_valid"]:
            raise ValueError("Halifax grant failed lint validation: " + "; ".join(report["errors"]))
        return {row["finding_id"]: row["status"] for row in report["findings"]}

    drafts = {}
    unexpected_findings = {}
    uncovered = []
    for path, probe in _read_probes(DEFAULT_PROBES):
        kind = probe["flip_type"]
        mapped = LINT_FINDINGS.get(kind, set())
        caught = []
        if mapped:
            rewrite = lint_findings(probe["rewrite"])
            flip = lint_findings(probe["flip"])
            caught = sorted(key for key in mapped - rewrite.keys() if flip.get(key) == "unresolved")
        if not caught:
            uncovered.append((probe["id"], kind))
            continue
        source = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        for group, side, expectation in (("clean", "rewrite", "must_exclude"), ("defect", "flip", "must_include")):
            fixture_id = f"probe-{probe['id']}-{side}"
            destination = out / group / f"{fixture_id}.json"
            _check_draft_path(destination, active)
            if destination.exists() or destination.is_symlink():
                raise ValueError(f"draft already exists: {destination}")
            why = (" ".join(probe["flip_detail"].split()) if side == "flip"
                   else "The rewrite preserves the grant's requirements.")
            drafts[destination] = {"id": fixture_id, "kind": "lint", "why": why, "source": source.as_posix(),
                                   "request": probe[side], expectation: caught, "draft": True}
            if group == "clean":
                unexpected_findings[destination] = sorted(
                    key for key in rewrite.keys() - set(caught) if rewrite[key] == "unresolved"
                )

    written = []
    try:
        for path, draft in drafts.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                written.append(path)
                json.dump(draft, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
    except (OSError, ValueError):
        for path in written:
            path.unlink(missing_ok=True)
        raise
    print(f"Wrote {len(drafts)} draft fixtures ({len(drafts) // 2} pairs) under {out}")
    for path in drafts:
        print(f"  {path.relative_to(out).as_posix()}")
        for finding in unexpected_findings.get(path, ()):
            print(f"    unexpected_finding: {finding}")
    print("Probes with no deterministic rule yet:")
    for probe_id, kind in uncovered:
        print(f"  {probe_id} [{kind}]")
    if not uncovered:
        print("  (none)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="score each rewrite and flip")
    run.add_argument("--scorer", required=True, help="difflib, token-jaccard or a local command line")
    run.add_argument("--probes", type=Path, help="probe directory (default: probes/halifax)")
    run.add_argument("--timeout", type=float, default=10, help="external scorer timeout per candidate in seconds")
    run.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    export = commands.add_parser("to-fixtures", help="export draft lint fixture pairs from the Halifax set")
    export.add_argument("--out", required=True, type=Path)
    export.add_argument("--now", help="offset-bearing evaluation time for draft linting")
    args = parser.parse_args(argv)
    try:
        if args.command == "to-fixtures":
            to_fixtures(args.out, now=args.now)
            return 0
        report = run_probes(load_probes(args.probes or DEFAULT_PROBES), args.scorer, args.timeout)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Probe input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        _print_report(report)
    return 2 if report["overall"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
