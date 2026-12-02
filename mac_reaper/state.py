"""The files in ~/.mac-reaper. Formats and columns match the bash version."""

import datetime as dt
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

    def stamp(self, kind: str) -> int | None:
        try:
            text = (self.dir / (".stamp-" + kind)).read_text().strip()
        except OSError:
            return None
        return int(text) if text.isdigit() else None
