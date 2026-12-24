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
CHECK_LABEL = "local.mac-reaper"        # the background check from version 2
MAP_EVERY = 24 * 3600


# ---------------------------------------------------------------------- keeping the background check alive

def check_plist_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / (CHECK_LABEL + ".plist")


def check_plist(script: Path, every_sec: int, reaper_dir: Path) -> str:
    """The same agent mac-reaper.sh --install writes."""
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>%s</string></array>
  <key>StartInterval</key><integer>%d</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>StandardOutPath</key><string>%s/launchd.log</string>
  <key>StandardErrorPath</key><string>%s/launchd.log</string>
</dict>
</plist>
""" % (CHECK_LABEL, script, every_sec, reaper_dir, reaper_dir)


def overdue(s: Settings, state: State) -> int | None:
    """Seconds since the background check last ran, when that is more than three intervals."""
    last = state.stamp("check")
    if last is None:
        return None
    late = state.clock() - last
    return int(late) if late > 3 * s.INTERVAL_SEC else None


def heal_background_check(s: Settings, state: State, runner: Runner) -> str | None:
    """Put the background check back on the schedule if macOS has dropped it, and run it now if
    it is long overdue. Returns what it did, or None when all was well."""
    script = state.dir / "mac-reaper.sh"
    if not script.is_file():
        return None
    domain = "gui/%d" % os.getuid()
    did = []
    if not runner.run(["launchctl", "print", "%s/%s" % (domain, CHECK_LABEL)], timeout=15).ok:
        path = check_plist_path()
        try:
            if not path.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(check_plist(script, s.INTERVAL_SEC, state.dir), encoding="utf-8")
            ok = runner.run(["launchctl", "bootstrap", domain, str(path)], timeout=15).ok
        except OSError:
            ok = False
        did.append("background check wasn't scheduled; %s" % ("scheduled it again" if ok else "couldn't schedule it"))
    late = overdue(s, state)
    kicked = state.stamp("kick-check")
    recently_kicked = kicked is not None and state.clock() - kicked < 300
    if late is not None and not did and not recently_kicked:
        runner.run(["/bin/bash", str(script)], timeout=600)
        did.append("background check was %d min overdue; ran it" % (late // 60))
    for line in did:
        state.log("watch: %s" % line)
    return "; ".join(did) or None


def keep_running(s: Settings, state: State, runner: Runner) -> list[str]:
    """Start the background check and the watcher when launchd has let them fall behind.

    launchd's timers are not reliable on a laptop: they pause while the Mac sleeps, and on
    some Macs a job stops firing after its first run. The SwiftBar menu redraws every minute
    while the Mac is awake, so it calls this to start a job that is more than two intervals
    late. Each job is started at most once per interval. Returns what it started.
    """
    domain = "gui/%d" % os.getuid()
    now = state.clock()
    started = []

    def due(kind: str, last: int | None, every: int) -> bool:
        if last is None or now - last <= 2 * every:
            return False
        kicked = state.stamp("kick-" + kind)
        return kicked is None or now - kicked >= every

    check_every = s.INTERVAL_SEC
    if (state.dir / "mac-reaper.sh").is_file() and due("check", state.stamp("check"), check_every):
        state.set_stamp("kick-check")
        late = (now - state.stamp("check")) // 60
        if runner.run(["launchctl", "kickstart", "%s/%s" % (domain, CHECK_LABEL)], timeout=10).ok:
            state.log("menu: background check was %d min late; started it" % late)
        else:
            heal_background_check(s, state, runner)
        started.append("check")

    watch_every = s.WATCH_EVERY_MIN * 60
    last = state.last_watch()
    if plist_path().is_file() and due("watch", last[0] if last else _mtime(plist_path()), watch_every):
        state.set_stamp("kick-watch")
        late = (now - (last[0] if last else _mtime(plist_path()))) // 60
        target = "%s/%s" % (domain, LABEL)
        ok = runner.run(["launchctl", "kickstart", target], timeout=10).ok
        if not ok:
            ok = runner.run(["launchctl", "bootstrap", domain, str(plist_path())], timeout=15).ok \
                and runner.run(["launchctl", "kickstart", target], timeout=10).ok
        state.log("menu: watcher was %d min late; %s" % (late, "started it" if ok else "couldn't start it"))
        started.append("watch")
    return started


def _mtime(path: Path) -> int | None:
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return None


def should_scan(s: Settings, state: State, low: bool) -> bool:
    when, _ = space.load(state)
    return low or when is None or state.clock() - when > s.WATCH_SCAN_HOURS * 3600


def grown(items: list[space.Suggestion], min_kb: int) -> list[space.Suggestion]:
    return sorted((x for x in items if x.grown_kb >= min_kb), key=lambda x: -x.grown_kb)


def prompt_text(disk: system.Disk, low: bool, items: list[space.Suggestion], growth: list[space.Suggestion],
                swap_mb: int = 0, swap_warn_mb: int = 4096) -> str:
    lines = ["Disk %d%% full · %s free." % (disk.pct, human(disk.free_kb))]
    if low and swap_mb >= swap_warn_mb:
        lines.append("Swap is using %s of it: restarting the Mac gives that back." % human(swap_mb * 1024))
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
    if low:
        lines.append("The top of the Disk menu has a step-by-step plan to get more back.")
    return "\n".join(lines)


def run(s: Settings, state: State, runner: Runner, home: Path | None = None) -> str:
    """One run of the watcher. Returns what it did, for the log and the tests."""
    home = home or Path.home()
    heal_background_check(s, state, runner)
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
    message = prompt_text(disk, low, items, growth, system.swap_used_mb(runner) or 0, s.SWAP_WARN_MB)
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
