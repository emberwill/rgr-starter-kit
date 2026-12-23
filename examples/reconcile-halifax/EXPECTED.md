# Halifax reconciliation at 09:30 (UTC−04:00)

| Record | Expected category | Evidence |
|---|---|---|
| `halifax-start` | `matched` | A 09:10 clearance covers the recorded action, airport, spend and arrival instant. The 09:12 start gives a 120-second lag and the two run IDs conflict. The first consequential block at 09:05 gives a 300-second hold wait for this job. The JSON timing item shows `scope_changed_during_hold: false` with empty scope differences and redactions. |
| `late-start` | `cleared_late` | The 09:24 clearance covers the recorded scope and follows the 09:20 start by 240 seconds. |
| `changed-scope` | `different_scope` | Work used CAD 590. The clearance for this job covered CAD 540 and is already accounted for by `halifax-start`. |
| `blocked-start` | `no_clearance_found` | The approvals searched contain a 09:15 block for this job. No clearance was found in that file. |
| `unstarted-booking` clearance | `cleared_not_started` | No matching start was found in the work log searched by 09:30. The clearance is 660 seconds old. |
| `ambiguous-start` and approval lines 6–7 | `cant_tell` | Both 09:21 clearances are equally good job-and-scope candidates for the 09:23 start. |
| Work-log line 6 | `cant_tell` | The line is malformed JSON. |

Both report formats exit 1. The report accounts for six work-log lines, including the malformed line, and five allowed consequential receipts.
