"""Tests for safe manifest opening and exclusive --out receipt files."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from action_receipt.engine import load_manifest

ROOT = Path(__file__).resolve().parents[1]


class V11Tests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.manifest = ROOT / "action_receipt/scenarios/lost-retry.json"

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "action_receipt", *map(str, args)],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )

    def test_out_writes_exact_json_and_preserves_exit_and_stdout(self):
        for scenario, expected_code in (("lost-retry", 0), ("double-write", 1), ("ambiguous", 3)):
            out = self.root / f"{scenario}.json"
            plain = self.cli("demo", scenario)
            self.assertEqual(plain.returncode, expected_code, plain.stderr)
            combined = self.cli("demo", scenario, "--out", out)
            self.assertEqual(combined.returncode, expected_code, combined.stderr)
            self.assertEqual(combined.stdout, plain.stdout)

            only_json = self.cli("demo", scenario, "--json")
            saved = out.read_text(encoding="utf-8")
            self.assertEqual(json.loads(saved), json.loads(only_json.stdout))
            self.assertEqual(saved.strip(), only_json.stdout.strip())

            again = self.cli("demo", scenario, "--out", out)
            self.assertEqual(again.returncode, 2)
            self.assertEqual(again.stdout, "")
            self.assertEqual(out.read_text(encoding="utf-8"), saved)

    def test_out_failure_produces_no_stdout_receipt(self):
        target = self.root / "missing-parent" / "receipt.json"
        result = self.cli("demo", "lost-retry", "--json", "--out", target)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertFalse(target.exists())

    def test_symlink_manifest_rejected_with_value_error(self):
        link = self.root / "link.json"
        try:
            link.symlink_to(self.manifest)
        except OSError:
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(ValueError):
            load_manifest(link)

    def test_fifo_manifest_rejected_without_blocking(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO unsupported")
        fifo = self.root / "manifest.fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            load_manifest(fifo)


if __name__ == "__main__":
    unittest.main()
