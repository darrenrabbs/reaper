"""The SwiftBar menu and the --status text. Wording matches the bash version.

Menu actions run this program with the Python interpreter as the command, so a menu
click never depends on the script file being marked executable.
"""

from pathlib import Path

from . import system
from .fmt import clean, gb, human
from .icon import ICON
from .runner import Runner
from .settings import Settings
from .state import State

LABEL = "local.mac-reaper"
PLUGIN_NAME = "mac-reaper.1m.sh"


def _param(value: str) -> str:
    value = clean(value)
    return '"%s"' % value if (" " in value or not value) else value


class Menu:
    def __init__(self, settings: Settings, state: State, runner: Runner, python: str, entry: str):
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

    def render(self) -> list[str]:
        s, state = self.s, self.state
        disk = system.read_disk(self.runner)
        swap = system.swap_used_mb(self.runner) or 0
        today, week, ever = state.totals()
        snoozed, until = state.snooze()
        out: list[str] = []

        title = "%d%%" % disk.pct
        if today >= 102400:
            title += "  ↓" + human(today)
        if snoozed:
            title += "  zz"
        color = ""
        if system.is_crit(disk, s):
            color = " color=#FF453A"
        elif system.is_low(disk, s):
            color = " color=#FF9F0A"
        out.append("%s | templateImage=%s%s" % (title, ICON, color))
        out.append("---")
        out.append("Disk %d%% full · %s GB free of %s GB | %s"
                   % (disk.pct, gb(disk.free_kb), gb(disk.total_kb), self.act("--report")))

        mem = system.mem_state(swap, system.pressure_level(self.runner), s)
        if mem == "fine" and swap >= s.SWAP_WARN_MB:
            out.append("Memory fine now · %s still in swap | %s" % (human(swap * 1024), self.act("--report")))
        else:
            out.append("Memory %s · swap %s | %s" % (mem, human(swap * 1024), self.act("--report")))
        for row in state.memory()[:6]:
            label = "%s · %s" % (clean(row.name), human(row.mb * 1024))
            if row.path.startswith("/") and row.path.endswith(".app"):
                out.append("--%s · quit… | %s" % (label, self.act("--app", row.path)))
            else:
                out.append("--" + label)
        colima = system.colima_running(self.runner)
        if colima:
            out.append('--Stop colima to free memory | bash=%s param1=stop terminal=false refresh=true' % _param(colima))

        out.append("---")
        out.append("Cleared today %s · 7 days %s · all time %s | %s"
                   % (human(today), human(week), human(ever), self.act("--report")))
        history = state.history()
        if history:
            for row in reversed(history[-12:]):
                out.append("--%s · %s · %s" % (row.when, row.label, human(row.kb)))
        else:
            out.append("--Nothing cleared yet")
        out.append("---")

        if _nonempty(state.candidates_file):
            cands = state.candidates()
            kb, n = state.sum_class("confirm")
            if n:
                out.append("Needs your OK · %s | size=12" % human(kb))
                for c in cands:
                    if c.cls == "confirm":
                        out.append("%s · %s · %s | %s" % (c.label, human(c.kb), c.reason, self.act("--approve", c.id)))
                out.append("Clear all of these… | %s" % self.act("--approve-all"))
                out.append("---")
            kb, n = state.sum_class("auto")
            if n:
                out.append("Safe to clear · %s | size=12" % human(kb))
                commands = 0
                for c in cands:
                    if c.cls != "auto":
                        continue
                    if c.kb < 0:
                        commands += 1
                        continue
                    out.append("%s · %s | %s" % (c.label, human(c.kb), self.act("--approve", c.id)))
                if commands:
                    out.append("Clear all safe items now, plus %d clean-up commands | %s" % (commands, self.act("--clean-safe")))
                else:
                    out.append("Clear all safe items now | %s" % self.act("--clean-safe"))
                out.append("---")
        else:
            out.append("Nothing to clear right now")
            out.append("---")

        if snoozed:
            out.append("Warnings snoozed until %s · click to resume | %s" % (until, self.act("--snooze", "0")))
        else:
            out.append("Snooze warnings")
            out.append("--For 1 hour | %s" % self.act("--snooze", "60"))
            out.append("--For 4 hours | %s" % self.act("--snooze", "240"))
            out.append("--For 24 hours | %s" % self.act("--snooze", "1440"))
        last = state.stamp("check")
        if last is not None:
            age = int((state.clock() - last) // 60)
            if age < 1:
                out.append("Last background check just now | size=12")
            elif age < 120:
                out.append("Last background check %d min ago | size=12" % age)
            else:
                out.append("Last background check %d hours ago | size=12" % (age // 60))
        out.append("---")
        out.append("Full report | %s" % self.act("--report"))
        out.append("Rescan now | %s" % self.act("--scan"))
        out.append('Settings | bash=/usr/bin/open param1=-t param2=%s terminal=false' % _param(str(state.config_file)))
        out.append('Log | bash=/usr/bin/open param1=-t param2=%s terminal=false' % _param(str(state.log_file)))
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
            "Memory:     %s (pressure %s), swap %s MB"
            % (system.mem_state(swap or 0, level, s), level if level is not None else "unknown",
               swap if swap is not None else "?"),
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
        tail = state.log_tail(6)
        if state.log_file.exists():
            out.append("--- last log lines ---")
            out.extend(tail)
        return out


def _nonempty(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False
