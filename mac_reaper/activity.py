"""What Mac Reaper has been doing, in plain words, from its log.

The log is written for troubleshooting. This picks out the lines a person cares about
(scans, deletions, questions, warnings, problems) and rewrites them for the menu.
"""

import datetime as dt
import re

from .state import State

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):\d{2} (.*)$")

# (pattern, icon, how to say it). The first pattern that matches wins.
_RULES = [
    (r"^watch: asking: (.*?)\. ", "bell", "Watcher asked you: {0}"),
    (r"^watch: installed", "eye", "Watcher switched on"),
    (r"^watch: background check wasn't scheduled; (.*)", "wrench.and.screwdriver", "Background check had stopped: {0}"),
    (r"^watch: background check was (\d+) min overdue", "wrench.and.screwdriver", "Background check was {0} min late: ran it"),
    (r"^watch: removed", "eye.slash", "Watcher switched off"),
    (r"^watch: scanned, nothing grew", "eye", "Watcher scanned: nothing grew"),
    (r"^watch: asked, reviewed", "eye", "Watcher: you reviewed the list"),
    (r"^watch: asked, not now", "eye", "Watcher: you said not now"),
    (r"^watch: (.*)", "eye", "Watcher: {0}"),
    (r"^find space: \d+ suggestions, (.*?), took (\d+) s", "magnifyingglass", "Scanned: {0} you could free ({1} s)"),
    (r"^find space: freed (.*?) from (.*)", "trash", "Freed {0} · {1}"),
    (r"^pick list: freed (.*?) from (\d+) items", "trash", "Freed {0} from {1} items"),
    (r"^pick list: nothing chosen", "list.bullet", "Free up space list: nothing chosen"),
    (r"^find space: kept (.*?) because (.*)", "questionmark.circle", "Kept {0}: {1}"),
    (r"^find space: nothing deleted for (.*?): (.*)", "questionmark.circle", "Left {0} alone: {1}"),
    (r"^find space: not (?:deleted|run) \(you said not now\): (.*)", "hand.raised", "Not now: {0}"),
    (r"^find space: (.*) failed: (.*)", "exclamationmark.triangle", "Failed: {0}"),
    (r"^dev process \d+ \((.*?)\): stopped", "stop.circle", "Stopped {0}"),
    (r"^simulators: shut down, about (.*?) of memory", "iphone", "Shut down the iOS simulators ({0})"),
    (r"^menu action: --(?:app|quit-app|kill-app) (.*?) finished, the app has quit", "xmark.circle", "Quit {0}"),
    (r"^NOTIFY \[Mac Reaper: (.*?)\]", "bell", "Warned: {0}"),
    (r"^menu: left out (.*?) after", "exclamationmark.triangle", "Part of the menu failed: {0}"),
    (r"^cleared \((?:auto|approved|manual)\): (.*?), freed (\d[\d.]* [MG]B)", "trash", "Freed {1} · {0}"),
]
_COMPILED = [(re.compile(p), icon, say) for p, icon, say in _RULES]


def _app_name(path: str) -> str:
    name = path.replace("\\ ", " ").rstrip("/").rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".app") else name


def events(state: State, limit: int = 12, scan_lines: int = 400) -> list[tuple[dt.datetime, str, str]]:
    """(when, icon, text) for the latest things worth showing, newest first."""
    found = []
    for line in reversed(state.log_tail(scan_lines)):
        match = _LINE.match(line)
        if not match:
            continue
        day, hour, minute, message = match.groups()
        for pattern, icon, say in _COMPILED:
            hit = pattern.search(message)
            if hit:
                parts = [g.strip() for g in hit.groups()]
                if "Quit {0}" == say:
                    parts = [_app_name(parts[0])]
                if " 0 MB" in say.format(*parts) or say.format(*parts).startswith("Freed 0 MB"):
                    break       # nothing was freed: not worth a line
                when = dt.datetime.strptime("%s %s:%s" % (day, hour, minute), "%Y-%m-%d %H:%M")
                found.append((when, icon, say.format(*parts)[:90]))
                break
        if len(found) >= limit:
            break
    return found


def when_text(when: dt.datetime, now: dt.datetime) -> str:
    if when.date() == now.date():
        return when.strftime("%H:%M")
    if (now.date() - when.date()).days < 7:
        return when.strftime("%a %H:%M")
    return when.strftime("%-d %b")
