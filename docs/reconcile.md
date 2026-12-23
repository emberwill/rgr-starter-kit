# Reconcile receipts and work starts

Reconciliation compares permission receipts with the executor's independent records of what started.

```sh
python checks/rgr_reconcile.py --approvals examples/reconcile-halifax/approvals.jsonl --work-log examples/reconcile-halifax/work_log.jsonl --now 2026-12-10T09:30:00-04:00
```

The work log is UTF-8 JSON Lines. Each start has a `work_id`, offset-bearing `started_at`, `grant_id`, `request_ref`, actual `action`, and `scope` containing the parameters used. An executor can include a `run_id`. The other file contains the checker's `permission_decision` receipts.
Log fractions of a second in `started_at` to make the order of closely timed events visible. Routine actions may be logged but don't have to be.

An allowed consequential receipt is a clearance. The tool matches on grant and request, compares the action and logged scope keys, and requires at least one comparable scope parameter. It compares objects field by field using dotted paths, numbers numerically and timestamps by instant. It lists masked paths under `not_comparable_redacted`. The work log can hold private information. The tool keeps work-log values for masked paths out of its report and leaves the work log as supplied. A conflicting run ID appears alongside the scope result.

| Result | Meaning |
|---|---|
| `matched` | A unique latest matching clearance arrived by the start plus permitted skew, or within the same logged second when the start has no fraction. |
| `routine` | An allowed routine receipt matches the job, action and logged scope and arrived by the start plus permitted skew or within the same logged second when the start has no fractional seconds. The same-second match carries a notice about uncertain order. A matching consequential clearance or any receipt marking the action consequential for the job takes precedence. |
| `cleared_late` | The only matching clearance arrived too late. |
| `different_scope` | Every candidate clearance differs in scope. |
| `no_clearance_found` | The approvals searched contain no clearance for that job. |
| `cleared_not_started` | The work log searched contains no corresponding start by the review time. |
| `cant_tell` | Evidence is missing, malformed, future-dated or ambiguous. |

Unresolved and not-found items say what was searched. A candidate clearance counts once, with timely use taking precedence over late or unresolved use. A notice gives the number of starts if more than one matched a clearance. When the clearance falls within a whole-second start's logged second, a notice says the log cannot show which came first. The report separates clearance-to-start lag, hold wait, and unstarted clearance age. Hold wait measures from the first consequential hold or missing approval to the first subsequent clearance for the job. The timing item also reports scope changes during the hold and redactions.

Use `--json` for structured output or `--skew-seconds N` for clock tolerance. The default skew is zero. Omit `--now` to reconcile at the current UTC time. Exit 0 means the records reconcile, including any starts classed as `routine`. Exit 1 means a discrepancy or unresolved item, including malformed JSONL or a run-ID conflict on a matched clearance. Exit 2 means unreadable input or bad arguments. The command above exits 1. See [Halifax expected results](../examples/reconcile-halifax/EXPECTED.md) and the [day-eight records](../examples/day-eight/README.md).

Reconciliation compares the two records supplied. It can't find work that appears in neither, and a missing record is reported as not found in what was searched, not as proof that something did or didn't happen.
