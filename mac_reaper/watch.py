"""The watcher: a scheduled job that looks for space you could free and asks when it matters.

Every WATCH_EVERY_MIN minutes it reads free space, which costs nothing. It scans for
candidates when the last scan is more than WATCH_SCAN_HOURS old or the disk is low, and maps
the disk once a day. Then it prompts, at most once every NOTIFY_EVERY_MIN minutes and not
while warnings are snoozed, when the disk is low or something grew by WATCH_GROWTH_GB or
more since the previous scan. The prompt's Review button opens the pick list.
"""

import os
from pathlib import Path

from . import dialogs, diskmap, space, system
from .fmt import human
from .runner import Runner
from .settings import Settings
from .state import State

LABEL = "local.mac-reaper.watch"
MAP_EVERY = 24 * 3600


def should_scan(s: Settings, state: State, low: bool) -> bool:
    when, _ = space.load(state)
    return low or when is None or state.clock() - when > s.WATCH_SCAN_HOURS * 3600


def grown(items: list[space.Suggestion], min_kb: int) -> list[space.Suggestion]:
    return sorted((x for x in items if x.grown_kb >= min_kb), key=lambda x: -x.grown_kb)


def prompt_text(disk: system.Disk, low: bool, items: list[space.Suggestion], growth: list[space.Suggestion]) -> str:
    lines = ["Disk %d%% full · %s free." % (disk.pct, human(disk.free_kb))]
    if growth:
        lines.append("")
        lines.append("Grew since the last check:")
        lines += ["• %s · up %s" % (x.label, human(x.grown_kb)) for x in growth[:4]]
    candidates = [x for x in items if space.safety(x) in ("safe", "check")]
    safe_kb = sum(x.kb for x in candidates if space.safety(x) == "safe")
    total_kb = sum(x.kb for x in candidates)
    lines.append("")
    if not total_kb:
        lines.append("Nothing can be deleted right away. Find more space in the menu lists things to look at.")
    elif safe_kb:
        lines.append("You could free %s here, %s of it safe to delete now. Review the list?" % (human(total_kb), human(safe_kb)))
    else:
        lines.append("You could free %s here, but each item needs a reinstall or loses data. Review the list?"
                     % human(total_kb))
    return "\n".join(lines)


def run(s: Settings, state: State, runner: Runner, home: Path | None = None) -> str:
    """One run of the watcher. Returns what it did, for the log and the tests."""
    home = home or Path.home()
    disk = system.read_disk(runner)
    if not disk.ok:
        return "no disk reading"
    low = system.is_low(disk, s)
    if not should_scan(s, state, low):
        return "nothing to do"

    previous_map = diskmap.load(state).get("scanned_at", 0)
    with_map = state.clock() - previous_map > MAP_EVERY
    items = space.find_space(s, state, runner, quiet=True, home=home, with_map=with_map)
    growth = grown(items, s.WATCH_GROWTH_GB * 1048576)
    if not (low or growth):
        return "scanned, nothing grew"

    snoozed, _ = state.snooze()
    critical = system.is_crit(disk, s)
    if snoozed and not critical:
        return "scanned, snoozed"
    for kind in ("watch", "ask"):     # the background check's own question counts too
        last = state.stamp(kind)
        if last is not None and state.clock() - last < s.NOTIFY_EVERY_MIN * 60:
            return "scanned, asked recently"
    state.set_stamp("watch")
    message = prompt_text(disk, low, items, growth)
    state.log("watch: asking: %s" % message.replace("\n", " "))
    if not dialogs.confirm(runner, message, "Review…", s.DIALOG_TIMEOUT_SEC):
        return "asked, not now"
    space.pick_and_free(s, state, runner, home=home, rescan=False)
    return "asked, reviewed"


# ---------------------------------------------------------------------- the schedule

def plist_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def plist(python: str, entry: str, every_min: int, reaper_dir: Path) -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key>
  <array><string>%s</string><string>%s</string><string>--watch</string></array>
  <key>StartInterval</key><integer>%d</integer>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>StandardOutPath</key><string>%s/launchd.log</string>
  <key>StandardErrorPath</key><string>%s/launchd.log</string>
</dict>
</plist>
""" % (LABEL, python, entry, every_min * 60, reaper_dir, reaper_dir)


def install(s: Settings, state: State, runner: Runner, python: str, entry: str) -> bool:
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(plist(python, entry, s.WATCH_EVERY_MIN, state.dir), encoding="utf-8")
    domain = "gui/%d" % os.getuid()
    runner.run(["launchctl", "bootout", "%s/%s" % (domain, LABEL)], timeout=15)
    ok = runner.run(["launchctl", "bootstrap", domain, str(path)], timeout=15).ok
    state.log("watch: %s, every %d minutes" % ("installed" if ok else "launchctl refused it", s.WATCH_EVERY_MIN))
    return ok


def uninstall(state: State, runner: Runner) -> None:
    runner.run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)], timeout=15)
    try:
        plist_path().unlink()
    except OSError:
        pass
    state.log("watch: removed")
