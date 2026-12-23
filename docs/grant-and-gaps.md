# Grants, gaps and receipts

The checker applies a versioned grant to one proposed action and writes an inspectable decision. This Halifax example exits 0 with outside confirmation and a fresh receipt history.

```sh
python checks/rgr_check.py --grant grant.yaml --action examples/action_allowed.json --human-confirmed --now 2026-12-05T12:00:00Z --receipts halifax-receipts.jsonl
```

## Describe the authority

Use the [disclosure template](../RGR.md) to identify who accepts responsibility. See the [worked Halifax disclosure](../examples/RGR-example-halifax.md). The grant identifies the issuer, version, active window, agent and request reference. Keep the original request in `request_context.verbatim_request`. Use `allowed_actions` and `forbidden_actions` to describe the scope and explicitly list consequential actions in `consequential_actions`. List other allowed actions in `routine_actions`. Every allowed action needs one classification. The checker denies actions absent from the allowlist and gives the denylist priority.

Declare travel limits under `hard_limits`. A grant that names a required check must supply its bound and bind it to a consequential action. Pre-commit checks fail closed. Every grant section has a closed list of keys. Unknown and duplicate keys invalidate a grant. Use the optional top-level `metadata` object for extra information. Its contents have no effect on decisions. Travel spend and arrival limits accept `<` and `<=`. Omitting the operator selects `<=`. To require approval, use a `human_confirmation` check with `always` or `spend >` and a threshold.

The kit can't tell that a safeguard is missing. If someone removes `custom_limits` or the human confirmation check, the grant can still be valid and lint can still pass. Compare the grant with the request yourself and keep an earlier copy so you can spot what was removed.

For a different job, copy the [folder-tidy JSON grant](../examples/folder-tidy/grant.json). It works without `--now` through 2028. Set your own grant ID, dates, request, action names, limits and gap owners and review dates. Declare one `custom_limits` entry per constraint with an `id`, `applies_to` list of consequential actions, `field`, `operator` and `value`. Dotted paths walk objects. Ordering compares finite numbers or UTC-offset timestamps. Equality and membership also accept strings and booleans. Membership takes a non-empty list of one type. All applicable constraints must pass. Missing fields and type mismatches block the action. The receipt captures each check as `custom_limit:<id>`.

Every custom limit applies per proposal. The folder tidy example allows a proposal to move 40 files and then allows a proposal to move one more. `max_permissions_per_grant: 1` limits a job to one approved consequential proposal when the checker uses the same receipt history. It covers the grant and the request it came from. Reissuing the grant under a new ID keeps the count when the request reference matches. Changing both the grant ID and the request reference, or using a new receipts file, starts a new count. After a proposal to move 20 files, the cap would also refuse a second proposal to move 20 more.

Python 3.10+ reads JSON grants with the standard library. The bundled `grant.yaml` uses JSON syntax compatible with YAML. PyYAML is optional for grants written using YAML-specific syntax.

## Known gaps and approval

A gap records an ID, description, why it is unchecked, owner, review date and default. A `notice` travels on the receipt. A `hold` requires an outside `--ack-gap ID` for consequential work. Use `proceed` for a recorded gap that requires neither a notice nor a hold. An expired review blocks consequential actions. A date-only review lasts through that day in the issuance offset. Use `covers_finding` for an exact [lint](lint.md) finding ID. For each prohibition, copy the lint coverage quote into `covers_text`, from that prohibition through the end of its sentence without closing punctuation. It accepts one string or a list. Case and extra spaces are ignored.

The operator supplies `--human-confirmed`, `--human-rejected` or `--ack-gap` from outside the proposed action. Approval fields supplied in action JSON cannot establish approval. A refusal vetoes an otherwise eligible action even without a confirmation rule. When another check blocks the action, the receipt keeps the block and records the refusal too. Decision receipts distinguish allowed, blocked, approval missing, human rejected, and validator error. Exit 0 means allowed. Other outcomes exit 1. For Halifax, the on-time proposal is allowed once under the cap. A repeat against the same receipt history is blocked. The boundary proposal at 14:00 also blocks.

Receipts are UTF-8 JSON Lines. They give the grant and request IDs, redacted action, check results, outcome and conditional gaps. Set `receipt_requirements.redact_fields` for sensitive fields. Don't put anything private in the grant ID or request reference. Dotted redaction paths can name values inside objects. Named values and their diagnostic spellings are masked in receipt content before it is saved or printed. A missing redaction name adds a receipt notice. The checker ignores case, spaces, hyphens and underscores when looking for a close match, and the notice identifies any additional field it masks. `timestamp` records when the receipt was written. `evaluated_at` records the decision clock, including when `--now` is used. A permission receipt proves what the validator allowed, not that downstream execution matched it. Use [reconciliation](reconcile.md) with a separate work log to check the recorded execution.

## Known limits in v0.3

- Nothing adds up a count across proposals. List the exact items, or allow one approval per item and cap the approvals.
- The approval cap covers all consequential actions together.
- The checker accepts a reported count without comparing it with a list or requiring a whole number.
- A receipt can record that an agent reported a yes. The person's actual words are outside what the checker can verify.
- Changing both the grant ID and the request reference makes it a new job, even if they change at different times. The approval count starts again, and the checker can't connect the two jobs.

## Why the sample uses a fixed date

The Halifax grant expires on 11 December 2026 and its return-leg gap is due for review on 31 December 2026. The example dates are fixed so the results can be reproduced. Without `--now`, the tools use the current date. In February 2027, the checker blocks the expired grant and lint exits 1 with an unresolved `unmapped:round_trip` because the covering gap is stale. Old authority and stale reviews should fail closed.

```sh
python checks/rgr_lint.py --grant grant.yaml --now 2027-02-10T12:00:00Z
```

The boundary replay gives each proposed arrival a fresh receipt history.

```sh
python replay.py --now 2026-12-05T12:00:00Z
```
