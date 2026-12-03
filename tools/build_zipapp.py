"""Build the offline CLI as a reproducible, standard-library .pyz archive."""

import argparse
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "action_receipt"
ENTRY = b"from action_receipt.__main__ import main\nraise SystemExit(main())\n"


def build(out):
    members = {"__main__.py": ENTRY}
    for path in sorted(PACKAGE.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".py", ".json"}:
            members[path.relative_to(ROOT).as_posix()] = path.read_bytes()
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
    print(f"{build(destination)}  {destination.name}")
