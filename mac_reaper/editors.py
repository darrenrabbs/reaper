"""Editor extensions you don't use, judged from the editor's own logs.

VS Code (and Cursor, which is built on it) writes a log line each time it activates an
extension. An extension that runs code but never appears in the logs kept on this Mac
hasn't been used in that time. Extensions that only add colours, grammars or snippets
never activate, so they can't be judged this way and are left alone.
"""

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .fmt import clean, human
from .runner import Runner


@dataclass(frozen=True)
class Editor:
    id: str
    name: str
    extensions: str     # relative to home
    logs: str           # relative to home
    cli: str            # the editor's command line tool inside its app


EDITORS = (
    Editor("code", "VS Code", ".vscode/extensions", "Library/Application Support/Code/logs",
           "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
    Editor("cursor", "Cursor", ".cursor/extensions", "Library/Application Support/Cursor/logs",
           "/Applications/Cursor.app/Contents/Resources/app/bin/cursor"),
)

_ACTIVATED = re.compile(r"_doActivateExtension ([A-Za-z0-9][\w.-]*)")
_SESSION = re.compile(r"^(\d{8})T\d{6}$")


@dataclass
class Extension:
    id: str
    folder: Path
    name: str
    runs_code: bool
    depends_on: set[str]
    installed_at: float     # seconds since 1970, 0 if unknown


def installed(folder: Path) -> list[Extension]:
    """Installed extensions, from the editor's own list of them."""
    try:
        entries = json.loads((folder / "extensions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = []
    for entry in entries:
        try:
            ext_id = entry["identifier"]["id"].lower()
            where = folder / entry.get("relativeLocation", "")
            package = json.loads((where / "package.json").read_text(encoding="utf-8"))
        except (KeyError, TypeError, OSError, ValueError):
            continue
        name = package.get("displayName") or package.get("name") or ext_id
        if name.startswith("%"):
            name = package.get("name") or ext_id
        found.append(Extension(
            id=ext_id, folder=where, name=name,
            runs_code=bool(package.get("main") or package.get("browser")),
            depends_on={d.lower() for d in package.get("extensionDependencies", [])},
            installed_at=(entry.get("metadata") or {}).get("installedTimestamp", 0) / 1000,
        ))
    return found


def activations(logs: Path) -> tuple[set[str], float | None]:
    """Extensions activated in the logs kept on this Mac, and when the oldest of those logs began."""
    used: set[str] = set()
    oldest = None
    try:
        sessions = [e for e in os.scandir(logs) if e.is_dir() and _SESSION.match(e.name)]
    except OSError:
        return used, None
    for session in sessions:
        started = time.mktime(time.strptime(session.name[:8], "%Y%m%d"))
        oldest = started if oldest is None else min(oldest, started)
        for dirpath, dirnames, filenames in os.walk(session.path):
            if dirpath.count(os.sep) - session.path.count(os.sep) >= 3:
                dirnames[:] = []
            for name in filenames:
                if name.startswith("exthost") and name.endswith(".log"):
                    try:
                        with open(os.path.join(dirpath, name), encoding="utf-8", errors="replace") as fh:
                            for line in fh:
                                match = _ACTIVATED.search(line)
                                if match:
                                    used.add(match.group(1).lower())
                    except OSError:
                        pass
    return used, oldest


def unused(extensions: list[Extension], used: set[str], since: float) -> list[Extension]:
    """Extensions that run code, were installed before the oldest log, and never activated,
    leaving out anything a used extension depends on."""
    needed = set()
    for ext in extensions:
        if ext.id in used:
            needed |= ext.depends_on
    return [e for e in extensions
            if e.runs_code and e.id not in used and e.id not in needed and e.installed_at < since]


def uninstall_order(chosen: list[Extension]) -> list[str]:
    """Ids in an order the editor accepts: anything that depends on another one comes off first."""
    ids = {e.id for e in chosen}
    deps = {e.id: e.depends_on & ids for e in chosen}
    order: list[str] = []
    placed: set[str] = set()

    def place(ext_id: str, path: tuple[str, ...] = ()) -> None:
        if ext_id in placed or ext_id in path:
            return
        for other, needs in deps.items():
            if ext_id in needs:
                place(other, path + (ext_id,))
        placed.add(ext_id)
        order.append(ext_id)

    for ext_id in sorted(ids):
        place(ext_id)
    return order


def suggestions(runner: Runner, home: Path):
    from .space import Suggestion, sizes_kb

    out = []
    for editor in EDITORS:
        extensions = installed(home / editor.extensions)
        used, oldest = activations(home / editor.logs)
        if not extensions or not used or oldest is None:
            continue    # no logs to judge from
        idle = unused(extensions, used, oldest)
        if not idle:
            continue
        size = sizes_kb(runner, [e.folder for e in idle])
        idle.sort(key=lambda e: -size.get(str(e.folder), 0))
        cli = editor.cli if runner.is_program(editor.cli) else runner.which(editor.id)
        since = time.strftime("%-d %b", time.localtime(oldest))
        names = ["%s · %s" % (clean(e.name), human(size.get(str(e.folder), 0))) for e in idle]
        shown = names[:12] + (["and %d more" % (len(names) - 12)] if len(names) > 12 else [])
        detail = ("%d extensions haven't run since %s, as far back as %s's logs go. Uninstalling them "
                  "frees disk space and memory; you can reinstall any of them from the Marketplace.\n%s"
                  % (len(idle), since, editor.name, "\n".join(shown)))
        common = dict(id="editor:%s-unused" % editor.id, kb=sum(size.values()), category="tools",
                      label="%s · %d extensions not used since %s" % (editor.name, len(idle), since), detail=detail)
        if cli:
            order = uninstall_order(idle)
            out.append(Suggestion(kind="command", command=[cli, "--uninstall-extension", order[0]],
                                  commands=[[cli, "--uninstall-extension", i] for i in order], **common))
        else:
            out.append(Suggestion(kind="reveal", paths=[str(home / editor.extensions)], **common))
    return out
