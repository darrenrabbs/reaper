"""Running macOS commands. Everything goes through a Runner so tests can fake the system."""

import os
import shutil
import subprocess
from collections.abc import Sequence

# launchd and SwiftBar start the reaper with a bare PATH; Homebrew tools live here.
EXTRA_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def ensure_path() -> None:
    """Put Homebrew and the system folders on PATH, as the bash version did."""
    current = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    os.environ["PATH"] = os.pathsep.join(EXTRA_PATH + [p for p in current if p not in EXTRA_PATH])


class Result:
    """What a command returned. rc is 127 if it was not found and 124 if it timed out."""

    def __init__(self, rc: int, out: str = "", err: str = ""):
        self.rc = rc
        self.out = out
        self.err = err

    @property
    def ok(self) -> bool:
        return self.rc == 0

    def __repr__(self) -> str:
        return "Result(rc=%r, out=%r, err=%r)" % (self.rc, self.out[:60], self.err[:60])


class Runner:
    """Runs real commands."""

    def run(self, args: Sequence[str], timeout: float = 30) -> Result:
        try:
            done = subprocess.run(
                list(args), capture_output=True, text=True, timeout=timeout,
                errors="replace", stdin=subprocess.DEVNULL,
            )
            return Result(done.returncode, done.stdout, done.stderr)
        except FileNotFoundError:
            return Result(127, "", "not found: %s" % args[0])
        except subprocess.TimeoutExpired:
            return Result(124, "", "timed out after %ss: %s" % (timeout, args[0]))
        except OSError as exc:
            return Result(126, "", str(exc))

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def is_program(self, path: str) -> bool:
        """True if path is a file that can be run."""
        return os.path.isfile(path) and os.access(path, os.X_OK)


class FakeRunner(Runner):
    """A Runner for tests: answers from a table, and records every call.

    The table maps a command (the arguments joined by spaces) or its first word to a
    Result, or to a function that takes the argument list and returns a Result.
    """

    def __init__(self, table=None, programs: Sequence[str] = ()):
        self.table = dict(table or {})
        self.programs = set(programs)
        self.calls: list[list[str]] = []

    def run(self, args: Sequence[str], timeout: float = 30) -> Result:
        args = list(args)
        self.calls.append(args)
        for key in (" ".join(args), args[0]):
            if key in self.table:
                answer = self.table[key]
                return answer(args) if callable(answer) else answer
        return Result(127, "", "not faked: %s" % " ".join(args))

    def which(self, name: str) -> str | None:
        return "/opt/homebrew/bin/" + name if name in self.programs else None

    def is_program(self, path: str) -> bool:
        return path in self.programs
