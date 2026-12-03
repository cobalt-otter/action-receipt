"""Verify sequencing, authoritative counts, adapter failures and bounded local input."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from action_receipt.engine import EvidenceUnavailable, load_manifest, parse_manifest_bytes, run_manifest


def event(kind, attempt="a", at=0):
    return {"at": at, "type": kind, "attempt": attempt}


def manifest(*events, policy="keyed", evidence="complete", expected=1):
    return {
        "version": 1,
        "key": "SAMPLE-01",
        "policy": policy,
        "evidence": evidence,
        "expected": expected,
        "events": list(events),
    }


def outcome(report):
    return report["verdict"], report["outcome"], report["recorded_effects"]


class ReceiptEngineTests(unittest.TestCase):
    def test_keyed_retry_after_one_response_is_lost(self):
        scenario = manifest(
            event("request"),
            event("commit"),
            event("lost"),
            event("request", "b", 1),
            event("commit", "b", 1),
            event("ack", "b", 1),
        )
        first = run_manifest(scenario)
        self.assertEqual(outcome(first), ("PASS", "one", 1))
        self.assertEqual(first, run_manifest(scenario))
        self.assertEqual(
            [(row["at"], row["type"], row["attempt"]) for row in first["timeline"]],
            [(0, "request", "a"), (0, "commit", "a"), (0, "lost", "a"),
             (1, "request", "b"), (1, "commit", "b"), (1, "ack", "b")],
        )

    def test_duplicate_append_effects_fail_even_with_one_ack(self):
        report = run_manifest(
            manifest(
                event("request"), event("lost"), event("commit"),
                event("request", "b"), event("commit", "b"), event("ack", "b"),
                policy="append",
            )
        )
        self.assertEqual(outcome(report), ("FAIL", "multiple", 2))

    def test_cancel_before_commit_suppresses_the_write_even_if_acked(self):
        report = run_manifest(
            manifest(event("request"), event("ack"), event("cancel"), event("commit"),
                     expected=0)
        )
        self.assertEqual(outcome(report), ("PASS", "zero", 0))
        self.assertIn("suppressed", report["timeline"][-1]["detail"].lower())

    def test_cancel_after_commit_preserves_the_write_even_without_response(self):
        report = run_manifest(
            manifest(event("request"), event("commit"), event("cancel"), expected=0)
        )
        self.assertEqual(outcome(report), ("FAIL", "one", 1))

    def test_unavailable_evidence_never_reports_or_leaks_ledger_result(self):
        for expected in (0, 1):
            with self.subTest(expected=expected):
                no_write = manifest(
                    event("request"), event("ack"), event("cancel"),
                    evidence="unavailable", expected=expected,
                )
                hidden_write = manifest(
                    event("request"), event("ack"), event("commit"), event("cancel"),
                    evidence="unavailable", expected=expected,
                )
                report = run_manifest(hidden_write)
                self.assertEqual(outcome(report), ("UNKNOWN", "unknown", None))
                self.assertEqual(report, run_manifest(no_write))
                self.assertEqual(
                    [row["type"] for row in report["timeline"]],
                    ["request", "ack", "cancel"],
                )

    def test_loss_and_ack_are_each_insufficient_for_a_settled_zero(self):
        for response in ("lost", "ack"):
            with self.subTest(response=response):
                events = (event("request"), event(response))
                with self.assertRaisesRegex(ValueError, "unsettled"):
                    run_manifest(manifest(*events, expected=0))
                report = run_manifest(manifest(*events, evidence="unavailable"))
                self.assertEqual(outcome(report), ("UNKNOWN", "unknown", None))

    def test_impossible_transitions_rejected_before_constructing_custom_ledger(self):
        cases = [
            ("without a request", [event("commit")]),
            ("already requested", [event("request"), event("request")]),
            ("already seen a commit", [event("request"), event("commit"), event("commit")]),
            ("already canceled", [event("request"), event("cancel"), event("cancel")]),
            ("already observed", [event("request"), event("lost"), event("ack")]),
        ]
        for message, events in cases:
            with self.subTest(message=message):
                def should_not_run(_):
                    self.fail("invalid input created a ledger")

                with self.assertRaisesRegex(ValueError, message):
                    run_manifest(manifest(*events), ledger_factory=should_not_run)

    def test_custom_local_adapter_supplies_count_and_receives_only_live_writes(self):
        effects = []

        class Ledger:
            def commit(self, key, attempt):
                effects.append(("commit", key, attempt))

            def count(self, key):
                effects.append(("read", key))
                return 300

        def ledger_for(policy):
            effects.append(("open", policy))
            return Ledger()

        scenario = manifest(
            event("request"), event("cancel"), event("commit"),
            event("request", "b"), event("commit", "b"),
        )
        report = run_manifest(scenario, ledger_factory=ledger_for)
        self.assertEqual(outcome(report), ("FAIL", "multiple", 300))
        self.assertEqual(effects, [("open", "keyed"), ("commit", "SAMPLE-01", "b"),
                                   ("read", "SAMPLE-01")])

        effects.clear()
        scenario["evidence"] = "unavailable"
        report = run_manifest(scenario, ledger_factory=ledger_for)
        self.assertEqual(outcome(report), ("UNKNOWN", "unknown", None))
        self.assertEqual(effects, [("open", "keyed"), ("commit", "SAMPLE-01", "b")])

    def test_explicit_count_failure_redacts_the_trace(self):
        class Ledger:
            def commit(self, key, attempt):
                pass

            def count(self, key):
                raise EvidenceUnavailable("private adapter diagnostics")

        scenario = manifest(event("request"), event("commit"), event("cancel"))
        report = run_manifest(scenario, ledger_factory=lambda _: Ledger())
        self.assertEqual(outcome(report), ("UNKNOWN", "unknown", None))
        self.assertEqual(
            report,
            run_manifest({**scenario, "evidence": "unavailable"}),
        )

    def test_commit_failures_and_other_count_failures_propagate(self):
        scenario = manifest(event("request"), event("commit"))

        class CommitFails:
            def commit(self, key, attempt):
                raise EvidenceUnavailable("write failure")

            def count(self, key):
                raise AssertionError("count ran after a failed write")

        with self.assertRaisesRegex(EvidenceUnavailable, "write failure"):
            run_manifest(scenario, ledger_factory=lambda _: CommitFails())

        class CountFails:
            def commit(self, key, attempt):
                pass

            def count(self, key):
                raise RuntimeError("unexpected adapter failure")

        with self.assertRaisesRegex(RuntimeError, "unexpected adapter failure"):
            run_manifest(scenario, ledger_factory=lambda _: CountFails())

    def test_invalid_adapter_counts_fail_closed(self):
        class Ledger:
            def commit(self, key, attempt):
                pass

            def count(self, key):
                return count

        scenario = manifest(event("request"), event("commit"))
        for count in (-1, True, "1", 1.0, 2**63):
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "ledger count"):
                    run_manifest(scenario, ledger_factory=lambda _: Ledger())

    def test_limits_and_invalid_data(self):
        valid = manifest(event("request", "a" * 64, 1_000_000),
                         event("cancel", "a" * 64, 1_000_000), expected=0)
        valid["key"] = "Z" * 64
        self.assertEqual(outcome(run_manifest(valid)), ("PASS", "zero", 0))
        full = manifest(*[event(kind, f"a{i}") for i in range(128)
                          for kind in ("request", "cancel")], expected=0)
        self.assertEqual(outcome(run_manifest(full)), ("PASS", "zero", 0))
        bad_data = [
            {"version": True}, {"expected": True}, {"policy": ["keyed"]},
            {"evidence": "maybe"}, {"key": "https://host.invalid"}, {"key": "测试"},
            {"key": "A" * 65}, {"events": []},
            {"events": full["events"] + [event("request", "extra")]},
            {"events": [event("request", at=True)]},
            {"events": [event("request", at=1_000_001)]},
            {"events": [event("request", at=2), event("cancel", at=1)]},
            {"events": [event("send", at=0)]},
            {"events": [dict(event("request"), script="not allowed")]},
            {"url": "https://host.invalid"},
        ]
        for change in bad_data:
            with self.subTest(fields=list(change)):
                invalid = {**manifest(event("request"), event("cancel")), **change}
                with self.assertRaises(ValueError):
                    run_manifest(invalid)

    def test_bounded_utf8_loader_rejects_ambiguous_json(self):
        scenario = manifest(event("request"), event("cancel"), expected=0)
        payload = json.dumps(scenario).encode("utf-8")
        at_limit = payload + b" " * (65536 - len(payload))
        self.assertEqual(parse_manifest_bytes(at_limit), scenario)
        bad_payloads = [
            at_limit + b" ",
            b"\xff",
            b'{"version": 1, "version": 1}',
            payload.replace(b'"attempt": "a"', b'"attempt": "a", "attempt": "a"', 1),
            b'{"expected": NaN}',
            b"[" * 2048 + b"0" + b"]" * 2048,
            b'{"version": ' + (b"9" * 4096) + b"}",
            payload + b"}",
        ]
        for invalid in bad_payloads:
            with self.subTest(size=len(invalid)):
                with self.assertRaises(ValueError):
                    parse_manifest_bytes(invalid)

    def test_local_file_entrypoint_rejects_nonlocal_or_nonregular_paths(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "synthetic.json"
            scenario = manifest(event("request"), event("commit"))
            path.write_bytes(json.dumps(scenario).encode("utf-8"))
            absolute = path.absolute()
            if os.name == "nt":
                self.assertTrue(absolute.drive.endswith(":"))
            self.assertEqual(load_manifest(absolute), scenario)
            self.assertEqual(load_manifest(absolute.relative_to(Path.cwd())), scenario)
            with self.assertRaisesRegex(ValueError, "regular file"):
                load_manifest(path.parent)
            with self.assertRaisesRegex(ValueError, "local"):
                load_manifest("https://host.invalid/manifest.json")
            if hasattr(os, "mkfifo"):
                fifo = path.parent / "local-fifo"
                os.mkfifo(fifo)
                with self.assertRaisesRegex(ValueError, "regular file"):
                    load_manifest(fifo)


if __name__ == "__main__":
    unittest.main()
