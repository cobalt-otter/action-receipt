"""Verify ActionReceipt through its real, offline command-line entry point."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
KEY = "synthetic-stock-42"
MAX_BYTES = 64 * 1024


def event(at, event_type, attempt="a"):
    return {"at": at, "type": event_type, "attempt": attempt}


def manifest(*events, policy="keyed", evidence="complete", expected=1, key=KEY):
    return {
        "version": 1,
        "key": key,
        "policy": policy,
        "evidence": evidence,
        "expected": expected,
        "events": list(events),
    }


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="action receipt ")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "synthetic scenario.json"

    def run_cli(self, source=None, *, json_output=True, hash_seed=None):
        if source is not None:
            if isinstance(source, dict):
                source = json.dumps(source).encode("utf-8")
            self.path.write_bytes(source)
        command = [sys.executable, "-m", "action_receipt", "run", str(self.path)]
        if json_output:
            command.append("--json")
        environment = None
        if hash_seed is not None:
            environment = dict(os.environ, PYTHONHASHSEED=str(hash_seed))
        return subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            timeout=10,
        )

    def assert_receipt(self, source, exit_code, verdict, outcome, count):
        result = self.run_cli(source)
        self.assertEqual(result.returncode, exit_code, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, b"")
        receipt = json.loads(result.stdout)
        self.assertIsInstance(receipt, dict)
        self.assertIs(type(receipt["expected"]), int)
        self.assertEqual(
            {name: receipt[name] for name in ("key", "expected", "verdict", "outcome")},
            {
                "key": source["key"],
                "expected": source["expected"],
                "verdict": verdict,
                "outcome": outcome,
            },
        )
        if count is None:
            self.assertIsNone(receipt["recorded_effects"])
        else:
            self.assertIs(type(receipt["recorded_effects"]), int)
            self.assertEqual(receipt["recorded_effects"], count)
        self.assertIsInstance(receipt["timeline"], list)
        visible_events = source["events"]
        if source["evidence"] == "unavailable":
            self.assertNotIn("commit", [row["type"] for row in receipt["timeline"]])
            visible_events = [item for item in visible_events if item["type"] != "commit"]
        self.assertEqual(len(receipt["timeline"]), len(visible_events))
        for original, observed in zip(visible_events, receipt["timeline"]):
            self.assertEqual({field: observed[field] for field in original}, original)
            self.assertIs(type(observed["at"]), int)
            self.assertIsInstance(observed["detail"], str)
            self.assertTrue(observed["detail"].strip())
        return receipt

    def assert_invalid(self, result):
        self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
        self.assertTrue(result.stderr.strip())
        self.assertNotIn(b"Traceback", result.stderr + result.stdout)
        self.assertLessEqual(len(result.stderr.splitlines()), 5)

    def test_duplicate_client_attempts_effect_one_keyed_write(self):
        source = manifest(
            event(0, "request"),
            event(1, "request", "b"),
            event(2, "commit"),
            event(3, "commit", "b"),
            event(4, "ack"),
            event(5, "ack", "b"),
        )
        self.assert_receipt(source, 0, "PASS", "one", 1)

    def test_acknowledgment_loss_preserves_the_accepted_write_across_retry(self):
        source = manifest(
            event(10, "request"),
            event(11, "commit"),
            event(12, "lost"),
            event(13, "request", "retry"),
            event(14, "commit", "retry"),
            event(15, "ack", "retry"),
        )
        self.assert_receipt(source, 0, "PASS", "one", 1)

    def test_complete_evidence_settles_a_write_even_when_its_response_is_lost(self):
        source = manifest(event(0, "request"), event(1, "commit"), event(2, "lost"))
        self.assert_receipt(source, 0, "PASS", "one", 1)

    def test_equal_time_events_respect_cancel_and_commit_order(self):
        cases = [
            ("cancel first", [event(1, "cancel"), event(1, "commit")], 0, "zero"),
            ("commit first", [event(1, "commit"), event(1, "cancel")], 1, "one"),
        ]
        for title, events, count, outcome in cases:
            with self.subTest(title=title):
                source = manifest(event(0, "request"), *events, expected=count)
                self.assert_receipt(source, 0, "PASS", outcome, count)

    def test_unavailable_evidence_is_unknown_for_both_zero_and_one(self):
        for events, expected in [
            ([event(0, "request"), event(1, "cancel")], 0),
            ([event(0, "request"), event(1, "commit"), event(2, "lost")], 1),
        ]:
            with self.subTest(expected=expected):
                source = manifest(*events, expected=expected, evidence="unavailable")
                self.assert_receipt(source, 3, "UNKNOWN", "unknown", None)

    def test_unsettled_attempt_cannot_pass_as_zero(self):
        source = manifest(event(0, "request"), expected=0)
        self.assert_invalid(self.run_cli(source))

    def test_unsettled_append_retry_cannot_pass_as_one(self):
        source = manifest(
            event(0, "request"),
            event(1, "commit"),
            event(2, "lost"),
            event(3, "request", "retry"),
            policy="append",
        )
        self.assert_invalid(self.run_cli(source))

    def test_append_writes_can_expose_a_duplicate(self):
        source = manifest(
            event(0, "request"),
            event(1, "commit"),
            event(2, "lost"),
            event(3, "request", "retry"),
            event(4, "commit", "retry"),
            event(5, "ack", "retry"),
            policy="append",
        )
        self.assert_receipt(source, 1, "FAIL", "multiple", 2)

    def test_complete_evidence_fails_if_the_expected_effect_is_absent(self):
        source = manifest(event(0, "request"), event(1, "cancel"))
        self.assert_receipt(source, 1, "FAIL", "zero", 0)

    def test_complete_evidence_fails_if_the_unexpected_effect_is_present(self):
        source = manifest(event(0, "request"), event(1, "commit"), expected=0)
        self.assert_receipt(source, 1, "FAIL", "one", 1)

    def test_human_output_contains_the_verdict_and_event_timeline(self):
        source = manifest(
            event(45, "request", "synthetic-attempt"),
            event(46, "commit", "synthetic-attempt"),
            expected=0,
        )
        result = self.run_cli(source, json_output=False)
        self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, b"")
        self.assertRegex(result.stdout, rb"\bFAIL\b")
        self.assertRegex(result.stdout, rb"\b1\b")
        lines = result.stdout.splitlines()
        timeline = [line for line in lines if b"synthetic-attempt" in line]
        self.assertTrue(any(b"request" in line.lower() for line in timeline), lines)
        self.assertTrue(any(b"commit" in line.lower() for line in timeline), lines)

    def test_json_is_byte_identical_across_processes_with_different_hash_seeds(self):
        source = manifest(
            event(0, "request", "z"),
            event(0, "request", "a"),
            event(1, "commit", "z"),
            event(1, "commit", "a"),
        )
        first = self.run_cli(source, hash_seed=11)
        second = self.run_cli(source, hash_seed=99)
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        self.assertTrue(first.stdout)
        self.assertEqual(first.stderr, b"")
        self.assertEqual(second.stderr, b"")
        self.assertEqual(first.stdout, second.stdout)

    def test_single_utf8_bom_is_accepted_and_counts_toward_file_limit(self):
        source = manifest(event(0, "request"), event(1, "commit"))
        raw = json.dumps(source).encode("utf-8-sig")
        result = self.run_cli(raw.ljust(MAX_BYTES, b" "))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.run_cli(source).stdout)
        self.assert_invalid(self.run_cli(raw.ljust(MAX_BYTES + 1, b" ")))
        self.assert_invalid(self.run_cli(b"\xef\xbb\xbf" + raw))

    def test_file_limit_accepts_exactly_64_kib_and_rejects_one_more_byte(self):
        raw = json.dumps(manifest(event(0, "request"), event(1, "commit"))).encode("utf-8")
        maximum = raw.ljust(MAX_BYTES, b" ")
        result = self.run_cli(maximum)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(json.loads(result.stdout)["recorded_effects"], 1)
        self.assert_invalid(self.run_cli(maximum + b" "))

    def test_manifest_accepts_256_events_and_boundary_timestamps_and_ids(self):
        events = []
        for index in range(128):
            attempt = str(index).zfill(64)
            at = 0 if index < 64 else 1_000_000
            events.extend((event(at, "request", attempt), event(at, "cancel", attempt)))
        source = manifest(*events, expected=0, key="x" * 64)
        self.assert_receipt(source, 0, "PASS", "zero", 0)
        self.assert_invalid(self.run_cli(manifest(
            *events[:-2],
            event(1_000_000, "request", "extra"),
            event(1_000_000, "commit", "extra"),
            event(1_000_000, "ack", "extra"),
        )))

    def test_validation_rejects_malformed_and_duplicate_json(self):
        raw = json.dumps(manifest(event(0, "request"), event(1, "commit"))).encode("utf-8")
        for title, invalid in [
            ("missing file", None),
            ("invalid UTF-8", b"\xff"),
            ("incomplete JSON", b'{"version":'),
            ("wrong root type", b"[]"),
            ("excessive JSON nesting", b"[" * 2000 + b"]" * 2000),
            ("duplicate manifest key", raw.replace(b'"version": 1', b'"version": 1, "version": 1')),
            ("duplicate event key", raw.replace(b'"at": 0', b'"at": 0, "at": 0')),
        ]:
            with self.subTest(title=title):
                self.assert_invalid(self.run_cli(invalid))

    def test_validation_rejects_invalid_manifest_fields(self):
        source = manifest(event(0, "request"), event(1, "commit"))
        missing_key = dict(source)
        del missing_key["key"]
        cases = [
            ("missing key", missing_key),
            ("extra field", dict(source, extra="synthetic")),
            ("boolean version", dict(source, version=True)),
            ("float version", dict(source, version=1.0)),
            ("unknown version", dict(source, version=2)),
            ("unexpected policy", dict(source, policy="silent")),
            ("unexpected evidence", dict(source, evidence="possible")),
            ("boolean expected", dict(source, expected=True)),
            ("float expected", dict(source, expected=1.0)),
            ("out-of-range expected", dict(source, expected=2)),
            ("empty key", dict(source, key="")),
            ("oversized key", dict(source, key="x" * 65)),
            ("non-ASCII key", dict(source, key="synth\u00e9tique")),
            ("missing events", {name: value for name, value in source.items() if name != "events"}),
            ("non-list events", dict(source, events={})),
            ("empty events", dict(source, events=[])),
        ]
        for title, invalid in cases:
            with self.subTest(title=title):
                self.assert_invalid(self.run_cli(invalid))

    def test_validation_rejects_unknown_event_after_a_valid_commit(self):
        source = manifest(event(0, "request"), event(1, "commit"), event(2, "magic"))
        self.assert_invalid(self.run_cli(source))

    def test_validation_rejects_invalid_event_fields(self):
        for title, request, commit in [
            ("non-object", "request", event(1, "commit")),
            ("extra property", dict(event(0, "request"), note="synthetic"), event(1, "commit")),
            ("boolean timestamp", event(False, "request"), event(1, "commit")),
            ("float timestamp", event(0.0, "request"), event(1, "commit")),
            ("negative timestamp", event(-1, "request"), event(1, "commit")),
            ("timestamp above limit", event(0, "request"), event(1_000_001, "commit")),
            ("decreasing timestamp", event(2, "request"), event(1, "commit")),
            ("empty attempt", event(0, "request", ""), event(1, "commit", "")),
            ("oversized attempt", event(0, "request", "x" * 65), event(1, "commit", "x" * 65)),
            ("non-ASCII attempt", event(0, "request", "\u2603"), event(1, "commit", "\u2603")),
        ]:
            with self.subTest(title=title):
                self.assert_invalid(self.run_cli(manifest(request, commit)))


if __name__ == "__main__":
    unittest.main()
