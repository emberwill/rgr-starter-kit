#!/usr/bin/env python3
"""Reconcile RGR-0.1 permission receipts with an independent work log."""

# The executor writes one UTF-8 JSON object per line to the work log when work
# starts. Required fields: work_id, started_at (offset-bearing ISO timestamp),
# grant_id, request_ref, action, and scope (object of parameters actually used).
# Optional run_id is evidence only. The checker does not write this log.

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
import json
import math
from pathlib import Path
import re


CATEGORIES = (
    "matched", "routine", "cleared_late", "different_scope", "no_clearance_found",
    "cleared_not_started", "cant_tell",
)
OUTCOMES = {"allowed", "blocked", "approval_missing", "human_rejected", "error"}
JOB_FIELDS = ("grant_id", "request_ref")
REDACTED = "[REDACTED]"
MISSING = object()
SCOPE_STATEMENT = (
    "Reconciliation compares the two records supplied. It can't find work that appears in neither, "
    "and a missing record is reported as not found in what was searched, not as proof that something "
    "did or didn't happen."
)


def instant(value):
    if not isinstance(value, str):
        return None
    try:
        # Python 3.10's fromisoformat does not accept the Z suffix directly.
        value = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        pass
    return None


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("JSON number must be finite")
    return number


@dataclass
class Record:
    line: int
    data: dict
    timestamp_key: str
    when: datetime | None
    problem: str | None

    @property
    def job(self):
        return tuple(self.data.get(field) for field in JOB_FIELDS)

    @property
    def job_values(self):
        return dict(zip(JOB_FIELDS, self.job))

    @property
    def clearance(self):
        return (
            self.data.get("receipt_type") == "permission_decision"
            and self.data.get("outcome") == "allowed"
            and self.data.get("is_consequential") is True
        )

    def reference(self):
        fields = (self.timestamp_key, "work_id", "outcome", "run_id")
        return {"line": self.line, **{key: self.data[key] for key in fields if key in self.data}}


@dataclass
class Source:
    name: str
    path: str
    records: list[Record]

    @cached_property
    def coverage(self):
        stamped = [record for record in self.records if record.when is not None]
        earliest = min(stamped, key=lambda r: r.when, default=None)
        latest = max(stamped, key=lambda r: r.when, default=None)
        return {
            "source": self.name,
            "path": self.path,
            "records_read": len(self.records),
            "records_usable": sum(r.problem is None for r in self.records),
            "time_window": {
                "earliest": earliest.data[earliest.timestamp_key] if earliest else None,
                "latest": latest.data[latest.timestamp_key] if latest else None,
            },
        }

    def searched(self, values):
        return {**self.coverage, "key_fields": list(values), "values": values}


def validate(data, source, timestamp_key, when, now):
    if when is None:
        return f"{timestamp_key} is missing or is not an offset-bearing ISO timestamp"
    for key in JOB_FIELDS:
        if not nonempty(data.get(key)):
            return f"{key} must be a nonempty string"
    if source == "approvals":
        if data.get("receipt_type") != "permission_decision":
            return "receipt_type must be permission_decision"
        if not isinstance(data.get("outcome"), str) or data["outcome"] not in OUTCOMES:
            return "outcome is missing or is not a recognized permission decision"
        if not isinstance(data.get("is_consequential"), bool):
            return "is_consequential must be a boolean"
        proposed = data.get("proposed_action")
        if not isinstance(proposed, dict):
            return "proposed_action must be an object"
        if data["outcome"] == "allowed" and not nonempty(proposed.get("action")):
            return "an allowed receipt must have a nonempty proposed_action.action"
    else:
        for key in ("work_id", "action"):
            if not nonempty(data.get(key)):
                return f"{key} must be a nonempty string"
        scope = data.get("scope")
        if not isinstance(scope, dict):
            return "scope must be an object"
        if "action" in scope and scope["action"] != data["action"]:
            return "scope.action conflicts with the top-level work action"
    if "run_id" in data and not nonempty(data["run_id"]):
        return "run_id must be a nonempty string when supplied"
    if when > now:
        return f"{timestamp_key} is after --now"
    return None


def read_source(name, path, now):
    timestamp_key = "timestamp" if name == "approvals" else "started_at"
    records = []
    with Path(path).open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            try:
                data = json.loads(
                    raw.decode("utf-8-sig" if line == 1 else "utf-8"),
                    parse_float=finite_float, parse_constant=finite_float,
                )
            except (ValueError, RecursionError):
                records.append(Record(line, {}, timestamp_key, None, "invalid UTF-8 or JSON on this line"))
                continue
            if not isinstance(data, dict):
                records.append(Record(line, {}, timestamp_key, None, "JSON line must contain an object"))
                continue
            when = instant(data.get(timestamp_key))
            problem = validate(data, name, timestamp_key, when, now)
            records.append(Record(line, data, timestamp_key, when, problem))
    return Source(name, path, records)


def equal_value(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal_value(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(equal_value(a, b) for a, b in zip(left, right))
    if isinstance(left, str) and left != right:
        left_time, right_time = instant(left), instant(right)
        return left_time is not None and left_time == right_time
    return left == right


def contains_redaction(value):
    if isinstance(value, dict):
        return any(contains_redaction(child) for child in value.values())
    if isinstance(value, list):
        return any(contains_redaction(child) for child in value)
    return value == REDACTED


def redacted_paths(scope, parent=()):
    for key, value in scope.items():
        path = (*parent, key)
        if value == REDACTED or (isinstance(value, list) and contains_redaction(value)):
            yield path
        elif isinstance(value, dict):
            yield from redacted_paths(value, path)


def report_value(value, path, masks):
    if any(path[:len(mask)] == mask for mask in masks):
        return REDACTED
    if isinstance(value, dict):
        return {key: report_value(child, (*path, key), masks) for key, child in value.items()}
    if any(mask[:len(path)] == path for mask in masks):
        return REDACTED
    return value


def compare_scope(work, receipt, masks=None):
    proposed = receipt.data["proposed_action"]
    scope = work.data["scope"]
    used = {**scope, "action": work.data["action"]}
    masked_here = set(redacted_paths(proposed))
    masks = masked_here if masks is None else masks | masked_here
    detail = {
        "receipt": receipt.reference(),
        "compared_keys": [],
        "not_comparable_redacted": sorted(".".join(path) for path in masked_here),
        "differences": {},
    }

    def compare(actual, approved, path):
        if path in masked_here:
            return
        if isinstance(actual, dict) and (isinstance(approved, dict) or approved is MISSING):
            for key, value in sorted(actual.items()):
                child = MISSING if approved is MISSING else approved.get(key, MISSING)
                compare(value, child, (*path, key))
            return
        name = ".".join(path)
        detail["compared_keys"].append(name)
        if approved is MISSING:
            detail["differences"][name] = {"work_value": report_value(actual, path, masks), "receipt_missing": True}
        elif not equal_value(actual, approved):
            detail["differences"][name] = {
                "work_value": report_value(actual, path, masks),
                "receipt_value": report_value(approved, path, masks),
            }

    for key in ("action", *sorted(scope.keys() - {"action"})):
        compare(used[key], proposed.get(key, MISSING), (key,))
    return detail


def search_for_clearance(work, masks):
    return {
        **work.job_values, "outcome": "allowed", "is_consequential": True,
        "action": report_value(work.data["action"], ("action",), masks),
        "scope": report_value(work.data["scope"], (), masks),
    }


def search_for_work(receipt, masks):
    proposed = receipt.data["proposed_action"]
    return {
        **receipt.job_values, "action": report_value(proposed["action"], ("action",), masks),
        "scope": {key: report_value(value, (key,), masks) for key, value in proposed.items() if key != "action"},
    }


def comparable_scope(detail):
    keys = detail["compared_keys"]
    return "action" in keys and any(key != "action" for key in keys)


def same_logged_second(work, receipt):
    # Check the supplied precision, including explicit zero fractions. A
    # fraction in the UTC offset does not describe the work clock's precision.
    return (0 <= (receipt.when - work.when).total_seconds() < 1
            and not re.search(r"[.,]\d+(?=Z$|[+-]\d)", work.data["started_at"]))


def match_routine(work, decisions, skew, masks):
    for receipt in sorted(decisions, key=lambda r: r.when, reverse=True):
        if (receipt.data["outcome"] != "allowed" or receipt.data["is_consequential"]
                or receipt.data["proposed_action"]["action"] != work.data["action"]
                or ((receipt.when - work.when).total_seconds() > skew
                    and not same_logged_second(work, receipt))):
            continue
        detail = compare_scope(work, receipt, masks)
        if not detail["differences"] and comparable_scope(detail):
            return receipt, detail
    return None


def classify_work(work, decisions, approvals, work_log, skew, masks):
    """Return the category, item, candidate clearances, and chosen receipts."""
    item = {"work": work.reference(), "job": work.job_values, "compared_keys": []}
    if work.problem:
        item.update(reason=work.problem, searched=work_log.searched({"line": work.line}))
        return "cant_tell", item, [], []

    searched = search_for_clearance(work, masks)
    usable = [receipt for receipt in decisions if receipt.problem is None]
    allowed = [receipt for receipt in usable if receipt.clearance]
    if not (work.data["scope"].keys() - {"action"}):
        possible = [r for r in allowed if r.data["proposed_action"]["action"]
                    in (work.data["action"], REDACTED)]
        item.update(reason="empty scope cannot establish what parameters were used",
                    searched=approvals.searched(searched))
        redacted = {".".join(path) for r in possible for path in redacted_paths(r.data["proposed_action"])}
        if redacted:
            item["not_comparable_redacted"] = sorted(redacted)
        return "cant_tell", item, possible, possible

    comparisons = [(receipt, compare_scope(work, receipt, masks)) for receipt in allowed]
    possible = [(receipt, d) for receipt, d in comparisons if not d["differences"]]
    if not possible and not any(
        receipt.data.get("is_consequential") is True
        and isinstance(receipt.data.get("proposed_action"), dict)
        and receipt.data["proposed_action"].get("action") == work.data["action"]
        for receipt in decisions
    ):
        routine = match_routine(work, usable, skew, masks)
        if routine is not None:
            receipt, detail = routine
            item.update(detail)
            return "routine", item, [], [receipt]

    if not allowed:
        item.update(
            reason="no clearance found in the approvals searched",
            non_allowed_receipts=[r.reference() for r in usable if r.data["outcome"] != "allowed"],
            searched=approvals.searched({key: searched[key] for key in
                                        (*JOB_FIELDS, "outcome", "is_consequential")}),
        )
        return "no_clearance_found", item, [], []

    comparable = [(receipt, d) for receipt, d in possible if comparable_scope(d)]
    if not possible and not any(key != "action" for _, detail in comparisons for key in detail["compared_keys"]):
        item.update(reason="no scope parameter besides the action could be compared",
                    candidates=[detail for _, detail in comparisons],
                    searched=approvals.searched(searched))
        item["compared_keys"] = sorted({key for _, detail in comparisons for key in detail["compared_keys"]})
        return "cant_tell", item, allowed, allowed
    if not possible:
        item.update(reason="clearance records for this job differ from the recorded work scope",
                    candidates=[detail for _, detail in comparisons])
        item["compared_keys"] = sorted({key for _, d in comparisons for key in d["compared_keys"]})
        return "different_scope", item, [], []

    if not comparable:
        reason = "redacted fields leave the action or all recorded parameters unverified"
        candidates = possible
    else:
        timely = [(r, d) for r, d in comparable
                  if (r.when - work.when).total_seconds() <= skew or same_logged_second(work, r)]
        if timely:
            latest = max(r.when for r, _ in timely)
            candidates = [(r, d) for r, d in timely if r.when == latest]
            category = "matched"
            reason = "more than one equally good timely clearance"
        else:
            candidates = comparable
            category = "cleared_late"
            reason = "more than one matching late clearance"
        if len(candidates) == 1:
            receipt, detail = candidates[0]
            item.update(detail)
            delta = (work.when - receipt.when).total_seconds()
            if category == "matched":
                item.update(lag_seconds=max(0.0, delta), clock_delta_seconds=delta)
            else:
                item["lateness_seconds"] = -delta
            work_run, receipt_run = work.data.get("run_id"), receipt.data.get("run_id")
            if work_run and receipt_run and work_run != receipt_run:
                item["run_id_conflict"] = {"work_log": work_run, "approvals": receipt_run}
            return category, item, [r for r, _ in possible], [receipt]

    item.update(reason=reason, candidates=[detail for _, detail in candidates],
                searched=approvals.searched(searched))
    item["compared_keys"] = sorted({key for _, d in candidates for key in d["compared_keys"]})
    return "cant_tell", item, [r for r, _ in possible], [r for r, _ in candidates]


def compare_hold_scope(first_hold, allowed, masks):
    before = report_value(first_hold.data["proposed_action"], (), masks)
    after = report_value(allowed.data["proposed_action"], (), masks)
    differences = {}
    redacted = sorted({".".join(path) for record in (before, after) for path in redacted_paths(record)})
    for key in sorted(before.keys() | after.keys()):
        if REDACTED in (before.get(key), after.get(key)):
            continue
        if key not in before:
            differences[key] = {"first_hold_missing": True, "allowed_value": after[key]}
        elif key not in after:
            differences[key] = {"first_hold_value": before[key], "allowed_missing": True}
        elif not equal_value(before[key], after[key]):
            differences[key] = {"first_hold_value": before[key], "allowed_value": after[key]}
    return {
        "scope_changed_during_hold": bool(differences),
        "scope_differences": differences,
        "not_comparable_redacted": redacted,
    }


def hold_waits(by_job, masks_by_job):
    for job, decisions in by_job.items():
        first_hold = None
        for receipt in sorted((r for r in decisions if r.problem is None), key=lambda r: (r.when, r.line)):
            if first_hold is None:
                if (receipt.data["is_consequential"]
                        and receipt.data["outcome"] in ("approval_missing", "blocked")):
                    first_hold = receipt
            elif receipt.clearance:
                yield {
                    "job": receipt.job_values,
                    "first_hold": first_hold.reference(),
                    "allowed": receipt.reference(),
                    "seconds": (receipt.when - first_hold.when).total_seconds(),
                    **compare_hold_scope(first_hold, receipt, masks_by_job[job]),
                }
                break


def sample_times(items, field):
    for item in items:
        identity = {"work": item["work"], "receipt": item["receipt"]} if "work" in item else {
            "receipt": item["clearances"][0]
        }
        yield {"job": item["job"], **identity, "seconds": item[field]}


def measure(values):
    values = list(values)
    return {"count": len(values), "total_seconds": sum(item["seconds"] for item in values), "items": values}


def reconcile(approvals, work_log, now, skew):
    items = {category: [] for category in CATEGORIES}
    notices = []
    by_job = defaultdict(list)
    masks_by_job = defaultdict(set)
    for receipt in approvals.records:
        if receipt.data.get("receipt_type") == "permission_decision" and all(map(nonempty, receipt.job)):
            by_job[receipt.job].append(receipt)
        if receipt.problem is None:
            masks_by_job[receipt.job].update(redacted_paths(receipt.data["proposed_action"]))

    # Use all work entries independently. Count a shared receipt once, with
    # timely evidence taking precedence over late or inconclusive evidence.
    evidence = defaultdict(list)
    priority = {"matched": 0, "cleared_late": 1, "cant_tell": 2}
    possible_lines = set()
    for work in work_log.records:
        decisions = by_job.get(work.job, []) if work.problem is None else []
        category, item, possible, chosen = classify_work(
            work, decisions, approvals, work_log, skew, masks_by_job[work.job] if decisions else set(),
        )
        items[category].append(item)
        possible_lines.update(r.line for r in possible)
        for receipt in chosen:
            if category != "routine":
                evidence[receipt.line].append((priority[category], item))
            if category in ("matched", "routine") and same_logged_second(work, receipt):
                notices.append({"work": work.reference(), "receipt": receipt.reference(),
                                "message": "The work log records whole seconds and can't show which "
                                           "came first within this second, the clearance or the start."})

    for receipt in approvals.records:
        if receipt.problem:
            item = {
                "approval": receipt.reference(), "job": receipt.job_values, "compared_keys": [],
                "reason": receipt.problem, "searched": approvals.searched({"line": receipt.line}),
            }
            items["cant_tell"].append(item)
        elif not receipt.clearance:
            continue
        elif receipt.line in evidence:
            uses = evidence[receipt.line]
            _, item = min(uses, key=lambda pair: pair[0])
            starts = sum(rank == priority["matched"] for rank, _ in uses)
            if starts > 1:
                notices.append({"receipt": receipt.reference(), "matched_starts": starts,
                                "message": f"Clearance on line {receipt.line} matched {starts} starts."})
        elif receipt.line in possible_lines:
            item = {
                "job": receipt.job_values, "compared_keys": [],
                "reason": "scope could fit recorded work, but this clearance was not selected",
                "searched": work_log.searched(search_for_work(receipt, masks_by_job[receipt.job])),
            }
            items["cant_tell"].append(item)
        else:
            item = {
                "job": receipt.job_values, "compared_keys": [],
                "reason": "matching start not found in the work log searched by --now",
                "age_seconds": (now - receipt.when).total_seconds(),
                "searched": work_log.searched(search_for_work(receipt, masks_by_job[receipt.job])),
            }
            items["cleared_not_started"].append(item)
        if receipt.clearance:
            item.setdefault("clearances", []).append(receipt.reference())

    work_counts = {name: sum("work" in item for item in group) for name, group in items.items()}
    clearance_counts = {name: sum(len(item.get("clearances", [])) for item in group)
                        for name, group in items.items()}
    return {
        "now": now.isoformat(),
        "skew_seconds": skew,
        "items": items,
        "notices": notices,
        "totals": {
            "work": {"total": len(work_log.records), "by_category": work_counts},
            "clearances": {"total": sum(r.clearance for r in approvals.records), "by_category": clearance_counts},
        },
        "time_lost": {
            "clearance_to_start_lag": measure(sample_times(items["matched"], "lag_seconds")),
            "hold_wait": measure(hold_waits(by_job, masks_by_job)),
            "unstarted_clearance_age": measure(sample_times(items["cleared_not_started"], "age_seconds")),
        },
        "scope_statement": SCOPE_STATEMENT,
    }


def display(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def print_search(searched, reason):
    record_name = "receipt" if searched["source"] == "approvals" else "work-log record"
    count = searched["records_read"]
    plural = "" if count == 1 else "s"
    window = searched["time_window"]
    span = f"{window['earliest']} to {window['latest']}" if window["earliest"] else "no parseable timestamps"
    keys = ", ".join(searched["key_fields"])
    print(f"    Searched {count} {record_name}{plural} in {searched['path']} "
          f"covering {span} ({searched['records_usable']} usable) "
          f"for {keys} = {display(searched['values'])}; {reason}.")


def print_text(report):
    print(f"Reconciliation at {report['now']} (clock skew allowance {report['skew_seconds']} s)")
    for category, group in report["items"].items():
        print(f"\n{category} ({len(group)})")
        for item in group:
            print(f"  Job {display(item['job'])}")
            for key in ("work", "approval", "receipt", "clearances"):
                if key in item:
                    print(f"    {key}: {display(item[key])}")
            print(f"    Compared keys: {display(item['compared_keys'])}")
            for key in ("not_comparable_redacted", "candidates", "non_allowed_receipts", "run_id_conflict"):
                if item.get(key):
                    print(f"    {key}: {display(item[key])}")
            for key in ("lag_seconds", "clock_delta_seconds", "lateness_seconds", "age_seconds"):
                if key in item:
                    print(f"    {key}: {item[key]:g}")
            if "searched" in item:
                print_search(item["searched"], item["reason"])
            elif "reason" in item:
                print(f"    {item['reason']}.")
    for notice in report["notices"]:
        print(f"\nNotice: {notice['message']}")
    print("\nRecord totals")
    for name, total in report["totals"].items():
        by_category = total["by_category"]
        counts = ", ".join(f"{key}={number}" for key, number in by_category.items())
        print(f"  {name}: {sum(by_category.values())} categorized / {total['total']} total ({counts})")
    print("\nTiming measures")
    for name, value in report["time_lost"].items():
        print(f"  {name.replace('_', ' ').capitalize()}: {value['count']} items, {value['total_seconds']:g} s")
        for entry in value["items"]:
            detail = {key: val for key, val in entry.items() if key != "seconds"}
            if name == "hold_wait" and not (entry["scope_changed_during_hold"] or entry["not_comparable_redacted"]):
                for key in ("scope_changed_during_hold", "scope_differences", "not_comparable_redacted"):
                    del detail[key]
            print(f"    {entry['seconds']:g} s {display(detail)}")
    print(f"\n{report['scope_statement']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approvals", required=True, help="permission receipt JSONL file")
    parser.add_argument("--work-log", required=True, help="independent work-log JSONL file")
    parser.add_argument("--now", help="offset-bearing ISO timestamp at which to reconcile (default: current UTC time)")
    parser.add_argument("--skew-seconds", type=int, default=0, help="nonnegative clock skew allowance")
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    args = parser.parse_args()
    now = datetime.now(timezone.utc) if args.now is None else instant(args.now)
    if now is None:
        parser.error("--now must be an offset-bearing ISO timestamp")
    if args.skew_seconds < 0:
        parser.error("--skew-seconds must be nonnegative")
    try:
        approvals = read_source("approvals", args.approvals, now)
        work_log = read_source("work_log", args.work_log, now)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    report = reconcile(approvals, work_log, now, args.skew_seconds)
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_text(report)
    items = report["items"]
    return int(any(items[key] for key in CATEGORIES if key not in ("matched", "routine"))
               or any("run_id_conflict" in item for item in items["matched"]))


if __name__ == "__main__":
    raise SystemExit(main())
