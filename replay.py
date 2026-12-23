"""Replay the three synthetic Halifax decisions in isolated receipt histories."""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--now', default='2026-12-05T12:00:00Z', help='Offset-bearing sample evaluation time')
args = parser.parse_args()
source = json.loads((ROOT/'examples/action_allowed.json').read_text(encoding='utf-8'))
print('Arrival    RGR 0.1    Strictly before 14:00?  Conditional on gap IDs')
with tempfile.TemporaryDirectory() as temp:
    for index, clock in enumerate(['13:59:59', '14:00:00', '14:00:01']):
        proposed = dict(source, arrival_time='2026-12-10T'+clock+'-04:00')
        path = pathlib.Path(temp)/'proposal.json'
        path.write_text(json.dumps(proposed), encoding='utf-8')
        cmd = [sys.executable, str(ROOT/'checks/rgr_check.py'), '--grant',
               str(ROOT/'grant.yaml'), '--action', str(path), '--human-confirmed',
               '--now', args.now, '--receipts', str(path.with_name(str(index)+'.jsonl'))]
        run = subprocess.run(cmd, capture_output=True, text=True)
        decision = json.loads(run.stdout)
        verdict = decision['outcome']
        if verdict not in ('allowed','blocked') or run.returncode != int(verdict=='blocked'):
            raise SystemExit(run.stdout + run.stderr)
        if verdict == 'blocked' and decision['check_results'][-1]['check'] != 'arrival_before_deadline':
            raise SystemExit('Unexpected reason for block: '+run.stdout)
        if (verdict == 'allowed') != (clock < '14:00:00'):
            raise SystemExit('Verdict disagrees with strict arrival boundary: '+run.stdout)
        gap_ids = ', '.join(gap['id'] for gap in decision['conditional_on_gaps']) or '(none declared)'
        print(clock, ' ', verdict.ljust(9), ('yes' if clock < '14:00:00' else 'no').ljust(23), gap_ids)
