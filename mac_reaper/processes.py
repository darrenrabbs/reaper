"""Memory by app, with each app's helpers and the background processes it started added in.

Every process knows its parent. Following the parents up to the app that started a
process puts language servers under the editor that runs them, and naming the parts
shows what inside an app uses the memory: "Java (extension) · 900 MB" rather than just
"VS Code · 5.7 GB". Programs started from a terminal stay on their own, and the long-running
ones (dev servers left behind) can be stopped from the menu.
"""

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import dialogs, system
from .fmt import clean, human
from .runner import Runner

SHELLS = {"zsh", "bash", "sh", "fish", "nu", "login", "tmux", "screen", "-zsh", "-bash", "-sh"}
DEV_PROGRAMS = {"node", "python", "python3", "ruby", "java", "deno", "bun", "go", "php", "dotnet", "uvicorn",
                "gunicorn", "flask", "rails", "npm", "pnpm", "yarn", "npx", "vite", "next-server", "tsx", "ts-node",
                "gradle", "mvn", "cargo", "air", "nodemon", "webpack"}
_EXTENSION_ARG = re.compile(r"/\.(?:vscode|cursor|windsurf)/extensions/([^/\s]+)/")
_VERSION_SUFFIX = re.compile(r"-\d+(?:\.\d+)*(?:-[a-z0-9-]+)?$")
VM = "com.apple.Virtualization.VirtualMachine"
# Plain names for macOS processes that show up near the top of the list.
FRIENDLY = {
    "com.apple.WebKit.WebContent": "Web pages in Safari and other apps",
    "com.apple.WebKit.GPU": "Web page graphics in Safari and other apps",
    "fileproviderd": "iCloud Drive and cloud folders (fileproviderd)",
    "WindowServer": "WindowServer (draws the screen)",
    "mds_stores": "Spotlight indexing (mds_stores)",
    "photoanalysisd": "Photos analysis (photoanalysisd)",
    "kernel_task": "macOS kernel",
}


@dataclass
class Proc:
    pid: int
    ppid: int
    mb: float
    comm: str
    args: str
    age: int        # seconds since it started


@dataclass
class App:
    name: str
    mb: int
    path: str                                   # the .app to quit, or "-"
    parts: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class DevProcess:
    pid: int
    started: int    # seconds since 1970, to check it's still the same process before stopping it
    program: str
    project: str
    mb: int
    age: int


# ---------------------------------------------------------------------- reading ps and top

def parse_etime(text: str) -> int:
    """Seconds from ps's elapsed time: [[dd-]hh:]mm:ss."""
    days, _, rest = text.strip().rpartition("-")
    parts = [int(p) for p in rest.split(":") if p.isdigit()]
    while len(parts) < 3:
        parts.insert(0, 0)
    return (int(days) if days.isdigit() else 0) * 86400 + parts[-3] * 3600 + parts[-2] * 60 + parts[-1]


def read(runner: Runner) -> dict[int, Proc]:
    ps = runner.run(["ps", "-axo", "pid=,ppid=,rss=,etime=,comm="], timeout=20)
    args = runner.run(["ps", "-axo", "pid=,args="], timeout=20)
    top = runner.run(["top", "-l", "1", "-stats", "pid,mem"], timeout=20)
    footprint: dict[int, float] = {}
    for line in (top.out if top.ok else "").splitlines():
        cols = line.split()
        if len(cols) >= 2 and cols[0].isdigit() and system._TOP_MEM.match(cols[1]):
            footprint[int(cols[0])] = system._top_mb(cols[1])
    arg_of: dict[int, str] = {}
    for line in (args.out if args.ok else "").splitlines():
        pid, _, rest = line.strip().partition(" ")
        if pid.isdigit():
            arg_of[int(pid)] = rest.strip()
    procs: dict[int, Proc] = {}
    for line in (ps.out if ps.ok else "").splitlines():
        cols = line.split(None, 4)
        if len(cols) < 5 or not (cols[0].isdigit() and cols[1].isdigit()):
            continue
        pid = int(cols[0])
        rss = int(cols[2]) / 1024 if cols[2].isdigit() else 0
        mb = footprint.get(pid, rss if not footprint else 0)
        procs[pid] = Proc(pid, int(cols[1]), mb, cols[4], arg_of.get(pid, cols[4]), parse_etime(cols[3]))
    return procs


# ---------------------------------------------------------------------- who owns what

def is_app(comm: str) -> bool:
    """True for a process inside a real app, not a framework's helper bundle such as Python.app."""
    if ".app/" not in comm:
        return False
    return ".framework/" not in comm.split(".app/")[0]


def _part_label(proc: Proc, app_name: str, app_path: str | None, names: dict[str, str]) -> str:
    match = _EXTENSION_ARG.search(proc.args)
    if match:
        folder = match.group(1)
        return "%s (extension)" % names.get(folder, _VERSION_SUFFIX.sub("", folder))
    base = os.path.basename(proc.comm)
    lowered = base.lower()
    if "(renderer)" in lowered:
        return "windows and tabs"
    if "(plugin)" in lowered:
        return "extensions"
    if "(gpu)" in lowered:
        return "graphics"
    if app_path and proc.comm.startswith(app_path + "/Contents/MacOS/"):
        return "main"
    if lowered.endswith(" helper"):
        return "background helpers"
    return base


def extension_names(home: Path) -> dict[str, str]:
    """Extension folder name -> display name, for the editors' extension folders."""
    names: dict[str, str] = {}
    for rel in (".vscode/extensions", ".cursor/extensions", ".windsurf/extensions"):
        folder = home / rel
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            try:
                with open(os.path.join(entry.path, "package.json"), encoding="utf-8") as fh:
                    package = json.load(fh)
            except (OSError, ValueError):
                continue
            name = package.get("displayName") or package.get("name") or entry.name
            names[entry.name] = (package.get("name") or entry.name) if name.startswith("%") else name
    return names


def owner(procs: dict[int, Proc], proc: Proc) -> tuple[str, str | None] | None:
    """(app name, .app path or None) of the app this process belongs to, or None when it was
    started from a terminal or by macOS itself."""
    if system.is_simulator(proc.comm):
        return system.SIMULATOR, None
    if is_app(proc.comm):
        return system._app_of(proc.comm)
    seen = set()
    parent = procs.get(proc.ppid)
    while parent and parent.pid > 1 and parent.pid not in seen:
        seen.add(parent.pid)
        if os.path.basename(parent.comm) in SHELLS:
            return None
        if system.is_simulator(parent.comm):
            return system.SIMULATOR, None
        if is_app(parent.comm):
            return system._app_of(parent.comm)
        parent = procs.get(parent.ppid)
    return None


def group(procs: dict[int, Proc], names: dict[str, str], dev_hours: int) -> tuple[list[App], list[Proc]]:
    """Apps with their parts, biggest first, and long-running programs started from a terminal."""
    apps: dict[str, App] = {}
    parts: dict[str, dict[str, float]] = {}
    totals: dict[str, float] = {}
    dev: list[Proc] = []
    vm_owner = _vm_owner(procs)
    for proc in procs.values():
        if proc.mb <= 0:
            continue
        found = owner(procs, proc)
        if found is None:
            base = os.path.basename(proc.comm)
            name = vm_owner if base == VM and vm_owner else FRIENDLY.get(base, base)
            path = None
            program = base.lower().rstrip("0123456789.")
            if (program in DEV_PROGRAMS or base.lower() in DEV_PROGRAMS) and _from_terminal(procs, proc) \
                    and proc.age >= dev_hours * 3600:
                dev.append(proc)
        else:
            name, path = found
        app = apps.setdefault(name, App(name, 0, "-"))
        if path:
            app.path = path
        totals[name] = totals.get(name, 0) + proc.mb
        if found is not None and name != system.SIMULATOR:
            label = _part_label(proc, name, path, names)
            parts.setdefault(name, {})
            parts[name][label] = parts[name].get(label, 0) + proc.mb
    rows = []
    for name, app in apps.items():
        app.mb = int(totals[name])
        if app.mb < 1:
            continue
        shown = sorted(((label, int(mb)) for label, mb in parts.get(name, {}).items() if mb >= 50),
                       key=lambda lm: -lm[1])
        app.parts = shown[:8] if len(shown) >= 2 else []
        rows.append(app)
    rows.sort(key=lambda a: -a.mb)
    return rows, dev


def _from_terminal(procs: dict[int, Proc], proc: Proc) -> bool:
    parent = procs.get(proc.ppid)
    seen = set()
    while parent and parent.pid > 1 and parent.pid not in seen:
        seen.add(parent.pid)
        if os.path.basename(parent.comm) in SHELLS:
            return True
        parent = procs.get(parent.ppid)
    return False


def _vm_owner(procs: dict[int, Proc]) -> str | None:
    """Who a running virtual machine most likely belongs to. macOS starts it on the app's
    behalf, so its parent doesn't say; the tools running beside it do."""
    bases = {os.path.basename(p.comm) for p in procs.values()}
    if "limactl" in bases:
        return "colima virtual machine"
    if any(b.startswith("com.docker") for b in bases):
        return "Docker Desktop virtual machine"
    if "Claude" in bases:
        return "Claude workspace virtual machine"
    return "virtual machine"


def projects(runner: Runner, pids: list[int]) -> dict[int, str]:
    """The folder each process was started in, from lsof."""
    if not pids:
        return {}
    res = runner.run(["lsof", "-a", "-d", "cwd", "-Fn", "-p", ",".join(str(p) for p in pids)], timeout=20)
    found, pid = {}, None
    for line in res.out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            found[pid] = os.path.basename(line[1:]) or line[1:]
    return found


# ---------------------------------------------------------------------- the saved snapshot

def snapshot(runner: Runner, home: Path, now: float, dev_hours: int) -> dict:
    procs = read(runner)
    apps, dev = group(procs, extension_names(home), dev_hours)
    dev = [p for p in dev if p.mb >= 100]
    where = projects(runner, [p.pid for p in dev])
    dev_rows = [DevProcess(p.pid, int(now - p.age), clean(os.path.basename(p.comm)), clean(where.get(p.pid, "")),
                           int(p.mb), p.age) for p in sorted(dev, key=lambda p: -p.mb)[:6]]
    return {"at": int(now), "apps": [asdict(a) for a in apps[:30]], "dev": [asdict(d) for d in dev_rows],
            "booted": boot_time(runner)}


def boot_time(runner: Runner) -> int | None:
    res = runner.run(["sysctl", "-n", "kern.boottime"], timeout=10)
    match = re.search(r"sec = (\d+)", res.out if res.ok else "")
    return int(match.group(1)) if match else None


def load(state, max_age: int | None = None) -> dict:
    try:
        data = json.loads(state.apps_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("at", 0), (int, float)):
        return {}
    if max_age is not None and state.clock() - data.get("at", 0) > max_age:
        return {}
    return data


def refresh(state, runner: Runner, home: Path, dev_hours: int, every: int = 300) -> dict:
    """The snapshot, taken again when the saved one is older than `every` seconds."""
    data = load(state, every)
    if data:
        return data
    data = snapshot(runner, home, state.clock(), dev_hours)
    try:
        state.dir.mkdir(parents=True, exist_ok=True)
        tmp = state.apps_file.with_name(state.apps_file.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(state.apps_file)
    except OSError:
        pass
    return data


def invalidate(state) -> None:
    """Forget the snapshot, so the next menu takes a fresh one."""
    try:
        state.apps_file.unlink()
    except OSError:
        pass


def running(runner: Runner) -> tuple[list[str], set[int]] | None:
    """Every running executable path and process id, or None if ps can't say."""
    res = runner.run(["ps", "-axo", "pid=,comm="], timeout=10)
    if not res.ok:
        return None
    comms, pids = [], set()
    for line in res.out.splitlines():
        pid, _, comm = line.strip().partition(" ")
        if pid.isdigit():
            pids.add(int(pid))
            comms.append(comm.strip())
    return comms, pids


def still_running(data: dict, runner: Runner) -> dict:
    """The snapshot without the apps and programs that have stopped since it was taken.

    The snapshot is kept for a few minutes because measuring memory takes a moment, but
    an app you just quit shouldn't stay in the menu until then. Checking what is still
    running is one quick ps.
    """
    if not data:
        return data
    now = running(runner)
    if now is None:
        return data
    comms, pids = now

    def alive(app: dict) -> bool:
        path = app.get("path") or "-"
        if path.endswith(".app"):
            return any(c.startswith(path + "/") for c in comms)
        if app.get("name") == system.SIMULATOR:
            return any(system.is_simulator(c) for c in comms)
        if str(app.get("name", "")).endswith("virtual machine"):
            return any(os.path.basename(c) == VM for c in comms)
        return True

    kept = dict(data)
    kept["apps"] = [a for a in data.get("apps", []) if alive(a)]
    kept["dev"] = [d for d in data.get("dev", []) if d.get("pid") in pids]
    return kept


def wait_until_gone(runner: Runner, path: str | None = None, pid: int | None = None,
                    seconds: float = 8, sleep=None) -> bool:
    """Wait for an app (by its .app path) or a process to exit. True once it has."""
    import time
    sleep = sleep or time.sleep
    for _ in range(int(seconds * 2)):
        now = running(runner)
        if now is None:
            return False
        comms, pids = now
        if path and not any(c.startswith(path + "/") for c in comms):
            return True
        if pid is not None and pid not in pids:
            return True
        sleep(0.5)
    return False


def apps_of(data: dict) -> list[App]:
    rows = []
    for a in data.get("apps", []):
        try:
            rows.append(App(a["name"], int(a["mb"]), a.get("path") or "-", [tuple(p) for p in a.get("parts", [])]))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


# ---------------------------------------------------------------------- stopping a dev process

def stop(s, state, runner: Runner, pid: int, started: int) -> bool:
    """Stop a program left running, after checking it's the same one and asking."""
    res = runner.run(["ps", "-o", "etime=,comm=", "-p", str(pid)], timeout=10)
    cols = res.out.split(None, 1) if res.ok else []
    if len(cols) < 2 or abs((state.clock() - parse_etime(cols[0])) - started) > 120:
        state.log("dev process %d: no longer running" % pid)
        dialogs.notify(runner, "Mac Reaper", "That program has already stopped.")
        return False
    program = os.path.basename(cols[1].strip())
    if program.lower().rstrip("0123456789.") not in DEV_PROGRAMS and program.lower() not in DEV_PROGRAMS:
        state.log("dev process %d: is now %s, not stopped" % (pid, program))
        return False
    message = ("Stop %s (process %d)?\n\nIt has been running for %s. Anything it was serving stops; "
               "start it again from its project when you need it." % (program, pid, _long(state.clock() - started)))
    if not dialogs.confirm(runner, message, "Stop", s.DIALOG_TIMEOUT_SEC):
        state.log("dev process %d (%s): not stopped (you said not now)" % (pid, program))
        return False
    done = runner.run(["kill", str(pid)], timeout=10)
    state.log("dev process %d (%s): %s" % (pid, program, "stopped" if done.ok else "could not stop: " + done.err.strip()))
    if done.ok:
        wait_until_gone(runner, pid=pid, seconds=5)
        invalidate(state)
    return done.ok


def _long(seconds: float) -> str:
    hours = int(seconds // 3600)
    if hours >= 48:
        return "%d days" % (hours // 24)
    if hours >= 1:
        return "%d hours" % hours
    return "%d minutes" % (seconds // 60)


def summary(rows: list[App], n: int) -> str:
    return ", ".join("%s %d MB" % (r.name, r.mb) for r in rows[:n])


def human_mb(mb: int) -> str:
    return human(mb * 1024)
