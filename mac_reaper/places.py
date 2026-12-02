"""Known places where developer tools pile things up.

Three kinds of place:

- caches: a folder a tool rebuilds or downloads again. Cleared with the tool's own command
  when it has one, otherwise deleted.
- versions: a folder of versioned copies where only the newest is in use, such as old VS
  Code extension versions or settings of old JetBrains IDEs. The older copies are deleted.
- advice: big folders that may well be in use. Shown in Finder with a line of advice.

Everything under ~/Library/Caches is left to the routine clean-up, so it isn't listed here.
"""

import os
import re
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Versions:
    id: str
    label: str
    root: str                       # relative to home
    pattern: str                    # regex with groups "key" and "ver"
    detail: str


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


def old_versions(root: Path, pattern: str) -> list[Path]:
    """Folders in root that have a newer folder of the same key beside them."""
    regex = re.compile(pattern)
    groups: dict[str, list[tuple[tuple[int, ...], Path]]] = {}
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        match = regex.match(entry.name)
        if match:
            groups.setdefault(match.group("key") or "", []).append((_version(match.group("ver")), Path(entry.path)))
    old: list[Path] = []
    for items in groups.values():
        newest = max(ver for ver, _ in items)
        old.extend(path for ver, path in items if ver < newest)
    return sorted(old)


def _sizes(runner: Runner, paths: list[Path]) -> dict[str, int]:
    from .space import sizes_kb
    return sizes_kb(runner, paths)


# ---------------------------------------------------------------------- the scan

def suggestions(runner: Runner, home: Path):
    """Suggestions for every known place that exists. Sizes come from one batch of du."""
    from .space import Suggestion

    caches = [(c, [home / p for p in c.paths if os.path.isdir(home / p)]) for c in CACHES]
    caches = [(c, paths) for c, paths in caches if paths]
    versions = [(v, old_versions(home / v.root, v.pattern)) for v in VERSIONS]
    versions = [(v, paths) for v, paths in versions if paths]
    advice = [(a, [home / p for p in a.paths if os.path.isdir(home / p)]) for a in ADVICE]
    advice = [(a, paths) for a, paths in advice if paths]

    every = [p for _, paths in caches + versions + advice for p in paths]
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
            out.append(Suggestion(id="place:" + c.id, kind="delete", kb=total(paths), category="tools",
                                  label=c.label, detail=c.detail, paths=[str(p) for p in paths]))
    for v, paths in versions:
        names = ["%s · %s" % (clean(p.name), human(size.get(str(p), 0))) for p in paths]
        shown = names[:8] + (["and %d more" % (len(names) - 8)] if len(names) > 8 else [])
        out.append(Suggestion(id="place:" + v.id, kind="delete", kb=total(paths), category="tools",
                              label="%s · %d" % (v.label, len(paths)),
                              detail="%s\n%s" % (v.detail, "\n".join(shown)), paths=[str(p) for p in paths]))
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

def still_deletable(path: Path, home: Path) -> str | None:
    """Why a folder suggested from this list must not be deleted now, or None if it may be."""
    if os.path.islink(path) or not os.path.isdir(path):
        return "it is no longer a folder"
    if os.path.realpath(path) != str(path):
        return "its path goes through a link"
    for c in CACHES:
        if not c.must_use_command and any(path == home / p for p in c.paths):
            return None
    for v in VERSIONS:
        if path.parent == home / v.root:
            if path in old_versions(path.parent, v.pattern):
                return None
            return "it is now the newest version"
    return "it isn't one of the known places"
