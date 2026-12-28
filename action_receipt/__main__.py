"""Command-line interface for the offline ActionReceipt harness."""

import argparse
import json
import os
import sys
from pkgutil import get_data

from . import __version__
from .engine import load_manifest, parse_manifest_bytes, run_manifest

DEMOS = {
    "duplicate": "Two client attempts with the same logical key",
    "lost-retry": "The first write settles, its response is lost, and the client retries",
    "cancel-before": "Cancellation reaches the ledger before the write",
    "cancel-after": "Cancellation arrives after the write",
    "ambiguous": "The client loses its response and the ledger cannot be inspected",
    "double-write": "A deliberately faulty append policy records both attempts",
}
EXIT = {"PASS": 0, "FAIL": 1, "UNKNOWN": 3}


def _arguments():
    parser = argparse.ArgumentParser(
        prog="action-receipt",
        description="Replay one logical operation against a fresh local synthetic ledger.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"ActionReceipt {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the bundled scenarios")
    demo = commands.add_parser("demo", help="run a bundled synthetic scenario", allow_abbrev=False)
    demo.add_argument("scenario", choices=DEMOS)
    run = commands.add_parser("run", help="run a local v1 JSON manifest", allow_abbrev=False)
    run.add_argument("path", metavar="FILE")
    for command in (demo, run):
        command.add_argument("--json", action="store_true", help="write a machine-readable receipt")
        command.add_argument("--out", metavar="NEW_FILE.json",
                             help="also save the JSON receipt to a new file (never overwrites)")
        command.add_argument("--expect-verdict", choices=("PASS", "FAIL", "UNKNOWN"),
                             help="exit 0 only if the receipt verdict equals this value, else exit 1")
    return parser.parse_args()


def _show(receipt):
    print(f"Operation  {receipt['key']}")
    print("Tick     Attempt           Event     Observation")
    for item in receipt["timeline"]:
        print(f"{item['at']:>7}  {item['attempt']:<16}  {item['type']:<8}  {item['detail']}")
    count = receipt["recorded_effects"]
    print()
    print(f"{receipt['verdict']}  outcome={receipt['outcome']}  "
          f"recorded_effects={count if count is not None else 'unknown'}  "
          f"expected={receipt['expected']}")


def _save_json_new(path, receipt):
    """Exclusively write a receipt and remove it again if writing fails partway."""
    payload = (json.dumps(receipt, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise ValueError(f"--out file already exists: {path}") from None
    info = os.fstat(fd)
    complete = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
        complete = True
    finally:
        if not complete:
            try:
                current = os.stat(path, follow_symlinks=False)
                if os.path.samestat(info, current):
                    os.unlink(path)
            except OSError:
                pass


def main():
    args = _arguments()
    if args.command == "list":
        for name, description in DEMOS.items():
            print(f"{name:<15} {description}")
        return 0
    try:
        if args.command == "demo":
            # The package loader handles both native paths and ZIP member names.
            data = get_data("action_receipt.scenarios", args.scenario + ".json")
            if data is None:
                raise ValueError("the bundled scenario is unavailable")
            manifest = parse_manifest_bytes(data)
        else:
            manifest = load_manifest(args.path)
        receipt = run_manifest(manifest)
        if args.out:
            _save_json_new(args.out, receipt)
    except (OSError, ValueError) as exc:
        print(f"action-receipt: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(receipt, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    else:
        _show(receipt)
    if args.expect_verdict is not None:
        return 0 if receipt["verdict"] == args.expect_verdict else 1
    return EXIT[receipt["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
