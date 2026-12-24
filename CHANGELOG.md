# Changelog

## v0.3

**Upgrade from v0.2.** Refusals, misspelled grant keys and receipt redaction
were faulty in v0.2 as well. Move to v0.3 if you use v0.2. Move extra grant
keys into the optional top-level `metadata` object. Prohibition gaps now
need `covers_text` quoting the request. Classify every allowed action in
`consequential_actions` or `routine_actions`.

- Halifax requires arrival strictly before 14:00. An arrival at 14:00 is now blocked.
- The checker rejects three malformed grants that v0.2 accepted: a pre-commit check that does not fail closed, an issuance time at or after expiry, and a bare string in place of the redaction field list.
- Versioned grants declare reviewable gaps and can enforce job-specific limits on proposed action fields. Receipts carry approval decisions and the gaps a pass leaves open.
- Request lint flags selected mismatches and records covered findings. Reconciliation compares receipts with independent work logs.
- A two-sided ratchet measures changes against defect and clean fixtures. The probe bank compares meaning-preserving rewrites with small changes to requirements.
- The folder-tidy example runs on the standard library. The kit still implements RGR-0.1.
- The checker blocks actions when receipt redaction would mask the grant ID or request reference.
- The checker and linter reject the reserved request references `invalid` and `unknown`.
- `AGENTS.md` lets an agent draft a grant for a person to approve, and field notes let people report how it went.
- Reconciliation recognizes routine starts and defaults to the current time. Routine and consequential matches both report uncertain order within a logged second.
- Permission receipts record a reported yes when no human confirmation rule was evaluated.
- Lint names consequential actions that lack a human confirmation rule.
- The named-files example lists exact moves, requires confirmation and caps the job at three approvals.
- Receipts say the caller reported approval or refusal. The checker can't tell who supplied the flag.
- `SLAB.md` is a short form for jobs that don't need the whole kit.
- `RGR.md` asks who is worse off if the work goes exactly as planned.
- `AGENTS.md` was revised after five agents used the kit on the same small job and now tells agents to stop and ask if something has changed since approval.

The checker and linter reject stale action classifications, conflicting
allow and forbid entries, unsupported receipt requirements, and conditions
outside human confirmation. Grants require `rgr_version: "0.1"`, a non-empty
`grant.version`, `grant.issued_by`, and `request_context.source_ref`.
Permission caps count matching grant or request IDs. Rejected IDs produce
readable receipts. Reconciliation compares dotted paths, keeps masked values
private, and notes shared clearances. Lint quotes whole prohibitions, requires
quotes for distinct occurrences, and notices expired grants and reviews.
Contributors can replay drafts without adoption. Redaction tests work across
clock times. Git ignores `my-*` files.
