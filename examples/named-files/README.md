# File three signed forms

This invented job shows an exact list of moves, approval for those moves and a cap of three permissions. Priya is still checking `form-d.txt`, so its move is blocked. [The invented approval note](approval-note.md) records what the yes covers.

Listing the exact moves is a limit the checker can hold an agent to. A count the agent reports about itself isn't.

Run from the kit folder with a fresh `my-named-files-practice.jsonl`. Use `--human-confirmed` here to simulate a yes. The first check exits 0 and the second exits 1. Reconcile compares the supplied records of three invented moves and exits 0.

```sh
python checks/rgr_lint.py --grant examples/named-files/grant.json --now 2026-12-22T14:00:00Z
python checks/rgr_check.py --grant examples/named-files/grant.json --action examples/named-files/action.json --receipts my-named-files-practice.jsonl --human-confirmed --now 2026-12-22T14:00:00Z
python checks/rgr_check.py --grant examples/named-files/grant.json --action examples/named-files/action_not_listed.json --receipts my-named-files-practice.jsonl --human-confirmed --now 2026-12-22T14:00:00Z
python checks/rgr_reconcile.py --approvals examples/named-files/approvals.jsonl --work-log examples/named-files/work_log.jsonl --now 2026-12-22T14:01:00Z
```
