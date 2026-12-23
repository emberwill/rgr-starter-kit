# Request lint

The lint flags selected phrases in the original request that may conflict with the grant.

```sh
python checks/rgr_lint.py --grant grant.yaml --now 2026-12-05T12:00:00Z --json
```

Keep the principal's words in `request_context.verbatim_request`. When only `summary` is present, the report adds a notice that the wording may already have changed. Findings retain the matched text and zero-based, half-open offsets. A current known gap must name the exact finding ID in `covers_finding`. For each prohibition, copy the `Coverage quote` printed by lint into `covers_text`. It includes the whole match and continues to sentence punctuation (`.`, `!`, `?` or `;`) followed by a space, a line break or the end of the request. The quote omits that closing punctuation. It continues across single line breaks and across blank lines after a colon. Other blank lines end the quote.

`covers_text` accepts one quotation or a list. Matching ignores case and treats runs of whitespace as one space. When the same finding ID matches different wording, quote each match the gap was reviewed for. Quoting even a single match is safer because an unquoted gap would also cover a replacement. A stale covering gap leaves its finding unresolved. An expired grant, an overdue gap review, an unused finding ID or a quotation with no corresponding text produces a notice.

Exit 0 means every finding is covered or is a notice. Exit 1 means an unresolved finding. Exit 2 means an invalid grant or input. Halifax records `unmapped:round_trip` against `gap-return-leg`. The lint runs separately from the action checker and does not change permission receipts. When a name in `redact_fields` is absent from a proposal, the checker adds a receipt notice and masks a close match if available. The checker blocks the proposal if redaction would mask any part of its grant ID or request reference. Lint cannot catch this because it cannot see the proposed action.

The rule table shows the supported English phrases and values. It checks arrival boundaries, dates and times, spend boundaries and amounts, refundability, return-leg wording and prohibitions. The deadline and price rules were written for travel. On other jobs they can mention travel limits that do not apply. Currency codes take precedence over symbols. A dollar symbol can mean any supported dollar currency. Spend boundaries use currency markers, price phrases, spending words in the same clause, and the presence of units. The rules can still misread bare numbers and ambiguous wording. The prohibition rule does not detect a list under “Don't:”. [Rule table](../checks/rgr_lint.py)

These are pattern rules. A clean lint means none of these patterns fired; it does not show that the grant matches the request.
