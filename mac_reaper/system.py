"""Reading the Mac: disk, swap, memory pressure and memory by app."""

import os
import re
from pathlib import Path
from typing import NamedTuple

from .runner import Runner
from .settings import Settings
from .state import AppMemory

DATA_VOLUME = "/System/Volumes/Data"


class Disk(NamedTuple):
    total_kb: int
    free_kb: int
    pct: int        # percent used, rounded down as the bash version did

    @property
    def ok(self) -> bool:
        return self.total_kb > 0


def read_disk(runner: Runner, volume: str = DATA_VOLUME) -> Disk:
    """Size and free space of the data volume, from df like the bash version."""
    target = volume if os.path.isdir(volume) else str(Path.home())
    res = runner.run(["df", "-Pk", target], timeout=15)
    total = free = 0
    lines = res.out.splitlines() if res.ok else []
    if len(lines) >= 2:
        cols = lines[1].split()
        if len(cols) >= 4 and cols[1].isdigit() and cols[3].isdigit():
            total, free = int(cols[1]), int(cols[3])
    pct = (total - free) * 100 // total if total > 0 else 0
    return Disk(total, free, pct)


def is_low(disk: Disk, s: Settings) -> bool:
    if disk.free_kb < s.WARN_FREE_GB * 1048576:
        return True
    return s.WARN_USED_PCT > 0 and disk.pct >= s.WARN_USED_PCT


def is_crit(disk: Disk, s: Settings) -> bool:
    return disk.free_kb < s.CRIT_FREE_GB * 1048576


def parse_swapusage(text: str, field: str = "used") -> int | None:
    """MB of swap in use from "total = 7168.00M  used = 6333.25M  free = ...". None if absent.
    field="total" gives the size of the swap files on the disk instead."""
    words = text.split()
    for i, word in enumerate(words[:-2]):
        if word == field and words[i + 1] == "=":
            value = words[i + 2]
            unit, number = value[-1:], value[:-1]
            try:
                mb = float(number)
            except ValueError:
                return None
            if unit == "G":
                mb *= 1024
            elif unit == "K":
                mb /= 1024
            return int(mb)
    return None


def swap_used_mb(runner: Runner) -> int | None:
    res = runner.run(["sysctl", "-n", "vm.swapusage"], timeout=10)
    return parse_swapusage(res.out) if res.ok else None


def swap_files_mb(runner: Runner) -> int | None:
    """MB the swap files take on the disk: what a restart gives back. It is often far more
    than the swap in use, because macOS doesn't shrink the files as memory frees up."""
    res = runner.run(["sysctl", "-n", "vm.swapusage"], timeout=10)
    return parse_swapusage(res.out, "total") if res.ok else None


def pressure_level(runner: Runner) -> int | None:
    """The kernel's memory pressure: 1 normal, 2 warning, 4 critical. None if macOS won't say."""
    res = runner.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], timeout=10)
    digits = "".join(ch for ch in res.out if ch.isdigit()) if res.ok else ""
    return int(digits) if digits else None


def memory_used_pct(runner: Runner) -> int | None:
    """Percent of memory in use, from macOS's own free percentage (memory_pressure)."""
    res = runner.run(["memory_pressure"], timeout=15)
    match = re.search(r"free percentage:\s*(\d+)%", res.out) if res.ok else None
    return 100 - int(match.group(1)) if match else None


def mem_state(swap_mb: int, level: int | None, s: Settings) -> str:
    """fine, tight or critical. The pressure level decides when macOS reports one."""
    if level == 4:
        return "critical"
    if level == 2:
        return "tight"
    if level == 1:
        return "fine"
    if swap_mb >= s.SWAP_CRIT_MB:
        return "critical"
    if swap_mb >= s.SWAP_WARN_MB:
        return "tight"
    return "fine"


# ---------------------------------------------------------------------- memory by app

_TOP_MEM = re.compile(r"^[0-9.]+[BKMG][+-]*$")

# Everything running inside an iOS simulator counts as one entry: its apps can't be quit
# on their own from the Mac, but the simulators can be shut down together.
SIMULATOR = "iOS Simulator"
# The runtime's own processes run from inside its .simruntime; the Mac-side services that
# draw and run the simulators (SimMetalHost, SimRenderServer) run from CoreSimulator.framework,
# and launchd_sim, which shows in ps with no path, is the parent of everything in a simulator.
_SIMULATOR_PATHS = (".simruntime/", "/CoreSimulator/", "/CoreSimulator.framework/")
_SIMULATOR_NAMES = {"launchd_sim"}


def is_simulator(path: str) -> bool:
    return path in _SIMULATOR_NAMES or any(marker in path for marker in _SIMULATOR_PATHS)


def merge_simulator(rows: list[AppMemory]) -> list[AppMemory]:
    """Rows with everything from the iOS simulators added up into one, biggest first."""
    sim = [r for r in rows if r.name == SIMULATOR or is_simulator(r.path)]
    if not sim:
        return rows
    rest = [r for r in rows if r not in sim] + [AppMemory(sum(r.mb for r in sim), SIMULATOR, "-")]
    return sorted(rest, key=lambda r: -r.mb)


def _top_mb(value: str) -> float:
    value = value.rstrip("+-")
    unit, number = value[-1:], value[:-1]
    try:
        x = float(number)
    except ValueError:
        return -1
    return {"G": x * 1024, "M": x, "K": x / 1024, "B": x / 1048576}.get(unit, -1)


def _app_of(command: str) -> tuple[str, str | None]:
    """(name, .app path that can be quit or None) for a process's executable path."""
    if is_simulator(command):
        return SIMULATOR, None
    parts = command.split("/")
    name = parts[-1]
    for i, part in enumerate(parts):
        if part.endswith(".app"):
            name = part[: -len(".app")]
            folder = "/".join(parts[: i + 1])
            quittable = (
                "/Applications/" in folder
                and not folder.startswith("/System/Library/")
                and name != "SwiftBar"
                and '"' not in folder and "|" not in folder
            )
            return name, (folder if quittable else None)
    return name, None


def group_memory(top_out: str, ps_out: str) -> list[AppMemory]:
    """Memory per app, helpers added to their parent .app, biggest first.

    Uses the footprint from top (what Activity Monitor shows). Falls back to resident
    memory from ps when top gave nothing.
    """
    footprint: dict[str, float] = {}
    for line in top_out.splitlines():
        cols = line.split()
        if len(cols) >= 2 and cols[0].isdigit() and _TOP_MEM.match(cols[1]):
            footprint[cols[0]] = _top_mb(cols[1])
    use_top = bool(footprint)

    total: dict[str, float] = {}
    paths: dict[str, str] = {}
    for line in ps_out.splitlines():
        cols = line.split()
        if len(cols) < 3 or not cols[0].isdigit():
            continue
        pid, rss, command = cols[0], cols[1], " ".join(cols[2:])
        name, path = _app_of(command)
        if path:
            paths[name] = path
        if use_top:
            if pid in footprint:
                total[name] = total.get(name, 0) + footprint[pid]
        else:
            try:
                total[name] = total.get(name, 0) + int(rss) / 1024
            except ValueError:
                pass

    rows = [AppMemory(int(mb), name, paths.get(name, "-")) for name, mb in total.items() if mb >= 1]
    rows.sort(key=lambda r: (r.mb, "%d\t%s\t%s" % r), reverse=True)
    return rows


def memory_snapshot(runner: Runner) -> list[AppMemory]:
    ps = runner.run(["ps", "-axo", "pid=,rss=,comm="], timeout=20)
    top = runner.run(["top", "-l", "1", "-stats", "pid,mem"], timeout=20)
    return group_memory(top.out if top.ok else "", ps.out if ps.ok else "")


def top_memory(rows: list[AppMemory], n: int) -> str:
    """"Visual Studio Code 1984 MB, Claude 897 MB, ..." for notifications and --status."""
    return ", ".join("%s %d MB" % (r.name, r.mb) for r in rows[:n])


# ---------------------------------------------------------------------- other checks

def colima_running(runner: Runner) -> str | None:
    """The path of colima if its virtual machine is running, else None."""
    path = runner.which("colima")
    if path and runner.run(["pgrep", "-f", "limactl"], timeout=10).ok:
        return path
    return None


def plugin_dir(runner: Runner) -> str:
    """SwiftBar's plugin folder, or "" if SwiftBar has none yet."""
    res = runner.run(["defaults", "read", "com.ameba.SwiftBar", "PluginDirectory"], timeout=10)
    folder = res.out.strip() if res.ok else ""
    if folder.startswith("~"):
        folder = str(Path.home()) + folder[1:]
    return folder


def schedule_installed(runner: Runner, label: str) -> bool:
    return runner.run(["launchctl", "print", "gui/%d/%s" % (os.getuid(), label)], timeout=10).ok


def ask_to_restart(runner: Runner) -> None:
    """macOS's own "Are you sure you want to restart?" dialog. Nothing happens unless you
    click Restart there, and apps still ask about unsaved work."""
    runner.run(["osascript", "-e", 'tell application "loginwindow" to \u00abevent aevtrrst\u00bb'], timeout=30)
