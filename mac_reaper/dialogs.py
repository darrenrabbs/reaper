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

_INFO = [
    "-e", "on run argv",
    "-e", "set answer to display dialog (item 1 of argv) with title \"Mac Reaper\" "
          "buttons {(item 2 of argv), \"OK\"} default button \"OK\" "
          "with icon note giving up after ((item 3 of argv) as integer)",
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


_PICK = [
    "-e", "on run argv",
    "-e", "set k to (item 2 of argv) as integer",
    "-e", "set theItems to items 3 thru -1 of argv",
    "-e", "if k > 0 then",
    "-e", "set defs to items 1 thru k of theItems",
    "-e", "else",
    "-e", "set defs to {}",
    "-e", "end if",
    "-e", "set picked to choose from list theItems with title \"Mac Reaper\" with prompt (item 1 of argv) "
          "default items defs OK button name \"Delete\" cancel button name \"Not now\" "
          "with multiple selections allowed and empty selection allowed",
    "-e", "if picked is false then return \"\"",
    "-e", "set AppleScript's text item delimiters to linefeed",
    "-e", "return picked as text",
    "-e", "end run",
]


def pick(runner: Runner, prompt: str, items: list[str], preselected: int, timeout_sec: int = 600) -> list[str]:
    """A list to tick, with the first `preselected` items already ticked. Enter deletes the
    ticked ones. Returns the chosen items, or [] for Not now."""
    if not items:
        return []
    res = runner.run(["osascript"] + _PICK + [prompt, str(preselected)] + items, timeout=timeout_sec)
    if not res.ok:
        return []
    return [line for line in res.out.splitlines() if line in items]


def info(runner: Runner, message: str, other: str, timeout_sec: int = 300) -> bool:
    """Show some information with an OK button and one more. True if the other was clicked."""
    res = runner.run(["osascript"] + _INFO + [message, other, str(timeout_sec)], timeout=timeout_sec + 15)
    return res.ok and res.out.strip() == other


def notify(runner: Runner, title: str, message: str) -> None:
    runner.run(["osascript"] + _NOTIFY + [title, message], timeout=15)
