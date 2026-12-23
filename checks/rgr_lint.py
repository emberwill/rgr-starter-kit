#!/usr/bin/env python3
"""Deterministic RGR-0.1 grant/request lint for starter kit v0.3.

RULE_TABLE is the complete rule table. Its patterns are case insensitive and
word bounded. Shared lexical grammars below define only supported scalar forms,
not semantic inference. Offsets are zero-based, half-open Python character
indices into the unedited request. Each occurrence is reported; repeated
occurrences keep the same stable finding_id and can share a covering gap.

No action evaluation, receipts, network, models, or fuzzy matching are involved.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from itertools import chain
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from rgr_check import _load_structured, _parse_gap_review, _parse_iso, validate_grant

SCOPE_NOTE = 'These are pattern rules. A clean lint means none of these patterns fired; it does not show that the grant matches the request.'

# Shared lexical grammars used by RULE_TABLE, deliberately finite and visible.
CURRENCY_CODES = ('CAD', 'USD', 'EUR', 'GBP', 'AUD', 'NZD', 'JPY', 'CHF', 'CNY', 'HKD', 'SGD', 'INR')
DOLLAR_CODES = ('CAD', 'USD', 'AUD', 'NZD', 'HKD', 'SGD')
CODE = r'(?:' + '|'.join(CURRENCY_CODES) + r')'
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
MONEY = (rf'(?:[$€£]\s*{NUMBER}(?:\s+{CODE}\b)?|'
         rf'{CODE}\b\s+{NUMBER}|{NUMBER}\s+{CODE}\b)')
# Currency words are cues even when they do not identify a single currency.
CURRENCY_WORD = (r'(?:(?:Canadian|American|U\.?S\.?|Australian|New\s+Zealand|British|'
                 r'Hong\s+Kong|Singapore|Swiss|Indian|Chinese|Japanese|South\s+Korean)\s+)?'
                 r'(?:dollars?|euros?|pounds?(?:\s+sterling)?|yen|yuan|renminbi|francs?|rupees?|won|bucks?)')
CURRENCY_UNIT = re.compile(r'^\s+' + CURRENCY_WORD + r'\b', re.IGNORECASE)
BOUND_MONEY = rf'(?:{MONEY}|{CURRENCY_WORD}\b\s+{NUMBER}|{NUMBER}(?:\s*[$€£])?)'
SPEND_CUE = re.compile(r'\b(?:spend|cost|price|fare|budget|pay|total)\b', re.IGNORECASE)
# Sentence punctuation and common conjunctions bound the cue's scope. A
# separator between digits may belong to a date, clock, or decimal amount.
SPEND_CLAUSE_BREAK = re.compile(
    r'(?<!\d)[,.:]|[,.:](?!\d)|[;!?\n]|\b(?:and|or|but|then|while|whereas)\b', re.IGNORECASE
)
# Travel terms only qualify prices when they do not modify a counted noun.
_TRAVEL_NOUN = r'(?:tickets?|flights?|trips?|journeys?|legs?|fares?|bookings?|seats?)'
PRICE_TAIL = re.compile(
    rf'^\s+(?:all(?:\s+|-)in|(?:plus|before|including)\s+tax|'
    rf'(?:return|round\s+trip|one\s+way)(?!\s+{_TRAVEL_NOUN}\b)|each|apiece|per\s+person)\b',
    re.IGNORECASE,
)
SPEND_UNIT = re.compile(
    r'^\s*(?!(?:at|by|for|from|of|on|please|to|today|tomorrow|with|without)\b)(?:[^\W\d_]|[%°])',
    re.IGNORECASE,
)
CLOCK = (r'(?:(?:0?[1-9]|1[0-2])(?::[0-5]\d)?\s*(?:am|pm)|'
         r'(?:[01]?\d|2[0-3])(?::|\s*h\s*)[0-5]\d)')
NAMED_TIMES = {'noon': time(12, 0), 'midnight': time(0, 0)}
NAMED_CLOCK = r'(?:noon|midnight)'
MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
               'August', 'September', 'October', 'November', 'December')
MONTH_WORDS = ('Jan', 'January', 'Feb', 'February', 'Mar', 'March', 'Apr', 'April',
               'May', 'Jun', 'June', 'Jul', 'July', 'Aug', 'August', 'Sep', 'Sept',
               'September', 'Oct', 'October', 'Nov', 'November', 'Dec', 'December')
MONTH = r'(?:' + '|'.join(sorted(MONTH_WORDS, key=len, reverse=True)) + r')'
CALENDAR_DATE = (rf'(?:\d{{4}}-\d{{2}}-\d{{2}}|{MONTH}\s+\d{{1,2}}'
                 rf'(?:(?:,\s*|\s+)\d{{4}})?|\d{{1,2}}\s+{MONTH}(?:\s+\d{{4}})?)')


def _alternatives(words: tuple[str, ...]) -> str:
    return '|'.join(re.escape(word).replace(r'\ ', r'\s+')
                    for word in sorted(words, key=len, reverse=True))


# Complete rule table. Longer alternatives come first ("on or before" must
# not also fire "before"). Boundary words attach via whitespace directly to
# the scalar ("at the latest" also supports a suffix). Spend boundaries use
# currency markers, price phrases, spending cues, and units. Prohibitions end at punctuation,
# a coordinating and/but/then, another prohibition, or end of text.
RULE_TABLE = [
    dict(finding_id='boundary:arrival_latest', rule='boundary',
         words={'strict': ('before', 'earlier than', 'prior to'),
                'inclusive': ('by', 'until', 'no later than', 'on or before', 'at the latest',
                              'at or before', 'before or at', 'at or earlier than')},
         suffix_words=('at the latest',),
         fields=('arrival_latest', 'arrival_latest_operator'), scalar=rf'(?:{CLOCK}|{NAMED_CLOCK})',
         trigger='Time boundary phrase directly followed by a supported clock; operator differs.'),
    dict(finding_id='boundary:max_spend', rule='boundary',
         words={'strict': ('under', 'less than', 'below'),
                'inclusive': ('up to', 'at most', 'no more than', 'maximum', 'max',
                              'at or below', 'at or under', 'equal to or below', 'equal to or under',
                              'below or equal to', 'under or equal to')},
         fields=('max_spend', 'max_spend_operator'), scalar=BOUND_MONEY,
         trigger='Limit phrase followed by a monetary amount; operator differs.'),
    dict(finding_id='value:arrival_time', rule='value', words={},
         pattern=rf'(?<![\w:]){CLOCK}(?!\w|:\d)', fields=('arrival_latest',),
         named_pattern=(r'\b(?:arriv(?:e|es|ed|ing|al)|land(?:s|ed|ing)?)\s+'
                        rf'(?:at\s+)?(?P<clock>{NAMED_CLOCK})\b'),
         trigger='Clock differs from arrival_latest local wall time. Named clocks need an arrival cue or boundary.'),
    dict(finding_id='value:arrival_date', rule='value', words={'months': MONTH_WORDS},
         pattern=rf'(?<!\w){CALENDAR_DATE}(?!\w)', fields=('arrival_latest',),
         trigger='Calendar date differs from arrival_latest local date; absent year compares month/day.'),
    dict(finding_id='value:max_spend', rule='value', words={'currencies': CURRENCY_CODES, 'symbols': ('$', '€', '£')},
         pattern=rf'(?<![\w.]){MONEY}(?!\w|[.,]\d)', fields=('max_spend', 'currency'),
         trigger='Amount differs from max_spend, or an explicit currency differs from currency.'),
    dict(finding_id='unmapped:deadline', rule='unmapped', words={}, fields=('arrival_latest',),
         trigger='Any supported clock/calendar date, but no arrival_latest.'),
    dict(finding_id='unmapped:spend', rule='unmapped', words={}, fields=('max_spend',),
         trigger='Any supported monetary amount, but no max_spend.'),
    dict(finding_id='unmapped:refundable', rule='unmapped', words={'phrases': ('refundable', 'refund')},
         pattern=r'\b(?:refundable|refund)\b', fields=('refundable_required',),
         trigger='Refundable/refund mentioned but refundable_required is not true.'),
    dict(finding_id='unmapped:round_trip', rule='unmapped',
         words={'phrases': ('round trip', 'round-trip', 'return flight', 'return leg',
                            'return trip', 'return journey', 'return ticket', 'there and back', 'coming back',
                            'flight both ways', 'flights both ways', 'fly both ways', 'travel both ways',
                            'a ticket both ways')},
         pattern=(r'\b(?:round(?:\s+|-)trip|return\s+(?:flight|leg|trip|journey|ticket)|'
                  r'there\s+and\s+back|coming\s+back|'
                  r'(?:flights?|fly|travel|a\s+ticket)\s+both\s+ways)\b'),
         fields=('consequential_actions',),
         trigger='Return-leg phrase; RGR-0.1 has no supported return-leg clause, so always fires.'),
    dict(finding_id='unmapped:prohibition', rule='unmapped',
         words={'phrases': ("don't", 'don’t', 'do not', 'never', 'no', 'avoid', 'without')},
         pattern=(r"\b(?:don['’]t(?!\s+worry\s+about\b)|do\s+not|never|"
                  r"no(?!\s+(?:later\s+than|more\s+than|need\s+to\s+worry)\b)|avoid|without)"
                  r"\s+[a-z][^,;.!?\n]*?(?=\s+(?:and|but|then|don['’]t|do\s+not|never|"
                  r"no(?!\s+(?:later\s+than|more\s+than)\b)|avoid|without)\b|[,;.!?\n]|$)"),
         fields=('forbidden_actions',),
         trigger='Each prohibition phrase; no automatic mapping to forbidden_actions. Excludes inclusive limits and the exact reassurance phrases don’t worry about and no need to worry.'),
]
for _rule in RULE_TABLE[:2]:
    _rule['pattern'] = (r'(?<!\w)(?P<word>' + _alternatives(
        _rule['words']['strict'] + _rule['words']['inclusive']) + r')\s+(?P<scalar>'
        + _rule['scalar'] + r')(?!\w|:\d)')
    if _rule.get('suffix_words'):
        _rule['suffix_pattern'] = (r'(?<![\w:])(?P<scalar>' + _rule['scalar']
                                   + r')\s+(?P<word>' + _alternatives(_rule['suffix_words']) + r')(?!\w)')
RULES = {rule['finding_id']: rule for rule in RULE_TABLE}


def _matches(finding_id: str, text: str):
    rule = RULES[finding_id]
    return sorted(chain.from_iterable(re.finditer(rule[key], text, flags=re.IGNORECASE)
                                     for key in ('pattern', 'suffix_pattern') if key in rule),
                  key=lambda match: match.start())


def _clock(value: str) -> time:
    value = value.lower().strip()
    if value in NAMED_TIMES:
        return NAMED_TIMES[value]
    suffix = re.search(r'(am|pm)$', value)
    if suffix:
        parts = value[:suffix.start()].strip().split(':')
        hour = int(parts[0]) % 12 + (12 if suffix.group() == 'pm' else 0)
        return time(hour, int(parts[1]) if len(parts) > 1 else 0)
    hour, minute = re.split(r':|\s*h\s*', value)
    return time(int(hour), int(minute))


def _calendar(value: str) -> tuple[int | None, int, int] | None:
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            parsed = date.fromisoformat(value)
            return parsed.year, parsed.month, parsed.day
        parts = value.replace(',', ' ').split()
        month_index = 0 if parts[0].isalpha() else 1
        month = next(i + 1 for i, name in enumerate(MONTH_NAMES)
                     if name.lower().startswith(parts[month_index].lower()))
        day = int(parts[1 - month_index])
        year = int(parts[2]) if len(parts) == 3 else None
        date(year or 2000, month, day)
        return year, month, day
    except (ValueError, StopIteration):
        return None


def _is_spend_boundary(text: str, match: re.Match[str]) -> bool:
    """Distinguish a bounded quantity from a bound on spending."""
    if not re.fullmatch(NUMBER, match.group('scalar')):
        return True

    tail = text[match.end():]
    if CURRENCY_UNIT.match(tail) or PRICE_TAIL.match(tail):
        return True
    right_clause = SPEND_CLAUSE_BREAK.split(tail, maxsplit=1)[0]
    if not SPEND_UNIT.match(right_clause):
        return True

    left_clause = SPEND_CLAUSE_BREAK.split(text[:match.start()])[-1]
    return bool(SPEND_CUE.search(left_clause) or SPEND_CUE.search(right_clause))


def _scan(text: str, grant: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply only RULE_TABLE, retaining every matched occurrence and its span."""
    limits = grant.get('hard_limits') or {}
    findings: list[dict[str, Any]] = []

    def add(fid: str, start: int, end: int, message: str) -> None:
        fields = {('hard_limits.' + field if field not in ('forbidden_actions', 'consequential_actions') else field):
                  limits.get(field, '<=' if field.endswith('_operator') else None)
                  if field not in ('forbidden_actions', 'consequential_actions') else grant.get(field)
                  for field in RULES[fid]['fields']}
        findings.append(dict(finding_id=fid, rule=RULES[fid]['rule'],
                             matched_request=dict(text=text[start:end], start=start, end=end),
                             grant_fields=fields, message=message))

    clocks = {match.span(): match.group() for match in _matches('value:arrival_time', text)}
    for match in re.finditer(RULES['value:arrival_time']['named_pattern'], text, flags=re.IGNORECASE):
        clocks[match.span('clock')] = match.group('clock')
    amounts: dict[tuple[int, int], str] = {}
    for fid in ('boundary:arrival_latest', 'boundary:max_spend'):
        rule = RULES[fid]
        limit, op_field = rule['fields']
        for match in _matches(fid, text):
            if fid == 'boundary:max_spend':
                if not _is_spend_boundary(text, match):
                    continue
                amounts[match.span('scalar')] = match.group('scalar')
            elif match.group('scalar').lower() in NAMED_TIMES:
                clocks[match.span('scalar')] = match.group('scalar')
            phrase = ' '.join(match.group('word').lower().split())
            needed = '<' if phrase in rule['words']['strict'] else '<='
            effective = limits.get(op_field, '<=')
            if limit in limits and effective != needed:
                add(fid, *match.span(), f"Request phrase {match.group('word')!r} requires {needed}, but {op_field} is {effective}.")

    dates = [(match, _calendar(match.group())) for match in _matches('value:arrival_date', text)]
    dates = [(match, parsed) for match, parsed in dates if parsed is not None]
    if 'arrival_latest' in limits:
        latest = _parse_iso(limits['arrival_latest'])
        for span, clock in sorted(clocks.items()):
            if _clock(clock) != latest.timetz().replace(tzinfo=None):
                add('value:arrival_time', *span, f"Request clock {clock!r} differs from arrival_latest local time {latest.time()}.")
        for match, (year, month, day) in dates:
            if (month, day) != (latest.month, latest.day) or (year is not None and year != latest.year):
                add('value:arrival_date', *match.span(), f"Request date {match.group()!r} differs from arrival_latest local date {latest.date()}.")
    else:
        for span in [*clocks, *(match.span() for match, _ in dates)]:
            add('unmapped:deadline', *span, 'Request names a deadline, but hard_limits.arrival_latest is absent.')

    for match in _matches('value:max_spend', text):
        amounts[match.span()] = match.group()
    # Boundary-captured and currency-marked amounts share a single occurrence.
    currency_spans = []
    for (start, end), value in sorted(amounts.items()):
        amount = Decimal(re.search(NUMBER, value).group().replace(',', ''))
        currency_spans.append((start, end))
        codes = re.findall(r'\b' + CODE + r'\b', value, flags=re.IGNORECASE)
        actual_currency = codes[0].upper() if codes else None
        expected_currency = str(limits.get('currency', '')).upper().strip()
        currency_mismatch = actual_currency is not None and actual_currency != expected_currency
        if actual_currency is None:
            symbol = next((symbol for symbol in ('$', '€', '£') if symbol in value), None)
            currency_mismatch = (symbol == '$' and expected_currency not in DOLLAR_CODES
                                 or symbol == '€' and expected_currency != 'EUR'
                                 or symbol == '£' and expected_currency != 'GBP')
        if 'max_spend' not in limits:
            add('unmapped:spend', start, end, 'Request names an amount, but hard_limits.max_spend is absent.')
        if ('max_spend' in limits and amount != Decimal(str(limits['max_spend']))) or currency_mismatch:
            add('value:max_spend', start, end, f"Request amount/currency {value!r} differs from max_spend={limits.get('max_spend')} and currency={limits.get('currency')}.")
    for match in re.finditer(r'\b' + CODE + r'\b', text, flags=re.IGNORECASE):
        if not any(start <= match.start() and match.end() <= end for start, end in currency_spans):
            if match.group().upper() != str(limits.get('currency', '')).upper().strip():
                add('value:max_spend', *match.span(), f"Request currency {match.group()!r} differs from currency={limits.get('currency')}.")

    for fid in ('unmapped:refundable', 'unmapped:round_trip', 'unmapped:prohibition'):
        if fid == 'unmapped:refundable' and limits.get('refundable_required') is True:
            continue
        for match in _matches(fid, text):
            end = match.end()
            while end > match.start() and text[end - 1].isspace():
                end -= 1
            message = {'unmapped:refundable': 'Request requires refundability, but refundable_required is not true.',
                       'unmapped:round_trip': 'Request names a return leg; this profile has no clause establishing one.',
                       'unmapped:prohibition': 'Prohibition cannot be mapped automatically; fix the grant or record this finding explicitly.'}[fid]
            add(fid, match.start(), end, message)
    return sorted(findings, key=lambda f: (f['matched_request']['start'], f['finding_id']))


def _report(errors=None, source=None, text=None, findings=None) -> dict[str, Any]:
    errors, findings = errors or [], findings or []
    return dict(grant_valid=not errors, errors=errors, request_source=source, request_text=text,
                findings=findings, exit_code=2 if errors else int(any(f['status'] == 'unresolved' for f in findings)),
                scope_note=SCOPE_NOTE)


def _normalize_quote(text: str) -> str:
    return ' '.join(text.casefold().split())


def _prohibition_quote(text: str, start: int, end: int) -> str:
    newline = r'(?:\r\n|\r(?!\n)|\n)'
    boundaries = re.compile(r'[.!?;](?= |[\r\n]|\Z)|' + newline + r'[ \t]*' + newline)
    for boundary in boundaries.finditer(text, end):
        before = text[start:boundary.start()].rstrip()
        if boundary[0][0] in '.!?;' or not before.endswith(':'):
            return before
    return text[start:].rstrip()


def _quotes(gap: dict[str, Any]) -> list[str]:
    value = gap.get('covers_text', [])
    return [value] if isinstance(value, str) else value


def lint_grant(grant: dict[str, Any], *, now: datetime | str | None = None) -> dict[str, Any]:
    """Validate first; stop on invalid input. Resolve only current valid gaps."""
    errors = validate_grant(grant)
    if errors:
        return _report(errors=errors)
    try:
        moment = _parse_iso(now if isinstance(now, str) else now.isoformat()) if now is not None else datetime.now(timezone.utc)
    except (ValueError, AttributeError) as exc:
        return _report(errors=[f'Invalid --now: {exc}'])
    context = grant['request_context']
    field = 'verbatim_request' if 'verbatim_request' in context else 'summary'
    text = context[field]
    source = 'request_context.' + field
    findings = _scan(text, grant)
    if field == 'summary':
        findings.insert(0, dict(finding_id='request_text_is_summary', rule='request_source', status='notice',
                               matched_request=dict(text=text, start=0, end=len(text)),
                               grant_fields={source: text}, covering_gap=None,
                               message="Only a summary is available; it may already have lost the principal's words."))
    gaps = grant.get('known_gaps', [])
    fired_ids = {finding['finding_id'] for finding in findings}
    matched_texts: dict[str, set[str]] = defaultdict(set)
    for finding in findings:
        if finding.get('status') != 'notice':
            matched_texts[finding['finding_id']].add(_normalize_quote(finding['matched_request']['text']))
    prohibition_quotes = set()
    for finding in findings:
        if finding.get('status') == 'notice':
            continue
        finding_id = finding['finding_id']
        matching_id = [gap for gap in gaps if gap.get('covers_finding') == finding_id]
        prohibition = finding_id == 'unmapped:prohibition'
        multiple_texts = len(matched_texts[finding_id]) > 1
        match = finding['matched_request']
        if prohibition:
            finding['coverage_quote'] = _prohibition_quote(text, match['start'], match['end'])
            quote = _normalize_quote(finding['coverage_quote'])
            prohibition_quotes.add(quote)
        else:
            quote = _normalize_quote(match['text'])
        covering = [gap for gap in matching_id
                    if quote in map(_normalize_quote, _quotes(gap)) or
                    (not prohibition and not multiple_texts and 'covers_text' not in gap)]
        current = [gap for gap in covering if _parse_gap_review(gap['review_date'], grant['grant']) >= moment]
        selected = (current or covering or [None])[0]
        finding['status'] = 'recorded_known_gap' if current else 'unresolved'
        finding['covering_gap'] = dict(id=selected['id'], owner=selected['owner']) if selected else None
        finding['resolution_reason'] = ('Recorded in a current, validated known gap.' if current else
                                        'Covering gap review_date is expired; review it before relying on it.' if covering else
                                        'A prohibition gap needs covers_text matching the coverage quote.'
                                        if prohibition and any('covers_text' not in gap for gap in matching_id) else
                                        'No covers_text entry matches the coverage quote.' if prohibition and matching_id else
                                        'This finding ID matches different request text. In covers_text, quote each match the gap was reviewed for.'
                                        if multiple_texts and any('covers_text' not in gap for gap in matching_id) else
                                        'No covers_text entry quotes the matched request text.' if matching_id else
                                        'No current known gap has an exactly matching covers_finding.')
    expires_at = grant['grant']['expires_at']
    if _parse_iso(expires_at) < moment:
        findings.append(dict(finding_id='grant_expired', rule='review_date', status='notice',
                             matched_request=None, grant_fields={'grant.expires_at': expires_at},
                             message=f"Grant expired at {expires_at}. Review its authority before use."))
    normalized_request = _normalize_quote(text)
    for index, gap in enumerate(gaps):
        if _parse_gap_review(gap['review_date'], grant['grant']) < moment:
            review = gap['review_date']
            if isinstance(review, date):
                review = review.isoformat()
            findings.append(dict(finding_id='gap_review_expired', rule='review_date', status='notice',
                                 matched_request=None, grant_fields={f'known_gaps[{index}].review_date': review},
                                 covering_gap=dict(id=gap['id'], owner=gap['owner']),
                                 message=f"Known gap {gap['id']} was due for review on {review}."))
        prohibition = gap.get('covers_finding') == 'unmapped:prohibition'
        valid_quotes = prohibition_quotes if prohibition else normalized_request
        quotation_target = 'match any prohibition coverage quote' if prohibition else 'occur in the request'
        for quote in _quotes(gap):
            if _normalize_quote(quote) not in valid_quotes:
                findings.append(dict(finding_id='orphan_covers_text', rule='coverage', status='notice',
                                     matched_request=None, covering_gap=dict(id=gap['id'], owner=gap['owner']),
                                     grant_fields={f'known_gaps[{index}].covers_text': quote},
                                     message=f"Gap {gap['id']} covers_text={quote!r} does not {quotation_target}."))
        if 'covers_finding' in gap and gap['covers_finding'] not in fired_ids:
            findings.append(dict(finding_id='orphan_covers_finding', rule='coverage', status='notice',
                                 matched_request=None,
                                 grant_fields={f'known_gaps[{index}].covers_finding': gap['covers_finding']},
                                 covering_gap=dict(id=gap['id'], owner=gap['owner']),
                                 message=f"Gap {gap['id']} covers_finding={gap['covers_finding']!r} matches no finding."))
    confirmation_actions = {action.strip() for gate in grant.get('pre_commit_checks') or []
                            if gate['name'] == 'human_confirmation' for action in gate['applies_to']}
    for action in sorted({name.strip() for name in grant.get('consequential_actions') or []} - confirmation_actions):
        findings.append(dict(finding_id='no_human_confirmation', rule='human_confirmation', status='notice',
                             matched_request=None, grant_fields={'consequential_actions': [action]},
                             covering_gap=None, message=f"No human_confirmation rule applies to {action!r}."))
    return _report(source=source, text=text, findings=findings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--grant', required=True, type=Path)
    parser.add_argument('--now', help='Offset-bearing ISO evaluation timestamp (default: current UTC time)')
    parser.add_argument('--json', action='store_true', help='Emit a JSON report')
    args = parser.parse_args(argv)
    try:
        report = lint_grant(_load_structured(args.grant), now=args.now)
    except Exception as exc:  # Includes optional PyYAML parser errors; fail closed.
        report = _report(errors=[f'Cannot read grant: {exc}'])
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"RGR-0.1 grant/request lint: exit {report['exit_code']}")
        print(f"Request source: {report['request_source'] or '(not scanned)'}")
        for error in report['errors']:
            print('Invalid grant/input: ' + error)
        for finding in report['findings']:
            print(f"{finding['finding_id']} [{finding['status']}]: {finding['message']}")
            if finding['matched_request'] is not None:
                match = finding['matched_request']
                print(f"  Request [{match['start']}:{match['end']}]: {match['text']!r}")
            if 'coverage_quote' in finding:
                print('  Coverage quote: ' + json.dumps(finding['coverage_quote'], ensure_ascii=False))
            print('  Grant fields: ' + json.dumps(finding['grant_fields'], ensure_ascii=False))
            if finding.get('covering_gap'):
                print('  Covering gap: ' + json.dumps(finding['covering_gap'], ensure_ascii=False))
            if finding.get('resolution_reason'):
                print('  Resolution: ' + finding['resolution_reason'])
        print(report['scope_note'])
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
