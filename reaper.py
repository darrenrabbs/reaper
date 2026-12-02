#!/usr/bin/env python3
"""Run Mac Reaper from a checkout: /opt/homebrew/bin/python3 reaper.py --status"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mac_reaper import check_python  # noqa: E402

check_python()

from mac_reaper.cli import main  # noqa: E402

sys.exit(main())
