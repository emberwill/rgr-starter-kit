# The two-sided ratchet

The ratchet replays cases that a rule should catch and similar cases it should leave alone.

```sh
python checks/rgr_ratchet.py replay --now 2026-12-05T12:00:00Z
```

Start with the worked pair. The defect case checks that “Never move the payroll files.” produces an unresolved prohibition. The clean case checks that “Move the payroll files.” does not. Each should pass on the current rules. [Defect fixture](../examples/ratchet-draft/defect/payroll-prohibition.json) · [Clean fixture](../examples/ratchet-draft/clean/payroll-move.json)

```sh
python checks/rgr_ratchet.py replay --draft examples/ratchet-draft --now 2026-12-05T12:00:00Z
```

For your own pair, put one JSON object per file in the `defect` or `clean` subfolder of your draft folder. Give each case a unique `id`, one-line `why`, `source`, and `kind`. Draft replay runs only those fixtures and leaves the adopted catalogue, its totals and the ledger alone. Posting the two cases in an issue is enough. The maintainer adds `added_in` and records adoption in the ledger.

- A `lint` fixture supplies the request and one or more expectations. Use `must_include` for unresolved findings, `must_exclude` for IDs that must be absent, and `must_record` to map IDs to covering gaps.
- A `check` fixture supplies an `action` or `action_overrides`, `now` with UTC offset, `human_confirmed`, and `expected_outcome`. It can name an `expected_failing_check`.
- Either can use `grant_overrides` with dotted paths to existing keys in the [Halifax JSON grant](../ratchet/halifax-grant.json). Replace a whole list or mapping to add an optional value. Each case gets a fresh grant and no prior receipts.

Add both fixtures and run the old rule first. After changing the rule, save before and after reports and compare to the [adopted baseline](../ratchet/baselines/adopted-final.json).

```sh
python checks/rgr_ratchet.py compare --baseline ratchet/baselines/adopted-final.json --now 2026-12-05T12:00:00Z
```

Add `--json` for machine-readable output. Ordinary and draft replay exit 1 on any failing fixture. Compare exits 1 on newly failing or removed fixtures. All exit 2 for invalid inputs and 0 otherwise. Ordinary replay and adoption use the full ledger checks. Review the new cases and both failure sets. A relaxation must still catch the defects that matter.

The [append-only ledger](../ratchet/LEDGER.jsonl) records proposals (`R`), amendments before a decision (`A`), regression notes (`N`), and attributed decisions (`D`). An amendment references a proposal and adds its own fixture and replay evidence. A decision binds the exact after-baseline hash for the effective proposal. Retirements require a named regression, a matching archived fixture, and a separate adoption decision. The shipped ledger names roles instead of people.

The ratchet shows what a rule change catches and what it breaks among the fixtures recorded. It can't show how a rule behaves on cases nobody has written down.
