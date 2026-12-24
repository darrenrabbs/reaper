"""The SwiftBar menu and the --status text.

Menu actions run this program with the Python interpreter as the command, so a menu
click never depends on the script file being marked executable.
"""

import datetime as dt
import os
from pathlib import Path

from . import __version__, activity, diskmap, plan, processes, space, system, watch
from .fmt import clean, gb, human
from .icon import ICON
from .runner import Runner
from .settings import Settings
from .state import State

LABEL = "local.mac-reaper"
PLUGIN_NAME = "mac-reaper.1m.sh"
# A do-nothing action for lines that open a submenu. SwiftBar 2.1.1 and earlier grey out
# submenu lines without an action after the menu refreshes (fixed in SwiftBar 2.1.2).
PARENT = "bash=/usr/bin/true terminal=false"


GREEN, ORANGE = "#30D158", "#FF9F0A"
# How Find more space groups its suggestions: (group, heading, symbol, color).
# The symbol goes inside the text with symbolize=true, because that is the only way
# SwiftBar 2.1.1 colors one; it draws a line's own icon (sfimage) without color.
SAFETY_GROUPS = (
    ("safe", "Safe to delete · comes back by itself", "checkmark.shield.fill", GREEN),
    ("check", "Check first · needs a reinstall or loses data", "exclamationmark.triangle.fill", ORANGE),
    ("look", "Your call · opens in Finder", "folder", None),
)


def _badged(symbol: str, color: str | None, text: str) -> tuple[str, str]:
    """(text with a leading symbol, the SwiftBar settings that draw it). Colons in the text
    are swapped for a look-alike so SwiftBar doesn't read them as symbol names."""
    settings = "symbolize=true" + (" sfcolor=%s" % color if color else "")
    return ":%s: %s" % (symbol, text.replace(":", "\u2236")), settings


def _param(value: str) -> str:
    value = clean(value)
    return '"%s"' % value if (" " in value or not value) else value


class Menu:
    def __init__(self, settings: Settings, state: State, runner: Runner, python: str, entry: str,
                 home: Path | None = None, live: bool = True):
        self.home = home or Path.home()
        self.live = live        # take a fresh look at running processes; tests turn it off
        self.s = settings
        self.state = state
        self.runner = runner
        self.python = python
        self.entry = entry

    def act(self, *args: str) -> str:
        """The SwiftBar action that runs this program with the given arguments."""
        params = [self.entry] + list(args)
        parts = ['bash=%s' % _param(self.python)]
        parts += ["param%d=%s" % (i, _param(p)) for i, p in enumerate(params, start=1)]
        return " ".join(parts + ["terminal=false", "refresh=true"])

    def title(self, disk: system.Disk, mem: str, mem_pct: int | None, snoozed: bool) -> str:
        """The menu bar: the scythe, then disk and memory, each with its own icon."""
        s = self.s
        disk_text = ":internaldrive: %d%%" % disk.pct
        mem_text = ":memorychip: %s" % ("%d%%" % mem_pct if mem_pct is not None else mem)
        text = {"disk": disk_text, "memory": mem_text, "icon": ""}.get(str(s.MENU_TITLE), disk_text + "  " + mem_text)
        if snoozed:
            text = (text + "  zz").strip()
        if self.state.busy() is not None:
            text = (text + "  :trash:").strip()
        elif self.state.scanning() is not None:
            text = (text + "  :hourglass:").strip()
        color = ""
        if system.is_crit(disk, s) or mem == "critical":
            color = " color=#FF453A"
        elif system.is_low(disk, s) or mem == "tight":
            color = " color=#FF9F0A"
        return "%s | templateImage=%s symbolize=true%s" % (text, ICON, color)

    def render(self) -> list[str]:
        s, state = self.s, self.state
        if self.live:
            self.safe(watch.keep_running, s, state, self.runner, default=[])
        disk = system.read_disk(self.runner)
        swap = system.swap_used_mb(self.runner) or 0
        mem = system.mem_state(swap, system.pressure_level(self.runner), s)
        mem_pct = system.memory_used_pct(self.runner)
        today, week, ever = state.totals()
        snoozed, until = state.snooze()
        out: list[str] = [self.title(disk, mem, mem_pct, snoozed), "---"]
        doing = self.safe(self.busy_lines)
        if doing:
            out += doing + ["---"]

        snap = {}
        if self.live:
            snap = self.safe(processes.refresh, state, self.runner, self.home, s.DEV_PROCESS_HOURS, default={})
            snap = self.safe(processes.still_running, snap, self.runner, default={})

        # ------------------------------------------------------------ disk
        state.add_disk_sample(disk.free_kb, swap)
        trend = self.safe(self.trend_lines)
        drop = " · down %s" % trend[0][1] if trend else ""
        out.append(":internaldrive: Disk %d%% full · %s GB free%s | %s symbolize=true" % (disk.pct, gb(disk.free_kb), drop, PARENT))
        notes = [line for line, _ in trend]
        on_disk = max(swap, system.swap_files_mb(self.runner) or 0)
        planned = self.safe(self.plan_lines, disk, on_disk, snap)
        notes += planned or self.safe(self.swap_lines, disk, on_disk, snap)
        pick = ["Free up space… · pick from a list, press Enter | %s sfimage=sparkles" % self.act("--pick"), "---"]
        out.extend(_nest(notes + (["---"] if notes else []) + pick + self.safe(self.clear_now_lines) + ["---"]
                         + self.safe(self.find_space_lines) + self.safe(self.where_lines, disk) + ["---"] + [
            "Disk report · %s GB of %s GB used | %s sfimage=chart.pie"
            % (gb(disk.total_kb - disk.free_kb), gb(disk.total_kb), self.act("--report"))]))
        out.append("---")

        # ------------------------------------------------------------ memory
        pct = "%d%% used · " % mem_pct if mem_pct is not None else ""
        if mem == "fine" and swap >= s.SWAP_WARN_MB:
            line = "Memory %sfine now · %s still in swap" % (pct, human(swap * 1024))
        else:
            line = "Memory %s%s · swap %s" % (pct, mem, human(swap * 1024))
        out.append(":memorychip: %s | %s symbolize=true" % (line, PARENT))
        colima = system.colima_running(self.runner)
        sub = self.safe(self.restart_lines, snap, swap)
        sub += (["---"] if sub else []) + self.safe(self.app_lines, mem in ("tight", "critical"), snap, colima)
        if colima and not any(":colima-vm:" in line for line in sub):
            sub += ["---"] if sub else []
            sub.append("Stop colima to free memory | bash=%s param1=stop terminal=false refresh=true sfimage=stop.circle"
                       % _param(colima))
        sub = [line.replace(":colima-vm:", "") for line in sub]
        dev = self.safe(self.dev_lines, snap)
        if dev:
            sub += (["---"] if sub else []) + dev
        sub += ["---"] if sub else []
        sub.append("Memory report | %s sfimage=chart.bar" % self.act("--report"))
        out.extend(_nest(sub))
        out.append("---")

        # ------------------------------------------------------------ activity
        out.extend(self.safe(self.activity_lines))

        # ------------------------------------------------------------ history, snooze, more
        out.append("Cleared today %s · 7 days %s | %s sfimage=checkmark.circle" % (human(today), human(week), PARENT))
        out.append("--All time %s | size=12" % human(ever))
        out.append("-----")
        history = state.history()
        if history:
            for row in reversed(history[-12:]):
                out.append("--%s · %s · %s" % (row.when, row.label, human(row.kb)))
        else:
            out.append("--Nothing cleared yet")
        if snoozed:
            out.append("Warnings snoozed until %s · click to resume | %s sfimage=bell.slash"
                       % (until, self.act("--snooze", "0")))
        else:
            out.append("Snooze warnings | %s sfimage=bell.slash" % PARENT)
            out.append("--For 1 hour | %s" % self.act("--snooze", "60"))
            out.append("--For 4 hours | %s" % self.act("--snooze", "240"))
            out.append("--For 24 hours | %s" % self.act("--snooze", "1440"))
        out.append("More | %s sfimage=ellipsis.circle" % PARENT)
        out.append("--Full report | %s" % self.act("--report"))
        out.append("--Rescan now | %s" % self.act("--scan"))
        out.append('--Settings | bash=/usr/bin/open param1=-t param2=%s terminal=false' % _param(str(state.config_file)))
        out.append('--Log | bash=/usr/bin/open param1=-t param2=%s terminal=false' % _param(str(state.log_file)))
        out.append("-----")
        last = state.stamp("check")
        if last is not None:
            out.append("--Last background check %s | size=12" % _age(state.clock() - last))
        out.append("--Mac Reaper %s (Python) | size=12" % __version__)
        return out

    def safe(self, fn, *args, default=None):
        """Run one part of the menu. If a damaged file or an odd reading breaks it, log
        that and leave the part out rather than lose the whole menu."""
        try:
            return fn(*args)
        except Exception as exc:    # the menu must always draw
            if os.environ.get("MAC_REAPER_STRICT"):
                raise
            self.state.log("menu: left out %s after %s: %s" % (getattr(fn, "__name__", "a part"),
                                                                type(exc).__name__, exc), echo=False)
            return [] if default is None else default

    def busy_lines(self) -> list[str]:
        """What Mac Reaper is doing right now, at the top of the menu."""
        now = self.state.clock()
        busy = self.state.busy()
        if busy:
            started, text = busy
            return ["%s… · %s | size=13 sfimage=trash" % (clean(text), _age(now - started, exact=True).replace(" ago", ""))]
        started = self.state.scanning()
        if started is not None:
            return ["Looking for space you could free… · %s | size=13 sfimage=hourglass"
                    % _age(now - started, exact=True).replace(" ago", "")]
        return []

    def activity_lines(self) -> list[str]:
        """Activity: how the two background jobs are doing, then what Mac Reaper did lately,
        newest first. Each line can be clicked: a job's line runs it now, an event's line
        shows it in full."""
        now = self.state.now()
        clock = self.state.clock()
        last = self.state.last_watch()
        on = watch.plist_path().exists()
        if on and last:
            watcher = "Watcher every %d min · last look %s · %s" % (
                self.s.WATCH_EVERY_MIN, _age(clock - last[0]), last[1])
            head = "Activity · watcher looked %s" % _age(clock - last[0])
        elif on:
            watcher = "Watcher every %d min · hasn't run yet" % self.s.WATCH_EVERY_MIN
            head = "Activity · watcher on"
        else:
            watcher = None
            head = "Activity · watcher off"
        late = watch.overdue(self.s, self.state)
        if late is not None:
            head = "Activity · background check stopped"
        out = ["%s | %s sfimage=list.bullet.rectangle" % (head, PARENT)]

        checked = self.state.stamp("check")
        run_check = ("bash=/bin/launchctl param1=kickstart param2=gui/%d/%s terminal=false refresh=true tooltip=%s"
                     % (os.getuid(), watch.CHECK_LABEL, _param("Run the background check now")))
        if late is not None:
            out.append("--Background check hasn't run since %s · click to run it now | %s sfimage=exclamationmark.triangle"
                       % (activity.when_text(dt.datetime.fromtimestamp(checked), now), run_check))
        elif checked is not None:
            out.append("--Background check every %d min · last ran %s | %s sfimage=clock"
                       % (max(1, self.s.INTERVAL_SEC // 60), _age(clock - checked), run_check))
        if watcher:
            out.append("--%s | %s tooltip=%s sfimage=eye" % (clean(watcher), self.act("--watch"),
                                                            _param("Look for space you could free now")))
        else:
            out.append("--Switch the watcher on: it looks for space every %d min and asks when it matters | %s sfimage=eye"
                       % (self.s.WATCH_EVERY_MIN, self.act("--install-watch")))
        out.append("-----")
        items = activity.events(self.state)
        if not items:
            out.append("--Nothing yet | size=12")
        for e in items:
            text = e.text
            if e.count > 1 and e.first is not None:
                text += " · %d× since %s" % (e.count, activity.when_text(e.first, now))
            out.append("--%s · %s | %s size=12 sfimage=%s"
                       % (activity.when_text(e.when, now), clean(text), self.act("--event", e.stamp), e.icon))
        out.append("-----")
        out.append('--Open the full log | bash=/usr/bin/open param1=-t param2=%s terminal=false' % _param(str(self.state.log_file)))
        return out

    def trend_lines(self) -> list[tuple[str, str]]:
        """Lines that explain a fast fall in free space, each with the short form of the drop."""
        trend = self.state.disk_trend()
        if not trend or trend[0] < 1048576:
            return []
        lost_kb, swap_mb, minutes = trend
        when = "the last hour" if minutes >= 50 else "the last %d min" % minutes
        lost = human(lost_kb)
        out = [("Free space down %s in %s | size=12 sfimage=arrow.down.right" % (lost, when), lost)]
        if swap_mb >= 512:
            out.append(("%s of that is swap: memory written to disk. Quitting an app gives it back. | size=12"
                        % human(min(swap_mb * 1024, lost_kb)), lost))
        else:
            out.append(("Not swap: files are growing. Find more space shows what grew since the last scan. | size=12", lost))
        return out

    def clear_now_lines(self) -> list[str]:
        """The routine clean-up: what needs an OK, then what is safe, each with a clear-all."""
        state = self.state
        cands = state.candidates() if _nonempty(state.candidates_file) else []
        if not cands:
            return ["Nothing to clear right now | size=12"]
        ask_kb, ask_n = state.sum_class("confirm")
        safe_kb, safe_n = state.sum_class("auto")
        out: list[str] = []
        if ask_n:
            out.append("Needs your OK · %s | size=12" % human(ask_kb))
            for c in cands:
                if c.cls == "confirm":
                    out.append("%s · %s · %s | %s" % (c.label, human(c.kb), c.reason, self.act("--approve", c.id)))
            out.append("Clear all of these… | %s sfimage=trash" % self.act("--approve-all"))
        if ask_n and safe_n and any(c.cls == "auto" and c.kb != 0 for c in cands):
            out.append("---")
        sized = [c for c in cands if c.cls == "auto" and c.kb > 0]
        commands = [c for c in cands if c.cls == "auto" and c.kb < 0]
        if sized:
            out.append("Safe to clear · %s | size=12" % human(sum(c.kb for c in sized)))
            for c in sized:
                out.append("%s · %s | %s" % (c.label, human(c.kb), self.act("--approve", c.id)))
            extra = ", plus %d clean-up command%s" % (len(commands), "" if len(commands) == 1 else "s") if commands else ""
            out.append("Clear all safe items now%s | %s sfimage=trash" % (extra, self.act("--clean-safe")))
        elif commands:
            out.append("Safe to clear · nothing measured | size=12")
            out.append("Run the routine clean-up: %s | %s sfimage=trash"
                       % (", ".join(c.label for c in commands), self.act("--clean-safe")))
        if not out:
            out.append("Nothing to clear right now | size=12")
        return out

    def rows(self, snap: dict) -> list[processes.App]:
        """Memory by app: the live snapshot when there is one, else the background check's list."""
        rows = processes.apps_of(snap)
        if rows:
            return rows
        return [processes.App(r.name, r.mb, r.path) for r in system.merge_simulator(self.state.memory())]

    def app_lines(self, pressing: bool, snap: dict | None = None, colima: str | None = None) -> list[str]:
        """Memory by app: apps that can be quit first, each with what inside it uses the memory."""
        apps = self.rows(snap or {})[:10]
        if not apps:
            return []

        def can_quit(r):
            return (r.name in (system.SIMULATOR, "colima virtual machine" if colima else None)
                    or (r.path.startswith("/") and r.path.endswith(".app")))
        quit_rows = [r for r in apps if can_quit(r)][:6]
        other = [r for r in apps if r not in quit_rows][:4]
        out = []
        if quit_rows:
            out.append("%s | size=12" % ("Quit an app to free memory" if pressing else "Apps using the most memory"))
        for row in quit_rows:
            size = human(row.mb * 1024)
            if row.name == system.SIMULATOR:
                out.append("%s · %s · shut down… | %s sfimage=iphone"
                           % (row.name, size, self.act("--shutdown-simulators")))
            elif row.name == "colima virtual machine":
                out.append(":colima-vm:%s · %s · stop… | bash=%s param1=stop terminal=false refresh=true sfimage=stop.circle"
                           % (row.name, size, _param(colima)))
            elif row.parts:
                out.append("%s · %s | %s sfimage=xmark.circle" % (clean(row.name), size, PARENT))
                out.append("--Quit %s… | %s" % (clean(row.name), self.act("--app", row.path)))
                out.append("-----")
                out.append("--What's using it | size=12")
                for label, mb in row.parts:
                    out.append("--%s · %s | size=12" % (clean(label), human(mb * 1024)))
            else:
                out.append("%s · %s · quit… | %s sfimage=xmark.circle"
                           % (clean(row.name), size, self.act("--app", row.path)))
        if other:
            if quit_rows:
                out.append("---")
            out.append("Also using memory | size=12")
            for row in other:
                out.append("%s · %s | size=12" % (clean(row.name), human(row.mb * 1024)))
        return out

    def dev_lines(self, snap: dict) -> list[str]:
        """Programs started from a terminal hours ago that are still holding memory."""
        rows = snap.get("dev") or []
        if not rows:
            return []
        out = ["Left running from a terminal | size=12"]
        for d in rows:
            where = " · %s" % d["project"] if d.get("project") else ""
            out.append("%s%s · %s · running %s · stop… | %s sfimage=stop.circle"
                       % (d["program"], where, human(d["mb"] * 1024), processes._long(d["age"]),
                          self.act("--stop-process", str(d["pid"]), str(d["started"]))))
        return out

    def plan_lines(self, disk, swap: int, snap: dict) -> list[str]:
        """How to get the disk down to TARGET_USED_PCT, step by step, at the top of Disk."""
        need, steps, reached = plan.to_target(self.s, self.state, disk, swap, self.home)
        if not need:
            plan.note_start(self.state, disk, self.s.TARGET_USED_PCT)     # under the target: forget the push
            return []
        target = self.s.TARGET_USED_PCT
        out = ["Get to %d%% · free %s | size=13 sfimage=target" % (target, human(need))]
        done = plan.progress(self.state, disk, target)
        if done and done[0] >= 100 * 1024:
            out.append("%s freed %s of %s so far · keep going | size=12"
                       % (plan.bar(done[0], done[1]), human(done[0]), human(done[1])))
        freed = 0
        for n, step in enumerate(steps, start=1):
            freed += step.kb
            mark = {"safe": "✅", "restart": "🔄", "check": "⚠️", "yours": "🗑️", "look": "📁"}[step.group]
            verb = {"safe": "delete…", "restart": "restart…", "check": "delete…", "yours": "delete… (asks first)",
                    "look": "show in Finder"}[step.group]
            action = self.reveal(step.reveal) if step.reveal else self.act(*step.args)
            out.append("%d. %s %s · %s → %d%% · %s | %s" % (n, mark, clean(step.label), human(step.kb),
                                                         plan.pct_after(disk, freed), verb, action))
            if step.group == "restart":
                big = next((r for r in self.rows(snap) if r.path.startswith("/") and r.path.endswith(".app")
                            and r.mb >= 1024), None)
                if big:
                    out.append("    or quit %s (%s) so swap can shrink · quit… | %s size=12"
                               % (clean(big.name), human(big.mb * 1024), self.act("--app", big.path)))
        if reached:
            out.append("That gets you to %d%% | size=12" % plan.pct_after(disk, freed))
        elif steps:
            out.append("All of this gets you to %d%%. Scan again or see Where the space goes for more | size=12"
                       % plan.pct_after(disk, freed))
        else:
            out.append("Nothing found yet: choose Find more space to scan | size=12")
        for x in plan.not_counted(self.state):
            out.append("Not counted: %s · %s · only its own app can clear it · details… | %s size=12"
                       % (clean(x.label), human(x.kb), self.act("--free", x.id)))
        return out

    def swap_lines(self, disk, swap: int, snap: dict) -> list[str]:
        """Swap in the Disk submenu: swap files live on the disk, so when it is low, say how
        to get that space back: restart now, or quit the app holding the most memory."""
        if swap < 1024:
            return []
        size = human(swap * 1024)
        if not system.is_low(disk, self.s):
            return ["Swap files take %s of this disk; a restart gives it back | size=12 sfimage=memorychip" % size]
        out = ["Swap files take %s of this disk | size=12 sfimage=memorychip" % size,
               "Restart to get back about %s · swap files are deleted when the Mac restarts | %s sfimage=arrow.clockwise"
               % (size, self.act("--restart"))]
        big = next((r for r in self.rows(snap) if r.path.startswith("/") and r.path.endswith(".app")
                    and r.mb >= 1024), None)
        if big:
            out.append("Or quit %s (%s) so swap can shrink · quit… | %s sfimage=xmark.circle"
                       % (clean(big.name), human(big.mb * 1024), self.act("--app", big.path)))
        return out

    def restart_lines(self, snap: dict, swap: int) -> list[str]:
        """A restart hint when swap has stayed high for hours and the Mac hasn't restarted in a day."""
        booted = snap.get("booted")
        now = self.state.clock()
        if not booted or now - booted < 86400 or swap < self.s.SWAP_WARN_MB:
            return []
        recent = [r for r in self.state.disk_samples() if r[0] >= now - 3 * 3600]
        if len(recent) < 3 or recent[0][0] > now - 2.5 * 3600 or min(r[2] for r in recent) < self.s.SWAP_WARN_MB:
            return []
        return ["Restart recommended · swap has stayed above %s for 3 hours, up %s · gives back %s of disk | %s sfimage=arrow.clockwise"
                % (human(self.s.SWAP_WARN_MB * 1024), processes._long(now - booted), human(swap * 1024), self.act("--restart"))]

    def where_lines(self, disk) -> list[str]:
        """Where the space goes: the disk map from the last scan."""
        current = diskmap.load(self.state)
        if not current:
            return []
        used = "%s GB used" % gb(disk.total_kb - disk.free_kb)
        lines = diskmap.menu_lines(current, self.home, self.state.clock(), self.reveal)
        return ["Where the space goes · %s | %s sfimage=chart.bar.doc.horizontal" % (used, PARENT)] + _nest(lines)

    def reveal(self, path: str) -> str:
        return "bash=/usr/bin/open param1=-R param2=%s terminal=false" % _param(path)

    def find_space_lines(self) -> list[str]:
        """Find more space: the last scan's suggestions in a submenu, or a button to scan."""
        when, items = space.load(self.state)
        started = self.state.scanning()
        running = "started %s" % _age(self.state.clock() - started, exact=True) if started is not None else ""
        if when is None:
            if started is not None:
                return ["Looking for space you could free… %s | %s sfimage=hourglass" % (running, PARENT),
                        "--It takes a minute or two. You'll get a notification when it's done. | size=12"]
            return ["Find more space… | %s sfimage=magnifyingglass" % self.act("--find-space")]
        total = sum(x.kb for x in items)
        head = "Find more space · %s" % human(total) if items else "Find more space · nothing big found"
        if started is not None:
            head = "Find more space · scanning…"
        out = [head + " | %s sfimage=magnifyingglass" % PARENT]
        for group, title, symbol, color in SAFETY_GROUPS:
            members = [x for x in items if space.safety(x) == group]
            if not members:
                continue
            out.append("--%s · %s | size=12" % (title, human(sum(x.kb for x in members))))
            for x in members[:8]:
                verb = {"delete": "delete…", "command": "remove…"}.get(x.kind, "show in Finder")
                grew = (" · new" if x.grown_kb == x.kb else " · up %s" % human(x.grown_kb)) if x.grown_kb >= 100 * 1024 else ""
                if x.shared_kb:
                    grew += " · %s more shared with copies" % human(x.shared_kb)
                text, look = _badged(symbol, color, "%s · %s%s · %s" % (clean(x.label), human(x.kb), grew, verb))
                out.append("--%s | %s %s" % (text, self.act("--free", x.id), look))
            out.append("-----")
        if started is not None:
            out.append("--Scanning now · %s · you'll get a notification | size=12 sfimage=hourglass" % running)
        else:
            out.append("--Scan again · last scan %s | %s" % (_age(self.state.clock() - when), self.act("--find-space")))
        return out

    def status(self) -> list[str]:
        s, state = self.s, self.state
        disk = system.read_disk(self.runner)
        swap = system.swap_used_mb(self.runner)
        level = system.pressure_level(self.runner)
        today, week, ever = state.totals()
        rows = system.memory_snapshot(self.runner)
        if rows:
            state.write_memory(rows)
        out = [
            "Disk:       %d%% full, %s GB free of %s GB   (acts below %d GB free)"
            % (disk.pct, gb(disk.free_kb), gb(disk.total_kb), s.WARN_FREE_GB),
            "Memory:     %s (pressure %s), swap %s MB%s"
            % (system.mem_state(swap or 0, level, s), level if level is not None else "unknown",
               swap if swap is not None else "?", _pct(system.memory_used_pct(self.runner))),
        ]
        snoozed, until = state.snooze()
        if snoozed:
            out.append("Warnings:   snoozed until %s" % until)
        out.append("Top memory: %s" % system.top_memory(rows or state.memory(), 5))
        out.append("Cleared:    today %s, last 7 days %s, all time %s" % (human(today), human(week), human(ever)))
        out.append("Schedule:   %s" % ("installed" if system.schedule_installed(self.runner, LABEL) else "not installed"))
        folder = system.plugin_dir(self.runner)
        installed = bool(folder) and (Path(folder) / PLUGIN_NAME).is_file()
        out.append("SwiftBar:   %s" % ("plugin installed" if installed else "plugin not installed"))
        if _nonempty(state.candidates_file):
            out.append("--- could clear now ---")
            for c in state.candidates():
                cls, reason = ("safe", "") if c.cls == "auto" else ("needs OK", c.reason)
                out.append("%-10s %12s  %s%s" % (cls, human(c.kb), c.label, "  (%s)" % reason if reason else ""))
        when, items = space.load(state)
        if when is not None:
            out.append("--- could free more (scanned %s) ---" % _age(state.clock() - when))
            for x in items:
                out.append("%-10s %12s  %s" % (x.kind, human(x.kb), x.label))
        tail = state.log_tail(6)
        if state.log_file.exists():
            out.append("--- last log lines ---")
            out.extend(tail)
        return out


def _age(seconds: float, exact: bool = False) -> str:
    """How long ago, in words. exact=True gives seconds under a minute rather than "just now"."""
    minutes = int(seconds // 60)
    if minutes < 1 and exact:
        return "%d s ago" % max(0, int(seconds))
    if minutes < 1:
        return "just now"
    if minutes < 120:
        return "%d min ago" % minutes
    if minutes < 48 * 60:
        return "%d hours ago" % (minutes // 60)
    return "%d days ago" % (minutes // 1440)


def _nest(lines: list[str]) -> list[str]:
    """Move menu lines one submenu level down. A separator "---" becomes "-----"."""
    return ["--" + line for line in lines]


def _pct(value: int | None) -> str:
    return ", %d%% of memory in use" % value if value is not None else ""


def _nonempty(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False
