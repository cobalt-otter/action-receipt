"""Smoke test the actual artifact and the offline guide's worked example."""

import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class CodeBlocks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        if tag == "code":
            self.active = True
            self.blocks.append("")

    def handle_endtag(self, tag):
        if tag == "code":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.blocks[-1] += data


def invoke(*args, cwd):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    return subprocess.run([sys.executable, *map(str, args)], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=10)


class DistributionTests(unittest.TestCase):
    def test_build_with_unicode_filename_and_legacy_redirect(self):
        with TemporaryDirectory() as folder:
            app = Path(folder) / "离线 工具.pyz"
            result = subprocess.run(
                [sys.executable, str(ROOT / "tools/build_zipapp.py"), "--out", str(app)],
                cwd=folder, capture_output=True, timeout=15,
                env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            digest = hashlib.sha256(app.read_bytes()).hexdigest()
            self.assertEqual(result.stdout.decode("utf-8").splitlines(), [digest + "  " + app.name])

    def test_reproducible_archive_runs_all_demos_outside_checkout(self):
        expected = {
            "duplicate": (0, 1), "lost-retry": (0, 1), "cancel-before": (0, 0),
            "cancel-after": (0, 1), "ambiguous": (3, None), "double-write": (1, 2),
        }
        with TemporaryDirectory(prefix="receipt archive ") as directory:
            first = Path(directory) / "standalone app.pyz"
            second = Path(directory) / "rebuilt.pyz"
            for destination in (first, second):
                result = invoke(ROOT / "tools/build_zipapp.py", "--out", destination, cwd=directory)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(result.stdout, r"^[a-f0-9]{64}  ")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            version = invoke(first, "--version", cwd=directory)
            self.assertEqual((version.returncode, version.stdout.strip()), (0, "ActionReceipt 1.0.0"))
            for name, (exit_code, count) in expected.items():
                with self.subTest(name=name):
                    packed = invoke(first, "demo", name, "--json", cwd=directory)
                    source = invoke("-m", "action_receipt", "demo", name, "--json", cwd=ROOT)
                    self.assertEqual(packed.returncode, exit_code, packed.stderr)
                    self.assertEqual(packed.stdout, source.stdout)
                    self.assertEqual(json.loads(packed.stdout)["recorded_effects"], count)

    def test_archive_excludes_local_scenarios_and_scratch_modules(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            builder = root / "tools/build_zipapp.py"
            shutil.copyfile(ROOT / "tools/build_zipapp.py", builder)
            for name in ("LICENSE", "THIRD_PARTY.md"):
                shutil.copyfile(ROOT / name, root / name)
            package = root / "action_receipt"
            shutil.copytree(ROOT / "action_receipt", package)
            (package / "scenarios/local-copy.json").write_bytes(b"{}")
            (package / "scratch.py").write_bytes(b"# local experiment")
            archive = root / "standalone.pyz"
            result = invoke(builder, "--out", archive, cwd=root)
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                self.assertIn("action_receipt/scenarios/lost-retry.json", names)
                self.assertNotIn("action_receipt/scenarios/local-copy.json", names)
                self.assertNotIn("action_receipt/scratch.py", names)

    def test_tutorial_cancel_example_and_its_negative_control(self):
        page = (ROOT / "docs/quickstart.zh-CN.html").read_text(encoding="utf-8")
        parser = CodeBlocks()
        parser.feed(page)
        examples = [json.loads(block) for block in parser.blocks if block.lstrip().startswith("{")]
        self.assertEqual(len(examples), 1)
        fixture = examples[0]
        self.assertFalse(re.search(r'(?:src|href)\s*=\s*["\x27](?:https?:|//)', page, re.I))
        with TemporaryDirectory(prefix="receipt guide ") as directory:
            path = Path(directory) / "cancel.json"
            for expected_code, expected_count in ((0, 0), (1, 1)):
                path.write_text(json.dumps(fixture), encoding="utf-8")
                result = invoke("-m", "action_receipt", "run", path, "--json", cwd=ROOT)
                self.assertEqual(result.returncode, expected_code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["recorded_effects"], expected_count)
                fixture["events"][-2:] = reversed(fixture["events"][-2:])
