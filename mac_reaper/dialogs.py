"""Dialogs and notifications through osascript.

The text goes in as script arguments rather than being pasted into the AppleScript, so
quotes, backslashes and line breaks in names and paths can't break the script.
"""

from .runner import Runner

_DIALOG = [
    "-e", "on run argv",
    "-e", "set answer to display dialog (item 1 of argv) with title \"Mac Reaper\" "
          "buttons {\"Not now\", (item 2 of argv)} default button \"Not now\" cancel button \"Not now\" "
          "with icon caution giving up after ((item 3 of argv) as integer)",
    "-e", "return button returned of answer",
    "-e", "end run",
]

_NOTIFY = [
    "-e", "on run argv",
    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
    "-e", "end run",
]


def confirm(runner: Runner, message: str, ok: str, timeout_sec: int = 120) -> bool:
    """True only if the user clicks `ok`. Not now, closing it or no answer all mean no."""
    res = runner.run(["osascript"] + _DIALOG + [message, ok, str(timeout_sec)], timeout=timeout_sec + 15)
    return res.ok and res.out.strip() == ok


def notify(runner: Runner, title: str, message: str) -> None:
    runner.run(["osascript"] + _NOTIFY + [title, message], timeout=15)
