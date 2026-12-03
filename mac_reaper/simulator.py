"""Shutting down the iOS simulators to give their memory back."""

from . import dialogs, system
from .fmt import human
from .runner import Runner
from .settings import Settings
from .state import State


def shutdown(s: Settings, state: State, runner: Runner) -> bool:
    """Shut down every running simulator, after a confirmation. True if they were shut down."""
    if not runner.which("xcrun"):
        dialogs.notify(runner, "Mac Reaper", "Xcode's command line tools aren't installed, so quit the Simulator app instead.")
        return False
    mb = next((r.mb for r in system.merge_simulator(state.memory()) if r.name == system.SIMULATOR), 0)
    using = "They are using about %s of memory. " % human(mb * 1024) if mb else ""
    message = ("Shut down the iOS simulators?\n\n%sApps running in them close. Nothing is deleted, and Xcode "
               "starts a simulator again the next time you run an app." % using)
    if not dialogs.confirm(runner, message, "Shut down", s.DIALOG_TIMEOUT_SEC):
        state.log("simulators: not shut down (you said not now)")
        return False
    res = runner.run(["xcrun", "simctl", "shutdown", "all"], timeout=120)
    if not res.ok:
        state.log("simulators: xcrun simctl shutdown all failed: %s" % (res.err or res.out).strip()[:200])
        dialogs.notify(runner, "Mac Reaper", "The simulators didn't shut down. The log has the details.")
        return False
    state.log("simulators: shut down, about %s of memory" % human(mb * 1024))
    from .processes import invalidate
    invalidate(state)
    return True
