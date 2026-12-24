"""Find more space: big things the routine clean-up never touches.

Each suggestion says what it costs you and offers one action: delete (folders that can be
rebuilt or reinstalled), run a tool's own command (simulators, colima, Ollama models), or
show in Finder (anything that might be yours to keep). Nothing is deleted without a
confirmation, and every folder is checked again just before it is deleted.
"""

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import clones, copies, dialogs, diskmap, editors, places, spotlight
from .fmt import clean, human
from .runner import Runner
from .settings import Settings
from .state import State

DAY = 86400
SF_DATALESS = 0x40000000   # macOS: the file is in iCloud and not downloaded

# Folders that come back on their own the next time you build or test.
REBUILT = {
    ".build": "Swift build output",
    "DerivedData": "Xcode build data",
    "cdk.out": "CDK output",
    ".next": "Next.js build output",
    ".gradle": "Gradle cache",
    ".pytest_cache": "pytest cache",
    ".mypy_cache": "mypy cache",
    ".ruff_cache": "ruff cache",
    ".tox": "tox environments",
}
# Names that are often build output, but only trusted inside a git repo where none of the
# folder's files are tracked.
AMBIGUOUS = {"build": "build output", "target": "build output"}
# Folders that need a reinstall to come back.
DEPENDENCIES = {"node_modules": "npm install", ".venv": "pip install", "venv": "pip install"}
SET_ASIDE = "_to_delete"
MAX_DEPTH = 5


@dataclass
class Suggestion:
    id: str
    kind: str            # "delete", "command" or "reveal"
    kb: int
    label: str           # menu text
    detail: str          # what it costs; shown in the dialog
    category: str        # "projects", "tools" or "files"
    paths: list[str] = field(default_factory=list)
    command: list[str] = field(default_factory=list)
    grown_kb: int = 0    # growth since the previous scan
    commands: list[list[str]] = field(default_factory=list)   # several commands to run in order
    shared_kb: int = 0   # counted by du but shared with clones elsewhere, so deleting doesn't free it


def safety(x: Suggestion) -> str:
    """safe: comes back by itself, nothing of yours is lost. check: needs a reinstall or a download,
    or loses data such as simulator apps or containers. look: shown in Finder for you to decide."""
    if x.kind == "reveal":
        return "look"
    if x.id.startswith(("build:", "place:")):
        return "safe"
    # editor extensions, simulator runtimes, dependencies, simulators, colima, models: check first
    return "check"


# ---------------------------------------------------------------------- helpers

def expand_dirs(spec: str, home: Path) -> list[Path]:
    found = []
    for part in spec.split(":"):
        part = part.strip()
        if part:
            found.append(Path(str(home) + part[1:]) if part.startswith("~") else Path(part))
    return found


def sizes_kb(runner: Runner, paths: list[Path]) -> dict[str, int]:
    """Disk use of each path in KB, measured with du like the rest of the reaper."""
    found: dict[str, int] = {}
    for i in range(0, len(paths), 50):
        batch = [str(p) for p in paths[i:i + 50]]
        res = runner.run(["du", "-sk"] + batch, timeout=180)
        for line in res.out.splitlines():
            kb, _, path = line.partition("\t")
            if kb.strip().isdigit():
                found[path] = int(kb)
    return found


def newest_mtime(path: Path) -> float:
    """Newest change time of a folder and the things directly inside it."""
    newest = 0.0
    try:
        newest = path.stat(follow_symlinks=False).st_mtime
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    return newest


def days_ago(when: float, now: float) -> int:
    return max(0, int((now - when) // DAY))


def ago(days: int) -> str:
    return "today" if days == 0 else "1 day ago" if days == 1 else "%d days ago" % days


def repo_of(path: Path, root: Path) -> Path | None:
    """The nearest folder above `path`, up to `root`, that is a git repository."""
    for parent in path.parents:
        if (parent / ".git").exists():
            return parent
        if parent == root:
            break
    return None


def project_of(path: Path, root: Path) -> Path:
    repo = repo_of(path, root)
    if repo:
        return repo
    rel = path.relative_to(root)
    return root / rel.parts[0] if len(rel.parts) > 1 else root


def project_idle_days(project: Path, now: float) -> int:
    """Days since anything happened in a project: a commit, a checkout or a changed file at its top."""
    newest = newest_mtime(project)
    for name in (".git/index", ".git/logs/HEAD"):
        try:
            newest = max(newest, (project / name).stat().st_mtime)
        except OSError:
            pass
    return days_ago(newest, now)


def has_tracked_files(runner: Runner, repo: Path, folder: Path) -> bool:
    """True if git tracks anything in the folder, or if git can't tell: then it is kept."""
    res = runner.run(["git", "-C", str(repo), "ls-files", "--", str(folder.relative_to(repo))], timeout=30)
    return (not res.ok) or bool(res.out.strip())


def holds_archive(folder: Path) -> bool:
    """True for anything that looks like a release archive: never suggested."""
    if folder.name.startswith("build-archive"):
        return True
    try:
        return any(child.name.endswith(".xcarchive") for child in folder.iterdir())
    except OSError:
        return False


def classify(name: str) -> str | None:
    if name in DEPENDENCIES:
        return "deps"
    if name in REBUILT or name in AMBIGUOUS or (name.startswith("build-") and not name.startswith("build-archive")):
        return "build"
    if name == SET_ASIDE:
        return "aside"
    return None


def describe(name: str) -> str:
    if name in REBUILT:
        return REBUILT[name]
    return AMBIGUOUS.get(name, "build output")


def walk(root: Path):
    """(folder, kind) for every candidate under root, not descending into candidates."""
    for dirpath, dirnames, _ in os.walk(root):
        here = Path(dirpath)
        depth = len(here.relative_to(root).parts)
        keep = []
        for name in dirnames:
            full = here / name
            if name == ".git" or full.is_symlink() or '"' in name or "|" in name:
                continue
            kind = classify(name)
            if kind:
                yield full, kind
            elif depth + 1 < MAX_DEPTH:
                keep.append(name)
        dirnames[:] = keep


def still_deletable(runner: Runner, folder: Path, home: Path, roots: list[Path]) -> str | None:
    """Why a folder must not be deleted now, or None if it is still safe to delete."""
    if os.path.islink(folder) or not os.path.isdir(folder):
        return "it is no longer a folder"
    if os.path.realpath(folder) != str(folder):
        return "its path goes through a link"
    if not str(folder).startswith(str(home) + "/"):
        return "it is outside your home folder"
    root = next((r for r in roots if str(folder).startswith(str(r) + "/")), None)
    if root is None:
        return "it is outside the project folders"
    kind = classify(folder.name) or ("aside" if SET_ASIDE in folder.relative_to(root).parts else None)
    if kind is None:
        return "its name no longer matches"
    if kind == "build" and holds_archive(folder):
        return "it holds a release archive"
    repo = repo_of(folder, root)
    if folder.name in AMBIGUOUS and repo is None:
        return "it isn't in a git repository"
    if repo and has_tracked_files(runner, repo, folder):
        return "git tracks files in it"
    return None


# ---------------------------------------------------------------------- the scan

def project_suggestions(s: Settings, runner: Runner, roots: list[Path], now: float) -> list[Suggestion]:
    builds: dict[Path, list[tuple[Path, int]]] = {}
    deps: list[tuple[Path, Path, int]] = []
    aside: list[tuple[Path, Path]] = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for folder, kind in walk(root):
            repo = repo_of(folder, root)
            if kind == "aside":
                if not (repo and has_tracked_files(runner, repo, folder)):
                    aside.append((folder, root))
                continue
            if folder.name in AMBIGUOUS and repo is None:
                continue
            if kind == "build" and holds_archive(folder):
                continue
            if repo and has_tracked_files(runner, repo, folder):
                continue
            project = project_of(folder, root)
            if kind == "build":
                age = days_ago(newest_mtime(folder), now)
                if age >= s.BUILD_IDLE_DAYS:
                    builds.setdefault(project, []).append((folder, age))
            else:
                idle = project_idle_days(project, now)
                if idle >= s.DEPS_IDLE_DAYS:
                    deps.append((folder, project, idle))

    every = [f for items in builds.values() for f, _ in items] + [f for f, _, _ in deps] + [f for f, _ in aside]
    size = sizes_kb(runner, every)
    out: list[Suggestion] = []
    for project, items in builds.items():
        kb = sum(size.get(str(f), 0) for f, _ in items)
        items.sort(key=lambda item: -size.get(str(item[0]), 0))
        lines = ["%s · %s · built %s" % (f.relative_to(project), human(size.get(str(f), 0)), ago(age)) for f, age in items]
        out.append(Suggestion(
            id="build:%s" % project, kind="delete", kb=kb, category="projects",
            label="%s · build output" % clean(project.name),
            detail="%d %s of build output, rebuilt the next time you build:\n%s"
                   % (len(items), "folder" if len(items) == 1 else "folders", _listing(lines)),
            paths=[str(f) for f, _ in items],
        ))
    for folder, project, idle in deps:
        how = DEPENDENCIES[folder.name]
        out.append(Suggestion(
            id="deps:%s" % folder, kind="delete", kb=size.get(str(folder), 0), category="projects",
            label="%s · %s" % (clean(project.name), clean(str(folder.relative_to(project)))),
            detail="Nothing has changed in %s for %d days. Deleting %s means running %s before you work on it again."
                   % (clean(project.name), idle, folder.name, how),
            paths=[str(folder)],
        ))
    for folder, root in aside:
        out.append(Suggestion(
            id="aside:%s" % folder, kind="delete", kb=size.get(str(folder), 0), category="projects",
            label="%s · set aside to delete" % clean(str(folder.relative_to(root))),
            detail="A folder you, or a tool you ran, moved here to delete later:\n%s" % folder,
            paths=[str(folder)],
        ))
    return out


def tool_suggestions(runner: Runner, home: Path) -> list[Suggestion]:
    out: list[Suggestion] = []
    sims = home / "Library/Developer/CoreSimulator/Devices"
    colima = home / ".colima"
    archives = home / "Library/Developer/Xcode/Archives"
    claude = home / "Library/Application Support/Claude"
    models = home / ".ollama/models"
    size = sizes_kb(runner, [p for p in (sims, colima, archives, claude, models) if os.path.isdir(p)])

    if str(sims) in size:
        if runner.which("xcrun"):
            out.append(Suggestion(
                id="simulators", kind="command", kb=size[str(sims)], category="tools",
                label="iOS simulators", command=["xcrun", "simctl", "delete", "all"],
                detail="Deletes every iOS simulator. Xcode makes new ones the next time you run an app, "
                       "but apps and data installed in the simulators are lost."))
        else:
            out.append(_reveal("simulators", sims, size[str(sims)], "iOS simulators", "tools",
                               "Xcode isn't set up here, so delete simulators in Xcode, Devices and Simulators."))
    if str(colima) in size and runner.which("colima"):
        out.append(Suggestion(
            id="colima", kind="command", kb=size[str(colima)], category="tools",
            label="colima virtual machine", command=["colima", "delete", "-f"],
            detail="Deletes colima's virtual machine with every container and image in it. "
                   "colima start makes a fresh one, and images are downloaded again as you use them."))
    listed = ollama_models(runner) if runner.which("ollama") else []
    for name, kb in listed:
        out.append(Suggestion(
            id="ollama:%s" % name, kind="command", kb=kb, category="tools",
            label="Ollama model %s" % clean(name), command=["ollama", "rm", name],
            detail="Removes the model %s. ollama pull %s downloads it again." % (name, name)))
    if not listed and str(models) in size:
        why = ("Ollama isn't running, so its models can't be listed. Open Ollama and scan again to remove them one by one."
               if runner.which("ollama") else "Ollama isn't installed, but its models are still here.")
        out.append(_reveal("ollama", models, size[str(models)], "Ollama models", "tools", why))
    if str(archives) in size:
        out.append(_reveal("archives", archives, size[str(archives)], "Xcode archives", "tools",
                           "Keep the archives of builds you shipped: they're needed to read crash reports. "
                           "Delete old ones in Xcode, Window, Organizer."))
    if str(claude) in size:
        out.append(_reveal("claude", claude, size[str(claude)], "Claude desktop app data", "tools",
                           "Clear Claude's caches in the Claude app, Settings, Storage. "
                           "Don't delete this folder by hand while the app is installed." + _biggest_inside(runner, claude)))
    return out + places.suggestions(runner, home) + editors.suggestions(runner, home)


def _biggest_inside(runner: Runner, folder: Path, limit: int = 4) -> str:
    """The biggest folders directly inside, as lines for a suggestion's detail."""
    res = runner.run(["du", "-k", "-d", "1", str(folder)], timeout=120)
    rows = []
    for line in res.out.splitlines() if res.ok else []:
        kb, _, path = line.partition("\t")
        if kb.strip().isdigit() and path and path != str(folder):
            rows.append((int(kb), os.path.basename(path)))
    rows = sorted(rows, reverse=True)[:limit]
    return ("\n\nWhat takes the space:\n" + "\n".join("%s · %s" % (clean(n), human(kb)) for kb, n in rows)) if rows else ""


def ollama_models(runner: Runner) -> list[tuple[str, int]]:
    res = runner.run(["ollama", "list"], timeout=30)
    found = []
    for line in res.out.splitlines()[1:] if res.ok else []:
        cols = line.split()
        if len(cols) >= 4:
            try:
                number = float(cols[2])
            except ValueError:
                continue
            unit = {"KB": 1, "MB": 1024, "GB": 1048576, "TB": 1073741824}.get(cols[3].upper())
            if unit:
                found.append((cols[0], int(number * unit)))
    return found


def file_suggestions(s: Settings, home: Path, now: float) -> list[Suggestion]:
    out: list[Suggestion] = []
    min_bytes = s.LARGE_FILE_MB * 1048576
    for folder in expand_dirs(s.LARGE_FILE_DIRS, home):
        try:
            if not os.path.isdir(folder):
                continue
        except OSError:
            continue
        base = len(folder.parts)
        for dirpath, dirnames, filenames in os.walk(folder, onerror=lambda e: None):
            here = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and len(here.parts) - base < 3
                           and not (here / d).is_symlink() and not d.endswith((".app", ".photoslibrary", ".fcpbundle"))]
            for name in filenames:
                path = here / name
                try:
                    st = path.stat(follow_symlinks=False)
                except OSError:
                    continue
                age = days_ago(st.st_mtime, now)
                on_disk = st.st_blocks * 512
                if getattr(st, "st_flags", 0) & SF_DATALESS:
                    on_disk = 0
                if on_disk >= min_bytes and age >= s.LARGE_FILE_DAYS and '"' not in name and "|" not in name:
                    out.append(_reveal("file:%s" % path, path, on_disk // 1024,
                                       "%s · in %s" % (clean(name), clean(folder.name)), "files",
                                       "Last changed %s. Shown in Finder: delete it there if you don't need it." % ago(age)))
    return out


def _reveal(sid: str, path: Path, kb: int, label: str, category: str, detail: str) -> Suggestion:
    return Suggestion(id=sid, kind="reveal", kb=kb, label=label, detail=detail, category=category, paths=[str(path)])


def _listing(lines: list[str], limit: int = 8) -> str:
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append("and %d more" % (len(lines) - limit))
    return "\n".join(shown)


def scan(s: Settings, runner: Runner, home: Path | None = None, now: float | None = None) -> list[Suggestion]:
    home = home or Path.home()
    now = now if now is not None else time.time()
    roots = expand_dirs(s.PROJECT_DIRS, home)
    found: list[Suggestion] = []
    def files():
        found = spotlight.large_files(s, runner, home, now)
        return file_suggestions(s, home, now) if found is None else found

    for part in (lambda: project_suggestions(s, runner, roots, now), lambda: tool_suggestions(runner, home),
                 files, lambda: spotlight.idle_apps(s, runner, now), lambda: spotlight.runtimes(s, runner, now),
                 lambda: copies.suggestions(runner, home)):
        try:
            found += part()
        except OSError:
            pass    # a folder macOS won't let us read: the other parts still count
    found = [x for x in found if x.kb >= s.SUGGEST_MIN_MB * 1024]
    count_clones(found, home)
    found = [x for x in found if x.kb >= s.SUGGEST_MIN_MB * 1024]
    found.sort(key=lambda x: -x.kb)
    return found


CLONE_BUDGET_SEC = 30


def count_clones(items: list[Suggestion], home: Path, budget_sec: float = CLONE_BUDGET_SEC, private=None) -> None:
    """Size each folder suggestion by what deleting it would really free. APFS clones share
    their data with the original, so du counts them in full but deleting them frees little."""
    import time as _time
    deadline = _time.monotonic() + budget_sec
    for x in sorted(items, key=lambda i: -i.kb):
        if x.kind not in ("delete", "reveal") or not x.paths or x.category == "tools":
            continue        # apps, caches and tool folders are rarely copies, and walking them is slow
        if not all(p.startswith(str(home) + "/") and not p.startswith(str(home / "Library") + "/") for p in x.paths):
            continue
        left = deadline - _time.monotonic()
        if left <= 1:
            break
        total = 0
        for path in x.paths:
            kb = clones.private_kb(path, budget_sec=min(20.0, left), private=private)
            if kb is None:
                total = None
                break
            total += kb
        if total is None or total >= x.kb * 0.9 or x.kb - total < 100 * 1024:
            continue
        x.shared_kb = x.kb - total
        x.kb = total
        x.detail += ("\n\n%s of it is shared with copies elsewhere (APFS clones), so deleting it frees about %s."
                     % (human(x.shared_kb), human(total)))


# ---------------------------------------------------------------------- saved results

def note_growth(items: list[Suggestion], previous: list[Suggestion]) -> None:
    """Set grown_kb on each item from its size in the previous scan."""
    before = {x.id: x.kb for x in previous}
    for x in items:
        if x.id in before:
            x.grown_kb = x.kb - before[x.id]
        elif previous:
            x.grown_kb = x.kb       # new since the previous scan, such as a model just downloaded


def save(state: State, items: list[Suggestion], now: float) -> None:
    state.dir.mkdir(parents=True, exist_ok=True)
    tmp = state.suggestions_file.with_name(state.suggestions_file.name + ".tmp")
    tmp.write_text(json.dumps({"scanned_at": int(now), "items": [asdict(x) for x in items]}, indent=1), encoding="utf-8")
    tmp.replace(state.suggestions_file)


def load(state: State) -> tuple[int | None, list[Suggestion]]:
    """(when the last scan ran, its suggestions). (None, []) if there was none."""
    try:
        data = json.loads(state.suggestions_file.read_text(encoding="utf-8"))
        return int(data["scanned_at"]), [Suggestion(**item) for item in data["items"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None, []


# ---------------------------------------------------------------------- actions

def refresh_menu(runner: Runner) -> None:
    """Ask SwiftBar to draw the menu again now, so it shows that a scan started or ended."""
    runner.run(["open", "-g", "swiftbar://refreshplugin?name=mac-reaper"], timeout=10)


def find_space(s: Settings, state: State, runner: Runner, quiet: bool, home: Path | None = None,
               with_map: bool = True) -> list[Suggestion]:
    home = home or Path.home()
    if state.scanning() is not None:
        state.log("find space: a scan is already running")
        return []
    now = state.clock()
    state.start_scan()
    refresh_menu(runner)
    try:
        items = scan(s, runner, home=home, now=now)
        note_growth(items, load(state)[1])
        save(state, items, now)
        if with_map:
            try:
                diskmap.save(state, diskmap.scan(runner, home, now))
            except OSError as exc:
                state.log("find space: could not map the disk: %s" % exc)
    finally:
        state.end_scan()
    refresh_menu(runner)
    total = sum(x.kb for x in items)
    state.log("find space: %d suggestions, %s, took %d s" % (len(items), human(total), max(0, state.clock() - now)))
    if not quiet:
        message = ("Found %s you could free, in %d places. Open the menu's Find more space to review it."
                   % (human(total), len(items))) if items else "Found nothing big to clear."
        dialogs.notify(runner, "Mac Reaper", message)
    return items


def free(s: Settings, state: State, runner: Runner, item_id: str, home: Path | None = None, ask: bool = True) -> int:
    """Carry out one suggestion, after a confirmation unless `ask` is False because the
    user already chose it from the pick list. Returns the KB freed."""
    try:
        return _free(s, state, runner, item_id, home, ask)
    finally:
        if state.busy() is not None:
            state.clear_busy()
            refresh_menu(runner)


ALREADY_GONE = ("is not installed", "not found", "No such file", "does not exist")


def _free(s: Settings, state: State, runner: Runner, item_id: str, home: Path | None, ask: bool) -> int:
    home = home or Path.home()
    _, items = load(state)
    item = next((x for x in items if x.id == item_id), None)
    if item is None:
        state.log("find space: no suggestion %s; scan again" % item_id)
        dialogs.notify(runner, "Mac Reaper", "That suggestion is out of date. Choose Scan again in the menu.")
        return 0

    if item.kind == "reveal":
        message = "%s (%s)\n\n%s" % (item.label, human(item.kb), item.detail)
        if not dialogs.confirm(runner, message, "Show in Finder", s.DIALOG_TIMEOUT_SEC):
            return 0
        runner.run(["open", "-R", item.paths[0]], timeout=15)
        state.log("find space: showed %s in Finder" % item.paths[0])
        return 0

    if item.kind == "delete":
        roots = expand_dirs(s.PROJECT_DIRS, home)
        ok_paths, refused = [], []
        for path in item.paths:
            if item.id.startswith(("place:", "workspaces:")):
                why = places.still_deletable(Path(path), home, runner)
            elif item.id.startswith("copies:"):
                why = copies.still_deletable(Path(path), home, item.id)
            else:
                why = still_deletable(runner, Path(path), home, roots)
            (refused if why else ok_paths).append((path, why))
        if not ok_paths:
            why = refused[0][1] if refused else "nothing listed"
            state.log("find space: nothing deleted for %s: %s" % (item.label, why))
            dialogs.notify(runner, "Mac Reaper", "Left %s alone: %s. Scan again to see it as it is now." % (item.label, why))
            _drop(state, item_id)
            return 0
        message = "Delete %s (%s)?\n\n%s" % (item.label, human(item.kb), item.detail)
        if refused:
            message += "\n\nThese will be kept, because they changed since the scan:\n%s" % "\n".join(
                "\u2022 %s: %s" % (p, why) for p, why in refused[:5])
            ask = True      # unsure about part of it: always ask
        if ask and not dialogs.confirm(runner, message, "Delete", s.DIALOG_TIMEOUT_SEC):
            state.log("find space: not deleted (you said not now): %s" % item.label)
            return 0
        from .system import read_disk
        state.set_busy("Deleting %s" % item.label)
        refresh_menu(runner)
        size = sizes_kb(runner, [Path(p) for p, _ in ok_paths])
        before = read_disk(runner)
        counted = 0
        for path, _ in ok_paths:
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.unlink(path)
                counted += size.get(path, 0)
            except OSError as exc:
                state.log("find space: could not delete %s: %s" % (path, exc))
        for path, why in refused:
            state.log("find space: kept %s because %s" % (path, why))
        freed = really_freed(runner, before, counted)
        if freed < counted // 2 and counted - freed >= 100 * 1024:
            state.log("find space: %s counted %s but the disk gained %s; the rest may be shared with "
                      "copies (APFS clones), kept by a Time Machine snapshot, or used by something writing at the same time" % (item.label, human(counted), human(freed)))
    else:
        commands = item.commands or [item.command]
        runs = (" ".join(commands[0]) if len(commands) == 1
                else "%s, for each of the %d" % (" ".join(commands[0][:-1]), len(commands)))
        message = "%s (%s)\n\n%s\n\nThis runs: %s" % (item.label, human(item.kb), item.detail, runs)
        if ask and not dialogs.confirm(runner, message, "Run", s.DIALOG_TIMEOUT_SEC):
            state.log("find space: not run (you said not now): %s" % item.label)
            return 0
        from .system import read_disk
        state.set_busy("Removing %s" % item.label)
        refresh_menu(runner)
        before = read_disk(runner).free_kb
        failed = []
        for command in commands:
            res = runner.run(command, timeout=600)
            if not res.ok and any(text in (res.err + res.out) for text in ALREADY_GONE):
                state.log("find space: %s: already gone" % " ".join(command))
                continue
            if not res.ok:
                failed.append(command)
                state.log("find space: %s failed: %s" % (" ".join(command), (res.err or res.out).strip()[:200]))
        freed = max(0, read_disk(runner).free_kb - before)
        if failed:
            dialogs.notify(runner, "Mac Reaper", "%s: %d of %d steps didn't finish. The log has the details."
                           % (item.label, len(failed), len(commands)))
            if len(failed) == len(commands):
                return freed

    state.add_history("approved", freed, "space:" + item.category, item.label)
    state.log("find space: freed %s from %s" % (human(freed), item.label))
    if ask:     # one at a time from the menu: say where that leaves the disk (the pick list sums up itself)
        from . import plan
        from .system import read_disk as _read
        dialogs.notify(runner, "Mac Reaper", "%s · the disk gained %s.%s" % (item.label, human(freed), plan.to_go_text(s, _read(runner))))
    _drop(state, item_id)
    return freed


# ---------------------------------------------------------------------- the pick list

STALE_AFTER = 6 * 3600
MARKS = {"safe": "\u2705", "check": "\u26a0\ufe0f"}


def pick_list(state: State, items: list[Suggestion]) -> tuple[list[str], list[object], int]:
    """(lines to show, what each line does, how many are ticked to start with).

    Safe things come first and start ticked; things that need a reinstall or lose data
    follow, unticked. Things only you can judge are left out: they open in Finder instead.
    """
    entries: list[tuple[str, object]] = []
    safe_kb, safe_n = state.sum_class("auto") if _has_candidates(state) else (0, 0)
    if safe_n:
        entries.append(("safe", ("routine", "--clean-safe", "Routine clean-up: app caches, Homebrew and simulators", safe_kb)))
    for x in items:
        if safety(x) == "safe":
            entries.append(("safe", x))
    ask_kb, ask_n = state.sum_class("confirm") if _has_candidates(state) else (0, 0)
    if ask_n:
        entries.append(("check", ("routine", "--approve-all", "Caches of apps that are open now", ask_kb)))
    for x in items:
        if safety(x) == "check":
            entries.append(("check", x))
    lines, actions = [], []
    for n, (group, what) in enumerate(entries, start=1):
        if isinstance(what, Suggestion):
            label, kb = what.label, what.kb
        else:
            label, kb = what[2], what[3]
        lines.append("%d. %s %s · %s" % (n, MARKS[group], clean(label).replace("\n", " "), human(kb) if kb > 0 else "size unknown"))
        actions.append(what)
    preselected = sum(1 for group, _ in entries if group == "safe")
    return lines, actions, preselected


def _has_candidates(state: State) -> bool:
    try:
        return state.candidates_file.stat().st_size > 0
    except OSError:
        return False


def pick_and_free(s: Settings, state: State, runner: Runner, home: Path | None = None, rescan: bool = True) -> int:
    """Show every suggestion in one list, safe ones ticked; Enter deletes what is ticked."""
    when, items = load(state)
    if rescan and (when is None or state.clock() - when > STALE_AFTER):
        dialogs.notify(runner, "Mac Reaper", "Looking for space first. The list opens in a minute or so.")
        items = find_space(s, state, runner, quiet=True, home=home)
    lines, actions, preselected = pick_list(state, items)
    if not lines:
        dialogs.notify(runner, "Mac Reaper", "Nothing to delete right now. Find more space lists things to look at in Finder.")
        return 0
    total = sum((a.kb if isinstance(a, Suggestion) else a[3]) for a in actions[:preselected])
    prompt = ("Tick what to delete, then press Enter. The \u2705 ones come back by themselves and are ticked "
              "(%s). The \u26a0\ufe0f ones need a reinstall or lose data." % human(total))
    chosen = dialogs.pick(runner, prompt, lines, preselected)
    if not chosen:
        state.log("pick list: nothing chosen")
        return 0
    picked = [actions[lines.index(line)] for line in chosen]
    risky = [a for a in picked if isinstance(a, Suggestion) and safety(a) == "check"
             or not isinstance(a, Suggestion) and a[1] == "--approve-all"]
    if risky:
        names = "\n".join("\u2022 %s" % (a.label if isinstance(a, Suggestion) else a[2]) for a in risky)
        message = "These need a reinstall or lose data:\n\n%s\n\nDelete them along with the rest?" % names
        if not dialogs.confirm(runner, message, "Delete", s.DIALOG_TIMEOUT_SEC):
            state.log("pick list: not deleted (you said not now at the check)")
            return 0
    freed = 0
    script = state.dir / "mac-reaper.sh"
    for action in picked:
        if isinstance(action, Suggestion):
            freed += free(s, state, runner, action.id, home=home, ask=False)
        elif script.is_file():
            flag = action[1]
            state.set_busy("Running the routine clean-up" if flag == "--clean-safe" else "Clearing caches of open apps")
            refresh_menu(runner)
            args = ["/bin/bash", str(script), flag] + (["--yes"] if flag == "--approve-all" else [])
            res = runner.run(args, timeout=900)
            state.clear_busy()
            state.log("pick list: %s %s" % (flag, "done" if res.ok else "failed: " + (res.err or res.out).strip()[:200]))
    state.log("pick list: freed %s from %d items" % (human(freed), len(picked)))
    from . import plan
    from .system import read_disk as _read
    togo = plan.to_go_text(s, _read(runner))
    dialogs.notify(runner, "Mac Reaper", ("Freed %s from %d items." % (human(freed), len(picked)) if freed
                   else "Done. The routine clean-up's results are in the menu's Cleared today.") + togo)
    refresh_menu(runner)
    return freed


PRIVATE_TOP = ("Library", "Pictures", "Music", "Public", "Applications", "Movies", "Documents", "Desktop", "Downloads")


def why_not_delete(path: Path, home: Path, state_dir: Path) -> str | None:
    """Why one of your folders or files must not be deleted from the plan, or None if it may be
    (after you confirm). Only things inside your home folder, never the folders macOS and
    apps manage, never a link, never Mac Reaper's own folder."""
    try:
        rel = path.relative_to(home)
    except ValueError:
        return "it is outside your home folder"
    if not rel.parts or rel.parts[0].startswith("."):
        return "it is your home folder or a hidden folder"
    if len(rel.parts) == 1 and rel.parts[0] in PRIVATE_TOP:
        return "macOS manages that folder"
    if rel.parts[0] in ("Library",) or rel.parts[0] in ("Pictures", "Music", "Applications") or path.suffix in (".photoslibrary", ".app"):
        return "an app manages it"
    if os.path.islink(path) or not os.path.lexists(path):
        return "it is no longer there"
    if os.path.realpath(path) != str(path):
        return "its path goes through a link"
    if str(state_dir) == str(path) or str(state_dir).startswith(str(path) + "/"):
        return "it holds Mac Reaper's own files"
    return None


def delete_path(s: Settings, state: State, runner: Runner, path: str, home: Path | None = None) -> int:
    """Delete one of your folders or files from the plan, after an "Are you sure?". Returns
    the KB the disk gained."""
    home = home or Path.home()
    target = Path(path)
    why = why_not_delete(target, home, state.dir)
    if why:
        state.log("find space: didn't delete %s: %s" % (path, why))
        dialogs.notify(runner, "Mac Reaper", "Didn't delete %s: %s." % (target.name, why))
        return 0
    counted = sizes_kb(runner, [target]).get(str(target), 0)
    own = clones.private_kb(target, budget_sec=30)
    frees = own if own is not None else counted
    where = "~/" + str(target.relative_to(home))
    message = ("Are you sure?\n\nDelete %s for good? It frees about %s. It isn't moved to the Bin and "
               "can't be undone." % (where, human(frees)))
    if own is not None and counted - own >= 100 * 1024:
        message += " (%s of what it holds is shared with copies elsewhere, so that part stays.)" % human(counted - own)
    if target.is_dir() and (target / ".git").exists():
        res = runner.run(["git", "-C", str(target), "status", "--porcelain"], timeout=30)
        message += ("\n\nIt's a git repository with changes that aren't committed: they'll be lost."
                    if res.ok and res.out.strip() else
                    "\n\nIt's a git repository: anything not pushed is lost.")
    if not dialogs.confirm(runner, message, "Delete", s.DIALOG_TIMEOUT_SEC):
        state.log("find space: not deleted (you said not now): %s" % where)
        return 0
    state.set_busy("Deleting %s" % where)
    refresh_menu(runner)
    from .system import read_disk
    before = read_disk(runner)
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        state.log("find space: could not delete %s: %s" % (where, exc))
    finally:
        state.clear_busy()
    freed = really_freed(runner, before, frees)
    state.add_history("approved", freed, "space:yours", where)
    state.log("find space: freed %s from %s" % (human(freed), where))
    from . import plan
    from .system import read_disk as _read
    dialogs.notify(runner, "Mac Reaper", "Deleted %s · the disk gained %s.%s" % (where, human(freed), plan.to_go_text(s, _read(runner))))
    _drop_paths(state, str(target))
    refresh_menu(runner)
    return freed


def _drop_paths(state: State, path: str) -> None:
    """Forget suggestions for a path that was just deleted."""
    when, items = load(state)
    if when is not None:
        save(state, [x for x in items if not any(p == path or p.startswith(path + "/") for p in x.paths)], when)


def really_freed(runner: Runner, before, counted_kb: int) -> int:
    """KB the disk gained, from free space before and after, rather than what du counted.
    Falls back to the count when free space can't be read."""
    from .system import read_disk
    after = read_disk(runner)
    if not (before.ok and after.ok):
        return counted_kb
    return max(0, after.free_kb - before.free_kb)


def _drop(state: State, item_id: str) -> None:
    when, items = load(state)
    if when is not None:
        save(state, [x for x in items if x.id != item_id], when)
