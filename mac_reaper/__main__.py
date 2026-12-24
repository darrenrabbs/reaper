"""python3 -m mac_reaper"""

import sys

from . import check_python

check_python()

from .cli import main  # noqa: E402

sys.exit(main())
