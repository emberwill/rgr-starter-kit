"""Pattern rules: positive/negative cases, every vocabulary phrase, resolution, CLI."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from test_rgr_check import FIXED_NOW, GRANT_PATH, ROOT, rgr_check
from test_v03_known_gaps import gap

try:
    import rgr_lint
except ModuleNotFoundError:
    rgr_lint = None

SCOPE = 'These are pattern rules. A clean lint means none of these patterns fired; it does not show that the grant matches the request.'


class TestStage2Lint(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rgr_lint, 'checks/rgr_lint.py does not yet exist')
        self.grant = rgr_check._load_structured(GRANT_PATH)
        self.grant['known_gaps'] = []

    def lint(self, text=None, **kwargs):
        if text is not None:
            self.grant['request_context']['verbatim_request'] = text
        return rgr_lint.lint_grant(self.grant, now=kwargs.get('now', FIXED_NOW))

    def findings(self, text, finding_id):
        return [f for f in self.lint(text)['findings'] if f['finding_id'] == finding_id]

    def remove_limit(self, field):
        self.grant['hard_limits'].pop(field, None)
        # Keep the grant coherent so validation-first doesn't mask the rule.
        check = {'arrival_latest': 'arrival_before_deadline', 'max_spend': 'spend_within_limit'}.get(field)
        self.grant['pre_commit_checks'] = [g for g in self.grant['pre_commit_checks'] if g['name'] != check]

    def test_halifax_exactly_one_recorded_round_trip_finding(self):
        self.grant = rgr_check._load_structured(GRANT_PATH)
        report = self.lint()
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual([(f['finding_id'], f['status']) for f in report['findings']],
                         [('unmapped:round_trip', 'recorded_known_gap')])
        self.assertEqual(report['findings'][0]['covering_gap'],
                         {'id': 'gap-return-leg', 'owner': 'Travel coordinator'})

    def test_boundary_arrival_all_words_positive_and_negative(self):
        for word, needed in ((w, '<') for w in ('before', 'earlier than', 'prior to')):
            for operator in ('<', '<='):
                with self.subTest(word=word, operator=operator):
                    self.grant['hard_limits']['arrival_latest_operator'] = operator
                    self.assertEqual(bool(self.findings(word.upper() + ' 14:00', 'boundary:arrival_latest')),
                                     operator != needed)
        for word in ('by', 'until', 'no later than', 'on or before', 'at the latest'):
            for operator in ('<', '<='):
                with self.subTest(word=word, operator=operator):
                    self.grant['hard_limits']['arrival_latest_operator'] = operator
                    self.assertEqual(bool(self.findings(word + ' 2 PM', 'boundary:arrival_latest')), operator != '<=')
        self.assertFalse(self.findings('before lunch; hereby 14:00; prior topic', 'boundary:arrival_latest'))

    def test_boundary_money_all_words_positive_and_negative(self):
        for word, needed in [(w, '<') for w in ('under', 'less than', 'below')] + [
                (w, '<=') for w in ('up to', 'at most', 'no more than', 'maximum', 'max')]:
            for operator in ('<', '<='):
                with self.subTest(word=word, operator=operator):
                    self.grant['hard_limits']['max_spend_operator'] = operator
                    self.assertEqual(bool(self.findings(word.upper() + ' CAD 650', 'boundary:max_spend')),
                                     operator != needed)
        self.assertFalse(self.findings('under review; maxwell 650 CAD; below deck', 'boundary:max_spend'))

    def test_arrival_value_time_formats_positive_and_negative(self):
        for phrase in ('13:45', '1:45 pm', '1 PM', '15:00'):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.findings('Arrive at ' + phrase, 'value:arrival_time'))
        for phrase in ('14:00', '2 pm', '2:00 PM'):
            self.assertFalse(self.findings('Arrive at ' + phrase, 'value:arrival_time'))
        self.assertFalse(self.findings('number 114:00; 22 pms; timekeeper', 'value:arrival_time'))

    def test_weather_trial_widened_deadline(self):
        self.grant['hard_limits']['arrival_latest'] = '2026-12-10T15:00:00-04:00'
        self.assertTrue(self.findings('Arrive before 13:45.', 'value:arrival_time'))

    def test_arrival_date_formats_positive_and_negative(self):
        for phrase in ('Dec 11', 'December 11', '11 December', '2026-12-11', 'Dec 10, 2027', '10 Dec 2027'):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.findings('Arrive on ' + phrase, 'value:arrival_date'))
        for phrase in ('Dec 10', 'December 10', '10 December', '2026-12-10', 'Dec 10, 2026'):
            self.assertFalse(self.findings('Arrive on ' + phrase, 'value:arrival_date'))
        self.assertFalse(self.findings('Decemberish 11; code2026-12-11x', 'value:arrival_date'))

    def test_arrival_values_use_grant_local_offset_not_utc(self):
        self.grant['hard_limits']['arrival_latest'] = '2026-12-10T23:30:00-04:00'
        self.assertFalse(self.findings('Dec 10 at 23:30', 'value:arrival_date'))
        self.assertFalse(self.findings('Dec 10 at 23:30', 'value:arrival_time'))
        self.assertTrue(self.findings('Dec 11 at 03:30', 'value:arrival_date'))
        self.assertTrue(self.findings('Dec 11 at 03:30', 'value:arrival_time'))

    def test_money_values_and_currency_positive_and_negative(self):
        for phrase in ('$651', '651 CAD', 'CAD 651', '650 USD', 'USD 650', 'USD'):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.findings('Budget ' + phrase, 'value:max_spend'))
        for phrase in ('$650', '650 CAD', 'CAD 650', '650.00 cad'):
            self.assertFalse(self.findings('Budget ' + phrase, 'value:max_spend'))
        self.assertFalse(self.findings('Dec 10; CADENCE 651; 651 cadmium', 'value:max_spend'))

    def test_unmapped_deadline_positive_and_negative(self):
        self.remove_limit('arrival_latest')
        self.assertTrue(self.findings('Arrive at 2 pm on Dec 10', 'unmapped:deadline'))
        self.assertFalse(self.findings('Arrive when ready', 'unmapped:deadline'))
        self.grant['hard_limits']['arrival_latest'] = '2026-12-10T14:00:00-04:00'
        self.assertFalse(self.findings('Arrive at 2 pm on Dec 10', 'unmapped:deadline'))

    def test_unmapped_spend_positive_and_negative(self):
        self.remove_limit('max_spend')
        for text in ('Budget $650', 'Budget 650 CAD', 'Budget CAD 650', 'Spend under 650'):
            self.assertTrue(self.findings(text, 'unmapped:spend'))
        self.assertFalse(self.findings('Budget discussed; Dec 10', 'unmapped:spend'))
        self.grant['hard_limits']['max_spend'] = 650
        self.assertFalse(self.findings('Budget $650', 'unmapped:spend'))

    def test_unmapped_refundable_positive_and_negative(self):
        self.grant['hard_limits']['refundable_required'] = False
        for word in ('REFUNDABLE', 'refund'):
            self.assertTrue(self.findings('Require ' + word, 'unmapped:refundable'))
        self.assertFalse(self.findings('refunding; nonrefundable', 'unmapped:refundable'))
        self.grant['hard_limits']['refundable_required'] = True
        self.assertFalse(self.findings('Require refundable', 'unmapped:refundable'))

    def test_unmapped_round_trip_all_words_positive_and_negative(self):
        for phrase in ('round trip', 'round-trip', 'return flight', 'return leg', 'there and back', 'coming back'):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.findings(phrase.upper(), 'unmapped:round_trip'))
        self.assertFalse(self.findings('round triplicate; return flights; returning leg; comeback', 'unmapped:round_trip'))

    def test_unmapped_prohibition_all_words_positive_and_negative(self):
        for phrase in ("don't book a red-eye", 'do not book a red-eye', 'never book a red-eye',
                       'no red-eye flights', 'avoid red-eye flights', 'without red-eye flights'):
            with self.subTest(phrase=phrase):
                findings = self.findings(phrase, 'unmapped:prohibition')
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]['matched_request']['text'], phrase)
        self.assertFalse(self.findings('notice; avoidance; no later than 14:00; no more than CAD 650',
                                       'unmapped:prohibition'))

    def test_each_prohibition_occurrence_is_reported_with_offsets(self):
        text = "Please don't book a red-eye, and never save my card."
        findings = self.findings(text, 'unmapped:prohibition')
        self.assertEqual(len(findings), 2)
        self.assertEqual([f['matched_request']['text'] for f in findings],
                         ["don't book a red-eye", 'never save my card'])
        for finding in findings:
            match = finding['matched_request']
            self.assertEqual(text[match['start']:match['end']], match['text'])

    def test_adjacent_prohibition_phrases_are_each_reported(self):
        findings = self.findings("don't book a red-eye without a refund", 'unmapped:prohibition')
        self.assertEqual([f['matched_request']['text'] for f in findings],
                         ["don't book a red-eye", 'without a refund'])

    def test_multi_space_round_trip_and_trailing_time_boundary(self):
        self.assertTrue(self.findings('Book a round   trip', 'unmapped:round_trip'))
        self.grant['hard_limits']['arrival_latest_operator'] = '<'
        self.assertTrue(self.findings('Arrive 14:00 at the latest', 'boundary:arrival_latest'))
        self.grant['hard_limits']['arrival_latest_operator'] = '<='
        self.assertFalse(self.findings('Arrive 14:00 at the latest', 'boundary:arrival_latest'))

    def test_findings_have_stable_ids_fields_offsets_and_messages(self):
        text = 'Élodie: arrive before 13:45; spend under CAD 651.'
        self.grant['hard_limits']['arrival_latest_operator'] = '<='
        report = self.lint(text)
        for finding in report['findings']:
            self.assertIn('finding_id', finding)
            self.assertIn('rule', finding)
            self.assertTrue(finding['message'])
            self.assertTrue(finding['grant_fields'])
            match = finding['matched_request']
            self.assertEqual(text[match['start']:match['end']], match['text'])
        self.assertEqual(report, self.lint(text))

    def test_summary_fallback_is_notice_and_does_not_fail(self):
        self.grant['request_context'].pop('verbatim_request', None)
        self.grant['request_context']['summary'] = 'Search flights.'
        report = self.lint()
        self.assertEqual(report['request_source'], 'request_context.summary')
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual([(f['finding_id'], f['status']) for f in report['findings']],
                         [('request_text_is_summary', 'notice')])

    def test_verbatim_wins_and_is_not_edited(self):
        self.grant['request_context']['summary'] = 'round trip'
        report = self.lint('  Search flights.  ')
        self.assertEqual(report['request_text'], '  Search flights.  ')
        self.assertEqual(report['request_source'], 'request_context.verbatim_request')
        self.assertEqual(report['findings'], [])

    def test_removing_cover_leaves_round_trip_unresolved(self):
        self.grant['known_gaps'] = [gap('return')]
        report = self.lint('Book a round trip.')
        self.assertEqual(report['exit_code'], 1)
        self.assertEqual(report['findings'][0]['status'], 'unresolved')

    def test_current_cover_records_gap_and_owner(self):
        self.grant['known_gaps'] = [dict(gap('return'), covers_finding='unmapped:round_trip')]
        report = self.lint('Book a round trip.')
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(report['findings'][0]['status'], 'recorded_known_gap')
        self.assertEqual(report['findings'][0]['covering_gap']['id'], 'return')

    def test_expired_cover_is_unresolved_with_reason(self):
        self.grant['known_gaps'] = [dict(gap('return', review_date='2026-12-04'),
                                         covers_finding='unmapped:round_trip')]
        report = self.lint('Book a round trip.')
        self.assertEqual(report['exit_code'], 1)
        finding = report['findings'][0]
        self.assertEqual(finding['status'], 'unresolved')
        self.assertIn('expired', finding['resolution_reason'])
        self.assertEqual(finding['covering_gap']['id'], 'return')

    def test_cover_review_equality_and_date_only_offset(self):
        self.grant['known_gaps'] = [dict(gap('return', review_date='2026-12-05'),
                                         covers_finding='unmapped:round_trip')]
        self.assertEqual(self.lint('round trip', now='2026-12-06T03:59:59.999999Z')['exit_code'], 0)
        self.assertEqual(self.lint('round trip', now='2026-12-06T04:00:00Z')['exit_code'], 1)

    def test_orphan_cover_is_notice(self):
        self.grant['known_gaps'] = [dict(gap(), covers_finding='boundary:arrival_latest')]
        report = self.lint('Search flights.')
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual([(f['finding_id'], f['status']) for f in report['findings']],
                         [('orphan_covers_finding', 'notice')])

    def test_invalid_grant_stops_before_pattern_scan(self):
        self.grant['known_gaps'] = [dict(gap(), owner='', covers_finding='unmapped:round_trip')]
        with patch.object(rgr_lint, '_scan', side_effect=AssertionError('scan must not run')):
            report = self.lint('round trip')
        self.assertEqual(report['exit_code'], 2)
        self.assertEqual(report['findings'], [])
        self.assertTrue(any('owner' in error for error in report['errors']))
        self.assertEqual(report['scope_note'], SCOPE)

    def test_malformed_request_and_now_return_invalid_reports(self):
        for value in (None, '', 42, [], {}):
            with self.subTest(value=value):
                self.grant['request_context']['verbatim_request'] = value
                self.assertEqual(self.lint()['exit_code'], 2)
        self.grant['request_context']['verbatim_request'] = 'Search flights.'
        self.assertEqual(self.lint(now='2026-12-05T12:00:00')['exit_code'], 2)

    def test_cli_text_and_json_end_with_scope_statement(self):
        for json_mode in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'grant.json'
                self.grant['request_context']['verbatim_request'] = 'Search flights.'
                path.write_text(json.dumps(self.grant), encoding='utf-8')
                output = StringIO()
                with redirect_stdout(output):
                    code = rgr_lint.main(['--grant', str(path), '--now', FIXED_NOW.isoformat()] +
                                         (['--json'] if json_mode else []))
                self.assertEqual(code, 0)
                if json_mode:
                    report = json.loads(output.getvalue())
                    self.assertEqual(list(report)[-1], 'scope_note')
                    self.assertEqual(report['scope_note'], SCOPE)
                else:
                    self.assertEqual(output.getvalue().splitlines()[-1], SCOPE)

    def test_cli_exit_codes_unresolved_invalid_and_load_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grant.json'
            for malformed, expected in ((False, 1), (True, 2)):
                self.grant['request_context']['verbatim_request'] = 'round trip'
                if malformed:
                    self.grant['hard_limits']['arrival_latest_operator'] = '>'
                path.write_text(json.dumps(self.grant), encoding='utf-8')
                output = StringIO()
                with redirect_stdout(output):
                    code = rgr_lint.main(['--grant', str(path), '--json'])
                self.assertEqual(code, expected)
                self.assertEqual(json.loads(output.getvalue())['scope_note'], SCOPE)
            with redirect_stdout(StringIO()):
                self.assertEqual(rgr_lint.main(['--grant', str(path.with_name('missing.json')), '--json']), 2)

    def test_malformed_yaml_reports_invalid_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grant.yaml'
            path.write_text('grant: [unterminated', encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                code = rgr_lint.main(['--grant', str(path), '--json'])
            self.assertEqual(code, 2)
            report = json.loads(output.getvalue())
            self.assertTrue(report['errors'])
            self.assertEqual(report['scope_note'], SCOPE)

    def test_standard_library_json_cli_does_not_write_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grant.json'
            self.grant['request_context']['verbatim_request'] = 'Search flights.'
            path.write_text(json.dumps(self.grant), encoding='utf-8')
            before = set(path.parent.iterdir())
            run = subprocess.run([sys.executable, '-S', str(ROOT / 'checks/rgr_lint.py'),
                                  '--grant', str(path), '--json'], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(set(path.parent.iterdir()), before)


if __name__ == '__main__':
    unittest.main()
