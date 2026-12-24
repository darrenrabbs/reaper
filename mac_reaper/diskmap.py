"""Where the space goes: what macOS reports per volume, then the biggest folders.

The volume sizes come straight from APFS, so they cost nothing. The folders come from one
du pass per root, three levels deep, and each map is kept so the next scan can say what
grew since a week ago.
"""

import json
import os
import plistlib
import re
from pathlib import Path

from . import clones
from .fmt import clean, human
from .runner import Runner
from .state import State

DEPTH = 3
ROOTS = ("~", "/Applications", "/Library", "/opt/homebrew", "/usr/local")
WEEK = 7 * 86400

ROLE_LABELS = {
    "System": "macOS",
    "Data": "Your files and apps",
    "VM": "Swap and sleep image",
    "Preboot": "macOS startup and recovery",
    "Recovery": "macOS startup and recovery",
    "Update": "macOS updates",
}


# ---------------------------------------------------------------------- volumes

def data_device(runner: Runner) -> str | None:
    """The device of the data volume, such as disk3s5, from df."""
    res = runner.run(["df", "-Pk", "/System/Volumes/Data"], timeout=15)
    lines = res.out.splitlines() if res.ok else []
    if len(lines) >= 2:
        return lines[1].split()[0].replace("/dev/", "")
    return None


def volumes(runner: Runner) -> list[tuple[str, int]]:
    """(label, KB) for each kind of volume in the startup disk's APFS container, biggest first."""
    res = runner.run(["diskutil", "apfs", "list", "-plist"], timeout=30)
    if not res.ok:
        return []
    try:
        data = plistlib.loads(res.out.encode())
    except Exception:
        return []
    device = data_device(runner)
    containers = data.get("Containers", [])
    chosen = None
    for container in containers:
        for vol in container.get("Volumes", []):
            if "Data" in vol.get("Roles", []) and (device is None or vol.get("DeviceIdentifier") == device):
                chosen = container
                break
        if chosen:
            break
    if chosen is None:
        return []
    totals: dict[str, int] = {}
    for vol in chosen.get("Volumes", []):
        roles = vol.get("Roles") or ["Other"]
        label = ROLE_LABELS.get(roles[0], "Other volumes")
        totals[label] = totals.get(label, 0) + int(vol.get("CapacityInUse", 0)) // 1024
    return sorted(((k, v) for k, v in totals.items() if v > 0), key=lambda kv: -kv[1])


def snapshots(runner: Runner) -> list[str]:
    """Dates of the Time Machine snapshots kept on this Mac, oldest first."""
    res = runner.run(["tmutil", "listlocalsnapshots", "/"], timeout=30)
    found = re.findall(r"com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2})-\d{6}", res.out if res.ok else "")
    return sorted(found)


# ---------------------------------------------------------------------- folders

def expand(root: str, home: Path) -> Path:
    return home if root == "~" else Path(root)


def measure(runner: Runner, root: Path, depth: int = DEPTH) -> tuple[dict[str, int], int]:
    """KB of root and every folder up to `depth` levels below it, and how many folders
    couldn't be read (macOS keeps some private, such as Mail and Messages)."""
    res = runner.run(["du", "-k", "-x", "-d", str(depth), str(root)], timeout=600)
    sizes: dict[str, int] = {}
    for line in res.out.splitlines():
        kb, _, path = line.partition("\t")
        if kb.strip().isdigit() and path:
            sizes[path] = int(kb)
    unreadable = res.err.count("Permission denied") + res.err.count("Operation not permitted")
    return sizes, unreadable


def scan(runner: Runner, home: Path, now: float) -> dict:
    sizes: dict[str, int] = {}
    roots: list[str] = []
    unreadable = 0
    for spec in ROOTS:
        root = expand(spec, home)
        if not os.path.isdir(root) or os.path.islink(root):
            continue
        found, denied = measure(runner, root)
        if str(root) in found:
            roots.append(str(root))
            sizes.update(found)
            unreadable += denied
    return {
        "scanned_at": int(now),
        "volumes": volumes(runner),
        "snapshots": snapshots(runner),
        "roots": roots,
        "sizes": sizes,
        "unreadable": unreadable,
        "own": shared_folders(sizes, home),
    }


def shared_folders(sizes: dict[str, int], home: Path, min_kb: int = 1048576, limit: int = 15,
                   budget_sec: float = 30.0, private=None) -> dict[str, int]:
    """For the biggest folders in your home folder (outside Library), the KB that is their
    own, where most of what du counts is shared with clones elsewhere. Folders that share
    little are left out. Deleting such a folder frees only its own part."""
    import time
    prefix = str(home) + "/"
    picked = [p for p, kb in sorted(sizes.items(), key=lambda pk: -pk[1])
              if kb >= min_kb and p.startswith(prefix) and not p.startswith(prefix + "Library")
              and p[len(prefix):].count("/") <= 1][:limit]
    deadline = time.monotonic() + budget_sec
    own: dict[str, int] = {}
    for path in picked:
        left = deadline - time.monotonic()
        if left <= 1:
            break
        kb = clones.private_kb(path, budget_sec=min(20.0, left), private=private)
        if kb is not None and kb < sizes[path] * 0.8 and sizes[path] - kb >= 512 * 1024:
            own[path] = kb
    return own


# ---------------------------------------------------------------------- saving and growth

def load(state: State) -> dict:
    try:
        data = json.loads(state.diskmap_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(state: State, current: dict) -> None:
    """Keep the new map, and a baseline about a week old to measure growth against."""
    old = load(state)
    baseline = old.get("baseline") or {}
    previous = {k: old[k] for k in ("scanned_at", "sizes") if k in old}
    if not baseline and previous:
        baseline = previous
    elif baseline and previous and current["scanned_at"] - baseline.get("scanned_at", 0) > WEEK:
        baseline = previous
    current = dict(current, baseline=baseline)
    state.dir.mkdir(parents=True, exist_ok=True)
    tmp = state.diskmap_file.with_name(state.diskmap_file.name + ".tmp")
    tmp.write_text(json.dumps(current), encoding="utf-8")
    tmp.replace(state.diskmap_file)


def children(sizes: dict[str, int], parent: str) -> list[tuple[str, int]]:
    found = [(p, kb) for p, kb in sizes.items() if os.path.dirname(p) == parent and p != parent]
    return sorted(found, key=lambda pk: -pk[1])


def growth(current: dict, min_kb: int = 512 * 1024, limit: int = 5) -> list[tuple[str, int]]:
    """Folders that grew the most since the baseline, most specific first."""
    base = (current.get("baseline") or {}).get("sizes") or {}
    if not base:
        return []
    sizes = current.get("sizes", {})
    own = current.get("own") or {}
    shared = {q: sizes[q] - kb for q, kb in own.items() if q in sizes}

    def real(path: str, delta: int) -> int:
        """Growth less what new clones add on paper: copies that share data cost nothing."""
        return delta - sum(extra for q, extra in shared.items()
                           if (q == path or q.startswith(path + "/")) and q not in base)

    grew = {p: real(p, kb - base[p]) for p, kb in sizes.items() if p in base}
    picked = []
    for path, delta in sorted(grew.items(), key=lambda pd: -pd[1]):
        if delta < min_kb:
            break
        kids = [grew.get(c, 0) for c, _ in children(sizes, path)]
        if kids and max(kids) >= delta * 0.5:
            continue    # a folder inside explains it better
        picked.append((path, delta))
        if len(picked) >= limit:
            break
    return picked


def label_of(path: str, home: Path) -> str:
    if path == str(home):
        return "Home folder"
    if path.startswith(str(home) + "/"):
        return "~/" + path[len(str(home)) + 1:]
    return path


def menu_lines(current: dict, home: Path, now: float, reveal, min_kb: int = 1048576) -> list[str]:
    """The Where the space goes submenu, one level down from its own line.

    `reveal(path)` gives the SwiftBar action that shows a folder in Finder.
    """
    if not current:
        return []
    out = []
    for label, kb in current.get("volumes", []):
        out.append("%s · %s | size=12" % (label, human(kb)))
    snaps = current.get("snapshots") or []
    if snaps:
        out.append("Time Machine snapshots on this Mac · %d, oldest %s | size=12" % (len(snaps), snaps[0]))
    if out:
        out.append("---")
    sizes = current.get("sizes", {})
    own = current.get("own") or {}

    def tree(path: str, level: int) -> list[str]:
        kids = [(p, kb) for p, kb in children(sizes, path) if kb >= min_kb][:12]
        name = os.path.basename(path) if level else label_of(path, home)
        text = "%s · %s" % (clean(name), human(sizes[path]))
        if path in own:
            text += " · only %s its own, the rest is shared with copies" % human(own[path])
        prefix = "--" * level
        if not kids or '"' in path or "|" in path:
            return ["%s%s | %s" % (prefix, text, reveal(path))]
        lines = ["%s%s | bash=/usr/bin/true terminal=false" % (prefix, text)]
        for kid, _ in kids:
            lines += tree(kid, level + 1)
        return lines

    for root in sorted(current.get("roots", []), key=lambda r: -sizes.get(r, 0)):
        if sizes.get(root, 0) >= min_kb:
            out += tree(root, 0)
    grew = growth(current)
    if grew:
        base_at = current["baseline"]["scanned_at"]
        out.append("---")
        out.append("Grew since the scan %s | size=12" % _days(now - base_at))
        for path, delta in grew:
            note = " · mostly copies that share data" if path in own else ""
            out.append("%s · up %s%s | %s" % (clean(label_of(path, home)), human(delta), note, reveal(path)))
    note = "Measured %s" % _days(now - current.get("scanned_at", now))
    if current.get("unreadable"):
        note += " · %d folders macOS keeps private weren't counted" % current["unreadable"]
    out += ["---", note + " | size=12"]
    return out


def _days(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 2:
        return "just now"
    if minutes < 120:
        return "%d min ago" % minutes
    if minutes < 2880:
        return "%d hours ago" % (minutes // 60)
    return "%d days ago" % (minutes // 1440)
