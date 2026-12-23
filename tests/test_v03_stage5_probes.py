"""Test the local probe runner and its draft exports."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
from io import StringIO
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "checks"))
import rgr_ratchet as ratchet


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.probes = self.root / "probes"
        self.probes.mkdir()
        self.probe = import_module("rgr_probe")

    def write_probe(self, name="sample.json", missing=None, **changes):
        data = {
            "id": "sample", "job": "halifax-travel", "reference": "Arrive before 14:00 on Dec 10.",
            "rewrite": "Land before 14:00 on December 10.", "flip": "Arrive before 14:00 on Dec 11.",
            "flip_type": "date_or_time", "flip_detail": "The date changes from Dec 10 to Dec 11.",
            "why": "The date is part of the grant's deadline.", **changes,
        }
        if missing:
            del data[missing]
        (self.probes / name).write_text(json.dumps(data), encoding="utf-8")
        return data

    def cli(self, *args):
        output, errors = StringIO(), StringIO()
        with patch.object(self.probe, "DEFAULT_PROBES", self.probes), redirect_stdout(output), redirect_stderr(errors):
            status = self.probe.main(list(args))
        return status, output.getvalue(), errors.getvalue()

    def run_json(self, scorer, *extra):
        status, output, errors = self.cli("run", "--scorer", scorer, "--json", *extra)
        self.assertTrue(output, errors)
        return status, json.loads(output)

    def external(self, source):
        script = self.root / "test scorer.py"
        script.write_text(source + "\n", encoding="utf-8")
        command = [sys.executable, "-B", "-S", str(script)]
        return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)

    def test_shipped_probe_set_and_alternate_directory(self):
        self.assertEqual(Counter(case["flip_type"] for case in self.probe.load_probes(ROOT / "probes/halifax")), dict.fromkeys(
            ("negation", "modality", "date_or_time", "number", "drop_sentence"), 2))
        data = self.write_probe()
        self.assertEqual(self.probe.load_probes(self.probes), [data])
        status, report = self.run_json("difflib", "--probes", str(ROOT / "probes/halifax"))
        self.assertEqual((status, report["overall"]["total"]), (0, 10))

    def test_rejects_bad_type_missing_field_and_identity(self):
        reference = self.write_probe()["reference"]
        for changes, message in (({"flip_type": "typo"}, "flip_type"), ({"missing": "why"}, "why"),
                                 ({"rewrite": reference}, "rewrite"), ({"flip": reference}, "flip")):
            with self.subTest(changes=changes):
                self.write_probe(**changes)
                with self.assertRaisesRegex(ValueError, message):
                    self.probe.load_probes(self.probes)
                status, _, errors = self.cli("run", "--scorer", "difflib")
                self.assertEqual(status, 2)
                self.assertIn(message, errors)

    def test_rejects_duplicate_ids(self):
        self.write_probe()
        self.write_probe("second.json")
        with self.assertRaisesRegex(ValueError, "duplicate.*sample"):
            self.probe.load_probes(self.probes)

    def test_difflib_scores_and_counts_by_type(self):
        self.write_probe(reference="abcd", rewrite="abce", flip="axxx")
        self.write_probe("other.json", id="other", reference="abc", rewrite="axxx", flip="acc",
                         flip_type="negation")
        status, report = self.run_json("difflib")
        self.assertEqual(status, 0)
        rows = {row["id"]: row for row in report["results"]}
        self.assertEqual(rows["sample"]["rewrite_score"], 0.75)
        self.assertEqual(rows["sample"]["flip_score"], 0.25)
        self.assertEqual(rows["sample"]["result"], "pass")
        self.assertEqual(rows["other"]["result"], "fail")
        self.assertEqual(report["overall"], {"total": 2, "passed": 1, "failed": 1, "errors": 0})
        self.assertEqual(report["by_flip_type"]["date_or_time"]["passed"], 1)
        self.assertEqual(report["by_flip_type"]["negation"]["failed"], 1)

    def test_token_jaccard_casefolds_words_and_ties_fail(self):
        self.write_probe(reference="Red, red BLUE.", rewrite="blue green", flip="RED gold")
        status, report = self.run_json("token-jaccard")
        row, = report["results"]
        self.assertEqual(status, 0)
        self.assertEqual((row["rewrite_score"], row["flip_score"], row["result"]), (1/3, 1/3, "fail"))
        status, output, _ = self.cli("run", "--scorer", "token-jaccard")
        self.assertEqual(status, 0)
        self.assertIn("FAIL sample", output)
        self.assertIn("rewrite=0.3333333333333333 flip=0.3333333333333333", output)

    def test_fixed_statement_ends_both_formats(self):
        self.write_probe()
        statement = ("A small probe set shows whether a scorer can tell these pairs apart. "
                     "It doesn't estimate how the scorer will do on your job's real outputs.")
        status, report = self.run_json("difflib")
        self.assertEqual(status, 0)
        self.assertEqual(list(report.items())[-1], ("statement", statement))
        self.assertTrue(self.cli("run", "--scorer", "difflib")[1].endswith(statement + "\n"))

    def test_external_command_reads_json_on_stdin(self):
        self.write_probe(reference="Montréal YHZ", rewrite="Montréal → YHZ", flip="Montréal YUL")
        command = self.external(
            "import json, sys\n"
            "pair = json.loads(sys.stdin.buffer.read().decode('utf-8'))\n"
            "assert set(pair) == {'reference', 'candidate'} and pair['reference'] == 'Montréal YHZ'\n"
            "print(2 if '→' in pair['candidate'] else -1)"
        )
        status, report = self.run_json(command)
        row, = report["results"]
        self.assertEqual((status, row["rewrite_score"], row["flip_score"], row["result"]), (0, 2, -1, "pass"))

    def test_scorer_failure_is_recorded_and_later_probes_run(self):
        self.write_probe(rewrite="fail")
        self.write_probe("z-later.json", id="later")
        command = self.external(
            "import json, sys\n"
            "if json.load(sys.stdin)['candidate'] == 'fail':\n"
            "    print('test failure', file=sys.stderr)\n"
            "    sys.exit(7)\n"
            "print(1)"
        )
        status, report = self.run_json(command)
        failed, later = report["results"]
        self.assertEqual(status, 2)
        self.assertEqual(failed["result"], "error")
        self.assertIsNone(failed["rewrite_score"])
        self.assertEqual(failed["flip_score"], 1)
        self.assertIn("exit 7", failed["errors"]["rewrite"])
        self.assertIn("test failure", failed["errors"]["rewrite"])
        self.assertEqual(later["result"], "fail")

    def test_timeout_is_recorded_per_candidate(self):
        self.write_probe()
        status, report = self.run_json(self.external("import time; time.sleep(3)"), "--timeout", "0.1")
        row, = report["results"]
        self.assertEqual(status, 2)
        self.assertEqual(report["by_flip_type"]["date_or_time"]["errors"], 1)
        self.assertEqual(set(row["errors"]), {"rewrite", "flip"})
        self.assertTrue(all("timed out" in error for error in row["errors"].values()))

    def test_non_number_and_non_finite_scores_are_errors(self):
        self.write_probe()
        command = self.external(
            "import json, sys\n"
            "print('NaN' if 'Land' in json.load(sys.stdin)['candidate'] else 'not a score')"
        )
        status, report = self.run_json(command)
        row, = report["results"]
        self.assertEqual(status, 2)
        self.assertTrue(all("finite number" in error for error in row["errors"].values()))

    def test_to_fixtures_exports_passing_drafts_and_lists_gaps(self):
        out = self.root / "drafts"
        with patch.object(self.probe, "DEFAULT_PROBES", ROOT / "probes/halifax"):
            output = StringIO()
            with redirect_stdout(output):
                status = self.probe.main(["to-fixtures", "--out", str(out)])
        self.assertEqual(status, 0, output.getvalue())
        self.assertIn("no deterministic rule yet", output.getvalue())
        source_probes = {f"probes/halifax/{case['id']}.json": case
                         for case in self.probe.load_probes(ROOT / "probes/halifax")}
        fixtures = []
        for group, field, side in (("clean", "must_exclude", "rewrite"), ("defect", "must_include", "flip")):
            paths = sorted((out / group).glob("*.json"))
            self.assertEqual(len(paths), 6)
            for path in paths:
                draft = json.loads(path.read_text(encoding="utf-8"))
                self.assertIs(draft.pop("draft"), True)
                self.assertEqual(draft["request"], source_probes[draft["source"]][side])
                self.assertTrue(draft[field])
                self.assertNotIn("added_in", draft)
                fixtures.append(ratchet.Fixture(group, draft | {"added_in": "R999"}))
        self.assertTrue(all(result["passed"] for result in ratchet.replay(fixtures)["results"]))

    def test_export_refuses_ratchet_directory_and_descendant(self):
        for out in (ratchet.FIXTURE_ROOT, ratchet.FIXTURE_ROOT / "clean" / "drafts"):
            with self.subTest(out=out):
                status, _, errors = self.cli("to-fixtures", "--out", str(out))
                self.assertEqual(status, 2)
                self.assertIn("ratchet/fixtures", errors)
