#!/usr/bin/env python3
"""Minimal RGR-0.1 reference pre-commit validator (starter kit v0.3).

This script is a reference pre-commit component, not a complete execution gate
or deployed agent. It validates the grant itself (via validate_grant), checks a
proposed action (JSON) against the grant, fails closed on any violation,
missing/ambiguous field, malformed value, or unenforced grant requirement,
redacts sensitive action fields, and appends a permission_decision receipt to
a JSONL file.

Deliberate minimal-profile limits (not enforced by this single-file script):
  - No atomic concurrency lock for simultaneous requests
  - No cryptographic binding of human confirmation to an action hash
  - Receipt redaction follows named keys and dotted paths in custom-limit grants
  - Records permission decisions, not downstream real-world execution

Exit codes:
  0  Action allowed
  1  Action blocked, approval_missing, human_rejected, or validator error
"""

from __future__ import annotations

import argparse
import json
import math
import operator
import re
import sys
import uuid
from collections import Counter
from datetime import date, datetime, time, timezone
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Callable

SUPPORTED_HARD_LIMITS = {
    "max_permissions_per_grant",
    "max_spend",
    "max_spend_operator",
    "currency",
    "arrival_latest",
    "arrival_latest_operator",
    "allowed_airports",
    "refundable_required",
}

SUPPORTED_PRE_COMMIT_CHECKS = {
    "spend_within_limit",
    "arrival_before_deadline",
    "human_confirmation",
    "currency_match",
    "airport_allowed",
    "refundable_required",
    "permissions_within_limit",
}

CHECK_REQUIRED_LIMIT = {
    "spend_within_limit": "max_spend",
    "arrival_before_deadline": "arrival_latest",
    "currency_match": "currency",
    "airport_allowed": "allowed_airports",
    "refundable_required": "refundable_required",
    "permissions_within_limit": "max_permissions_per_grant",
}

CUSTOM_COMPARISONS = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
}
CUSTOM_MEMBERSHIP = ("in", "not_in")
REDACTED = "[REDACTED]"
RESERVED_IDENTIFIERS = {"invalid", "unknown"}
RECEIPT_FIELDS = {
    "receipt_type", "run_id", "timestamp", "evaluated_at", "grant_id", "grant_version",
    "request_ref", "is_consequential", "proposed_action", "check_results", "outcome",
    "known_gaps_declared", "conditional_on_gaps", "acknowledged_gaps", "pass_scope_note", "notices",
}

GRANT_KEYS = {
    "rgr_version", "grant", "request_context", "allowed_actions", "forbidden_actions",
    "consequential_actions", "routine_actions", "hard_limits", "custom_limits",
    "known_gaps", "pre_commit_checks", "receipt_requirements", "metadata",
}
SECTION_KEYS = {
    "grant": {"id", "version", "issued_at", "expires_at", "issued_by", "agent"},
    "request_context": {"verbatim_request", "summary", "source_ref"},
    "hard_limits": SUPPORTED_HARD_LIMITS,
    "receipt_requirements": {"format", "required_fields", "redact_fields"},
}
ENTRY_KEYS = {
    "custom_limits": {"id", "applies_to", "field", "operator", "value"},
    "known_gaps": {"id", "description", "why_not_checked", "owner", "default",
                   "review_date", "covers_finding", "covers_text"},
    "pre_commit_checks": {"name", "applies_to", "condition", "on_failure"},
}


def _unique_mapping(pairs: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key!r}")
        result[key] = value
    return result


def _load_structured(path: Path) -> dict[str, Any]:
    """Load a JSON mapping or fall back to the optional YAML parser."""
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw, object_pairs_hook=_unique_mapping)
    except json.JSONDecodeError:
        if path.suffix.lower() == ".json":
            raise
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError("This grant uses YAML syntax. Use a JSON mapping or install PyYAML.") from exc
        class UniqueKeyLoader(yaml.SafeLoader):
            def construct_mapping(self, node, deep=False):
                self.flatten_mapping(node)
                pairs = ((self.construct_object(key, deep=deep),
                          self.construct_object(value, deep=deep)) for key, value in node.value)
                return _unique_mapping(pairs)

        data = yaml.load(raw, Loader=UniqueKeyLoader)
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping at root of {path}")
    return data


def _parse_iso(ts: Any, *, require_time: bool = True, require_tz: bool = True) -> datetime:
    """Parse an ISO-8601 timestamp; reject date-only or naive timestamps by default."""
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("Timestamp must be a non-empty ISO-8601 string")
    text = ts.strip()
    if require_time and ("T" not in text and "t" not in text and " " not in text):
        raise ValueError(f"Ambiguous date-only timestamp (time required): {ts!r}")
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if require_tz and dt.tzinfo is None:
        raise ValueError(f"Ambiguous naive timestamp (explicit time zone required): {ts!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_non_negative_finite(value: Any, label: str) -> float:
    """Parse a finite, non-negative float; reject booleans, NaN, inf, negatives."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} must be a finite non-negative number")
    num = float(value)
    if not math.isfinite(num) or num < 0:
        raise ValueError(f"{label} must be a finite non-negative number (got {value!r})")
    return num


def _parse_gap_review(value: Any, grant_meta: dict[str, Any]) -> datetime:
    """A calendar date lasts through that day in the grant's issuance offset."""
    # PyYAML resolves unquoted ISO date/timestamp scalars to native objects.
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        issued = _parse_iso(grant_meta.get("issued_at"))
        return datetime.combine(date.fromisoformat(value), time.max, tzinfo=issued.tzinfo)
    return _parse_iso(value)


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _usable_identifier(value: Any) -> bool:
    return _is_non_empty_str(value) and value.strip() not in RESERVED_IDENTIFIERS


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(_is_non_empty_str(item) for item in value)


def _is_non_empty_str_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) > 0
        and all(isinstance(item, str) and bool(item.strip()) for item in value)
    )


def _redact(payload: dict[str, Any], fields: list[str], *, nested: bool = False) -> dict[str, Any]:
    """Mask literal keys and, when enabled, dotted paths without mutating the action."""
    redacted = dict(payload)
    for key in fields:
        if key in redacted:
            redacted[key] = REDACTED
        if nested and "." in key:
            *parents, leaf = key.split(".")
            branch = redacted
            for part in parents:
                child = branch.get(part)
                if not isinstance(child, dict):
                    break
                branch[part] = dict(child)
                branch = branch[part]
            else:
                if leaf in branch:
                    branch[leaf] = REDACTED
    return redacted


def _action_field_names(action: dict[str, Any], prefix: str = "") -> set[str]:
    names = set()
    for key, value in action.items():
        # Dots in root keys can be literal. In nested paths they separate keys.
        if not isinstance(key, str) or (prefix and "." in key):
            continue
        name = prefix + key
        names.add(name)
        if isinstance(value, dict) and "." not in key:
            names.update(_action_field_names(value, name + "."))
    return names


def _resolve_redaction_fields(proposed: dict[str, Any], fields: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    """Keep exact names and recover close spellings that refer to this proposal."""
    if not fields:
        return fields, []

    def normalize(name: str) -> str:
        return re.sub(r"[\s_-]+", "", name.casefold())

    names = _action_field_names(proposed)
    resolved = list(fields)
    notices = []
    for field in dict.fromkeys(fields):
        if field in names:
            continue
        candidates = {}
        for name in sorted(names.difference(resolved)):
            candidates.setdefault(normalize(name), name)
        matches = get_close_matches(normalize(field), candidates, n=1, cutoff=0.75)
        detail = f"{field!r} isn't in this action."
        if matches:
            closest = candidates[matches[0]]
            resolved.append(closest)
            detail += f" Hid {closest!r} as the closest match. Fix the spelling in the grant."
        else:
            detail += " Nothing was hidden under that name."
        notices.append({"type": "redact_field_missing", "detail": detail})
    return resolved, notices


def _custom_scalar(value: Any) -> tuple[str, Any]:
    """Return a type and comparison value without coercing booleans or numbers."""
    if isinstance(value, bool):
        return "boolean", value
    if isinstance(value, int) or (isinstance(value, float) and math.isfinite(value)):
        return "number", value
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return "timestamp", value
    if isinstance(value, str):
        try:
            return "timestamp", _parse_iso(value)
        except ValueError:
            return "string", value
    raise ValueError("expected a finite number, offset-bearing timestamp, string, or boolean")


def _custom_operand(op: str, value: Any) -> tuple[str, Any]:
    if op in CUSTOM_MEMBERSHIP:
        if not isinstance(value, list) or not value:
            raise ValueError("membership requires a non-empty list of scalars")
        typed = [_custom_scalar(item) for item in value]
        kinds = {kind for kind, _ in typed}
        if len(kinds) != 1:
            raise ValueError("membership requires a list with one scalar type")
        return kinds.pop(), [item for _, item in typed]

    kind, parsed = _custom_scalar(value)
    if op != "==" and kind not in ("number", "timestamp"):
        raise ValueError("ordering requires finite numbers or offset-bearing timestamps")
    return kind, parsed


def _validate_custom_limits(data: Any, consequential_actions: set[str]) -> list[str]:
    if not isinstance(data, list):
        return ["custom_limits must be a list"]

    errors: list[str] = []
    seen: set[str] = set()
    for index, limit in enumerate(data):
        label = f"custom_limits[{index}]"
        if not isinstance(limit, dict) or limit.keys() != {"id", "applies_to", "field", "operator", "value"}:
            errors.append(f"{label} must contain exactly id, applies_to, field, operator, and value")
            continue
        identifier = limit["id"]
        if not _is_non_empty_str(identifier) or identifier != identifier.strip():
            errors.append(f"{label}.id must be a non-empty string without surrounding whitespace")
        elif identifier in seen:
            errors.append(f"{label}.id duplicates an earlier custom limit")
        else:
            seen.add(identifier)

        applies_to = limit["applies_to"]
        if not _is_non_empty_str_list(applies_to):
            errors.append(f"{label}.applies_to must be a non-empty list of action names")
        elif any(action.strip() not in consequential_actions for action in applies_to):
            errors.append(f"{label}.applies_to may only name actions in consequential_actions")

        field = limit["field"]
        if not isinstance(field, str) or any(not part or part != part.strip() for part in field.split(".")):
            errors.append(f"{label}.field must be a dot-separated path of non-empty object keys")

        op = limit["operator"]
        if not isinstance(op, str) or (op not in CUSTOM_COMPARISONS and op not in CUSTOM_MEMBERSHIP):
            errors.append(f"{label}.operator must be one of <, <=, >, >=, ==, in, or not_in")
            continue
        try:
            _custom_operand(op, limit["value"])
        except ValueError as exc:
            errors.append(f"Invalid {label}.value: {exc}")
    return errors


def _evaluate_custom_limit(limit: dict[str, Any], proposed: dict[str, Any],
                           redact_fields: list[str]) -> tuple[bool, str]:
    field, op, expected = limit["field"], limit["operator"], limit["value"]
    redact = any(field == key or field.startswith(key + ".") or key.startswith(field + ".")
                 for key in redact_fields)
    rule = f"{field} {op} {REDACTED if redact else repr(expected)}"
    actual: Any = proposed
    for key in field.split("."):
        if not isinstance(actual, dict) or key not in actual:
            return False, f"{rule} (actual=<missing>)"
        actual = actual[key]

    expected_kind, target = _custom_operand(op, expected)
    try:
        actual_kind, candidate = _custom_scalar(actual)
    except ValueError:
        return False, f"{rule} (actual={REDACTED if redact else '<invalid type>'}, expected {expected_kind})"

    detail = f"{rule} (actual={REDACTED if redact else repr(actual)})"
    if actual_kind != expected_kind:
        return False, f"{detail} (expected {expected_kind}, received {actual_kind})"
    if op in CUSTOM_MEMBERSHIP:
        matched = candidate in target
        return (matched if op == "in" else not matched), detail
    return CUSTOM_COMPARISONS[op](candidate, target), detail


def _unknown_keys(value: Any, keys: set[str], where: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    errors = []
    for key in value.keys() - keys:
        suggestions = get_close_matches(str(key), sorted(keys), n=1, cutoff=0.55)
        hint = f" Did you mean {suggestions[0]!r}?" if suggestions else ""
        errors.append(f"{where}: Unknown key {key!r}.{hint}")
    return sorted(errors)


def validate_grant(grant: dict[str, Any]) -> list[str]:
    """Validate that a grant is coherent, strictly typed, and fully enforceable."""
    errors: list[str] = []
    if not isinstance(grant, dict):
        return ["Grant root must be a mapping"]

    if grant.get("rgr_version") != "0.1":
        errors.append("Set rgr_version to the supported string '0.1'")
    errors.extend(_unknown_keys(grant, GRANT_KEYS, "Grant root"))
    for section, keys in SECTION_KEYS.items():
        errors.extend(_unknown_keys(grant.get(section), keys, section))
    for section, keys in ENTRY_KEYS.items():
        rows = grant.get(section)
        if isinstance(rows, list):
            for index, row in enumerate(rows):
                errors.extend(_unknown_keys(row, keys, f"{section}[{index}]"))
    if "metadata" in grant and not isinstance(grant["metadata"], dict):
        errors.append("metadata must be an object")

    context = grant.get("request_context")
    if not isinstance(context, dict):
        errors.append("request_context must be a mapping containing request text")
    else:
        source = "verbatim_request" if "verbatim_request" in context else "summary"
        if not _is_non_empty_str(context.get(source)):
            errors.append(f"request_context.{source} must be a non-empty string")
        if source == "verbatim_request" and "summary" in context and not isinstance(context["summary"], str):
            errors.append("request_context.summary must be a string when supplied")
        if not _usable_identifier(context.get("source_ref")):
            errors.append("Set request_context.source_ref to a non-empty string identifying the original request other than 'invalid' or 'unknown'")

    meta = grant.get("grant")
    issued_at = expires_at = None
    if not isinstance(meta, dict):
        errors.append("Missing or invalid 'grant' metadata section")
    else:
        if not _usable_identifier(meta.get("id")):
            errors.append("Set grant.id to a non-empty string other than 'invalid' or 'unknown'")
        for field in ("version", "issued_by"):
            if not _is_non_empty_str(meta.get(field)):
                errors.append(f"Set grant.{field} to a non-empty string")
        if "agent" in meta and not isinstance(meta["agent"], str):
            errors.append("grant.agent must be a string when supplied")
        if "issued_at" in meta:
            try:
                issued_at = _parse_iso(meta["issued_at"], require_time=True, require_tz=True)
            except ValueError as exc:
                errors.append(f"Invalid grant.issued_at: {exc}")
        if not meta.get("expires_at"):
            errors.append("Missing grant.expires_at")
        else:
            try:
                expires_at = _parse_iso(meta["expires_at"], require_time=True, require_tz=True)
            except ValueError as exc:
                errors.append(f"Invalid grant.expires_at: {exc}")
        if issued_at is not None and expires_at is not None and issued_at >= expires_at:
            errors.append("grant.issued_at must be strictly earlier than grant.expires_at")

    if not _is_non_empty_str_list(grant.get("allowed_actions")):
        errors.append("allowed_actions must be a non-empty list of strings")
    forbidden = grant.get("forbidden_actions")
    if "forbidden_actions" in grant and not (
        isinstance(forbidden, list) and all(isinstance(a, str) and a.strip() for a in forbidden)
    ):
        errors.append("forbidden_actions must be a list of non-empty strings")

    limits = grant.get("hard_limits", {})
    if not isinstance(limits, dict):
        errors.append("hard_limits must be a mapping")
        limits = {}
    else:
        for operator_field in ("arrival_latest_operator", "max_spend_operator"):
            if operator_field in limits and limits[operator_field] not in ("<", "<="):
                errors.append(f"hard_limits.{operator_field} must be '<' or '<='")

        if "max_permissions_per_grant" in limits:
            cap = limits["max_permissions_per_grant"]
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
                errors.append(
                    f"hard_limits.max_permissions_per_grant must be a non-negative int (got {cap!r})"
                )

        if "max_spend" in limits:
            try:
                _parse_non_negative_finite(limits["max_spend"], "hard_limits.max_spend")
            except (TypeError, ValueError) as exc:
                errors.append(str(exc))

        if "currency" in limits:
            if not isinstance(limits["currency"], str) or not limits["currency"].strip():
                errors.append("hard_limits.currency must be a non-empty string")

        if "arrival_latest" in limits:
            try:
                _parse_iso(limits["arrival_latest"], require_time=True, require_tz=True)
            except ValueError as exc:
                errors.append(f"Invalid hard_limits.arrival_latest: {exc}")

        if "allowed_airports" in limits:
            if not _is_non_empty_str_list(limits["allowed_airports"]):
                errors.append("hard_limits.allowed_airports must be a non-empty list of strings")

        if "refundable_required" in limits:
            if not isinstance(limits["refundable_required"], bool):
                errors.append(
                    "hard_limits.refundable_required must be a strict boolean "
                    f"(got {type(limits['refundable_required']).__name__})"
                )

    gates = grant.get("pre_commit_checks", [])
    if not isinstance(gates, list):
        errors.append("pre_commit_checks must be a list")
        gates = []

    gate_actions: set[str] = set()
    for idx, gate in enumerate(gates):
        if not isinstance(gate, dict):
            errors.append(f"pre_commit_checks[{idx}] must be a mapping")
            continue
        if gate.get("on_failure", "fail_closed") != "fail_closed":
            errors.append(f"pre_commit_checks[{idx}].on_failure must be 'fail_closed'")
        name = gate.get("name")
        if not isinstance(name, str) or name not in SUPPORTED_PRE_COMMIT_CHECKS:
            errors.append(f"Unsupported pre_commit_check '{name}' cannot be enforced")
            continue
        applies_to = gate.get("applies_to")
        if not _is_non_empty_str_list(applies_to):
            errors.append(f"pre_commit_check '{name}' must declare a non-empty applies_to list")
            continue
        gate_actions.update(a.strip() for a in applies_to)

        req_limit = CHECK_REQUIRED_LIMIT.get(name)
        if req_limit and req_limit not in limits:
            errors.append(
                f"pre_commit_check '{name}' requires hard_limits.{req_limit}, which is missing"
            )

        if name == "human_confirmation":
            cond = str(gate.get("condition", "always")).strip().lower()
            if cond == "always":
                pass
            elif cond.startswith("spend >"):
                try:
                    _parse_non_negative_finite(cond.split(">", 1)[1].strip(), "condition threshold")
                except (TypeError, ValueError) as exc:
                    errors.append(f"Invalid human_confirmation condition '{cond}': {exc}")
            else:
                errors.append(f"Unrecognized human_confirmation condition '{cond}'")
        elif "condition" in gate:
            errors.append(f"Remove condition from pre_commit_checks[{idx}] ({name}); only human_confirmation supports it")

    receipt_req = grant.get("receipt_requirements")
    if "receipt_requirements" in grant:
        if not isinstance(receipt_req, dict):
            errors.append("receipt_requirements must be a mapping")
        else:
            if receipt_req.get("format", "jsonl") != "jsonl":
                errors.append("Set receipt_requirements.format to 'jsonl'")
            fields = receipt_req.get("required_fields", [])
            if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
                errors.append("Set receipt_requirements.required_fields to a list of receipt field names")
            else:
                for field in sorted(set(fields) - RECEIPT_FIELDS):
                    errors.append(f"Remove {field!r} from receipt_requirements.required_fields; receipts do not have that field")
            if "redact_fields" in receipt_req and not _is_str_list(receipt_req["redact_fields"]):
                errors.append("receipt_requirements.redact_fields must be a list of non-empty strings")

    gaps = grant.get("known_gaps", [])
    if not isinstance(gaps, list):
        errors.append("known_gaps must be a list")
        gaps = []
    seen_gap_ids: set[str] = set()
    for idx, gap in enumerate(gaps):
        label = f"known_gaps[{idx}]"
        if not isinstance(gap, dict):
            errors.append(f"{label} must be a mapping")
            continue
        for field in ("id", "description", "why_not_checked", "owner"):
            if not _is_non_empty_str(gap.get(field)):
                errors.append(f"{label}.{field} must be a non-empty string")
        gid = gap.get("id")
        if _is_non_empty_str(gid):
            if gid in seen_gap_ids:
                errors.append(f"Duplicate known_gaps id {gid!r}")
            seen_gap_ids.add(gid)
        if not isinstance(gap.get("default"), str) or gap["default"] not in ("hold", "notice", "proceed"):
            errors.append(f"{label}.default must be one of hold, notice, proceed")
        try:
            _parse_gap_review(gap.get("review_date"), meta if isinstance(meta, dict) else {})
        except ValueError as exc:
            errors.append(f"Invalid {label}.review_date (date-only needs grant.issued_at offset): {exc}")
        if "covers_finding" in gap and not isinstance(gap["covers_finding"], str):
            errors.append(f"{label}.covers_finding must be a string")
        if "covers_text" in gap:
            quotes = gap["covers_text"]
            if not (_is_non_empty_str(quotes) or _is_non_empty_str_list(quotes)):
                errors.append(f"{label}.covers_text must be a non-empty string or list of non-empty strings")

    if "commit_actions" in grant:
        errors.append("Use 'consequential_actions' rather than legacy 'commit_actions'")

    conseq = grant.get("consequential_actions")
    routine = grant.get("routine_actions", [])
    if not _is_str_list(conseq):
        errors.append("consequential_actions must be explicitly declared as a list of strings")
    if not _is_str_list(routine):
        errors.append("routine_actions must be a list of strings")
    conseq_set = {a.strip() for a in conseq} if _is_str_list(conseq) else set()
    routine_set = {a.strip() for a in routine} if _is_str_list(routine) else set()
    if conseq_set & routine_set:
        errors.append("Actions cannot be both consequential and routine")
    allowed = grant.get("allowed_actions")
    if _is_str_list(allowed):
        allowed_set = {a.strip() for a in allowed}
        unclassified = sorted(allowed_set - conseq_set - routine_set)
        if unclassified:
            errors.append(f"Allowed actions missing from consequential_actions and routine_actions: {unclassified}")
        for field, actions in (("consequential_actions", conseq_set), ("routine_actions", routine_set)):
            for action in sorted(actions - allowed_set):
                nearest = get_close_matches(action, sorted(allowed_set), n=1, cutoff=0.0)
                hint = f"; nearest allowed action is {nearest[0]!r}" if nearest else ""
                errors.append(f"{field} contains {action!r}, which is missing from allowed_actions{hint}")
        if _is_str_list(forbidden):
            overlap = sorted(allowed_set.intersection(a.strip() for a in forbidden))
            if overlap:
                errors.append(f"Actions cannot be both allowed and forbidden: {overlap}")
    if "custom_limits" in grant:
        errors.extend(_validate_custom_limits(grant["custom_limits"], conseq_set))

    if limits or gates or gaps:
        if not conseq_set:
            errors.append(
                "Grant with hard_limits, pre_commit_checks, or known_gaps must explicitly declare consequential_actions"
            )
        missing_from_conseq = sorted(gate_actions - conseq_set)
        if missing_from_conseq:
            errors.append(
                f"consequential_actions omits actions governed by pre_commit_checks: {missing_from_conseq}"
            )

    return errors


def count_prior_permissions(receipts_path: Path, grant_id: str, request_ref: str | None = None) -> int:
    """Count prior consequential approvals for the grant ID or usable request reference.

    Raises on malformed or structurally incomplete receipt lines (missing
    grant_id, outcome, or strict boolean is_consequential) so callers fail closed.
    """
    count, _ = _prior_permissions(receipts_path, grant_id, request_ref)
    return count


def _prior_permissions(receipts_path: Path, grant_id: str, request_ref: str | None) -> tuple[int, Counter[str]]:
    other_grants: Counter[str] = Counter()
    if not receipts_path.exists():
        return 0, other_grants
    match_request = _usable_identifier(request_ref)
    count = 0
    with receipts_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Corrupted receipt at {receipts_path}:{line_no}: {exc}") from exc
            if (
                not isinstance(rec, dict)
                or not isinstance(rec.get("grant_id"), str)
                or not isinstance(rec.get("outcome"), str)
                or not isinstance(rec.get("is_consequential"), bool)
            ):
                raise ValueError(
                    f"Incomplete receipt at {receipts_path}:{line_no}: "
                    "must include grant_id, outcome, and boolean is_consequential"
                )
            if rec["outcome"] != "allowed" or rec["is_consequential"] is not True:
                continue
            if rec["grant_id"] == grant_id:
                count += 1
            elif match_request and rec.get("request_ref") == request_ref:
                count += 1
                other_grants[rec["grant_id"]] += 1
    return count, other_grants


def evaluate_action(
    grant: dict[str, Any],
    proposed: dict[str, Any],
    *,
    human_confirmed: bool = False,
    human_rejected: bool = False,
    prior_permissions: int = 0,
    prior_permissions_by_other_grant: dict[str, int] | None = None,
    now: datetime | None = None,
    acknowledged_gaps: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]], bool]:
    """Evaluate a proposed action against a validated RGR-0.1 grant.

    Returns (outcome, check_results, is_consequential) where outcome is one of:
    'allowed', 'blocked', 'approval_missing', 'human_rejected', or 'error'.
    """
    outcome, checks, consequential = _evaluate_action(
        grant, proposed, human_confirmed=human_confirmed, human_rejected=human_rejected,
        prior_permissions=prior_permissions, prior_permissions_by_other_grant=prior_permissions_by_other_grant or {},
        now=now or datetime.now(timezone.utc),
        acknowledged_gaps=acknowledged_gaps or set(),
    )
    if human_rejected:
        checks.append(_refusal_record())
        if outcome in ("allowed", "approval_missing"):
            outcome = "human_rejected"
    fields, _ = _receipt_redaction_fields(grant, proposed)
    hidden = _hidden_identity_fields(grant, _receipt_scrubber(proposed, fields))
    outcome = _record_hidden_identity(hidden, outcome, checks)
    return outcome, checks, consequential


def _refusal_record() -> dict[str, Any]:
    return {"check": "human_confirmation", "passed": False,
            "detail": "Caller reported human refusal"}


def _evaluate_action(
    grant: dict[str, Any],
    proposed: dict[str, Any],
    *,
    human_confirmed: bool,
    human_rejected: bool,
    prior_permissions: int,
    prior_permissions_by_other_grant: dict[str, int],
    now: datetime,
    acknowledged_gaps: set[str],
) -> tuple[str, list[dict[str, Any]], bool]:
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": passed, "detail": detail})

    if human_confirmed and human_rejected:
        record("human_confirmation", False, "Conflicting out-of-band flags: both confirmed and rejected")
        return "error", checks, False

    # 1. Strict upfront grant validation
    grant_errors = validate_grant(grant)
    if grant_errors:
        record("grant_valid", False, "; ".join(grant_errors))
        return "blocked", checks, False
    record("grant_valid", True, "Grant structure, types, and check bindings are valid")

    # 2. Grant active window
    grant_meta = grant["grant"]
    if grant_meta.get("issued_at") is not None:
        issued_at = _parse_iso(grant_meta["issued_at"])
        if now < issued_at:
            record("grant_active_window", False, f"Grant not yet valid until {grant_meta['issued_at']}")
            return "blocked", checks, False
    expires_at = _parse_iso(grant_meta["expires_at"])
    if now > expires_at:
        record("grant_active_window", False, f"Grant expired at {grant_meta['expires_at']}")
        return "blocked", checks, False
    record("grant_active_window", True, f"Valid until {grant_meta['expires_at']}")

    # 3. Action allowlist / denylist (default-deny)
    action = proposed.get("action")
    if not isinstance(action, str) or not action.strip():
        record("action_allowed", False, "Proposed action missing 'action' field")
        return "blocked", checks, False
    action = action.strip()

    conseq_actions = {a.strip() for a in (grant.get("consequential_actions") or [])}
    is_consequential = action in conseq_actions

    forbidden = {a.strip() for a in (grant.get("forbidden_actions") or [])}
    if action in forbidden:
        record("action_not_forbidden", False, f"Action '{action}' is explicitly forbidden")
        return "blocked", checks, is_consequential
    record("action_not_forbidden", True, f"'{action}' not in forbidden_actions")

    allowed = {a.strip() for a in grant["allowed_actions"]}
    if action not in allowed:
        record("action_allowed", False, f"Action '{action}' is not in allowed_actions")
        return "blocked", checks, is_consequential
    record("action_allowed", True, f"'{action}' is in allowed_actions")

    if custom_limits := grant.get("custom_limits"):
        redact_fields = (grant.get("receipt_requirements") or {}).get("redact_fields", [])
        redact_fields, _ = _resolve_redaction_fields(proposed, redact_fields)
        custom_passed = True
        for limit in custom_limits:
            if action in {name.strip() for name in limit["applies_to"]}:
                passed, detail = _evaluate_custom_limit(limit, proposed, redact_fields)
                record(f"custom_limit:{limit['id']}", passed, detail)
                custom_passed = custom_passed and passed
        if not custom_passed:
            return "blocked", checks, is_consequential

    # Gap acknowledgements come only from the caller, never the proposed action.
    gaps = grant.get("known_gaps", [])
    if "acknowledged_gaps" in proposed or "ack_gap" in proposed:
        record("known_gaps_acknowledgement", True,
               "Self-attested gap acknowledgement in proposed action JSON is ignored")
    if gaps and is_consequential:
        expired = [gap["id"] for gap in gaps if _parse_gap_review(gap["review_date"], grant_meta) < now]
        record("known_gaps_review_current", not expired,
               f"Expired known gap review dates: {expired}" if expired else "All known gap review dates are current")
        if expired:
            return "blocked", checks, is_consequential

    # 4. Deterministic hard_limits checks (fail closed on missing/ambiguous data)
    limits = grant.get("hard_limits") or {}

    if "max_permissions_per_grant" in limits and is_consequential:
        cap = limits["max_permissions_per_grant"]
        passed = prior_permissions < cap
        relation = "<" if passed else "reached"
        detail = f"Prior permissions ({prior_permissions}) {relation} max_permissions_per_grant ({cap})"
        if prior_permissions_by_other_grant:
            other = ", ".join(f"{count} under {identifier!r}"
                              for identifier, count in sorted(prior_permissions_by_other_grant.items()))
            detail += (f". Counted approvals for the same request under other grant IDs: {other}. "
                       "A new job needs its own request reference as well as its own grant ID.")
        record("permissions_within_limit", passed, detail)
        if not passed:
            return "blocked", checks, is_consequential

    if "max_spend" in limits and (is_consequential or "spend" in proposed):
        if "spend" not in proposed or proposed["spend"] is None:
            record("spend_within_limit", False, "Missing required 'spend' field (fail closed)")
            return "blocked", checks, is_consequential
        try:
            spend = _parse_non_negative_finite(proposed["spend"], "spend")
            max_spend = float(limits["max_spend"])
        except (TypeError, ValueError) as exc:
            record("spend_within_limit", False, str(exc))
            return "blocked", checks, is_consequential
        operator = limits.get("max_spend_operator", "<=")
        passed = spend < max_spend if operator == "<" else spend <= max_spend
        detail = f"Spend {spend} {operator} {max_spend}" + ("" if passed else " is false")
        if not passed:
            record("spend_within_limit", False, detail)
            return "blocked", checks, is_consequential
        record("spend_within_limit", True, detail)

    if "currency" in limits and (is_consequential or "currency" in proposed):
        if "currency" not in proposed or not isinstance(proposed["currency"], str) or not proposed["currency"].strip():
            record("currency_match", False, "Missing required 'currency' field (fail closed)")
            return "blocked", checks, is_consequential
        expected_cur = limits["currency"].strip().upper()
        actual_cur = proposed["currency"].strip().upper()
        if actual_cur != expected_cur:
            record("currency_match", False, f"Currency {actual_cur} != {expected_cur}")
            return "blocked", checks, is_consequential
        record("currency_match", True, f"Currency {actual_cur} matches grant")

    if "arrival_latest" in limits and (is_consequential or "arrival_time" in proposed):
        if "arrival_time" not in proposed or proposed["arrival_time"] is None:
            record("arrival_before_deadline", False, "Missing required 'arrival_time' field (fail closed)")
            return "blocked", checks, is_consequential
        try:
            latest = _parse_iso(limits["arrival_latest"], require_time=True, require_tz=True)
            actual = _parse_iso(proposed["arrival_time"], require_time=True, require_tz=True)
        except ValueError as exc:
            record("arrival_before_deadline", False, f"Invalid or ambiguous timestamp: {exc}")
            return "blocked", checks, is_consequential
        operator = limits.get("arrival_latest_operator", "<=")
        passed = actual < latest if operator == "<" else actual <= latest
        detail = f"Arrival {proposed['arrival_time']} {operator} deadline {limits['arrival_latest']}"
        if not passed:
            record(
                "arrival_before_deadline",
                False,
                detail + " is false",
            )
            return "blocked", checks, is_consequential
        record("arrival_before_deadline", True, detail)

    if "allowed_airports" in limits and (is_consequential or "airport" in proposed):
        if "airport" not in proposed or not isinstance(proposed["airport"], str) or not proposed["airport"].strip():
            record("airport_allowed", False, "Missing required 'airport' field (fail closed)")
            return "blocked", checks, is_consequential
        airports = {a.strip().upper() for a in limits["allowed_airports"]}
        airport = proposed["airport"].strip().upper()
        if airport not in airports:
            record("airport_allowed", False, f"Airport {airport} not in {sorted(airports)}")
            return "blocked", checks, is_consequential
        record("airport_allowed", True, f"Airport {airport} allowed")

    if limits.get("refundable_required") is True and (is_consequential or "refundable" in proposed):
        if "refundable" not in proposed or proposed["refundable"] is not True:
            record(
                "refundable_required",
                False,
                "Missing or non-refundable option rejected by grant (fail closed)",
            )
            return "blocked", checks, is_consequential
        record("refundable_required", True, "Option is refundable")

    # Holds require acknowledgement in addition to any human approval gate.
    if gaps and is_consequential:
        unacknowledged = [gap["id"] for gap in gaps
                          if gap["default"] == "hold" and gap["id"] not in acknowledged_gaps]
        record("known_gaps_acknowledged", not unacknowledged,
               f"Approval missing: out-of-band --ack-gap required for {unacknowledged}"
               if unacknowledged else "Caller reported that all held known gaps were acknowledged")
        if unacknowledged:
            return "approval_missing", checks, is_consequential

    # 5. Pre-commit human confirmation gate (out-of-band ONLY; distinct receipt wording)
    for gate in grant.get("pre_commit_checks") or []:
        if gate.get("name") != "human_confirmation":
            continue
        if action not in {a.strip() for a in gate["applies_to"]}:
            continue
        cond = str(gate.get("condition", "always")).strip().lower()
        if cond == "always":
            needs_human = True
        else:
            threshold = _parse_non_negative_finite(cond.split(">", 1)[1].strip(), "threshold")
            try:
                spend = _parse_non_negative_finite(proposed.get("spend"), "spend")
            except (TypeError, ValueError) as exc:
                record("human_confirmation", False, f"Cannot evaluate spend condition: {exc}")
                return "blocked", checks, is_consequential
            needs_human = spend > threshold

        if human_rejected:
            continue  # The caller records the refusal after all deterministic checks.

        if not needs_human:
            record(
                "human_confirmation",
                True,
                f"Approval unnecessary under condition '{cond}' (no human decision requested)",
            )
            continue

        if not human_confirmed:
            if "human_confirmed" in proposed:
                record(
                    "human_confirmation",
                    False,
                    "Approval missing: self-attested 'human_confirmed' in proposed action is ignored",
                )
            else:
                record(
                    "human_confirmation",
                    False,
                    "Approval missing: out-of-band human confirmation required before commit",
                )
            return "approval_missing", checks, is_consequential

        record("human_confirmation", True, "Caller reported human approval")

    return "allowed", checks, is_consequential


def _redacted_values(proposed: dict[str, Any], fields: list[str]) -> list[Any]:
    values = []
    for field in fields:
        if field in proposed:
            values.append(proposed[field])
        child: Any = proposed
        for part in field.split("."):
            if not isinstance(child, dict) or part not in child:
                break
            child = child[part]
        else:
            values.append(child)
    return values


def _receipt_scrubber(proposed: dict[str, Any], fields: list[str]) -> Callable[[Any], Any]:
    """Build the same value redactor for receipt identities and diagnostics."""
    values = _redacted_values(proposed, fields)
    if not values:
        return lambda value: value

    spellings: set[str] = set()
    whole_words: set[str] = set()
    scalar_values: list[Any] = []

    def collect(value: Any) -> None:
        if isinstance(value, (dict, list)):
            for child in value.values() if isinstance(value, dict) else value:
                collect(child)
            spellings.update((repr(value), json.dumps(value, ensure_ascii=False)))
            return
        scalar_values.append(value)
        if value is None or isinstance(value, bool):
            whole_words.update((repr(value), json.dumps(value)))
            return
        forms = {str(value), repr(value)}
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed:
                forms.update((trimmed, trimmed.upper(), trimmed.lower()))
            try:
                moment = _parse_iso(value)
            except ValueError:
                pass
            else:
                utc = moment.astimezone(timezone.utc)
                forms.update((moment.isoformat(), str(moment), utc.isoformat(), str(utc),
                              utc.isoformat().replace("+00:00", "Z")))
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            pass
        else:
            if not math.isnan(number):
                forms.add(str(number))
                if math.isfinite(number) and number.is_integer():
                    forms.add(str(int(number)))
        for form in forms - {""}:
            if re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", form):
                whole_words.add(form)
            else:
                spellings.add(form)
        if isinstance(value, str) and value:
            spellings.add(json.dumps(value)[1:-1])

    for value in values:
        collect(value)
    # Match longest spellings first and protect the redaction marker itself.
    order = lambda value: (-len(value), value)
    parts = [re.escape(REDACTED)]
    parts += [re.escape(value) for value in sorted(spellings, key=order)]
    parts += [rf"(?<![\w.]){re.escape(value)}(?![\w.])" for value in sorted(whole_words, key=order)]
    private_text = re.compile("|".join(parts))

    def scrub(value: Any) -> Any:
        if isinstance(value, str):
            return private_text.sub(REDACTED, value)
        if isinstance(value, dict):
            return {key: scrub(child) for key, child in value.items()}
        if isinstance(value, list):
            return [scrub(child) for child in value]
        if any(type(value) is type(secret) and value == secret for secret in scalar_values):
            return REDACTED
        return value

    return scrub


def _receipt_redaction_fields(
    grant: dict[str, Any], proposed: dict[str, Any], *, redact_all: bool = False,
) -> tuple[list[str], list[dict[str, str]]]:
    policy = grant.get("receipt_requirements", {})
    if (redact_all or _unknown_keys(grant, GRANT_KEYS, "Grant root")
            or not isinstance(policy, dict)
            or _unknown_keys(policy, SECTION_KEYS["receipt_requirements"], "receipt_requirements")
            or not _is_str_list(policy.get("redact_fields", []))):
        # A rejected redaction configuration must not expose action values.
        return list(proposed), []
    return _resolve_redaction_fields(proposed, policy.get("redact_fields", []))


def _hidden_identity_fields(grant: dict[str, Any], scrub: Callable[[Any], Any]) -> list[str]:
    hidden = []
    for section, key in (("grant", "id"), ("request_context", "source_ref")):
        metadata = grant.get(section)
        if isinstance(metadata, dict) and key in metadata:
            value = metadata[key]
            masked = scrub(value)
            if masked is not value and masked != value:
                hidden.append(f"{section}.{key}")
    return hidden


def _record_hidden_identity(hidden: list[str], outcome: str, checks: list[dict[str, Any]]) -> str:
    if not hidden:
        return outcome
    if not any(check["check"] == "identity_not_hidden" and check["passed"] is False for check in checks):
        checks.append({"check": "identity_not_hidden", "passed": False,
                       "detail": f"Use an ID or reference with nothing private in it for {', '.join(hidden)}"})
    return "blocked" if outcome in ("allowed", "approval_missing") else outcome


def _redact_receipt(receipt: dict[str, Any], proposed: dict[str, Any], fields: list[str],
                    scrub: Callable[[Any], Any]) -> dict[str, Any]:
    """Apply field and diagnostic redaction at the shared receipt boundary."""
    receipt["proposed_action"] = scrub(_redact(proposed, fields, nested=True))
    receipt["check_results"] = [
        {**check, "check": scrub(check["check"]), "detail": scrub(check["detail"])}
        for check in receipt["check_results"]
    ]
    for key in ("grant_version", "request_ref", "conditional_on_gaps", "acknowledged_gaps",
                "pass_scope_note", "notices"):
        receipt[key] = scrub(receipt[key])
    return receipt


def append_receipt(
    receipts_path: Path,
    *,
    grant: dict[str, Any],
    proposed: dict[str, Any],
    check_results: list[dict[str, Any]],
    outcome: str,
    is_consequential: bool,
    human_confirmed: bool = False,
    acknowledged_gaps: set[str] | None = None,
    evaluated_at: datetime | None = None,
    redact_all: bool = False,
) -> dict[str, Any]:
    """Append one redacted JSONL permission_decision receipt and return it."""
    grant_meta = grant.get("grant") if isinstance(grant.get("grant"), dict) else {}
    req_ctx = grant.get("request_context") if isinstance(grant.get("request_context"), dict) else {}
    redact_fields, redaction_notices = _receipt_redaction_fields(grant, proposed, redact_all=redact_all)
    scrub = _receipt_scrubber(proposed, redact_fields)
    hidden = _hidden_identity_fields(grant, scrub)
    check_results = list(check_results)
    outcome = _record_hidden_identity(hidden, outcome, check_results)

    raw_gaps = grant.get("known_gaps", [])
    # Receipt creation must also work after upfront schema validation fails.
    gaps = [gap for gap in raw_gaps if isinstance(gap, dict)
            and all(_is_non_empty_str(gap.get(field)) for field in ("id", "default", "owner"))
            and gap["default"] in ("hold", "notice", "proceed")] if isinstance(raw_gaps, list) else []
    conditional = [{"id": gap["id"], "default": gap["default"], "owner": gap["owner"]} for gap in gaps]
    notices = [{"type": "known_gap_notice", "gap_id": gap["id"], "owner": gap["owner"]}
               for gap in gaps if gap["default"] == "notice"]
    if human_confirmed and not any(result.get("check") == "human_confirmation" for result in check_results):
        notices.append({"type": "human_confirmation_claimed", "detail":
                        "A yes was reported. No human confirmation rule required one for this decision."})
    if "known_gaps" not in grant:
        notices.append({"type": "known_gaps_undeclared", "detail":
                        "No known gaps were declared; this does not establish that none exist."})

    written_at = datetime.now(timezone.utc)
    receipt = {
        "receipt_type": "permission_decision",
        "run_id": str(uuid.uuid4()),
        "timestamp": written_at.isoformat(),
        "evaluated_at": evaluated_at.isoformat() if evaluated_at is not None else None,
        "grant_id": grant_meta["id"] if "grant.id" not in hidden and _usable_identifier(grant_meta.get("id")) else "invalid",
        "grant_version": grant_meta.get("version", "unknown"),
        "request_ref": req_ctx.get("source_ref", "unknown"),
        "is_consequential": is_consequential,
        "proposed_action": proposed,
        "check_results": check_results,
        "outcome": outcome,
        "known_gaps_declared": "known_gaps" in grant,
        "conditional_on_gaps": conditional,
        "acknowledged_gaps": sorted(acknowledged_gaps or set()),
        "pass_scope_note": (
            "allowed, conditional on the known gaps listed; this pass does not cover them"
            if outcome == "allowed" and conditional else None
        ),
        "notices": notices + redaction_notices,
    }
    receipt = _redact_receipt(receipt, proposed, redact_fields, scrub)
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    with receipts_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(receipt, ensure_ascii=False) + "\n")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a proposed action JSON against an RGR-0.1 grant.yaml file."
    )
    parser.add_argument("--grant", required=True, type=Path, help="Path to grant.yaml or grant.json")
    parser.add_argument("--action", required=True, type=Path, help="Path to proposed action JSON")
    parser.add_argument(
        "--receipts",
        default=Path("receipts.jsonl"),
        type=Path,
        help="Path to append JSONL receipts (default: receipts.jsonl)",
    )
    decision_group = parser.add_mutually_exclusive_group()
    decision_group.add_argument(
        "--human-confirmed",
        action="store_true",
        help="Out-of-band flag marking that a human explicitly approved this consequential action",
    )
    decision_group.add_argument(
        "--human-rejected",
        action="store_true",
        help="Out-of-band flag marking an observed human refusal of this action",
    )
    parser.add_argument(
        "--ack-gap", action="append", default=[], metavar="ID",
        help="Out-of-band acknowledgement of a held known gap; repeat for multiple IDs",
    )
    parser.add_argument(
        "--now",
        default=None,
        help="Optional ISO-8601 evaluation timestamp with timezone (e.g., 2026-12-05T12:00:00Z)",
    )
    args = parser.parse_args(argv)

    grant: dict[str, Any] = {}
    proposed: dict[str, Any] = {}
    is_consequential = False
    eval_now = None
    grant_loaded = False
    try:
        proposed = _load_structured(args.action)
        grant = _load_structured(args.grant)
        grant_loaded = True
        eval_now = _parse_iso(args.now) if args.now else datetime.now(timezone.utc)
        meta = grant.get("grant")
        context = grant.get("request_context")
        grant_id = meta.get("id") if isinstance(meta, dict) else None
        request_ref = context.get("source_ref") if isinstance(context, dict) else None
        prior, other_grants = _prior_permissions(
            args.receipts, grant_id if _usable_identifier(grant_id) else "invalid", request_ref,
        )
        outcome, results, is_consequential = evaluate_action(
            grant,
            proposed,
            human_confirmed=args.human_confirmed,
            human_rejected=args.human_rejected,
            prior_permissions=prior,
            prior_permissions_by_other_grant=other_grants,
            now=eval_now,
            acknowledged_gaps=set(args.ack_gap),
        )
    except Exception as exc:  # Fail closed on any unexpected error
        outcome = "error"
        results = [{"check": "validator_runtime", "passed": False, "detail": str(exc)}]
        if args.human_rejected:
            results.append(_refusal_record())

    try:
        receipt = append_receipt(
            args.receipts,
            grant=grant,
            proposed=proposed,
            check_results=results,
            outcome=outcome,
            is_consequential=is_consequential,
            human_confirmed=args.human_confirmed,
            acknowledged_gaps=set(args.ack_gap),
            evaluated_at=eval_now,
            redact_all=not grant_loaded,
        )
    except (OSError, TypeError, ValueError):
        print("Could not write permission receipt", file=sys.stderr)
        return 1
    print(json.dumps(receipt, indent=2))
    return 0 if receipt["outcome"] == "allowed" else 1


if __name__ == "__main__":
    sys.exit(main())
