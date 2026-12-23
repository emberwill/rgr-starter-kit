"""Regression tests for strict and inclusive grant operators."""
import copy
import json
import os
import subprocess
import sys
import unittest

from test_rgr_check import FIXED_NOW, GRANT_PATH, ROOT, _valid_booking, rgr_check


class TestStage2Operators(unittest.TestCase):
    def setUp(self):
        self.grant = rgr_check._load_structured(GRANT_PATH)

    def evaluate(self, **proposal):
        return rgr_check.evaluate_action(self.grant, _valid_booking(**proposal),
                                        human_confirmed=True, now=FIXED_NOW)

    def test_arrival_operators_and_legacy_default_at_boundary(self):
        for operator, expected in ((None, 'allowed'), ('<=', 'allowed'), ('<', 'blocked')):
            with self.subTest(operator=operator):
                self.grant['hard_limits'].pop('arrival_latest_operator', None)
                if operator is not None:
                    self.grant['hard_limits']['arrival_latest_operator'] = operator
                outcome, checks, _ = self.evaluate(arrival_time='2026-12-10T14:00:00-04:00')
                self.assertEqual(outcome, expected)
                result = next(c for c in checks if c['check'] == 'arrival_before_deadline')
                self.assertIn(f" {operator or '<='} deadline ", result['detail'])

    def test_spend_operators_and_legacy_default_at_boundary(self):
        for operator, expected in ((None, 'allowed'), ('<=', 'allowed'), ('<', 'blocked')):
            with self.subTest(operator=operator):
                self.grant['hard_limits'].pop('max_spend_operator', None)
                if operator is not None:
                    self.grant['hard_limits']['max_spend_operator'] = operator
                outcome, checks, _ = self.evaluate(spend=650)
                self.assertEqual(outcome, expected)
                result = next(c for c in checks if c['check'] == 'spend_within_limit')
                self.assertIn(f" {operator or '<='} ", result['detail'])

    def test_strict_limits_allow_below_and_block_above_with_operator_detail(self):
        self.grant['hard_limits'].update(arrival_latest_operator='<', max_spend_operator='<')
        self.assertEqual(self.evaluate(spend=649.99, arrival_time='2026-12-10T13:59:59-04:00')[0], 'allowed')
        for proposal, name in ((dict(spend=650.01), 'spend_within_limit'),
                               (dict(arrival_time='2026-12-10T14:00:01-04:00'), 'arrival_before_deadline')):
            with self.subTest(proposal=proposal):
                outcome, checks, _ = self.evaluate(**proposal)
                self.assertEqual(outcome, 'blocked')
                self.assertEqual(checks[-1]['check'], name)
                self.assertIn(' < ', checks[-1]['detail'])

    def test_invalid_operator_types_and_values_fail_closed(self):
        for field in ('arrival_latest_operator', 'max_spend_operator'):
            for value in (None, '', '>', '=', 'lt', ' <', True, [], {}):
                with self.subTest(field=field, value=value):
                    grant = copy.deepcopy(self.grant)
                    grant['hard_limits'][field] = value
                    self.assertTrue(any(field in e for e in rgr_check.validate_grant(grant)))
                    self.assertEqual(rgr_check.evaluate_action(
                        grant, _valid_booking(), human_confirmed=True, now=FIXED_NOW)[0], 'blocked')

    def test_halifax_operator_and_retired_gap(self):
        self.assertEqual(self.grant['hard_limits'].get('arrival_latest_operator'), '<')
        self.assertEqual([g['id'] for g in self.grant['known_gaps']], ['gap-return-leg'])
        self.assertNotIn('gap-arrival-boundary', GRANT_PATH.read_text(encoding='utf-8'))

    def test_replay_verdicts_agree_with_strict_column(self):
        run = subprocess.run([sys.executable, str(ROOT / 'replay.py')],
                             capture_output=True, text=True, env=os.environ.copy())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        rows = run.stdout.splitlines()[1:]
        self.assertEqual([row.split()[1] for row in rows], ['allowed', 'blocked', 'blocked'])
        self.assertEqual([row.split()[2] for row in rows], ['yes', 'no', 'no'])
        self.assertTrue(all('gap-return-leg' in row and 'gap-arrival-boundary' not in row for row in rows))


if __name__ == '__main__':
    unittest.main()
