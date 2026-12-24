"""What Mac Reaper has been doing, in plain words, from its log.

The log is written for troubleshooting. This picks out the lines a person cares about
(scans, deletions, questions, warnings, problems) and rewrites them for the menu.
"""

import datetime as dt
import re
from typing import NamedTuple

from .fmt import human
from .state import State

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$")

# (pattern, icon, how to say it). The first pattern that matches wins.
_RULES = [
    (r"^watch: asking: (.*?)\. ", "bell", "Watcher asked you: {0}"),
    (r"^watch: installed", "eye", "Watcher switched on"),
    (r"^watch: background check wasn't scheduled; (.*)", "wrench.and.screwdriver", "Background check had stopped: {0}"),
    (r"^watch: background check was \d+ min overdue", "wrench.and.screwdriver", "Background check was late: ran it"),
    (r"^menu: background check was \d+ min late; started it", "clock.arrow.circlepath", "Background check was late: started it"),
    (r"^menu: watcher was \d+ min late; (.*)", "clock.arrow.circlepath", "Watcher was late: {0}"),
    (r"^watch: removed", "eye.slash", "Watcher switched off"),
    (r"^watch: scanned, nothing grew", "eye", "Watcher scanned: nothing grew"),
    (r"^watch: asked, reviewed", "eye", "Watcher: you reviewed the list"),
    (r"^watch: asked, not now", "eye", "Watcher: you said not now"),
    (r"^watch: (.*)", "eye", "Watcher: {0}"),
    (r"^find space: \d+ suggestions, (.*?), took (\d+) s", "magnifyingglass", "Scanned: {0} you could free ({1} s)"),
    (r"^find space: (.*?) counted (.*?) but the disk gained (.*?);", "info.circle", "{0}: the disk gained {2}, not the {1} counted"),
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
    (r"^menu: left out (.*?) after", "exclamationmark.triangle", "Part of the menu failed: {0}"),
    (r"^cleared \((?:auto|approved|manual)\): (.*?), freed (\d[\d.]* [MG]B)", "trash", "Freed {1} · {0}"),
]
_COMPILED = [(re.compile(p), icon, say) for p, icon, say in _RULES]
_NOTIFY = re.compile(r"^NOTIFY \[Mac Reaper: (.*?)\] ?(.*)$")
_BIGGEST = re.compile(r"(?:Biggest|freeze): ([^,]+?) (\d+) MB")


class Event(NamedTuple):
    when: dt.datetime       # the newest time it happened
    icon: str
    text: str
    stamp: str              # the newest log line's timestamp, to find it again
    message: str            # the newest log line's message in full
    count: int = 1          # how many times it happened in what was read
    first: dt.datetime | None = None    # the oldest of those times


def _app_name(path: str) -> str:
    name = path.replace("\\ ", " ").rstrip("/").rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".app") else name


def _friendly(name: str) -> str:
    if "Virtualization.VirtualMachine" in name:
        return "Virtual machine"
    from .processes import FRIENDLY
    return FRIENDLY.get(name, name)


def warning_text(title: str, body: str) -> str:
    """A warning the background check showed, with what it was about: the app using the
    most memory, or how full the disk was."""
    if title.startswith("memory"):
        hit = _BIGGEST.search(body)
        if hit:
            return "Warned: %s · %s %s" % (title, _friendly(hit.group(1).strip()), human(int(hit.group(2)) * 1024))
    elif body:
        return "Warned: %s · %s" % (title, body.split(". ")[0].rstrip("."))
    return "Warned: %s" % title


def say(message: str) -> tuple[str, str, str] | None:
    """(icon, text, key) for a log message worth showing, or None. Events with the same key
    are shown once, with a count."""
    notify = _NOTIFY.match(message)
    if notify:
        return "bell", warning_text(notify.group(1), notify.group(2)), "notify:" + notify.group(1)
    for pattern, icon, text in _COMPILED:
        hit = pattern.search(message)
        if hit:
            parts = [g.strip() for g in hit.groups()]
            if text == "Quit {0}":
                parts = [_app_name(parts[0])]
            text = text.format(*parts)
            if text.startswith("Freed 0 MB"):
                return None     # nothing was freed: not worth a line
            return icon, text[:90], text
    return None


def events(state: State, limit: int = 12, scan_lines: int = 600) -> list[Event]:
    """The latest things worth showing, newest first. Repeats (the same warning, the watcher
    switched on again) are folded into their newest line with a count."""
    found: list[Event] = []
    where: dict[str, int] = {}
    for line in reversed(state.log_tail(scan_lines)):
        match = _LINE.match(line)
        if not match:
            continue
        stamp, message = match.groups()
        said = say(message)
        if said is None:
            continue
        when = dt.datetime.strptime(stamp[:16], "%Y-%m-%d %H:%M")
        icon, text, key = said
        if key in where:
            i = where[key]
            found[i] = found[i]._replace(count=found[i].count + 1, first=when)
            continue
        if len(found) >= limit:
            break
        where[key] = len(found)
        found.append(Event(when, icon, text, stamp, message))
    return found


def find(state: State, stamp: str, scan_lines: int = 2000) -> str | None:
    """The message logged at `stamp` that the menu showed, for its details."""
    for line in reversed(state.log_tail(scan_lines)):
        match = _LINE.match(line)
        if match and match.group(1) == stamp and say(match.group(2)):
            return match.group(2)
    return None


def details(message: str) -> str:
    """A log message, readable in a dialog."""
    notify = _NOTIFY.match(message)
    if notify:
        return "Warned: %s\n\n%s" % (notify.group(1), notify.group(2))
    return message.replace(" · ", "\n").replace(".  ", ".\n\n")


def when_text(when: dt.datetime, now: dt.datetime) -> str:
    if when.date() == now.date():
        return when.strftime("%H:%M")
    if (now.date() - when.date()).days < 7:
        return when.strftime("%a %H:%M")
    return when.strftime("%-d %b")
