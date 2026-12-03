"""The files in ~/.mac-reaper. Formats and columns match the bash version."""

import datetime as dt
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple


class Candidate(NamedTuple):
    """Something that could be cleared. kb is -1 when the size is unknown."""
    id: str
    cls: str        # "auto" (safe) or "confirm" (needs your OK)
    kb: int
    label: str
    reason: str     # "-" when there is none


class Cleared(NamedTuple):
    """A row of history.tsv: something that was deleted."""
    when: str       # "YYYY-MM-DD HH:MM"
    how: str        # auto, approved or manual
    kb: int
    id: str
    label: str


class AppMemory(NamedTuple):
    """A row of memory.tsv. path is the .app to quit, or "-" when it can't be quit."""
    mb: int
    name: str
    path: str


def _int(text: str, default: int = 0) -> int:
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _rows(path: Path) -> list[list[str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line.split("\t") for line in text.splitlines() if line]


class State:
    def __init__(self, directory: Path, clock: Callable[[], float] = time.time):
        self.dir = Path(directory)
        self.clock = clock
        self.log_file = self.dir / "reaper.log"
        self.candidates_file = self.dir / "candidates.tsv"
        self.caches_file = self.dir / "caches.tsv"
        self.history_file = self.dir / "history.tsv"
        self.memory_file = self.dir / "memory.tsv"
        self.large_file = self.dir / "large.tsv"
        self.snooze_file = self.dir / ".snooze"
        self.report_file = self.dir / "report.html"
        self.config_file = self.dir / "config"
        self.suggestions_file = self.dir / "suggestions.json"
        self.disk_file = self.dir / "disk.tsv"
        self.scanning_file = self.dir / ".scanning"
        self.busy_file = self.dir / ".busy"
        self.watch_file = self.dir / ".watch-last"
        self.diskmap_file = self.dir / "diskmap.json"
        self.apps_file = self.dir / "apps.json"

    def now(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.clock())

    # ------------------------------------------------------------------ log

    def log(self, message: str, echo: bool | None = None) -> None:
        line = "%s %s" % (self.now().strftime("%Y-%m-%d %H:%M:%S"), message)
        if echo if echo is not None else sys.stdout.isatty():
            print(line)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with self.log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def log_tail(self, n: int) -> list[str]:
        try:
            lines = self.log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        return lines[-n:]

    # ------------------------------------------------------------------ what could be cleared

    def candidates(self) -> list[Candidate]:
        found = []
        for cols in _rows(self.candidates_file):
            cols += [""] * (5 - len(cols))
            found.append(Candidate(cols[0], cols[1], _int(cols[2], -1), cols[3], cols[4] or "-"))
        return found

    def sum_class(self, cls: str) -> tuple[int, int]:
        """(KB of known sizes, number of items) for one class of candidates."""
        items = [c for c in self.candidates() if c.cls == cls]
        return sum(c.kb for c in items if c.kb > 0), len(items)

    # ------------------------------------------------------------------ what was cleared

    def history(self) -> list[Cleared]:
        found = []
        for cols in _rows(self.history_file):
            cols += [""] * (5 - len(cols))
            found.append(Cleared(cols[0], cols[1], _int(cols[2]), cols[3], cols[4]))
        return found

    def add_history(self, how: str, kb: int, item_id: str, label: str) -> None:
        """Record a deletion, as the bash version does: only when something was freed."""
        if kb <= 0:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        row = "%s\t%s\t%d\t%s\t%s\n" % (self.now().strftime("%Y-%m-%d %H:%M"), how, kb, item_id, label)
        with self.history_file.open("a", encoding="utf-8") as fh:
            fh.write(row)

    def totals(self) -> tuple[int, int, int]:
        """KB cleared today, in the last 7 days, and ever."""
        today = self.now().date()
        today_s = today.isoformat()
        cutoff = (today - dt.timedelta(days=7)).isoformat()
        day = week = total = 0
        for row in self.history():
            date = row.when[:10]
            total += row.kb
            if date == today_s:
                day += row.kb
            if date >= cutoff:
                week += row.kb
        return day, week, total

    # ------------------------------------------------------------------ memory by app

    def memory(self) -> list[AppMemory]:
        found = []
        for cols in _rows(self.memory_file):
            cols += [""] * (3 - len(cols))
            found.append(AppMemory(_int(cols[0]), cols[1], cols[2] or "-"))
        return found

    def write_memory(self, rows: list[AppMemory]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.memory_file.with_name(self.memory_file.name + ".tmp")
        tmp.write_text("".join("%d\t%s\t%s\n" % r for r in rows), encoding="utf-8")
        tmp.replace(self.memory_file)

    # ------------------------------------------------------------------ free space over time

    def disk_samples(self) -> list[tuple[int, int, int]]:
        """(time, free KB, swap MB) rows of disk.tsv, oldest first."""
        found = []
        for cols in _rows(self.disk_file):
            if len(cols) >= 3 and all(c.isdigit() for c in cols[:3]):
                found.append((int(cols[0]), int(cols[1]), int(cols[2])))
        return found

    def add_disk_sample(self, free_kb: int, swap_mb: int, every: int = 600, keep: int = 7 * 86400) -> None:
        """Note free space and swap, at most once every `every` seconds. Keeps a week."""
        now = int(self.clock())
        rows = self.disk_samples()
        if free_kb <= 0 or (rows and now - rows[-1][0] < every):
            return
        rows.append((now, free_kb, swap_mb))
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            if rows[0][0] < now - keep - every:
                kept = [r for r in rows if r[0] >= now - keep]
                tmp = self.disk_file.with_name(self.disk_file.name + ".tmp")
                tmp.write_text("".join("%d\t%d\t%d\n" % r for r in kept), encoding="utf-8")
                tmp.replace(self.disk_file)
            else:
                with self.disk_file.open("a", encoding="utf-8") as fh:
                    fh.write("%d\t%d\t%d\n" % rows[-1])
        except OSError:
            pass

    def disk_trend(self, window: int = 3600, at_least: int = 1200) -> tuple[int, int, int] | None:
        """(free KB lost, swap MB gained, minutes) since the oldest sample in the last `window` seconds."""
        rows = self.disk_samples()
        if len(rows) < 2:
            return None
        now, free, swap = rows[-1]
        start = next((r for r in rows if r[0] >= now - window), None)
        if start is None or now - start[0] < at_least:
            return None
        return start[1] - free, swap - start[2], (now - start[0]) // 60

    # ------------------------------------------------------------------ a scan in progress

    def scanning(self, max_age: int = 1800) -> int | None:
        """When the Find more space scan that is running now started, or None if none is."""
        rows = _rows(self.scanning_file)
        if not rows or len(rows[0]) < 2 or not (rows[0][0].isdigit() and rows[0][1].isdigit()):
            return None
        started, pid = int(rows[0][0]), int(rows[0][1])
        if self.clock() - started > max_age:
            return None
        try:
            os.kill(pid, 0)
        except PermissionError:
            pass
        except OSError:
            return None     # the scan was stopped without cleaning up
        return started

    def busy(self, max_age: int = 3600) -> tuple[int, str] | None:
        """(when it started, what it is doing) while Mac Reaper is deleting or stopping something."""
        rows = _rows(self.busy_file)
        if not rows or len(rows[0]) < 3 or not (rows[0][0].isdigit() and rows[0][1].isdigit()):
            return None
        started, pid, text = int(rows[0][0]), int(rows[0][1]), rows[0][2]
        if self.clock() - started > max_age:
            return None
        try:
            os.kill(pid, 0)
        except PermissionError:
            pass
        except OSError:
            return None
        return started, text

    def set_busy(self, text: str) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            clean_text = text.replace("\t", " ").replace("\n", " ")
            self.busy_file.write_text("%d\t%d\t%s\n" % (self.clock(), os.getpid(), clean_text), encoding="utf-8")
        except OSError:
            pass

    def clear_busy(self) -> None:
        try:
            self.busy_file.unlink()
        except OSError:
            pass

    def note_watch(self, result: str) -> None:
        """Remember the watcher's last run, for the menu, without a log line every 30 minutes."""
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.watch_file.write_text("%d\t%s\n" % (self.clock(), result), encoding="utf-8")
        except OSError:
            pass

    def last_watch(self) -> tuple[int, str] | None:
        rows = _rows(self.watch_file)
        if not rows or not rows[0][0].isdigit():
            return None
        return int(rows[0][0]), rows[0][1] if len(rows[0]) > 1 else ""

    def start_scan(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.scanning_file.write_text("%d\t%d\n" % (self.clock(), os.getpid()), encoding="utf-8")

    def end_scan(self) -> None:
        try:
            self.scanning_file.unlink()
        except OSError:
            pass

    # ------------------------------------------------------------------ snooze and stamps

    def snooze(self) -> tuple[bool, str]:
        """(snoozed now, label of when warnings resume)."""
        rows = _rows(self.snooze_file)
        if not rows:
            return False, ""
        end = rows[0][0].strip()
        label = rows[0][1] if len(rows[0]) > 1 else ""
        if not end.isdigit():
            return False, label
        return self.clock() < int(end), label

    def set_stamp(self, kind: str) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / (".stamp-" + kind)).write_text("%d\n" % self.clock())
        except OSError:
            pass

    def stamp(self, kind: str) -> int | None:
        try:
            text = (self.dir / (".stamp-" + kind)).read_text().strip()
        except OSError:
            return None
        return int(text) if text.isdigit() else None
