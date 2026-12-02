"""Mac Reaper: a disk and memory watchdog for macOS, with a SwiftBar menu.

This is the Python port of mac-reaper.sh. It reads and writes the same files in
~/.mac-reaper, so the two versions can run side by side while the port is finished.
"""

__version__ = "3.0.0.dev2"

# Python 3.12 or later. Kept as plain code here because this file and the launchers must
# still run on older versions long enough to say so.
MIN_PYTHON = (3, 12)


def check_python():
    """Exit with a clear message on a Python that is too old, before anything else loads."""
    import sys
    if sys.version_info < MIN_PYTHON:
        sys.exit(
            "Mac Reaper needs Python %d.%d or later, but this is %d.%d (%s).\n"
            "Install a current one with: brew install python\n"
            "then run it as: /opt/homebrew/bin/python3 ..."
            % (MIN_PYTHON + tuple(sys.version_info[:2]) + (sys.executable,))
        )
