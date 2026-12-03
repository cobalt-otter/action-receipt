"""Replay a bundled scenario against the separate, local Node ledger example."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from action_receipt.__main__ import DEMOS, EXIT, _show
from action_receipt.engine import load_manifest, run_manifest


class NodeLedger:
    """A serial test ledger in a directory that belongs to this run."""

    def __init__(self, node, directory, policy):
        self.node = node
        self.path = Path(directory) / "sample-ledger.json"
        self.policy = policy

    def _invoke(self, operation, key, attempt):
        message = json.dumps({"operation": operation, "policy": self.policy,
                              "key": key, "attempt": attempt})
        result = subprocess.run(
            [self.node, str(Path(__file__).with_name("node_ledger.cjs")), str(self.path)],
            input=message, text=True, capture_output=True, timeout=5, check=False,
        )
        if result.returncode:
            raise ValueError("the local Node ledger could not process a synthetic operation")
        return json.loads(result.stdout)

    def commit(self, key, attempt):
        self._invoke("commit", key, attempt)

    def count(self, key):
        return self._invoke("count", key, None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=DEMOS)
    args = parser.parse_args()
    node = shutil.which("node")
    if node is None:
        parser.error("this example requires Node.js on PATH")
    manifest = load_manifest(ROOT / "action_receipt" / "scenarios" / (args.scenario + ".json"))
    try:
        with TemporaryDirectory(prefix="action-receipt-") as directory:
            receipt = run_manifest(manifest, ledger_factory=lambda policy: NodeLedger(node, directory, policy))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"node-adapter: {exc}\n")
    _show(receipt)
    return EXIT[receipt["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
