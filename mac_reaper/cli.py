"""Command line. The flags match mac-reaper.sh, so the SwiftBar plugin and launchd agent can
switch to this version without other changes.

Ported so far: --status and --menu (read-only). Every other command still runs in
mac-reaper.sh; this version says so instead of guessing.
"""

import os
import sys
from pathlib import Path

from . import __version__
from .menu import Menu
from .runner import Runner, ensure_path
from .settings import Settings
from .state import State

USAGE = """mac-reaper %s (Python): disk and memory watchdog for macOS, with a SwiftBar menu.

  --status     disk, memory, what was cleared, what could be
  --menu       print the SwiftBar menu
  --version    print the version

Not ported yet (use mac-reaper.sh): --install, --install-plugin, --uninstall, --report,
--scan, --dry-run, --force, --clean-safe, --approve, --approve-all, --snooze, --app,
--quit-app, --kill-app, and the scheduled check (no arguments).
""" % __version__

NOT_PORTED = {
    "", "--install", "--install-plugin", "--uninstall", "--report", "--scan", "--dry-run",
    "--force", "--clean-safe", "--approve", "--approve-all", "--snooze", "--app",
    "--quit-app", "--kill-app",
}


def entry_path() -> str:
    """The file SwiftBar should run for menu actions: this launcher or the .pyz."""
    override = os.environ.get("MAC_REAPER_ENTRY")
    if override:
        return override
    first = Path(sys.argv[0]).resolve()
    if first.name == "__main__.py":
        launcher = first.parent.parent / "reaper.py"
        if launcher.is_file():
            return str(launcher)
    return str(first)


def main(argv: list[str] | None = None, runner: Runner | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else ""
    ensure_path()
    settings = Settings.load()
    state = State(settings.dir)
    runner = runner or Runner()
    menu = Menu(settings, state, runner, sys.executable, entry_path())

    if command == "--menu":
        print("\n".join(menu.render()))
        return 0
    if command == "--status":
        print("\n".join(menu.status()))
        return 0
    if command in ("--version", "-V"):
        print(__version__)
        return 0
    if command in NOT_PORTED:
        print("%s is not in the Python version yet. Use mac-reaper.sh for it." % (command or "The scheduled check"),
              file=sys.stderr)
        return 3
    print(USAGE, end="")
    return 0 if command in ("--help", "-h") else 2
