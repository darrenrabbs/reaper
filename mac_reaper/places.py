"""Known places where developer tools pile things up.

Three kinds of place:

- caches: a folder a tool rebuilds or downloads again. Cleared with the tool's own command
  when it has one, otherwise deleted.
- versions: a folder of versioned copies where only the newest is in use, such as old VS
  Code extension versions or settings of old JetBrains IDEs. The older copies are deleted.
- advice: big folders that may well be in use. Shown in Finder with a line of advice.
- editor data: the caches inside VS Code's and Cursor's own folders, deleted only while the
  editor is closed, and the saved state of folders that no longer exist.

Everything under ~/Library/Caches is left to the routine clean-up, so it isn't listed here.
"""

import json
import os
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse
from pathlib import Path

from .fmt import clean, human
from .runner import Runner

# ---------------------------------------------------------------------- the list


@dataclass(frozen=True)
class Cache:
    id: str
    label: str
    paths: tuple[str, ...]          # relative to home
    detail: str
    command: tuple[str, ...] = ()   # the tool's own clean-up command, if it has one
    must_use_command: bool = False  # True when the files can't simply be deleted (Go marks them read-only)
    app: str = ""                   # only deleted while this app is closed: a fragment of its path


@dataclass(frozen=True)
class Versions:
    id: str
    label: str
    root: str                       # relative to home
    pattern: str                    # regex with groups "key" and "ver"
    detail: str
    files: bool = False             # the versions are files rather than folders
    keep_link: str = ""             # never the version this link points at (relative to home)


@dataclass(frozen=True)
class Advice:
    id: str
    label: str
    paths: tuple[str, ...]
    detail: str


CACHES = (
    Cache("uv", "uv package cache", (".cache/uv",),
          "uv downloads packages again as projects need them.", ("uv", "cache", "clean")),
    Cache("pre-commit", "pre-commit hook environments", (".cache/pre-commit",),
          "pre-commit sets the hooks up again the next time it runs.", ("pre-commit", "clean")),
    Cache("gradle", "Gradle caches", (".gradle/caches",),
          "Gradle downloads dependencies again on the next build, so that build is slower."),
    Cache("maven", "Maven repository", (".m2/repository",),
          "Maven downloads dependencies again on the next build, so that build is slower."),
    Cache("cargo", "Cargo registry", (".cargo/registry/cache", ".cargo/registry/src"),
          "Cargo downloads crates again on the next build."),
    Cache("go", "Go module cache", ("go/pkg/mod",),
          "Go downloads modules again on the next build.", ("go", "clean", "-modcache"), must_use_command=True),
    Cache("pnpm", "pnpm store", ("Library/pnpm/store",),
          "Removes packages no project uses any more.", ("pnpm", "store", "prune"), must_use_command=True),
    Cache("bun", "Bun package cache", (".bun/install/cache",),
          "Bun downloads packages again as projects need them.", ("bun", "pm", "cache", "rm")),
    Cache("derived-data", "Xcode DerivedData", ("Library/Developer/Xcode/DerivedData",),
          "Xcode rebuilds it, so the next build of each project is slower."),
    Cache("previews", "Xcode preview simulators", ("Library/Developer/Xcode/UserData/Previews",),
          "Xcode sets SwiftUI previews up again the next time you open one."),
    Cache("sim-caches", "Simulator caches", ("Library/Developer/CoreSimulator/Caches",),
          "The simulators rebuild these caches when they next start."),
)

# Caches inside an Electron editor's own folder. They are rebuilt when the editor starts,
# which is a little slower the first time, and are only deleted while the editor is closed.
_EDITOR_CACHES = ("Cache", "CachedData", "Code Cache", "GPUCache", "CachedExtensionVSIXs",
                  "CachedProfilesData", "DawnGraphiteCache", "DawnWebGPUCache", "Service Worker/CacheStorage")
EDITORS = (("vscode", "VS Code", "Library/Application Support/Code", "/Visual Studio Code.app/"),
           ("cursor", "Cursor", "Library/Application Support/Cursor", "/Cursor.app/"))
CACHES += tuple(
    Cache("%s-caches" % key, "%s caches" % name, tuple("%s/%s" % (root, c) for c in _EDITOR_CACHES),
          "%s rebuilds these caches, compiled code from older versions included, when it next starts, "
          "which takes a little longer the first time. Only deleted while %s is closed." % (name, name),
          app=app)
    for key, name, root, app in EDITORS)

_EXTENSION = r"^(?P<key>.+?)-(?P<ver>\d+(?:\.\d+)*)(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?$"
_IDE = r"^(?P<key>[A-Za-z]+)(?P<ver>\d{4}\.\d+)$"
_DEVICE = r"^(?:(?P<key>\S+,\S+) )?(?P<ver>\d+(?:\.\d+)*) \("

VERSIONS = (
    Versions("vscode-old", "VS Code · old extension versions", ".vscode/extensions", _EXTENSION,
             "Older copies of extensions that VS Code has already updated. Only the newest is used."),
    Versions("cursor-old", "Cursor · old extension versions", ".cursor/extensions", _EXTENSION,
             "Older copies of extensions that Cursor has already updated. Only the newest is used."),
    Versions("windsurf-old", "Windsurf · old extension versions", ".windsurf/extensions", _EXTENSION,
             "Older copies of extensions that Windsurf has already updated. Only the newest is used."),
    Versions("jetbrains-old", "JetBrains · old IDE versions", "Library/Application Support/JetBrains", _IDE,
             "Settings and plugins of IDE versions you've since upgraded from. The new version copied "
             "your settings when it first started."),
    Versions("android-studio-old", "Android Studio · old versions", "Library/Application Support/Google", _IDE,
             "Settings and plugins of Android Studio versions you've since upgraded from."),
    Versions("ios-device-support", "Xcode · old iOS device support", "Library/Developer/Xcode/iOS DeviceSupport",
             _DEVICE, "Debug symbols for iOS versions your devices no longer run. Xcode copies them "
                      "again if you connect a device with that version."),
    Versions("watchos-device-support", "Xcode · old watchOS device support",
             "Library/Developer/Xcode/watchOS DeviceSupport", _DEVICE,
             "Debug symbols for watchOS versions your watch no longer runs."),
    Versions("claude-code-old", "Claude Code · old versions", ".local/share/claude/versions",
             r"^(?P<key>)(?P<ver>\d+\.\d+\.\d+)$",
             "Copies of Claude Code kept after it updated itself. It runs the newest one.",
             files=True, keep_link=".local/bin/claude"),
)

ADVICE = (
    Advice("vscode-extensions", "VS Code extensions", (".vscode/extensions",),
           "Every installed extension takes disk space, and language extensions start their own "
           "background process, which adds to VS Code's memory. Uninstall the ones you don't use "
           "in VS Code, Extensions."),
    Advice("cursor-extensions", "Cursor extensions", (".cursor/extensions",),
           "Every installed extension takes disk space and can add to Cursor's memory. Uninstall "
           "the ones you don't use in Cursor, Extensions."),
    Advice("huggingface", "Hugging Face models", (".cache/huggingface",),
           "Downloaded models and datasets. Delete the ones you no longer use; they download again when needed."),
    Advice("lm-studio", "LM Studio models", (".lmstudio/models", ".cache/lm-studio/models"),
           "Delete models you no longer use in LM Studio, My Models."),
    Advice("pyenv", "pyenv Python versions", (".pyenv/versions",),
           "Remove versions no project uses with: pyenv uninstall VERSION"),
    Advice("nvm", "nvm Node versions", (".nvm/versions/node",),
           "Remove versions no project uses with: nvm uninstall VERSION"),
    Advice("android-sdk", "Android SDK", ("Library/Android/sdk",),
           "Remove old system images and platforms in Android Studio, SDK Manager."),
    Advice("android-avd", "Android emulators", (".android/avd",),
           "Delete emulators you don't use in Android Studio, Device Manager."),
    Advice("docker-desktop", "Docker Desktop data", ("Library/Containers/com.docker.docker",),
           "Clean up in Docker Desktop, Troubleshoot, or run: docker system prune"),
    Advice("iphone-backups", "iPhone backups", ("Library/Application Support/MobileSync/Backup",),
           "Delete old backups in Finder: select your iPhone, then Manage Backups."),
)

# Where some tools put themselves when they aren't on the PATH.
_PROGRAM_DIRS = (".local/bin", ".cargo/bin", ".bun/bin", "Library/pnpm", "go/bin")
_GO_DIRS = ("/usr/local/go/bin",)


# ---------------------------------------------------------------------- helpers

def find_program(runner: Runner, name: str, home: Path) -> str | None:
    found = runner.which(name)
    if found:
        return found
    for folder in [str(home / d) for d in _PROGRAM_DIRS] + list(_GO_DIRS):
        path = os.path.join(folder, name)
        if runner.is_program(path):
            return path
    return None


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def old_versions(root: Path, pattern: str, files: bool = False, keep: str | None = None) -> list[Path]:
    """Folders (or files) in root that have a newer one of the same key beside them, leaving
    out `keep`, the one a link points at."""
    regex = re.compile(pattern)
    groups: dict[str, list[tuple[tuple[int, ...], Path]]] = {}
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for entry in entries:
        if not (entry.is_file(follow_symlinks=False) if files else entry.is_dir(follow_symlinks=False)):
            continue
        if keep and os.path.realpath(entry.path) == keep:
            continue
        match = regex.match(entry.name)
        if match:
            groups.setdefault(match.group("key") or "", []).append((_version(match.group("ver")), Path(entry.path)))
    old: list[Path] = []
    for items in groups.values():
        newest = max(ver for ver, _ in items)
        old.extend(path for ver, path in items if ver < newest)
    return sorted(old)


def _old(v: Versions, home: Path) -> list[Path]:
    keep = os.path.realpath(home / v.keep_link) if v.keep_link and os.path.lexists(home / v.keep_link) else None
    return old_versions(home / v.root, v.pattern, v.files, keep)


def app_running(runner: Runner, app: str) -> bool:
    return bool(app) and runner.run(["pgrep", "-f", app], timeout=10).ok


def gone_workspaces(root: Path) -> list[Path]:
    """Folders in an editor's workspaceStorage whose project folder no longer exists."""
    found = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        target = workspace_target(Path(entry.path))
        if target is not None and not os.path.exists(target):
            found.append(Path(entry.path))
    return sorted(found)


def workspace_target(folder: Path) -> str | None:
    """The local folder or .code-workspace file a workspaceStorage entry belongs to, or None
    for one that isn't local (a remote, a container) or can't be read."""
    try:
        data = json.loads((folder / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    uri = data.get("folder") or data.get("workspace") if isinstance(data, dict) else None
    if not isinstance(uri, str) or not uri.startswith("file://"):
        return None
    path = unquote(urlparse(uri).path)
    return path if path.startswith("/") else None


def _sizes(runner: Runner, paths: list[Path]) -> dict[str, int]:
    from .space import sizes_kb
    return sizes_kb(runner, paths)


# ---------------------------------------------------------------------- the scan

def suggestions(runner: Runner, home: Path):
    """Suggestions for every known place that exists. Sizes come from one batch of du."""
    from .space import Suggestion

    caches = [(c, [home / p for p in c.paths if os.path.isdir(home / p)]) for c in CACHES]
    caches = [(c, paths) for c, paths in caches if paths]
    versions = [(v, _old(v, home)) for v in VERSIONS]
    versions = [(v, paths) for v, paths in versions if paths]
    advice = [(a, [home / p for p in a.paths if os.path.isdir(home / p)]) for a in ADVICE]
    advice = [(a, paths) for a, paths in advice if paths]

    gone = [(key, name, gone_workspaces(home / root / "User/workspaceStorage")) for key, name, root, _ in EDITORS]
    gone = [(key, name, paths) for key, name, paths in gone if paths]

    every = [p for _, paths in caches + versions + advice for p in paths] + [p for _, _, paths in gone for p in paths]
    size = _sizes(runner, every)

    def total(paths):
        return sum(size.get(str(p), 0) for p in paths)

    out = []
    for c, paths in caches:
        program = find_program(runner, c.command[0], home) if c.command else None
        if program:
            out.append(Suggestion(id="place:" + c.id, kind="command", kb=total(paths), category="tools",
                                  label=c.label, detail=c.detail, command=[program] + list(c.command[1:])))
        elif c.must_use_command:
            out.append(Suggestion(id="place:" + c.id, kind="reveal", kb=total(paths), category="tools",
                                  label=c.label, paths=[str(paths[0])],
                                  detail=c.detail + " %s isn't installed, so it can't clear this itself." % c.command[0]))
        else:
            label, detail = c.label, c.detail
            if app_running(runner, c.app):
                label += " · quit it first"
                detail += " It's open now: quit it, then choose this again."
            out.append(Suggestion(id="place:" + c.id, kind="delete", kb=total(paths), category="tools",
                                  label=label, detail=detail, paths=[str(p) for p in paths]))
    for v, paths in versions:
        names = ["%s · %s" % (clean(p.name), human(size.get(str(p), 0))) for p in paths]
        shown = names[:8] + (["and %d more" % (len(names) - 8)] if len(names) > 8 else [])
        out.append(Suggestion(id="place:" + v.id, kind="delete", kb=total(paths), category="tools",
                              label="%s · %d" % (v.label, len(paths)),
                              detail="%s\n%s" % (v.detail, "\n".join(shown)), paths=[str(p) for p in paths]))
    for key, name, paths in gone:
        out.append(Suggestion(id="workspaces:" + key, kind="delete", kb=total(paths), category="tools",
                              label="%s · saved state of %d folders that no longer exist" % (name, len(paths)),
                              detail="%s keeps editor state, local history and chat for each folder you open. "
                                     "These folders have been deleted or moved, so their state is never used "
                                     "again unless you put the folder back where it was." % name,
                              paths=[str(p) for p in paths]))
    for a, paths in advice:
        label = a.label
        if a.id.endswith("-extensions"):
            label = "%s · %d installed" % (a.label, _count_dirs(paths[0]))
        out.append(Suggestion(id="place:" + a.id, kind="reveal", kb=total(paths), category="tools",
                              label=label, detail=a.detail, paths=[str(paths[0])]))
    return out


def _count_dirs(folder: Path) -> int:
    try:
        return sum(1 for e in os.scandir(folder) if e.is_dir(follow_symlinks=False) and not e.name.startswith("."))
    except OSError:
        return 0


# ---------------------------------------------------------------------- checks before deleting

def still_deletable(path: Path, home: Path, runner: Runner | None = None) -> str | None:
    """Why a folder suggested from this list must not be deleted now, or None if it may be."""
    version_files = [v for v in VERSIONS if v.files and path.parent == home / v.root]
    if os.path.islink(path) or not (os.path.isfile(path) if version_files else os.path.isdir(path)):
        return "it is no longer a file" if version_files else "it is no longer a folder"
    if os.path.realpath(path) != str(path):
        return "its path goes through a link"
    for c in CACHES:
        if not c.must_use_command and any(path == home / p for p in c.paths):
            if runner is not None and app_running(runner, c.app):
                return "%s is open; quit it first" % c.label.rsplit(" caches", 1)[0]
            return None
    for v in VERSIONS:
        if path.parent == home / v.root:
            if path in _old(v, home):
                return None
            return "it is now the newest version, or the one in use"
    for _, _, root, _ in EDITORS:
        if path.parent == home / root / "User/workspaceStorage":
            target = workspace_target(path)
            if target is None:
                return "it no longer says which folder it belongs to"
            if os.path.exists(target):
                return "its folder is back: %s" % target
            return None
    return "it isn't one of the known places"
