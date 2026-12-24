"""Shared fixtures: a fake Mac and a temporary ~/.mac-reaper."""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from mac_reaper.runner import FakeRunner, Result
from mac_reaper.settings import Settings
from mac_reaper.state import State

# 2026-12-02 16:15:00 local time, so dates in the fixtures are stable.
NOW = time.mktime((2026, 12, 2, 16, 15, 0, 0, 0, -1))

DF = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
      "/dev/disk3s5 239362496 213500000 12976440 95% /System/Volumes/Data\n")
PS = (
    "  836 197000 /Applications/Visual Studio Code.app/Contents/MacOS/Electron\n"
    "  937 356000 /Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Renderer).app/Contents/MacOS/Code Helper (Renderer)\n"
    "  840 212000 /Applications/Claude.app/Contents/MacOS/Claude\n"
    "  578 374000 /System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer\n"
    "  901  50000 /System/Applications/Calculator.app/Contents/MacOS/Calculator\n"
    "  950  40000 /Applications/SwiftBar.app/Contents/MacOS/SwiftBar\n"
    "  970  30000 /System/Library/CoreServices/Finder.app/Contents/MacOS/Finder\n"
)
# What `ps -axo pid=,comm=` shows: the processes still running when the menu is drawn.
RUNNING = (" 836 /Applications/Visual Studio Code.app/Contents/MacOS/Electron\n"
           " 840 /Applications/Claude.app/Contents/MacOS/Claude\n"
           " 203 /opt/homebrew/bin/node\n"
           " 300 /System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/"
           "com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/com.apple.Virtualization.VirtualMachine\n")
TOP = ("Processes: 7 total\nPhysMem: 7513M used\n\nPID    MEM\n"
       "836    198M\n937    1200M+\n840    1022M-\n578    430M\n901    41M\n950    38M\n970    500K\n")


def fake_mac(swap="5530.25M", pressure="2", mem_free="23", total="7168.00M", **extra):
    table = {
        "df": Result(0, DF),
        "sysctl -n vm.swapusage": Result(0, "total = %s  used = %s  free = 834.75M  (encrypted)\n" % (total, swap)),
        "sysctl -n kern.memorystatus_vm_pressure_level": Result(0, pressure + "\n"),
        "ps -axo pid=,comm=": Result(0, RUNNING),
        "ps": Result(0, PS),
        "top": Result(0, TOP),
        "memory_pressure": Result(0, "The system has 8589934592 (2097152 pages with a page size of 4096).\n"
                                     "System-wide memory free percentage: %s%%\n" % mem_free),
        "pgrep": Result(1),
        "launchctl": Result(1),
        "defaults": Result(1),
    }
    table.update(extra)
    return FakeRunner(table)


class ReaperDirTest(unittest.TestCase):
    """A test with an empty temporary ~/.mac-reaper in self.dir."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="reaper-test-"))
        self._saved = {k: os.environ.get(k) for k in ("REAPER_DIR", "MAC_REAPER_STRICT")}
        os.environ["REAPER_DIR"] = str(self.dir)
        os.environ["MAC_REAPER_STRICT"] = "1"    # a menu part that fails is a test failure
        # Never read or write the real ~/Library/LaunchAgents: on the owner's Mac the agents are installed.
        from unittest import mock
        from mac_reaper import watch
        # On a Mac, macOS would measure the test files' real (tiny) size and overrule the
        # sizes the fake du reports: tests act as if macOS can't say, unless they pass their own.
        from mac_reaper import clones
        patcher = mock.patch.object(clones, "file_private_bytes", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        agents = self.dir / "LaunchAgents"
        for name, file in (("plist_path", watch.LABEL), ("check_plist_path", watch.CHECK_LABEL)):
            patcher = mock.patch.object(watch, name, return_value=agents / (file + ".plist"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def settings(self, **values):
        s = Settings.load(self.dir, environ={})
        s._values.update({"TARGET_USED_PCT": 0, **values})    # the plan has its own tests
        return s

    def state(self, now=NOW):
        return State(self.dir, clock=lambda: now)
