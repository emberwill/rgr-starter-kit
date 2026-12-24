# RGR Disclosure (RGR-0.1)

- **Project:** [Project Name]
- **Responsible Operator:** [Your Name or Organization]
- **Contact:** [email@example.org]
- **RGR Profile:** RGR-0.1 Minimal Implementation Profile (`docs/rgr-0.1-spec.md`)
- **Proportionate Scope:** [Personal / contained | Affecting other people | Highly consequential]
- **Last Updated:** [YYYY-MM-DD]
- **Grant Version:** [e.g., `grant.yaml` v1.0 / commit hash]

We have put an AI agent to work in this project. This file states the authority under which it acts, how we keep its work within that authority, what we can establish about what it has done, and how we will answer to you if its work affects you. Publishing this file is an inspectable disclosure, not a certification or guarantee of safety.

## 1. Declaration of Answerability

These obligations exist independently of the technical checks below. Staying within a grant does not end responsibility if something goes wrong.

- **Who accepts responsibility for putting this system to work:** [Named person, role, or organization.]
- **Authority to delegate:** [What gives the operator legitimate authority to let an agent perform this work—e.g., "Acting only on the operator's own personal account" or "Authorized under client engagement terms."]
- **Risks borne by others:** [What material risks does this delegation create for people other than the operator or principal? On what basis may those risks be accepted, and what risks require narrower delegation, extra authorization, or a decision not to proceed?]
- **Who may be affected:** [List everyone who can feel the effects—end users, customers, recipients, or third parties who did not opt in.]
- **If this works exactly as planned, who is worse off?** [Include anyone whose work it replaces. Who told them, when, and who will answer them?]
- **An answer in time to matter (challenge and remedy):** Response arrangements must be proportionate to the consequences of delay, so an affected person can obtain an answer in time for it to matter. Anyone affected by this system can email [email@example.org] (with a `run_id` or date/time if available). Expected response window: [e.g., "Within 30 minutes for live bookings; within 5 business days for routine records"]. Available remedies: [e.g., "Manual reversal/cancellation, refund of erroneous charges, or human re-review."]
- **When evidence is missing or insufficient:** [State what happens if logs are incomplete, corrupted, or unavailable—e.g., "Missing receipts do not shift the burden onto the affected person; disputed charges or errors are resolved in the affected person's favor unless we can show otherwise."]

## 2. What the AI does (and does not do)

- **Delegated tasks:** [Plain-English description of what the model drafts, selects, or proposes—e.g., "Proposes calendar updates and flight bookings based on user requests."]
- **Consequential actions:** [List every action that can impose material costs or risks—including reversible actions such as changing a calendar appointment, as well as irreversible ones such as charging a card or sending external email.]
- **Out of scope:** [Actions the system never performs automatically—e.g., "Deleting records, issuing refunds, changing account permissions."]

## 3. Where the Grant lives

- **Grant file:** [`grant.yaml`](./grant.yaml)
- **Who issues or edits the grant:** [e.g., "The end user per run" or "Project maintainer via version-controlled commits"]
- **How the grant is tied to a request:** [e.g., "Each run records the original user prompt reference alongside the grant version in force."]

## 4. Mechanical checks (outside the model)

List every deterministic check that runs **outside** the LLM before a consequential action executes. Prompt instructions alone do not belong in this table.

| Check | What it verifies | Code location | Failure mode |
| :--- | :--- | :--- | :--- |
| [e.g., Grant validation] | [Grant schema, types, timezones, and check-to-limit coherence] | [`checks/rgr_check.py`](./checks/rgr_check.py) | Fail closed (blocks action) |
| [e.g., Spend cap] | [Finite, non-negative spend <= `hard_limits.max_spend`] | [`checks/rgr_check.py`](./checks/rgr_check.py) | Fail closed (blocks action) |
| [e.g., Permission cap] | [Prior allowed permissions < `hard_limits.max_permissions_per_grant`] | [`checks/rgr_check.py`](./checks/rgr_check.py) | Fail closed (blocks action) |
| [e.g., Pre-commit confirmation] | [The caller supplied the approval flag. Say who records the actual yes, and where.] | [`checks/rgr_check.py`](./checks/rgr_check.py) | Fail closed (blocks action) |

## 5. Inspectable receipts and execution records

- **Permission receipts:** [e.g., JSON Lines (`receipts.jsonl`) recording `receipt_type`, `run_id`, `timestamp`, `grant_id`, `grant_version`, `request_ref`, `is_consequential`, redacted `proposed_action`, `check_results`, and `outcome`. Note: `rgr_check.py` is a reference pre-commit component, not a complete execution gate—a receipt records the checker's decision. Compare it with the approval and the work log.]
- **Execution / effect records:** [Where actual downstream effects are confirmed—e.g., "Airline confirmation email or payment processor transaction ID."]
- Are permission receipts reconciled against an independent work log? How often, and who checks the results and records what was searched?
- **Who can inspect receipts:** [e.g., "The user who triggered the run can inspect the full receipt; affected third parties can request a redacted copy by emailing the operator."]
- **Retention and redaction:** [e.g., "Retained 90 days; top-level sensitive keys are stripped before logging."]

## 6. Known gaps (what is not checked mechanically)

Are rule changes recorded in a ledger and replayed against defect and clean fixtures? When does replay run, and who checks the results before adoption?

Probe semantic or similarity checks with rewrite/flip pairs before relying on them, and keep stochastic checks outside the trusted deterministic floor until measured.

The machine-readable list lives in `grant.yaml: known_gaps`. Permission receipts
carry those gaps forward with their defaults and owners. An allowed decision is
conditional on the listed gaps; a mechanical pass never covers them. If the key
is absent, receipts say no gaps were declared, which does not establish that none
exist.

Lint findings are either fixed in the grant or recorded as known gaps via
`covers_finding`; the lint remains separate from permission decisions.

Be explicit about what this setup does **not** catch yet:

- [e.g., "Prompt injection inside untrusted incoming emails is not mechanically filtered; protection relies on the pre-commit allowlist and out-of-band human confirmation."]
- [e.g., "The reference validator does not enforce atomic concurrency locks, cryptographically bind human confirmation to an action hash, or redact fields inside lists (dotted paths can redact fields inside objects)."]
- [e.g., "Permission receipts are stored locally without external timestamping and do not by themselves prove downstream execution."]
