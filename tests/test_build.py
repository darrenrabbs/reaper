import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mac_reaper import __version__

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_pyz  # noqa: E402


class BuildTest(unittest.TestCase):
    def test_the_single_file_build_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            pyz = build_pyz.build(Path(tmp) / "mac-reaper.pyz")
            done = subprocess.run([sys.executable, str(pyz), "--version"], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), __version__)
