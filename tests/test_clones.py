import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from mac_reaper import clones, diskmap, space, watch, system
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion

from helpers import NOW, ReaperDirTest, fake_mac


def private_table(table):
    """A stand-in for macOS's private size: bytes by file name, else the file's length."""
    def private(path):
        name = os.path.basename(path)
        return table.get(name, os.path.getsize(path)) if name != "unknown" else None
    return private


class PrivateSizeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="reaper-clones-"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_sums_what_each_file_has_of_its_own(self):
        (self.dir / "a").mkdir()
        (self.dir / "a/one").write_bytes(b"x" * 4096)
        (self.dir / "a/clone").write_bytes(b"x" * 8192)
        (self.dir / "a/link").symlink_to(self.dir / "a/one")
        self.assertEqual(clones.private_kb(self.dir / "a", private=private_table({"clone": 0})), 4)
        self.assertEqual(clones.private_kb(self.dir / "a/one", private=private_table({})), 4)
        self.assertEqual(clones.private_kb(self.dir / "a/link", private=private_table({})), 0)

    def test_unknown_when_macos_cannot_say(self):
        (self.dir / "unknown").write_bytes(b"x")
        self.assertIsNone(clones.private_kb(self.dir, private=private_table({})))

    @unittest.skipIf(sys.platform == "darwin", "macOS answers for real")
    def test_elsewhere_there_is_no_answer(self):
        (self.dir / "f").write_bytes(b"x")
        self.assertIsNone(clones.file_private_bytes(str(self.dir / "f")))
        self.assertIsNone(clones.private_kb(self.dir))


class CountClonesTest(PrivateSizeTest):
    def item(self, sid, rel, kb, kind="reveal"):
        path = self.dir / rel
        path.mkdir(parents=True, exist_ok=True)
        (path / "data").write_bytes(b"x" * 1024)
        return Suggestion(id=sid, kind=kind, kb=kb, label=rel, detail="Yours.", category="files", paths=[str(path)])

    def test_copies_are_sized_by_what_deleting_frees(self):
        copy = self.item("copy", "NoteVault-before-x", 2 * 1048576)
        real = self.item("real", "EvernoteExport", 1048576)
        app = self.item("app:/Applications/X.app", "X.app", 1048576)
        app.category = "tools"
        space.count_clones([copy, real, app], self.dir, private=private_table({"data": 0}))
        self.assertEqual((copy.kb, copy.shared_kb), (0, 2 * 1048576))
        self.assertIn("2.0 GB of it is shared with copies elsewhere (APFS clones), so deleting it frees about 0 MB.",
                      copy.detail)
        self.assertEqual((app.kb, app.shared_kb), (1048576, 0))      # apps and tool folders aren't walked

    def test_folders_that_share_little_keep_their_size(self):
        item = self.item("real", "EvernoteExport", 1024)
        space.count_clones([item], self.dir, private=private_table({}))
        self.assertEqual((item.kb, item.shared_kb, item.detail), (1024, 0, "Yours."))

    def test_outside_home_is_left_alone(self):
        item = self.item("x", "y", 2 * 1048576)
        space.count_clones([item], self.dir / "elsewhere", private=private_table({"data": 0}))
        self.assertEqual(item.shared_kb, 0)


class DiskMapClonesTest(PrivateSizeTest):
    def test_folders_that_are_mostly_shared(self):
        home = self.dir
        for rel in ("NoteVault", "NoteVault-before-a", "Library/big"):
            (home / rel).mkdir(parents=True)
            (home / rel / ("orig" if rel == "NoteVault" else "data")).write_bytes(b"x" * 2048)
        gb2 = 2 * 1048576
        sizes = {str(home): 3 * gb2, str(home / "NoteVault"): gb2, str(home / "NoteVault-before-a"): gb2,
                 str(home / "Library"): gb2, str(home / "Library/big"): gb2}
        own = diskmap.shared_folders(sizes, home, private=private_table({"data": 0, "orig": gb2 * 1024}))
        self.assertEqual(own, {str(home / "NoteVault-before-a"): 0})

        current = {"scanned_at": int(NOW), "roots": [str(home)], "sizes": sizes, "own": own,
                   "baseline": {"scanned_at": int(NOW) - 6 * 86400, "sizes": {str(home): gb2, str(home / "NoteVault"): gb2}}}
        self.assertEqual(diskmap.growth(current), [(str(home), gb2)])     # the copy doesn't count
        lines = diskmap.menu_lines(current, home, NOW, lambda p: "x")
        self.assertIn("--NoteVault-before-a · 2.0 GB · only 0 MB its own, the rest is shared with copies | x", lines)


class RealFreedTest(ReaperDirTest):
    def df(self, *free_kb):
        answers = iter(free_kb)
        return lambda args: Result(0, "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                                      "/dev/disk3s5 239362496 1 %d 95%% /System/Volumes/Data\n" % next(answers))

    def test_measures_free_space_not_the_count(self):
        runner = FakeRunner({"df": self.df(1000, 1500)})
        before = system.read_disk(runner)
        self.assertEqual(space.really_freed(runner, before, 2_000_000), 500)

    def test_falls_back_to_the_count_without_a_reading(self):
        runner = FakeRunner({"df": Result(1)})
        self.assertEqual(space.really_freed(runner, system.read_disk(runner), 300), 300)


class RestartTest(ReaperDirTest):
    LOW_DF = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
              "/dev/disk3s5 239362496 233000000 6000000 98% /System/Volumes/Data\n")

    def test_disk_submenu_offers_a_restart_when_swap_fills_a_low_disk(self):
        from mac_reaper.menu import Menu
        runner = fake_mac(swap="12830.00M", df=Result(0, self.LOW_DF))
        lines = Menu(self.settings(), self.state(), runner, "py", "e", live=False).render()
        line = next(l for l in lines if "Restart to get back" in l)
        self.assertTrue(line.startswith("--Restart to get back about 12.5 GB · swap files are deleted when the Mac restarts | "))
        self.assertIn("param2=--restart", line)

    def test_no_restart_line_when_the_disk_is_fine(self):
        from mac_reaper.menu import Menu
        lines = Menu(self.settings(), self.state(), fake_mac(swap="12830.00M"), "py", "e", live=False).render()
        self.assertFalse(any("Restart to get back" in l for l in lines))

    def test_restart_shows_macos_own_dialog(self):
        runner = FakeRunner({"osascript": Result(0)})
        system.ask_to_restart(runner)
        self.assertEqual(runner.calls, [["osascript", "-e", 'tell application "loginwindow" to \u00abevent aevtrrst\u00bb']])

    def test_watcher_says_a_restart_gives_swap_back(self):
        disk = system.Disk(239362496, 6000000, 97)
        text = watch.prompt_text(disk, True, [], [], swap_mb=12830, swap_warn_mb=4096)
        self.assertIn("Swap is using 12.5 GB of it: restarting the Mac gives that back.", text)
        self.assertNotIn("Swap", watch.prompt_text(disk, True, [], [], swap_mb=1000))


if __name__ == "__main__":
    unittest.main()
