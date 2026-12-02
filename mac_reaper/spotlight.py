"""Asking Spotlight and Xcode rather than walking folders.

Spotlight already knows every indexed file's size and when it was last opened, so big,
forgotten files and apps can be found in a second. Xcode keeps its own list of simulator
runtimes with their sizes and when each was last used.
"""

import datetime as dt
import json
import os
import re
from pathlib import Path

from .fmt import clean, human
from .runner import Runner

DAY = 86400
# Folders the other parts of the scan already cover, or that hold things that aren't files
# to throw away one by one.
SKIP_PARTS = {"Library", "node_modules", ".venv", "venv", ".git", ".colima", ".ollama", ".vscode", ".cursor",
              ".pyenv", ".nvm", ".gradle", ".m2", ".cargo", ".cache", ".Trash", "go"}
SKIP_BUNDLES = (".app", ".photoslibrary", ".musiclibrary", ".fcpbundle", ".xcarchive", ".logicx", ".tvlibrary")
SF_DATALESS = 0x40000000


def last_used(runner: Runner, path: str) -> float | None:
    """When Spotlight says the item was last opened, or None if it never was or can't say."""
    res = runner.run(["mdls", "-raw", "-name", "kMDItemLastUsedDate", path], timeout=10)
    text = res.out.strip() if res.ok else ""
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z").timestamp()
    except ValueError:
        return None


def _when(ts: float | None, now: float) -> str:
    if ts is None:
        return "never opened"
    days = int((now - ts) // DAY)
    return "last opened %s" % ("today" if days == 0 else "1 day ago" if days == 1 else "%d days ago" % days)


def _skipped(path: str, home: Path) -> bool:
    rel = path[len(str(home)) + 1:] if path.startswith(str(home) + "/") else path
    parts = rel.split("/")
    if any(p in SKIP_PARTS for p in parts[:-1]):
        return True
    return any(p.endswith(SKIP_BUNDLES) for p in parts[:-1]) or '"' in path or "|" in path


def large_files(s, runner: Runner, home: Path, now: float):
    """Big files in the home folder that haven't been opened or changed for a while.
    None when Spotlight can't answer, so the caller can look the slow way."""
    from .space import Suggestion

    min_bytes = s.LARGE_FILE_MB * 1048576
    res = runner.run(["mdfind", "-onlyin", str(home), "kMDItemFSSize > %d" % min_bytes], timeout=60)
    if not res.ok:
        return None
    out = []
    for path in res.out.splitlines():
        if not path.startswith(str(home) + "/") or _skipped(path, home):
            continue
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if not os.path.isfile(path) or os.path.islink(path) or getattr(st, "st_flags", 0) & SF_DATALESS:
            continue
        on_disk = st.st_blocks * 512
        if on_disk < min_bytes or now - st.st_mtime < s.LARGE_FILE_DAYS * DAY:
            continue
        used = last_used(runner, path)
        if used is not None and now - used < s.LARGE_FILE_DAYS * DAY:
            continue
        name, folder = os.path.basename(path), os.path.basename(os.path.dirname(path))
        out.append(Suggestion(
            id="file:%s" % path, kind="reveal", kb=on_disk // 1024, category="files", paths=[path],
            label="%s · in %s" % (clean(name), clean(folder)),
            detail="%s, %s. Shown in Finder: delete it there if you don't need it."
                   % (human(on_disk // 1024), _when(used, now))))
    return out


def idle_apps(s, runner: Runner, now: float, apps_dir: str = "/Applications"):
    """Apps in /Applications not opened for APP_IDLE_DAYS, biggest first."""
    from .space import Suggestion, sizes_kb

    res = runner.run(["mdfind", "-onlyin", apps_dir, "kMDItemContentType == 'com.apple.application-bundle'"], timeout=60)
    if not res.ok:
        return []
    apps = []
    for path in res.out.splitlines():
        parent = os.path.dirname(path)
        if not path.endswith(".app") or ".app/" in parent + "/" or os.path.islink(path):
            continue
        if '"' in path or "|" in path or os.path.basename(path) in ("SwiftBar.app",):
            continue
        used = last_used(runner, path)
        if used is None:
            try:
                if now - os.stat(path).st_mtime < s.APP_IDLE_DAYS * DAY:
                    continue
            except OSError:
                continue
        elif now - used < s.APP_IDLE_DAYS * DAY:
            continue
        apps.append((path, used))
    size = sizes_kb(runner, [Path(p) for p, _ in apps])
    return [Suggestion(
        id="app:%s" % path, kind="reveal", kb=size.get(path, 0), category="apps", paths=[path],
        label="%s · %s" % (clean(os.path.basename(path)[:-4]), _when(used, now)),
        detail="If you don't need it any more, drag it to the Bin from Finder, or use its own "
               "uninstaller if it came with one.") for path, used in apps]


# ---------------------------------------------------------------------- simulator runtimes

_RUNTIME = re.compile(r"^(?P<os>[A-Za-z]+)-(?P<ver>\d+(?:-\d+)*)(?:-(?P<extra>.+))?$")


def runtime_name(identifier: str) -> str:
    short = identifier.rsplit(".", 1)[-1]
    match = _RUNTIME.match(short)
    if not match:
        return short
    name = "%s %s" % (match.group("os"), match.group("ver").replace("-", "."))
    return name + (" (%s)" % match.group("extra") if match.group("extra") else "")


def _iso(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def runtimes(s, runner: Runner, now: float):
    """Simulator runtimes not used for RUNTIME_IDLE_DAYS that Xcode can delete."""
    from .space import Suggestion

    xcrun = runner.which("xcrun")
    if not xcrun:
        return []
    res = runner.run([xcrun, "simctl", "runtime", "list", "-j"], timeout=60)
    try:
        data = json.loads(res.out) if res.ok else {}
    except ValueError:
        return []
    out = []
    for key, rt in (data.items() if isinstance(data, dict) else []):
        if not isinstance(rt, dict) or rt.get("deletable") is False:
            continue
        used = _iso(rt.get("lastUsedAt"))
        if used is not None and now - used < s.RUNTIME_IDLE_DAYS * DAY:
            continue
        ident = rt.get("identifier") or key
        name = runtime_name(rt.get("runtimeIdentifier") or "")
        when = "never used" if used is None else "last used %d days ago" % ((now - used) // DAY)
        out.append(Suggestion(
            id="runtime:%s" % ident, kind="command", kb=int(rt.get("sizeBytes") or 0) // 1024, category="tools",
            label="%s simulator runtime · %s" % (name, when), command=[xcrun, "simctl", "runtime", "delete", ident],
            detail="Xcode downloads it again (several GB) if you pick this iOS version for a simulator."))
    return out
