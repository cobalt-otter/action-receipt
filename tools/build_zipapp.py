"""Build the offline CLI as a reproducible, standard-library .pyz archive."""

import argparse
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Only ship the runtime and bundled demos, even when a user has added local files.
PACKAGE_FILES = (
    "__init__.py", "__main__.py", "engine.py", "scenarios/__init__.py",
    "scenarios/ambiguous.json", "scenarios/cancel-after.json", "scenarios/cancel-before.json",
    "scenarios/double-write.json", "scenarios/duplicate.json", "scenarios/lost-retry.json",
)
ENTRY = b"from action_receipt.__main__ import main\nraise SystemExit(main())\n"


def build(out):
    members = {"__main__.py": ENTRY}
    for name in PACKAGE_FILES:
        members["action_receipt/" + name] = (ROOT / "action_receipt" / name).read_bytes()
    for name in ("LICENSE", "THIRD_PARTY.md"):
        members[name] = (ROOT / name).read_bytes()
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent, prefix=".action-receipt-", delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, content in sorted(members.items()):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, content)
        temp_path.replace(out)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    return hashlib.sha256(out.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "action-receipt.pyz")
    destination = parser.parse_args().out
    # Preserve exact filenames in redirected checksum lists on legacy code pages.
    sys.stdout.reconfigure(encoding=None if sys.stdout.isatty() else "utf-8", errors="backslashreplace")
    print(f"{build(destination)}  {destination.name}")
