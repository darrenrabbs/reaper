"""Command line. The flags match mac-reaper.sh, so the SwiftBar plugin and launchd agent can
switch to this version without other changes.

Ported so far: --status and --menu. New in this version: --find-space, --free and
--shutdown-simulators. Every other command is handed to the
installed bash version, ~/.mac-reaper/mac-reaper.sh, with the same arguments, so the menu
works in full while the rest is ported. Commands move over one at a time.
"""

import os
import sys
from collections.abc import Callable
from pathlib import Path

from . import __version__, activity, clones, dialogs, processes, simulator, space, system, watch
from .fmt import human
from .menu import Menu
from .runner import Runner, ensure_path
from .settings import Settings
from .state import State

USAGE = """mac-reaper %s (Python): disk and memory watchdog for macOS, with a SwiftBar menu.

  --status          disk, memory, what was cleared, what could be
  --menu            print the SwiftBar menu
  --find-space      look for big things the routine clean-up leaves alone
  --free <id>       act on one of those, after asking
  --pick            one list of everything worth deleting, safe ones ticked; Enter deletes
  --watch           one run of the watcher: scan when due, ask when the disk is low or something grew
  --install-watch   run the watcher every WATCH_EVERY_MIN minutes (a launchd agent)
  --uninstall-watch stop running the watcher
  --event <time>    show one Activity line in full (the time is in the menu)
  --restart         show macOS's own Restart dialog, to get back the disk space swap uses
  --own-size <path>...   how much deleting each path would really free, next to what du counts
  --delete <path>   delete one of your folders or files for good, after an "Are you sure?"
  --shutdown-simulators   shut down the iOS simulators to free memory, after asking
  --stop-process <pid> <started>   stop a program left running from a terminal, after asking
  --version         print the version

Handed to ~/.mac-reaper/mac-reaper.sh until they are ported: --install, --install-plugin,
--uninstall, --report, --scan, --dry-run, --force, --clean-safe, --approve, --approve-all,
--snooze, --app, --quit-app, --kill-app, and the scheduled check (no arguments).
""" % __version__

NOT_PORTED = {
    "", "--install", "--install-plugin", "--uninstall", "--report", "--scan", "--dry-run",
    "--force", "--clean-safe", "--approve", "--approve-all", "--snooze", "--app",
    "--quit-app", "--kill-app",
}


# Stable paths that survive Homebrew upgrades. The versioned path the interpreter reports
# (…/Cellar/python@3.15/3.15.0/…/python3.15) disappears when Homebrew updates Python.
STABLE_PYTHONS = ("/opt/homebrew/bin/python3", "/usr/local/bin/python3")


def python_for_actions(executable: str | None = None, candidates: tuple[str, ...] = STABLE_PYTHONS) -> str:
    """The interpreter SwiftBar menu actions should run.

    $MAC_REAPER_PYTHON wins if set. Otherwise a stable path from `candidates` that points at
    the interpreter running now. Otherwise the running interpreter itself, for example a
    pyenv Python, which has no stable Homebrew link.
    """
    override = os.environ.get("MAC_REAPER_PYTHON")
    if override:
        return override
    executable = executable or sys.executable
    current = os.path.realpath(executable)
    for path in candidates:
        if os.path.exists(path) and os.path.realpath(path) == current:
            return path
    return executable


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


APP_ACTIONS = {"--app", "--quit-app", "--kill-app"}


def app_action(script: Path, argv: list[str], state: State, runner: Runner) -> int:
    """Quit or force quit an app with the bash version's dialog, then make the menu show the
    change: wait for the app to exit, forget the memory snapshot and ask SwiftBar to redraw."""
    if not script.is_file():
        print("%s is not in the Python version yet, and %s was not found." % (argv[0], script), file=sys.stderr)
        return 3
    res = runner.run(["/bin/bash", str(script)] + argv, timeout=900)
    state.set_busy("Waiting for %s to quit" % os.path.basename(argv[1]).removesuffix(".app"))
    space.refresh_menu(runner)
    gone = processes.wait_until_gone(runner, path=argv[1])
    state.clear_busy()
    processes.invalidate(state)
    space.refresh_menu(runner)
    state.log("menu action: %s %s finished, the app %s" % (argv[0], argv[1], "has quit" if gone else "is still running"))
    return res.rc


def hand_to_bash(script: Path, argv: list[str], execv: Callable[[str, list[str]], None]) -> int:
    """Run a command that isn't ported yet in the bash version, replacing this process."""
    if not script.is_file():
        command = argv[0] if argv else "The scheduled check"
        print("%s is not in the Python version yet, and %s was not found." % (command, script), file=sys.stderr)
        return 3
    sys.stdout.flush()
    execv("/bin/bash", ["/bin/bash", str(script)] + argv)
    return 0  # only reached when execv is faked in tests


def main(argv: list[str] | None = None, runner: Runner | None = None,
         execv: Callable[[str, list[str]], None] = os.execv) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else ""
    ensure_path()
    settings = Settings.load()
    state = State(settings.dir)
    runner = runner or Runner()
    menu = Menu(settings, state, runner, python_for_actions(), entry_path())

    if command == "--menu":
        print("\n".join(menu.render()))
        return 0
    if command == "--status":
        print("\n".join(menu.status()))
        return 0
    if command == "--find-space":
        items = space.find_space(settings, state, runner, quiet=sys.stdout.isatty())
        if sys.stdout.isatty():
            for x in items:
                print("%-8s %10s  %s" % (x.kind, human(x.kb), x.label))
            print("%d suggestions, %s in all" % (len(items), human(sum(x.kb for x in items))))
        return 0
    if command == "--free":
        if len(argv) < 2:
            print("usage: --free <id>   (ids are in --find-space and the menu)", file=sys.stderr)
            return 2
        state.log("menu action: --free %s" % argv[1])
        space.free(settings, state, runner, argv[1])
        return 0
    if command == "--watch":
        result = watch.run(settings, state, runner)
        state.note_watch(result)
        if result not in ("nothing to do",):
            state.log("watch: %s" % result)
        return 0
    if command == "--install-watch":
        return 0 if watch.install(settings, state, runner, python_for_actions(), entry_path()) else 1
    if command == "--uninstall-watch":
        watch.uninstall(state, runner)
        return 0
    if command == "--event":
        message = activity.find(state, argv[1]) if len(argv) >= 2 else None
        if message is None:
            print("usage: --event <time>   (the times are in the menu's Activity)", file=sys.stderr)
            return 2
        if dialogs.info(runner, activity.details(message), "Open the full log"):
            runner.run(["/usr/bin/open", "-t", str(state.log_file)], timeout=15)
        return 0
    if command == "--delete":
        if len(argv) < 2:
            print("usage: --delete <path>   (the plan in the Disk menu offers these)", file=sys.stderr)
            return 2
        state.log("menu action: --delete %s" % argv[1])
        space.delete_path(settings, state, runner, argv[1])
        return 0
    if command == "--own-size":
        if len(argv) < 2:
            print("usage: --own-size <path>...", file=sys.stderr)
            return 2
        sizes = space.sizes_kb(runner, [Path(p) for p in argv[1:]])
        for path in argv[1:]:
            own = clones.private_kb(path, budget_sec=120)
            counted = sizes.get(path)
            print("%-10s counted by du, %-10s its own: %s" % (
                human(counted) if counted is not None else "?", human(own) if own is not None else "unknown", path))
        return 0
    if command == "--restart":
        state.log("menu action: --restart")
        system.ask_to_restart(runner)
        return 0
    if command == "--pick":
        state.log("menu action: --pick")
        space.pick_and_free(settings, state, runner)
        return 0
    if command == "--stop-process":
        if len(argv) < 3 or not (argv[1].isdigit() and argv[2].isdigit()):
            print("usage: --stop-process <pid> <started>   (both are in the menu)", file=sys.stderr)
            return 2
        state.log("menu action: --stop-process %s" % argv[1])
        processes.stop(settings, state, runner, int(argv[1]), int(argv[2]))
        space.refresh_menu(runner)
        return 0
    if command == "--shutdown-simulators":
        state.log("menu action: --shutdown-simulators")
        simulator.shutdown(settings, state, runner)
        space.refresh_menu(runner)
        return 0
    if command in ("--version", "-V"):
        print(__version__)
        return 0
    if command in APP_ACTIONS and len(argv) >= 2:
        return app_action(settings.dir / "mac-reaper.sh", argv, state, runner)
    if command in NOT_PORTED:
        return hand_to_bash(settings.dir / "mac-reaper.sh", argv, execv)
    print(USAGE, end="")
    return 0 if command in ("--help", "-h") else 2
