"""Settings: defaults, then environment variables, then ~/.mac-reaper/config.

The config file keeps the bash format (KEY=VALUE lines, # for comments), and the
precedence matches the bash version, where sourcing the file overrides the environment.
"""

import os
import re
from pathlib import Path

Value = int | str

DEFAULTS: dict[str, Value] = {
    "WARN_FREE_GB": 10,         # act when free disk drops below this
    "CRIT_FREE_GB": 5,          # urgent warning below this
    "WARN_USED_PCT": 0,         # also act when the disk is this % full; 0 = off
    "SWAP_WARN_MB": 4096,       # warn when swap in use passes this
    "SWAP_CRIT_MB": 10240,      # urgent warning past this
    "SWAP_RISE_MB": 1024,       # also warn when swap grows this much between two checks
    "AUTO_STOP_COLIMA": 0,      # 1 = run "colima stop" when swap passes SWAP_CRIT_MB
    "TRASH_MAX_AGE_DAYS": 30,   # offer Trash items older than this; 0 = never touch Trash
    "KEEP_CACHES": "",          # names inside ~/Library/Caches to keep, colon-separated
    "ASK_MIN_MB": 200,          # only ask for an OK when at least this much is at stake
    "DIALOG_TIMEOUT_SEC": 120,  # an unanswered dialog closes after this and counts as "not now"
    "SCAN_EVERY_MIN": 30,       # how often "could delete" sizes are refreshed when disk is fine
    "NOTIFY_EVERY_MIN": 60,     # minimum gap between repeats of the same warning or question
    "INTERVAL_SEC": 600,        # how often the schedule runs
    # Python version only
    "MENU_TITLE": "both",       # menu bar text: both, disk, memory or icon
    "PROJECT_DIRS": "~/Developer:~/Projects:~/git_repos:~/code:~/src",  # where projects live; missing ones are skipped
    "BUILD_IDLE_DAYS": 2,       # suggest build output not rebuilt for this many days
    "DEPS_IDLE_DAYS": 14,       # suggest node_modules and .venv in projects idle this long
    "LARGE_FILE_MB": 500,       # list files at least this big ...
    "LARGE_FILE_DAYS": 30,      # ... and not changed for this many days ...
    "LARGE_FILE_DIRS": "~/Downloads:~/Desktop:~/Movies",  # ... in these folders
    "SUGGEST_MIN_MB": 100,      # leave out suggestions smaller than this
    "APP_IDLE_DAYS": 90,        # suggest apps not opened for this many days
    "RUNTIME_IDLE_DAYS": 30,    # suggest simulator runtimes not used for this many days
    "DEV_PROCESS_HOURS": 2,     # offer to stop dev servers running longer than this
    "WATCH_EVERY_MIN": 30,      # how often the watcher looks at free space
    "WATCH_SCAN_HOURS": 2,      # it scans for candidates when the last scan is older than this
    "WATCH_GROWTH_GB": 1,       # it asks when something grew this much since the previous scan
    "TARGET_USED_PCT": 88,      # the Disk menu plans how to get the disk down to this % full; 0 = off
}

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=(.*)$")


def reaper_dir() -> Path:
    """The state folder: $REAPER_DIR if set, otherwise ~/.mac-reaper."""
    value = os.environ.get("REAPER_DIR")
    return Path(value).expanduser() if value else Path.home() / ".mac-reaper"


def _value_of(raw: str) -> str:
    """The value part of a KEY=VALUE line, the way bash would read it."""
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        return raw[1:end] if end > 0 else raw[1:]
    return raw.split()[0] if raw else ""


def parse_config(text: str) -> dict[str, str]:
    """KEY=VALUE pairs from a config file. Comment lines and unknown keys are skipped."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        match = _LINE.match(line)
        if match and match.group(1) in DEFAULTS:
            found[match.group(1)] = _value_of(match.group(2))
    return found


class Settings:
    """All settings as attributes, for example settings.WARN_FREE_GB."""

    def __init__(self, values: dict[str, Value], directory: Path):
        self._values = values
        self.dir = directory

    def __getattr__(self, name: str) -> Value:
        try:
            return self.__dict__["_values"][name]
        except KeyError:
            raise AttributeError(name) from None

    def as_dict(self) -> dict[str, Value]:
        return dict(self._values)

    @classmethod
    def load(cls, directory: Path | None = None, environ: dict[str, str] | None = None) -> "Settings":
        directory = directory or reaper_dir()
        environ = os.environ if environ is None else environ
        raw: dict[str, str] = {}
        for key in DEFAULTS:
            if key in environ:
                raw[key] = environ[key]
        config = directory / "config"
        try:
            raw.update(parse_config(config.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            pass
        values: dict[str, Value] = dict(DEFAULTS)
        for key, text in raw.items():
            if isinstance(DEFAULTS[key], int):
                try:
                    values[key] = int(text)
                except ValueError:
                    pass  # a bad number keeps the default, as the bash arithmetic effectively did
            else:
                values[key] = text
        return cls(values, directory)
