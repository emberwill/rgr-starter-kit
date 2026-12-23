from collections import Counter
from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_release_regressions import SAMPLES, cli, load, rgr_check


FREE_TEXT = {
    "agent", "issued_by", "description", "why_not_checked", "owner",
    "verbatim_request", "summary", "covers_text",
}
ACTION_LISTS = {"allowed_actions", "consequential_actions", "routine_actions"}
CONFIRMED = ("--human-confirmed",)


def string_paths(value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            if key not in FREE_TEXT:
                yield from string_paths(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from string_paths(child, (*path, index))
    elif isinstance(value, str):
        yield path, value


def replace_at(value, path, replacement):
    for key in path[:-1]:
        value = value[key]
    value[path[-1]] = replacement


def typos(text):
    return {
        "drop last": text[:-1],
        "drop first": text[1:],
        "add": text + "x",
        "swap last two": text[:-2] + text[-2:][::-1],
        "upper": text.upper(),
        "lower": text.lower(),
        "space": text + " ",
    }


def proposals(grant, action):
    rejected = [(f"forbidden {name}", dict(action, action=name), CONFIRMED, False)
                for name in grant["forbidden_actions"]]
    if action["action"] == "files.move":
        rejected.extend([
            ("maximum file count", dict(action, file_count=41), CONFIRMED, False),
            ("minimum file count", dict(action, file_count=0), CONFIRMED, False),
        ])
    else:
        rejected.extend([
            ("maximum spend", dict(action, spend=651), CONFIRMED, False),
            ("currency", dict(action, currency="USD"), CONFIRMED, False),
            ("arrival cutoff", dict(action, arrival_time="2026-12-10T14:00:00-04:00"), CONFIRMED, False),
            ("earliest arrival", dict(action, arrival_time="2026-12-09T23:59:00-04:00"), CONFIRMED, False),
            ("airport", dict(action, airport="YUL"), CONFIRMED, False),
            ("refundability", dict(action, refundable=False), CONFIRMED, False),
            ("missing human confirmation", action, (), False),
            ("prior permission cap", action, CONFIRMED, True),
        ])
    return rejected


def run_proposal(grant, action, now, flags, history_seed=None):
    if history_seed is None:
        outcome, checks, _ = rgr_check.evaluate_action(
            grant, action, human_confirmed="--human-confirmed" in flags, now=rgr_check._parse_iso(now),
        )
        return {"outcome": outcome, "check_results": checks}
    with TemporaryDirectory() as directory:
        path = Path(directory) / "history.jsonl"
        path.write_bytes(history_seed)
        receipt, _ = cli(grant, action, now, *flags, path=path)
    return receipt


class ActionMutations(unittest.TestCase):
    def test_one_typo_in_each_string_keeps_rejected_proposals_out(self):
        for grant_name, action_name, now in SAMPLES:
            grant, action = load(grant_name), load(action_name)
            candidates = proposals(grant, action)
            history_seed = None
            if any(with_history for _, _, _, with_history in candidates):
                with TemporaryDirectory() as directory:
                    path = Path(directory) / "history.jsonl"
                    allowed, _ = cli(grant, action, now, *CONFIRMED, path=path)
                    self.assertEqual(allowed["outcome"], "allowed")
                    history_seed = path.read_bytes()
            outcomes = Counter()
            for label, proposal, flags, with_history in candidates:
                baseline = run_proposal(grant, proposal, now, flags, history_seed if with_history else None)
                self.assertNotEqual(baseline["outcome"], "allowed", label)
            expired_time = "2030-01-01T12:00:00Z"
            expired = run_proposal(grant, action, expired_time, CONFIRMED)
            self.assertEqual(expired["outcome"], "blocked")
            candidates.append(("expired grant", action, CONFIRMED, False))
            unchanged = 0
            for path, spelling in string_paths(grant):
                for kind, typo in typos(spelling).items():
                    if spelling == typo:
                        unchanged += 1
                        continue
                    changed = deepcopy(grant)
                    replace_at(changed, path, typo)
                    for label, proposal, flags, with_history in candidates:
                        moment = expired_time if label == "expired grant" else now
                        receipt = run_proposal(changed, proposal, moment, flags, history_seed if with_history else None)
                        outcomes[receipt["outcome"]] += 1
                        with self.subTest(sample=grant_name, field=path, mutation=kind, proposal=label):
                            self.assertNotEqual(receipt["outcome"], "allowed", receipt["check_results"])
            print(f"One typo, {grant_name}: {sum(outcomes.values())} cases "
                  f"{dict(sorted(outcomes.items()))}; {unchanged} unchanged transformations skipped")

    def test_permission_cap_follows_either_identity_without_double_counting(self):
        grant_name, action_name, now = SAMPLES[1]
        grant, action = load(grant_name), load(action_name)
        grant_id = grant["grant"]["id"]
        request_ref = grant["request_context"]["source_ref"]
        with TemporaryDirectory() as directory:
            history = Path(directory) / "history.jsonl"
            first, _ = cli(grant, action, now, *CONFIRMED, path=history)
            self.assertEqual(first["outcome"], "allowed")
            initial = history.read_bytes()
            for change_id, change_ref, outcome in (
                (True, False, "blocked"), (False, True, "blocked"), (True, True, "allowed"),
            ):
                with self.subTest(change_id=change_id, change_ref=change_ref):
                    history.write_bytes(initial)
                    edited = deepcopy(grant)
                    if change_id:
                        edited["grant"]["id"] = "reissued-grant"
                    if change_ref:
                        edited["request_context"]["source_ref"] = "different-request"
                    receipt, _ = cli(edited, action, now, *CONFIRMED, path=history)
                    self.assertEqual(receipt["outcome"], outcome)
                    if change_id and not change_ref:
                        detail = next(c["detail"] for c in receipt["check_results"]
                                      if c["check"] == "permissions_within_limit")
                        self.assertIn("1", detail)
                        self.assertIn(grant_id, detail)
                        self.assertIn("request reference", detail)
            history.write_bytes(initial)
            self.assertEqual(rgr_check.count_prior_permissions(history, grant_id), 1)
            self.assertEqual(rgr_check.count_prior_permissions(history, grant_id, request_ref), 1)
            self.assertEqual(rgr_check.count_prior_permissions(history, "other"), 0)

    def test_missing_and_reserved_references_never_match(self):
        with TemporaryDirectory() as directory:
            history = Path(directory) / "history.jsonl"
            prior = {"grant_id": "prior", "outcome": "allowed", "is_consequential": True}
            for ref in (None, "", " ", "unknown", "invalid"):
                with self.subTest(reference=ref):
                    row = prior if ref is None else dict(prior, request_ref=ref)
                    history.write_text(json.dumps(row) + "\n", encoding="utf-8")
                    self.assertEqual(rgr_check.count_prior_permissions(history, "other", ref), 0)
                    self.assertEqual(rgr_check.count_prior_permissions(history, "prior", ref), 1)

    def test_half_finished_renames_keep_rejected_proposals_out(self):
        for grant_name, action_name, now in SAMPLES:
            grant, action = load(grant_name), load(action_name)
            candidates = proposals(grant, action)
            history_seed = None
            if any(with_history for _, _, _, with_history in candidates):
                with TemporaryDirectory() as directory:
                    path = Path(directory) / "history.jsonl"
                    allowed, _ = cli(grant, action, now, *CONFIRMED, path=path)
                    self.assertEqual(allowed["outcome"], "allowed")
                    history_seed = path.read_bytes()
            occurrences = {}
            for path, name in string_paths(grant):
                if path[0] in ACTION_LISTS or "applies_to" in path:
                    occurrences.setdefault(name, []).append(path)
            outcomes = Counter()
            finished_outcomes = Counter()
            for old, paths in occurrences.items():
                new = old + ".renamed"
                finished = deepcopy(grant)
                for path in paths:
                    replace_at(finished, path, new)
                comparisons = []
                for label, proposal, flags, with_history in candidates:
                    for name in (old, new):
                        renamed = dict(proposal, action=name)
                        seed = history_seed if with_history else None
                        result = run_proposal(finished, renamed, now, flags, seed)["outcome"]
                        if result != "allowed":
                            comparisons.append((label, renamed, flags, seed))
                        finished_outcomes[result] += 1
                for size in range(1, len(paths)):
                    for subset in combinations(paths, size):
                        changed = deepcopy(grant)
                        for path in subset:
                            replace_at(changed, path, new)
                        for label, proposal, flags, seed in comparisons:
                            receipt = run_proposal(changed, proposal, now, flags, seed)
                            outcomes[receipt["outcome"]] += 1
                            with self.subTest(sample=grant_name, action=old, changed=subset,
                                              proposal=label, name=proposal["action"]):
                                self.assertNotEqual(receipt["outcome"], "allowed", receipt["check_results"])
            print(f"Half-finished renames, {grant_name}: {sum(outcomes.values())} cases "
                  f"{dict(sorted(outcomes.items()))}; finished controls {dict(sorted(finished_outcomes.items()))}")
