"""Build Mac Reaper as one file that Python runs directly.

    /opt/homebrew/bin/python3 tools/build_pyz.py [output]

The default output is dist/mac-reaper.pyz. Run it with
/opt/homebrew/bin/python3 mac-reaper.pyz --status.
"""

import shutil
import sys
import tempfile
import zipapp
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTERPRETER = "/opt/homebrew/bin/python3"

# Kept runnable on old Pythons, so check_python() can explain instead of crashing.
MAIN = '''"""Mac Reaper as one file: /opt/homebrew/bin/python3 ~/.mac-reaper/mac-reaper.pyz --status"""

import sys

from mac_reaper import check_python

check_python()

from mac_reaper.cli import main  # noqa: E402

sys.exit(main())
'''


def build(output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "src"
        shutil.copytree(ROOT / "mac_reaper", src / "mac_reaper", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (src / "__main__.py").write_text(MAIN, encoding="utf-8")
        zipapp.create_archive(src, output, interpreter=INTERPRETER, compressed=True)
    return output


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "mac-reaper.pyz"
    print(build(target))
