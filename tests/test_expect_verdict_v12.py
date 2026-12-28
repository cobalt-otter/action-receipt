"""Round 2 tests for --expect-verdict gating on demo and run."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "action_receipt", *map(str, args)],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30,
    )


class ExpectVerdictTests(unittest.TestCase):
    def test_match_mismatch_and_default_exit_codes(self):
        demos = json.loads(run_cli("list", "--json").stdout) if False else None
        scenarios = ["duplicate", "lost-retry", "cancel-before", "cancel-after", "ambiguous", "double-write"]
        seen_verdicts = set()
        for scenario in scenarios:
            base = run_cli("demo", scenario, "--json")
            self.assertNotEqual(base.returncode, 2, base.stderr)
            verdict = json.loads(base.stdout)["verdict"]
            seen_verdicts.add(verdict)
            default_exit = {"PASS": 0, "FAIL": 1, "UNKNOWN": 3}[verdict]
            self.assertEqual(base.returncode, default_exit)
            self.assertEqual(run_cli("demo", scenario).returncode, default_exit)

            matched = run_cli("demo", scenario, "--expect-verdict", verdict)
            self.assertEqual(matched.returncode, 0, (scenario, matched.stdout, matched.stderr))
            self.assertIn(verdict, matched.stdout)
            for other in ("PASS", "FAIL", "UNKNOWN"):
                if other != verdict:
                    missed = run_cli("demo", scenario, "--json", "--expect-verdict", other)
                    self.assertEqual(missed.returncode, 1)
                    self.assertEqual(json.loads(missed.stdout)["verdict"], verdict)
        self.assertTrue(seen_verdicts)

    def test_with_out_file_and_unknown_choice_rejected(self):
        scenario = "lost-retry"
        verdict = json.loads(run_cli("demo", scenario, "--json").stdout)["verdict"]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "receipt.json"
            ok = run_cli("demo", scenario, "--out", target, "--expect-verdict", verdict)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["verdict"], verdict)
            clash = run_cli("demo", scenario, "--out", target, "--expect-verdict", verdict)
            self.assertEqual(clash.returncode, 2)
        bad = run_cli("demo", scenario, "--expect-verdict", "pass")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("invalid choice", bad.stderr)
        self.assertNotIn("INVALID", bad.stdout)

    def test_invalid_manifest_still_exit_2_with_expect_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_file = Path(tmp) / "bad.json"
            bad_file.write_text('{"schema_version": 999}', encoding="utf-8")
            res = run_cli("run", bad_file, "--expect-verdict", "PASS")
            self.assertEqual(res.returncode, 2)
            self.assertEqual(res.stdout, "")
