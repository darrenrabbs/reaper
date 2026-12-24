# Mac Reaper

A disk and memory watchdog for macOS with a SwiftBar menu. `mac-reaper.sh` (bash) is the
version that ships and is installed on the owner's Mac. `mac_reaper/` is the Python port,
in progress on the `python` branch.

## Layout

- `mac-reaper.sh`: the shipped bash version. Its `VERSION=` line drives releases.
- `mac_reaper/`: the Python port. `reaper.py` runs it from a checkout.
- `tests/`: `test_*.py` are unittest tests for the Python port. `test-quit.sh` is a manual
  check of quitting apps on a real Mac and is not committed.
- `docs/`: the GitHub Pages site.

## Rules for the Python port

- Python 3.12 or later, standard library only. On the Mac it runs on Homebrew's Python,
  `/opt/homebrew/bin/python3`, not the `/usr/bin/python3` from Xcode, which is 3.9 and past
  end of life. launchd and SwiftBar call it by that full path, with a bare environment.
- Menu actions call the stable `/opt/homebrew/bin/python3` link, never the versioned path
  the interpreter reports, which disappears when Homebrew updates Python. See
  `python_for_actions()` in `cli.py`.
- `mac_reaper/__init__.py`, `__main__.py` and `reaper.py` stay runnable on old Pythons so
  `check_python()` can say what's wrong. Modern syntax goes in the other modules.
- Stay compatible with `~/.mac-reaper`: the same config keys, the same TSV files and
  columns, the same command-line flags. The SwiftBar plugin and launchd agent must keep
  working when they switch from bash to Python.
- Run every external command through `mac_reaper.runner.Runner`, so tests can use
  `FakeRunner` in place of the Mac.
- Port one area at a time and compare it with bash on the same files before moving on.
- Never delete anything outside the user's home folder, never quit an app without the
  user's confirmation, and never touch documents, logs or crash reports.

## Testing

- `python3 -m unittest discover -s tests` must pass on Python 3.12 and the latest Python.
- Anything that changes behaviour on the Mac is tried on the Mac before it is committed:
  run it from `~/.mac-reaper` and confirm the result in `~/.mac-reaper/reaper.log`.
- The CI workflow runs the tests on macOS and Linux, on Python 3.12 and the latest Python.

## Git and the owner's terminal

- Stage files by name. Never `git add .` or `git add -A`.
- `main` is protected: no force pushes, no deletion. A push to `main` that changes
  `VERSION=` in `mac-reaper.sh` publishes a release.
- Commands for the owner to paste: one per line, no comments. zsh breaks on comment lines.
- Files under `.github/workflows/` can't be written by remote tools; hand them over at the
  repo root with a command to move them.
