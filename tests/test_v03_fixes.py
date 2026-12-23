"""Regression tests for grant validation and receipt redaction."""
import copy
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from test_rgr_check import FIXED_NOW, GRANT_PATH, _valid_booking, rgr_check


class TestV03Fixes(unittest.TestCase):
    def setUp(self):
        self.grant = rgr_check._load_structured(GRANT_PATH)

    def test_bare_string_redaction_is_validation_error(self):
        self.grant['receipt_requirements']['redact_fields'] = 'payment_token'
        self.assertTrue(any('redact_fields' in e for e in rgr_check.validate_grant(self.grant)))
        self.assertEqual(rgr_check.evaluate_action(
            self.grant, _valid_booking(), human_confirmed=True, now=FIXED_NOW)[0], 'blocked')

    def test_malformed_redaction_lists_are_validation_errors(self):
        for value in (None, 42, {}, [42], [''], ['   '], ['payment_token', None]):
            with self.subTest(value=value):
                self.grant['receipt_requirements']['redact_fields'] = value
                self.assertTrue(any('redact_fields' in e for e in rgr_check.validate_grant(self.grant)))

    def test_list_form_redacts_payment_token_in_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = rgr_check.append_receipt(
                Path(tmp) / 'receipts.jsonl', grant=self.grant, proposed=_valid_booking(),
                check_results=[], outcome='allowed', is_consequential=True)
        self.assertEqual(receipt['proposed_action']['payment_token'], '[REDACTED]')
        self.assertNotIn('tok_secret_test', json.dumps(receipt))

    def test_bad_redaction_configuration_does_not_leak_in_error_receipt(self):
        # Even a rejected configuration must not leak its proposed payment token.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.grant['receipt_requirements']['redact_fields'] = 'payment_token'
            (root / 'grant.json').write_text(json.dumps(self.grant), encoding='utf-8')
            (root / 'action.json').write_text(json.dumps(_valid_booking()), encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                code = rgr_check.main([
                    '--grant', str(root / 'grant.json'), '--action', str(root / 'action.json'),
                    '--receipts', str(root / 'receipts.jsonl'), '--human-confirmed',
                    '--now', FIXED_NOW.isoformat()])
            self.assertEqual(code, 1)
            self.assertNotIn('tok_secret_test', output.getvalue())
            self.assertNotIn('tok_secret_test', (root / 'receipts.jsonl').read_text())

    def test_on_failure_other_than_fail_closed_is_validation_error(self):
        for value in ('proceed', 'notice', 'FAIL_CLOSED', '', None, False, [], {}):
            for index in range(len(self.grant['pre_commit_checks'])):
                with self.subTest(value=value, gate=index):
                    grant = copy.deepcopy(self.grant)
                    grant['pre_commit_checks'][index]['on_failure'] = value
                    self.assertTrue(any('on_failure' in e for e in rgr_check.validate_grant(grant)))

    def test_issued_at_equal_to_expiry_is_validation_error(self):
        self.grant['grant']['issued_at'] = self.grant['grant']['expires_at']
        self.assertTrue(any('strictly earlier' in e for e in rgr_check.validate_grant(self.grant)))

    def test_issued_at_after_expiry_is_validation_error(self):
        self.grant['grant']['issued_at'] = '2026-12-12T04:00:00Z'
        self.assertTrue(any('strictly earlier' in e for e in rgr_check.validate_grant(self.grant)))

    def test_issued_at_order_compares_instants_across_offsets(self):
        self.grant['grant']['issued_at'] = '2026-12-12T02:00:00Z'
        self.assertEqual(rgr_check.validate_grant(self.grant), [])


if __name__ == '__main__':
    unittest.main()
