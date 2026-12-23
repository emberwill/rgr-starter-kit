#!/usr/bin/env python3
"""Replay the RGR-0.1 defect and clean fixtures in memory."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re
import sys

from rgr_check import _parse_iso, evaluate_action
from rgr_lint import lint_grant


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = ROOT / "ratchet/fixtures"
LEDGER_PATH = ROOT / "ratchet/LEDGER.jsonl"
BASE_GRANT = ROOT / "ratchet/halifax-grant.json"
BASE_ACTION = ROOT / "examples/action_allowed.json"
LINT_NOW = "2026-12-05T12:00:00Z"
GROUPS = ("defect", "clean")
OUTCOMES = ("allowed", "blocked", "approval_missing", "human_rejected", "error")
FORMAT_VERSION = 1
FIXTURE_FIELDS = {"id", "kind", "why", "source", "added_in", "grant_overrides"}
EXPECTATIONS = {
    "lint": ("must_include", "must_exclude", "must_record"),
    "check": ("expected_outcome", "expected_failing_check"),
}
LEDGER_FIELDS = {
    "id", "date", "direction", "rule_family", "rule", "trigger", "change", "fixtures_added",
    "replay_before", "replay_after", "regressions", "decision", "decided_by", "rationale",
}


@dataclass(frozen=True)
class Fixture:
    group: str
    data: dict

    @property
    def id(self):
        return self.data["id"]


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _string_list(value):
    return isinstance(value, list) and all(_nonempty(item) for item in value)


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _read_json(path):
    return _object(json.loads(path.read_text(encoding="utf-8-sig")))


def apply_overrides(base, overrides):
    """Copy the base and replace existing object keys named by dotted paths."""
    result = deepcopy(base)
    paths = set(overrides)
    for path, value in overrides.items():
        parts = path.split(".")
        if not all(parts) or any(".".join(parts[:i]) in paths for i in range(1, len(parts))):
            raise ValueError(f"invalid or overlapping override path {path!r}")
        parent = result
        for key in parts[:-1]:
            if not isinstance(parent.get(key), dict):
                raise ValueError(f"override path is not an object path: {path!r}")
            parent = parent[key]
        if parts[-1] not in parent:
            raise ValueError(f"unknown override path {path!r}")
        parent[parts[-1]] = deepcopy(value)
    return result


def _validate_fixture(data, *, draft=False):
    _object(data)
    for key in ("id", "why", "source"):
        if not _nonempty(data.get(key)):
            raise ValueError(f"{key} must be a nonempty string")
    if len(data["why"].splitlines()) != 1:
        raise ValueError("why must be one line")
    if not draft or "added_in" in data:
        if not _nonempty(data.get("added_in")) or not re.fullmatch(r"[RA]\d{3,}", data["added_in"]):
            raise ValueError("added_in must be a ledger ID")
    kind = data.get("kind")
    if kind not in ("lint", "check"):
        raise ValueError("kind must be lint or check")
    if not isinstance(data.get("grant_overrides", {}), dict):
        raise ValueError("grant_overrides must be an object")
    if kind == "lint":
        extra = {"request"}
        if not _nonempty(data.get("request")):
            raise ValueError("request must be nonempty text")
        for key in ("must_include", "must_exclude"):
            if not _string_list(data.get(key, [])):
                raise ValueError(f"{key} must be an array of finding IDs")
        recorded = data.get("must_record", {})
        if not isinstance(recorded, dict) or not all(_nonempty(k) and _nonempty(v) for k, v in recorded.items()):
            raise ValueError("must_record must map finding IDs to covering gap IDs")
        include, exclude = set(data.get("must_include", [])), set(data.get("must_exclude", []))
        if not (include or exclude or recorded):
            raise ValueError("lint fixture must have at least one expectation")
        if (include | recorded.keys()) & exclude:
            raise ValueError("lint expectations contradict each other")
    else:
        extra = {"now", "human_confirmed", "action", "action_overrides"}
        try:
            _parse_iso(data.get("now"))
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"invalid now: {exc}") from exc
        if type(data.get("human_confirmed")) is not bool:
            raise ValueError("human_confirmed must be a boolean")
        action_keys = {"action", "action_overrides"} & data.keys()
        if len(action_keys) != 1 or not isinstance(data[next(iter(action_keys))], dict):
            raise ValueError("provide exactly one action or action_overrides object")
        if data.get("expected_outcome") not in OUTCOMES:
            raise ValueError("expected_outcome must be a recognized checker outcome")
        if "expected_failing_check" in data and not _nonempty(data["expected_failing_check"]):
            raise ValueError("expected_failing_check must be a check name")

    unknown = data.keys() - FIXTURE_FIELDS - set(EXPECTATIONS[kind]) - extra
    if draft and data.get("draft") is True:
        unknown -= {"draft"}
    if unknown:
        raise ValueError("unknown fixture fields: " + ", ".join(sorted(unknown)))


def load_fixtures(root, *, draft=False):
    fixtures = []
    seen = set()
    for group in GROUPS:
        directory = root / group
        if not directory.is_dir():
            raise ValueError(f"missing fixture directory {directory}")
        for path in sorted(directory.glob("*.json")):
            try:
                data = _read_json(path)
                _validate_fixture(data, draft=draft)
                if data["id"] in seen:
                    raise ValueError(f"duplicate fixture ID {data['id']!r}")
            except (OSError, ValueError) as exc:
                raise ValueError(f"{path}: {exc}") from exc
            seen.add(data["id"])
            fixtures.append(Fixture(group, data))
    if not fixtures:
        raise ValueError(f"no fixtures found under {root}")
    return fixtures


def _lint_result(case, grant, now):
    context = grant.get("request_context")
    if not isinstance(context, dict):
        raise ValueError("grant request_context must be an object")
    context["verbatim_request"] = case["request"]
    report = lint_grant(grant, now=now)
    if not report["grant_valid"]:
        raise ValueError("; ".join(report["errors"]))
    findings = [
        {"id": entry["finding_id"], "status": entry["status"],
         "covering_gap": entry["covering_gap"]["id"] if entry.get("covering_gap") else None,
         "match": entry["matched_request"]}
        for entry in report["findings"]
    ]
    ids = {entry["id"] for entry in findings}
    unresolved = {entry["id"] for entry in findings if entry["status"] == "unresolved"}
    covered = {(entry["id"], entry["covering_gap"]) for entry in findings
               if entry["status"] == "recorded_known_gap"}
    passed = (unresolved.issuperset(case.get("must_include", []))
              and ids.isdisjoint(case.get("must_exclude", []))
              and covered.issuperset(case.get("must_record", {}).items()))
    return passed, {"findings": findings}


def _check_result(case, grant, base_action):
    action = case.get("action")
    if action is None:
        action = apply_overrides(base_action, case["action_overrides"])
    outcome, checks, _ = evaluate_action(
        grant, deepcopy(action), human_confirmed=case["human_confirmed"], now=_parse_iso(case["now"]),
    )
    failing = [check["check"] for check in checks if not check["passed"]]
    passed = (outcome == case["expected_outcome"] and
              ("expected_failing_check" not in case or case["expected_failing_check"] in failing))
    return passed, {"outcome": outcome, "failing_checks": failing}


def replay(fixtures, *, base_grant=None, lint_now=LINT_NOW):
    grant = _read_json(BASE_GRANT) if base_grant is None else base_grant
    action = _read_json(BASE_ACTION)
    results = []
    for fixture in sorted(fixtures, key=lambda item: (GROUPS.index(item.group), item.id)):
        case = fixture.data
        kind = case["kind"]
        try:
            fixture_grant = apply_overrides(grant, case.get("grant_overrides", {}))
            passed, observed = (_lint_result(case, fixture_grant, lint_now) if kind == "lint"
                                else _check_result(case, fixture_grant, action))
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"fixture {fixture.id!r}: {exc}") from exc
        expected = {key: case[key] for key in EXPECTATIONS[kind] if key in case}
        results.append({"id": fixture.id, "group": fixture.group, "kind": kind, "passed": passed,
                        "expected": expected, "observed": observed})
    summary = {}
    for group in GROUPS:
        cases = [result for result in results if result["group"] == group]
        failures = [result["id"] for result in cases if not result["passed"]]
        summary[group] = {"passed": len(cases) - len(failures), "total": len(cases), "failures": failures}
    return {"format_version": FORMAT_VERSION, "summary": summary, "results": results}


def _indexed_results(report):
    if (type(report.get("format_version")) is not int or report["format_version"] != FORMAT_VERSION
            or not isinstance(report.get("results"), list) or not report["results"]):
        raise ValueError("baseline must be a version 1 replay JSON report with results")
    indexed = {}
    for result in report["results"]:
        _object(result)
        fixture_id = result.get("id")
        if (not _nonempty(fixture_id) or fixture_id in indexed or result.get("group") not in GROUPS
                or result.get("kind") not in ("lint", "check") or type(result.get("passed")) is not bool
                or not isinstance(result.get("expected"), dict) or not isinstance(result.get("observed"), dict)):
            raise ValueError(f"invalid or duplicate replay result for {fixture_id!r}")
        indexed[fixture_id] = result
    return indexed


def compare(baseline, current, *, retirements=None):
    old, new = _indexed_results(baseline), _indexed_results(current)
    common = sorted(old.keys() & new.keys())
    removed = old.keys() - new.keys()
    retirements = retirements or {}
    return {
        "newly_failing": [key for key in common if old[key]["passed"] and not new[key]["passed"]],
        "retired_fixtures": [
            {"id": key, "history_path": retirements.get(key), "removed_since_baseline": key in removed}
            for key in sorted(removed | (retirements.keys() - new.keys()))
        ],
        "newly_passing": [key for key in common if not old[key]["passed"] and new[key]["passed"]],
        "new_fixtures": sorted(new.keys() - old.keys()),
        "removed_fixtures": sorted(removed),
        "changed_expectations": [key for key in common if any(
            old[key][field] != new[key][field] for field in ("group", "kind", "expected")
        )],
        "replay": current,
    }


def _validate_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("date must be in YYYY-MM-DD form")
    date.fromisoformat(value)


def _regression_note(value):
    return (isinstance(value, dict) and value.keys() == {"fixture", "reason"}
            and all(_nonempty(item) for item in value.values()))


def _validate_rule_entry(entry):
    missing = LEDGER_FIELDS - entry.keys()
    if missing:
        raise ValueError("missing ledger fields: " + ", ".join(sorted(missing)))
    for key in ("date", "rule", "trigger", "change", "rationale"):
        if not _nonempty(entry[key]):
            raise ValueError(f"{key} must be a nonempty string")
    _validate_date(entry["date"])
    if entry["direction"] not in ("tighten", "relax") or entry["rule_family"] not in ("lint", "check"):
        raise ValueError("bad direction or rule_family")
    decision = entry["decision"]
    if decision not in ("adopted", "proposed", "rejected"):
        raise ValueError("bad decision")
    retired = _object(entry.get("fixtures_retired", {}))
    if not all(_nonempty(key) and _nonempty(value) for key, value in retired.items()):
        raise ValueError("fixtures_retired must map fixture IDs to history paths")
    if retired and decision != "proposed":
        raise ValueError("a retirement requires a separate decision entry")
    if (not isinstance(entry["regressions"], list)
            or not all(_nonempty(item) or _regression_note(item) for item in entry["regressions"])
            or (decision == "adopted" and entry["regressions"])):
        raise ValueError("regressions must be a list and must be empty for adoption")
    if (decision != "proposed" or entry["decided_by"] is not None) and not _nonempty(entry["decided_by"]):
        raise ValueError("decided_by must name the reviewer and date for a decision")
    _validate_replays(entry)


def _introduce_fixtures(entry, introduced):
    added = _object(entry.get("fixtures_added"))
    if added.keys() != set(GROUPS) or not all(_string_list(ids) for ids in added.values()):
        raise ValueError("fixtures_added must list defect and clean IDs")
    for group, ids in added.items():
        for fixture_id in ids:
            if fixture_id in introduced:
                raise ValueError(f"fixture {fixture_id!r} was already introduced")
            introduced[fixture_id] = (entry["id"], group)


def _validate_replays(entry):
    for key in ("replay_before", "replay_after"):
        evidence = _object(entry.get(key))
        for part, total in (("defect_caught", "defect_total"), ("clean_passing", "clean_total")):
            if (type(evidence.get(part)) is not int or type(evidence.get(total)) is not int
                    or not 0 <= evidence[part] <= evidence[total]):
                raise ValueError(f"invalid {key} counts")
        if not _nonempty(evidence.get("baseline")) or not re.fullmatch(r"[0-9a-f]{64}", evidence.get("sha256", "") if isinstance(evidence.get("sha256"), str) else ""):
            raise ValueError(f"invalid {key} baseline or sha256")


def _check_retirement_regressions(entry):
    recorded = {item["fixture"] for item in entry["regressions"] if _regression_note(item)}
    missing = entry.get("fixtures_retired", {}).keys() - recorded
    if missing:
        raise ValueError(f"{entry['id']}: retirement needs a regression with a reason for {', '.join(sorted(missing))}")


def adopted_retirements(entries):
    """Return the history paths of retirements with effective human adoption."""
    retired = {}
    for entry in entries:
        if entry["decision"] == "adopted":
            for fixture_id, history_path in entry.get("fixtures_retired", {}).items():
                if fixture_id in retired:
                    raise ValueError(f"duplicate adopted retirement for fixture {fixture_id!r}")
                retired[fixture_id] = history_path
    return retired


def load_ledger(path, fixtures):
    """Validate the ledger and active catalogue, returning effective rule entries."""
    proposals = {}
    latest_decisions = {}
    introduced = {}
    sequence = dict.fromkeys("RAND", 0)
    with path.open(encoding="utf-8-sig") as stream:
        for line, raw in enumerate(stream, 1):
            try:
                entry = _object(json.loads(raw))
                entry_id = entry.get("id")
                prefix = entry_id[:1] if isinstance(entry_id, str) else ""
                if prefix not in sequence:
                    raise ValueError("expected ledger ID starting with R, A, N or D")
                sequence[prefix] += 1
                expected_id = f"{prefix}{sequence[prefix]:03d}"
                if entry_id != expected_id:
                    raise ValueError(f"expected ledger ID {expected_id}, got {entry_id!r}")
                if prefix == "R":
                    _validate_rule_entry(entry)
                    for fixture_id, history_path in entry.get("fixtures_retired", {}).items():
                        _validate_archive(path.parent, fixture_id, history_path, introduced)
                    _introduce_fixtures(entry, introduced)
                    proposals[entry_id] = entry
                    continue
                _validate_date(entry.get("date"))
                target = entry.get("proposal")
                if not isinstance(target, str) or target not in proposals:
                    raise ValueError("proposal must reference an earlier rule entry")
                proposal = proposals[target]
                if prefix == "A":
                    if target in latest_decisions or proposal["decision"] != "proposed":
                        raise ValueError("an amendment requires a proposal awaiting its first decision")
                    if not all(_nonempty(entry.get(key)) for key in ("change", "rationale")):
                        raise ValueError("an amendment requires a change and rationale")
                    if set(entry) != {"id", "proposal", "date", "change", "rationale", "fixtures_added",
                                      "replay_before", "replay_after", "regressions"}:
                        raise ValueError("unexpected or missing amendment fields")
                    notes = entry["regressions"]
                    if not isinstance(notes, list) or not all(map(_regression_note, notes)):
                        raise ValueError("an amendment's regressions must name fixtures and reasons")
                    _validate_replays(entry)
                    _introduce_fixtures(entry, introduced)
                    proposal["replay_after"] = entry["replay_after"]
                    proposal["regressions"].extend(notes)
                    continue
                if prefix == "N":
                    notes = entry.get("regressions")
                    if (target in latest_decisions or proposal["decision"] != "proposed"
                            or not isinstance(notes, list) or not notes or not all(map(_regression_note, notes))):
                        raise ValueError("a note must add fixture regressions with reasons before a decision")
                    proposal["regressions"].extend(notes)
                    continue
                if entry.get("decision") not in ("adopted", "rejected") or not _nonempty(entry.get("decided_by")):
                    raise ValueError("a decision entry needs adopted or rejected and decided_by")
                if entry.get("baseline_sha256") != proposal["replay_after"]["sha256"]:
                    raise ValueError("baseline_sha256 must match the proposal's effective replay_after")
                _check_retirement_regressions(proposal)
                if entry["decision"] == "adopted" and any(
                    not _regression_note(item) or item["fixture"] not in proposal.get("fixtures_retired", {})
                    for item in proposal["regressions"]
                ):
                    raise ValueError("adoption requires resolving non-retirement regressions")
                latest_decisions[target] = entry
            except (OSError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
    if not proposals:
        raise ValueError(f"ledger has no entries: {path}")
    for entry_id, proposal in proposals.items():
        _check_retirement_regressions(proposal)
        decision = latest_decisions.get(entry_id)
        if decision is not None:
            proposal.update(decision=decision["decision"], decided_by=decision["decided_by"])
    entries = list(proposals.values())
    retired = adopted_retirements(entries)
    active = set()
    for fixture in fixtures:
        added_in = fixture.data["added_in"]
        if introduced.get(fixture.id) != (added_in, fixture.group):
            raise ValueError(f"fixture {fixture.id!r}: added_in {added_in!r} does not list this fixture")
        if fixture.id in retired:
            raise ValueError(f"fixture {fixture.id!r}: still active after adopted retirement")
        active.add(fixture.id)
    missing = introduced.keys() - active - retired.keys()
    if missing:
        raise ValueError(f"missing fixtures {', '.join(sorted(missing))} without an adopted retirement")
    return entries


def _validate_archive(directory, fixture_id, history_path, introduced):
    relative = Path(history_path)
    archive = (directory / relative).resolve()
    history = directory.resolve() / "history"
    if (relative.anchor or not archive.is_relative_to(history) or archive.suffix != ".json"
            or fixture_id not in introduced):
        raise ValueError(f"fixture {fixture_id!r}: retirement must archive a previously added fixture in history/")
    data = _read_json(archive)
    _validate_fixture(data)
    if data["id"] != fixture_id or data["added_in"] != introduced[fixture_id][0]:
        raise ValueError(f"fixture {fixture_id!r}: history file must match the fixture ID and added_in")


def _print_replay(report):
    for result in report["results"]:
        verdict = "PASS" if result["passed"] else "FAIL"
        print(f"{verdict} {result['group']} {result['id']}")
        if not result["passed"]:
            print("  Expected " + json.dumps(result["expected"], sort_keys=True))
            print("  Observed " + json.dumps(result["observed"], sort_keys=True))
    for group, label in (("defect", "Defect fixtures caught"), ("clean", "Clean fixtures passing")):
        counts = report["summary"][group]
        print(f"{label}: {counts['passed']}/{counts['total']}")
        print(f"  Failures: {', '.join(counts['failures']) or '(none)'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    replay_parser = commands.add_parser("replay", help="check all current fixtures")
    replay_parser.add_argument("--draft", type=Path, help="check a folder of draft fixtures without the ledger")
    compare_parser = commands.add_parser("compare", help="compare a fresh replay with saved replay JSON")
    for command in (replay_parser, compare_parser):
        command.add_argument("--json", action="store_true", help="emit machine-readable JSON")
        command.add_argument("--now", default=LINT_NOW, help="offset-bearing evaluation time for lint fixtures")
    compare_parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        baseline = _read_json(args.baseline) if args.command == "compare" else None
        draft = getattr(args, "draft", None)
        fixtures = load_fixtures(draft or FIXTURE_ROOT, draft=draft is not None)
        ledger = load_ledger(LEDGER_PATH, fixtures) if draft is None else None
        _parse_iso(args.now)
        current = replay(fixtures, lint_now=args.now)
        if args.command == "compare":
            report = compare(baseline, current, retirements=adopted_retirements(ledger))
            status = int(bool(report["newly_failing"] or report["removed_fixtures"]))
        else:
            report = current
            if draft is not None:
                report["draft"] = True
            status = int(any(counts["failures"] for counts in current["summary"].values()))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Ratchet input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        if draft is not None:
            print("Draft fixtures only. The adopted catalogue and ledger are unchanged.")
        if args.command == "compare":
            for key in ("newly_failing", "retired_fixtures", "newly_passing", "new_fixtures", "removed_fixtures",
                        "changed_expectations"):
                ids = report[key]
                label = f"{key.replace('_', ' ').capitalize()} ({len(ids)}):"
                if key == "retired_fixtures" and ids:
                    print(label)
                    for item in ids:
                        path = item["history_path"] or "(no history path recorded)"
                        previous = "" if item["removed_since_baseline"] else " (already absent from baseline)"
                        print(f"  {item['id']}: {path}{previous}")
                else:
                    print(f"{label} {', '.join(ids) or '(none)'}")
        _print_replay(current)
    return status


if __name__ == "__main__":
    sys.exit(main())
