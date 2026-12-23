"""Structured gap schema, enforcement, receipts, and CLI regression tests."""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path

from test_rgr_check import FIXED_NOW, GRANT_PATH, ROOT, _valid_booking, rgr_check


def gap(gid='gap-test', default='notice', review_date='2026-12-10'):
    return dict(id=gid, description='A boundary the checks do not settle.',
                why_not_checked='Requires human judgment.', owner='[Human principal or role]',
                default=default, review_date=review_date)


class TestV03KnownGaps(unittest.TestCase):
    def setUp(self):
        self.grant = rgr_check._load_structured(GRANT_PATH)
        self.grant['known_gaps'] = [gap()]

    def evaluate(self, proposed=None, **kwargs):
        options = dict(human_confirmed=True, now=FIXED_NOW)
        options.update(kwargs)
        return rgr_check.evaluate_action(self.grant, proposed or _valid_booking(), **options)

    def receipt(self, outcome='allowed', **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            return rgr_check.append_receipt(
                Path(tmp) / 'receipts.jsonl', grant=self.grant, proposed=_valid_booking(),
                check_results=[], outcome=outcome, is_consequential=True, **kwargs)

    def test_seed_gaps_and_required_receipt_fields(self):
        grant = rgr_check._load_structured(GRANT_PATH)
        self.assertEqual([g['id'] for g in grant['known_gaps']],
                         ['gap-return-leg'])
        for entry in grant['known_gaps']:
            self.assertEqual(entry['owner'], 'Travel coordinator')
            self.assertEqual(entry['default'], 'notice')
            self.assertNotIn('covered_by_pass', entry)
            self.assertGreater(entry['review_date'], '2026-12-15')
        for name in ('known_gaps_declared', 'conditional_on_gaps', 'acknowledged_gaps', 'pass_scope_note'):
            self.assertIn(name, grant['receipt_requirements']['required_fields'])

    def test_known_gaps_must_be_list(self):
        for value in (None, {}, 'gap-test', 0, False):
            with self.subTest(value=value):
                self.grant['known_gaps'] = value
                self.assertTrue(any('known_gaps' in e for e in rgr_check.validate_grant(self.grant)))

    def test_entries_must_be_mappings(self):
        for value in (None, [], 'gap-test', 42):
            with self.subTest(value=value):
                self.grant['known_gaps'] = [value]
                self.assertTrue(rgr_check.validate_grant(self.grant))

    def test_required_text_fields_cannot_be_missing_empty_or_malformed(self):
        for field in ('id', 'description', 'why_not_checked', 'owner'):
            for value in (None, '', '   ', 42, [], {}):
                with self.subTest(field=field, value=value):
                    self.grant['known_gaps'] = [dict(gap(), **{field: value})]
                    self.assertTrue(any(field in e for e in rgr_check.validate_grant(self.grant)))
            entry = gap()
            del entry[field]
            self.grant['known_gaps'] = [entry]
            self.assertTrue(any(field in e for e in rgr_check.validate_grant(self.grant)))

    def test_duplicate_gap_ids_rejected(self):
        self.grant['known_gaps'] = [gap(), gap()]
        self.assertTrue(any('Duplicate' in e for e in rgr_check.validate_grant(self.grant)))

    def test_default_required_and_strict_enum(self):
        for value in (None, '', 'approve', 'NOTICE', True, [], {}):
            with self.subTest(value=value):
                self.grant['known_gaps'] = [dict(gap(), default=value)]
                self.assertTrue(any('default' in e for e in rgr_check.validate_grant(self.grant)))
        entry = gap()
        del entry['default']
        self.grant['known_gaps'] = [entry]
        self.assertTrue(rgr_check.validate_grant(self.grant))

    def test_review_date_required_and_strict(self):
        for value in (None, '', '   ', 42, [], {}, '2026-02-30', '2026-12-05T12:00:00',
                      '20261205', '2026-W49-5', 'not-a-date'):
            with self.subTest(value=value):
                self.grant['known_gaps'] = [gap(review_date=value)]
                self.assertTrue(any('review_date' in e for e in rgr_check.validate_grant(self.grant)))
        entry = gap()
        del entry['review_date']
        self.grant['known_gaps'] = [entry]
        self.assertTrue(rgr_check.validate_grant(self.grant))

    def test_covers_finding_is_optional_string_type_only(self):
        for value in ('finding-return-leg', ''):
            self.grant['known_gaps'] = [dict(gap(), covers_finding=value)]
            self.assertEqual(rgr_check.validate_grant(self.grant), [])
        for value in (None, [], ['finding'], {}, 42, True):
            with self.subTest(value=value):
                self.grant['known_gaps'] = [dict(gap(), covers_finding=value)]
                self.assertTrue(any('covers_finding' in e for e in rgr_check.validate_grant(self.grant)))

    def test_empty_and_missing_lists_are_backward_compatible(self):
        self.grant['known_gaps'] = []
        self.assertEqual(rgr_check.validate_grant(self.grant), [])
        self.assertEqual(self.evaluate()[0], 'allowed')
        del self.grant['known_gaps']
        self.assertEqual(rgr_check.validate_grant(self.grant), [])
        self.assertEqual(self.evaluate()[0], 'allowed')

    def test_date_only_review_requires_issued_at_offset(self):
        del self.grant['grant']['issued_at']
        self.assertTrue(any('review_date' in e for e in rgr_check.validate_grant(self.grant)))

    def test_gap_only_grant_requires_explicit_consequential_actions(self):
        self.grant.pop('consequential_actions')
        self.grant['hard_limits'] = {}
        self.grant['pre_commit_checks'] = []
        self.assertTrue(any('consequential_actions' in e for e in rgr_check.validate_grant(self.grant)))

    def test_expired_gaps_block_and_name_all_ids(self):
        self.grant['known_gaps'] = [gap('stale-one', review_date='2026-12-04'),
                                    gap('stale-two', review_date='2026-12-05T11:59:59Z')]
        outcome, checks, consequential = self.evaluate()
        self.assertEqual(outcome, 'blocked')
        self.assertTrue(consequential)
        result = next(c for c in checks if c['check'] == 'known_gaps_review_current')
        self.assertFalse(result['passed'])
        self.assertIn('stale-one', result['detail'])
        self.assertIn('stale-two', result['detail'])

    def test_date_only_review_expires_at_end_of_issued_offset_day(self):
        self.grant['known_gaps'] = [gap(review_date='2026-12-05')]
        for instant, expected in (('2026-12-06T03:59:59.999999Z', 'allowed'),
                                  ('2026-12-06T04:00:00Z', 'blocked')):
            with self.subTest(instant=instant):
                self.assertEqual(self.evaluate(now=datetime.fromisoformat(instant.replace('Z', '+00:00')))[0], expected)

    def test_review_timestamp_is_inclusive_and_compares_offsets(self):
        self.grant['known_gaps'] = [gap(review_date='2026-12-05T08:00:00-04:00')]
        self.assertEqual(self.evaluate()[0], 'allowed')
        self.assertEqual(self.evaluate(now=datetime.fromisoformat('2026-12-05T12:00:00.000001+00:00'))[0],
                         'blocked')

    def test_yaml_native_review_dates_and_timestamps(self):
        # PyYAML resolves unquoted ISO scalars to date/datetime objects.
        for value, boundary in (
            (date(2026, 12, 5), '2026-12-06T03:59:59.999999+00:00'),
            (datetime.fromisoformat('2026-12-05T08:00:00-04:00'), '2026-12-05T12:00:00+00:00'),
        ):
            with self.subTest(value=value):
                self.grant['known_gaps'] = [gap(review_date=value)]
                self.assertEqual(rgr_check.validate_grant(self.grant), [])
                moment = datetime.fromisoformat(boundary)
                self.assertEqual(self.evaluate(now=moment)[0], 'allowed')
                self.assertEqual(self.evaluate(now=moment + timedelta(microseconds=1))[0], 'blocked')

    def test_expired_gap_acknowledgement_cannot_override_review(self):
        self.grant['known_gaps'] = [gap(default='hold', review_date='2026-12-04')]
        self.assertEqual(self.evaluate(acknowledged_gaps={'gap-test'})[0], 'blocked')

    def test_expired_or_hold_gaps_do_not_block_read_only_actions(self):
        self.grant['known_gaps'] = [gap(default='hold', review_date='2026-12-04')]
        outcome, _, consequential = self.evaluate({'action': 'flights.search'}, human_confirmed=False)
        self.assertEqual(outcome, 'allowed')
        self.assertFalse(consequential)

    def test_hold_requires_out_of_band_acknowledgement(self):
        self.grant['known_gaps'] = [gap(default='hold')]
        outcome, checks, _ = self.evaluate()
        self.assertEqual(outcome, 'approval_missing')
        self.assertIn('gap-test', checks[-1]['detail'])

    def test_all_holds_require_acknowledgement_and_human_confirmation_is_separate(self):
        self.grant['known_gaps'] = [gap('one', 'hold'), gap('two', 'hold')]
        self.assertEqual(self.evaluate(acknowledged_gaps={'one'})[0], 'approval_missing')
        self.assertEqual(self.evaluate(acknowledged_gaps={'one', 'two'})[0], 'allowed')
        self.assertEqual(self.evaluate(acknowledged_gaps={'one', 'two'}, human_confirmed=False)[0],
                         'approval_missing')

    def test_action_json_acknowledgements_are_ignored_and_noted(self):
        self.grant['known_gaps'] = [gap(default='hold')]
        for field in ('acknowledged_gaps', 'ack_gap'):
            with self.subTest(field=field):
                outcome, checks, _ = self.evaluate(_valid_booking(**{field: ['gap-test']}))
                self.assertEqual(outcome, 'approval_missing')
                self.assertTrue(any('self-attested' in c['detail'].lower() and 'ignored' in c['detail']
                                    for c in checks))

    def test_unknown_ack_does_not_release_hold(self):
        self.grant['known_gaps'] = [gap(default='hold')]
        self.assertEqual(self.evaluate(acknowledged_gaps={'other-gap'})[0], 'approval_missing')

    def test_notice_allows_and_receipt_names_gap_and_owner(self):
        self.assertEqual(self.evaluate()[0], 'allowed')
        receipt = self.receipt()
        notice = next(n for n in receipt['notices'] if n.get('gap_id') == 'gap-test')
        self.assertEqual(notice['owner'], '[Human principal or role]')

    def test_proceed_allows_but_still_lists_gap_in_receipt(self):
        self.grant['known_gaps'] = [gap(default='proceed')]
        self.assertEqual(self.evaluate()[0], 'allowed')
        receipt = self.receipt()
        self.assertEqual(receipt['conditional_on_gaps'], [
            {'id': 'gap-test', 'default': 'proceed', 'owner': '[Human principal or role]'}])
        self.assertFalse(any(notice['type'] == 'known_gap_notice' for notice in receipt['notices']))

    def test_receipt_fields_present_for_every_outcome(self):
        for outcome in ('allowed', 'blocked', 'approval_missing', 'human_rejected', 'error'):
            with self.subTest(outcome=outcome):
                receipt = self.receipt(outcome, acknowledged_gaps={'gap-test'})
                self.assertTrue(receipt['known_gaps_declared'])
                self.assertEqual(receipt['conditional_on_gaps'][0]['id'], 'gap-test')
                self.assertEqual(receipt['acknowledged_gaps'], ['gap-test'])
                self.assertEqual(receipt['pass_scope_note'],
                    'allowed, conditional on the known gaps listed; this pass does not cover them'
                    if outcome == 'allowed' else None)

    def test_missing_gap_key_says_undeclared_rather_than_no_gaps_exist(self):
        del self.grant['known_gaps']
        receipt = self.receipt()
        self.assertFalse(receipt['known_gaps_declared'])
        self.assertEqual(receipt['conditional_on_gaps'], [])
        self.assertIsNone(receipt['pass_scope_note'])
        self.assertIn('No known gaps were declared', json.dumps(receipt['notices']))
        self.assertIn('does not establish that none exist', json.dumps(receipt['notices']))

    def test_empty_list_is_declared_and_has_no_scope_note(self):
        self.grant['known_gaps'] = []
        receipt = self.receipt()
        self.assertTrue(receipt['known_gaps_declared'])
        self.assertEqual(receipt['conditional_on_gaps'], [])
        self.assertEqual(receipt['acknowledged_gaps'], [])
        self.assertIsNone(receipt['pass_scope_note'])

    def test_malformed_gaps_fail_closed_without_receipt_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, malformed in enumerate((None, 'bad', [None], [dict(gap(), owner=[])],
                                                [dict(gap(), review_date={})])):
                with self.subTest(value=malformed):
                    self.grant['known_gaps'] = malformed
                    path = root / 'grant.json'
                    path.write_text(json.dumps(self.grant), encoding='utf-8')
                    output = StringIO()
                    with redirect_stdout(output):
                        code = rgr_check.main([
                            '--grant', str(path), '--action', str(ROOT / 'examples/action_allowed.json'),
                            '--receipts', str(root / f'{index}.jsonl'), '--human-confirmed',
                            '--now', FIXED_NOW.isoformat()])
                    self.assertEqual(code, 1)
                    receipt = json.loads(output.getvalue())
                    self.assertEqual(receipt['outcome'], 'blocked')
                    self.assertTrue(receipt['known_gaps_declared'])
                    self.assertIsNone(receipt['pass_scope_note'])

    def test_expired_gaps_stay_visible_in_blocked_receipt(self):
        self.grant['known_gaps'] = [gap(review_date='2026-12-04')]
        receipt = self.receipt('blocked')
        self.assertEqual(receipt['conditional_on_gaps'][0]['id'], 'gap-test')

    def test_exact_1400_arrival_now_blocked(self):
        outcome, checks, _ = self.evaluate(_valid_booking(arrival_time='2026-12-10T14:00:00-04:00'))
        self.assertEqual(outcome, 'blocked')
        self.assertFalse(next(c['passed'] for c in checks if c['check'] == 'arrival_before_deadline'))

    def test_repeatable_cli_ack_gap_and_receipt_attribution(self):
        self.grant['known_gaps'] = [gap('one', 'hold'), gap('two', 'hold')]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'grant.json'
            path.write_text(json.dumps(self.grant), encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                code = rgr_check.main([
                    '--grant', str(path), '--action', str(ROOT / 'examples/action_allowed.json'),
                    '--receipts', str(root / 'receipts.jsonl'), '--human-confirmed',
                    '--now', FIXED_NOW.isoformat(), '--ack-gap', 'two', '--ack-gap', 'one',
                    '--ack-gap', 'two'])
            self.assertEqual(code, 0)
            receipt = json.loads(output.getvalue())
            self.assertEqual(receipt['acknowledged_gaps'], ['one', 'two'])


if __name__ == '__main__':
    unittest.main()
