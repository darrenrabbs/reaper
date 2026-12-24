"""The plan: how to get the disk back down to TARGET_USED_PCT.

Puts everything Mac Reaper knows about in one ordered list: what comes back by itself
first, then restarting (swap files are deleted when the Mac restarts), then what needs a
reinstall or loses data, then big folders only you can judge. Sizes are what deleting
really frees. The list stops once the target is reached.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from . import diskmap, space
from .copies import HOLDER as COPY_HOLDER
from .settings import Settings
from .state import State
from .system import Disk

MIN_FOLDER_KB = 2 * 1048576
SKIP_FOLDERS = (".photoslibrary", ".app")


# Suggestions only their own app can clear: shown after the plan, never counted in it.
APP_ONLY = {"claude"}


@dataclass
class Step:
    label: str
    kb: int
    group: str          # safe, restart, check, yours (deleted after an "Are you sure?") or look (shown in Finder)
    args: tuple = ()    # arguments for this program's action
    reveal: str = ""    # or a path to show in Finder


def needed_kb(disk: Disk, target_pct: int) -> int:
    """KB to free to bring the disk to target_pct full; 0 when it already is."""
    if not disk.ok or target_pct <= 0:
        return 0
    allowed_used = disk.total_kb * target_pct // 100
    return max(0, (disk.total_kb - disk.free_kb) - allowed_used)


def pct_after(disk: Disk, freed_kb: int) -> int:
    used = max(0, disk.total_kb - disk.free_kb - freed_kb)
    return used * 100 // disk.total_kb if disk.total_kb else 0


CONTAINERS = ("Documents", "Desktop", "Downloads")
PRIVATE = ("Library", "Pictures", "Music", "Public", "Applications")   # managed by apps, never suggested


def big_folders(current: dict, home: Path, covered: list[str], containers: list[str] = ()) -> list[tuple[str, int]]:
    """Your biggest folders (outside Library and hidden folders), sized by what is their own.
    A folder in your home folder is listed as one, except folders that hold many separate
    things (your projects folders, Documents, Desktop, Downloads, a folder of copies), whose
    biggest folders are listed instead. Anything a suggestion covers is left out."""
    sizes = current.get("sizes") or {}
    own = current.get("own") or {}
    prefix = str(home) + "/"
    holders = {str(home / c) for c in CONTAINERS} | set(containers)

    def size(path):
        return own.get(path, sizes.get(path, 0))

    def usable(path):
        rel = path[len(prefix):]
        return not (rel.startswith(".") or "/." in rel or rel.split("/")[0] in PRIVATE or path.endswith(SKIP_FOLDERS)
                    or any(path == c or path.startswith(c + "/") or c.startswith(path + "/") for c in covered))

    found = []
    for path in sizes:
        if not path.startswith(prefix) or "/" in path[len(prefix):] or sizes[path] < MIN_FOLDER_KB:
            continue
        if path in holders or COPY_HOLDER.search(os.path.basename(path)):
            picks = [k for k, _ in diskmap.children(sizes, path)]
        else:
            picks = [path]
        found += [(k, size(k)) for k in picks if size(k) >= MIN_FOLDER_KB and usable(k)]
    return sorted(found, key=lambda pk: -pk[1])


def steps(s: Settings, state: State, disk: Disk, swap_mb: int, home: Path) -> list[Step]:
    """Every step Mac Reaper can offer, in the order to take them."""
    _, items = space.load(state)
    out: list[Step] = []
    safe_kb, safe_n = state.sum_class("auto") if _nonempty(state.candidates_file) else (0, 0)
    if safe_kb > 0:
        out.append(Step("Routine clean-up: caches of closed apps, Homebrew, simulators", safe_kb, "safe", ("--clean-safe",)))
    out += [Step(x.label, x.kb, "safe", ("--free", x.id)) for x in items if space.safety(x) == "safe" and x.kb > 0]
    if swap_mb >= 512:
        out.append(Step("Restart the Mac · swap files are deleted when it restarts", swap_mb * 1024, "restart", ("--restart",)))
    ask_kb, _ = state.sum_class("confirm") if _nonempty(state.candidates_file) else (0, 0)
    if ask_kb > 0:
        out.append(Step("Caches of apps that are open now", ask_kb, "check", ("--approve-all",)))
    out += [Step(x.label, x.kb, "check", ("--free", x.id)) for x in items if space.safety(x) == "check" and x.kb > 0]
    looks = [Step(x.label, x.kb, "yours", ("--delete", x.paths[0])) if x.id.startswith("file:") and x.paths
             else Step(x.label, x.kb, "look", ("--free", x.id))
             for x in items if space.safety(x) == "look" and x.kb > 0 and x.id not in APP_ONLY]
    covered = [p for x in items for p in x.paths]
    roots = [str(p) for p in space.expand_dirs(s.PROJECT_DIRS, home)]
    looks += [Step("%s · your folder" % diskmap.label_of(p, home), kb, "yours", ("--delete", p))
              for p, kb in big_folders(diskmap.load(state), home, covered, roots)]
    out += sorted(looks, key=lambda st: -st.kb)
    return out


def not_counted(state: State) -> list[space.Suggestion]:
    """Big things the plan leaves out because only their own app can clear them."""
    _, items = space.load(state)
    return [x for x in items if x.id in APP_ONLY and x.kb > 0]


def to_target(s: Settings, state: State, disk: Disk, swap_mb: int, home: Path,
              limit: int = 10) -> tuple[int, list[Step], bool]:
    """(KB still to free, the steps that get there, whether they reach the target)."""
    need = needed_kb(disk, s.TARGET_USED_PCT)
    if not need:
        return 0, [], True
    picked, total = [], 0
    for step in steps(s, state, disk, swap_mb, home):
        picked.append(step)
        total += step.kb
        if total >= need or len(picked) >= limit:
            break
    return need, picked, total >= need


# ---------------------------------------------------------------------- progress

START_FILE = ".plan-start"
WEEK = 7 * 86400


def note_start(state: State, disk: Disk, target_pct: int) -> tuple[int, int] | None:
    """(when, KB used) at the start of this push to the target: the fullest the disk has
    been since the plan appeared. Forgotten once the target is reached or after a week."""
    path = state.dir / START_FILE
    now = int(state.clock())
    used = disk.total_kb - disk.free_kb
    if not needed_kb(disk, target_pct):
        try:
            path.unlink()
        except OSError:
            pass
        return None
    start = None
    try:
        when, kb = path.read_text().split()
        start = (int(when), int(kb))
    except (OSError, ValueError):
        pass
    if start is None or now - start[0] > WEEK or used > start[1]:
        start = (now if start is None or now - start[0] > WEEK else start[0], used)
        try:
            state.dir.mkdir(parents=True, exist_ok=True)
            path.write_text("%d %d\n" % start)
        except OSError:
            pass
    return start


def progress(state: State, disk: Disk, target_pct: int) -> tuple[int, int] | None:
    """(KB freed since the start, KB the whole push needs), or None with no push under way."""
    start = note_start(state, disk, target_pct)
    if start is None:
        return None
    used = disk.total_kb - disk.free_kb
    goal = disk.total_kb * target_pct // 100
    return max(0, start[1] - used), max(1, start[1] - goal)


def bar(done: int, total: int, cells: int = 10) -> str:
    filled = min(cells, done * cells // total) if total else 0
    return "\u25b0" * filled + "\u25b1" * (cells - filled)


def to_go_text(s: Settings, disk: Disk) -> str:
    """For notifications after a delete: where the disk is now against the target."""
    need = needed_kb(disk, s.TARGET_USED_PCT)
    if not disk.ok or s.TARGET_USED_PCT <= 0:
        return ""
    if not need:
        return " Now %d%% full: under your %d%% target." % (disk.pct, s.TARGET_USED_PCT)
    from .fmt import human
    return " Now %d%% full · %s to go to %d%%." % (disk.pct, human(need), s.TARGET_USED_PCT)


def _nonempty(path: Path) -> bool:
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False
