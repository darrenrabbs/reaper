import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from mac_reaper import copies, plan, space
from mac_reaper.menu import Menu
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion
from mac_reaper.system import Disk

from helpers import NOW, ReaperDirTest, fake_mac

GB = 1048576
LOW_DF = Result(0, "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                   "/dev/disk3s5 239362496 232300000 7062496 98% /System/Volumes/Data\n")


def du(args):
    return Result(0, "".join("%d\t%s\n" % (2 * GB, p) for p in args[2:] if os.path.exists(p)))


class CopiesTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="reaper-home-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def mk(self, rel, age_days):
        path = self.home / rel
        path.mkdir(parents=True)
        when = NOW - age_days * 86400
        os.utime(path, (when, when))
        return path

    def test_dated_copies_in_a_copies_folder_keep_the_newest(self):
        self.mk("NoteVault", 0)
        old1 = self.mk("NoteVault-safety-copies/2026-12-20-before-phase-4", 3)
        old2 = self.mk("NoteVault-safety-copies/2026-12-21-before-stage-1", 2)
        new = self.mk("NoteVault-safety-copies/2026-12-22-before-stage-5", 1)
        self.mk("NoteVault-safety-copies/previous-app", 5)
        os.utime(self.home / "NoteVault-safety-copies", (NOW, NOW))
        found = copies.groups(self.home)
        self.assertEqual([(sid.split("/")[-1], kept.name, [p.name for p in older]) for sid, _, kept, older in found],
                         [("NoteVault-safety-copies", new.name, [old1.name, old2.name])])
        item = copies.suggestions(FakeRunner({"du": du}), self.home)[0]
        self.assertEqual((item.kind, item.kb, space.safety(item)), ("delete", 4 * GB, "check"))
        self.assertEqual(item.label, "NoteVault-safety-copies · 2 older copies, keeping the newest")
        self.assertIn("Kept: 2026-12-22-before-stage-5 and the folder itself.", item.detail)
        self.assertIsNone(copies.still_deletable(old1, self.home, item.id))
        self.assertEqual(copies.still_deletable(new, self.home, item.id), "it is now the newest copy")
        self.assertEqual(copies.still_deletable(self.home / "NoteVault-safety-copies/previous-app", self.home, item.id),
                         "it is no longer one of the older copies")

    def test_copies_beside_the_original(self):
        self.mk("Thesis", 0)
        self.mk("Thesis-backup-1", 3)
        self.mk("Thesis-before-edits", 2)
        self.mk("Thesis copy", 1)
        self.mk("Thesisfinal", 1)          # not a copy: no separator
        found = copies.groups(self.home)
        self.assertEqual([(label, kept.name, sorted(p.name for p in older)) for _, label, kept, older in found],
                         [("copies of Thesis", "Thesis copy", ["Thesis-backup-1", "Thesis-before-edits"])])

    def test_one_copy_is_left_alone(self):
        self.mk("Thesis", 0)
        self.mk("Thesis-backup", 1)
        self.assertEqual(copies.groups(self.home), [])

    def test_free_deletes_only_the_older_copies(self):
        self.mk("NoteVault-safety-copies/2026-12-20-a", 3)
        self.mk("NoteVault-safety-copies/2026-12-21-b", 1)
        item = copies.suggestions(FakeRunner({"du": du}), self.home)[0]
        space.save(self.state(), [item], NOW)
        runner = FakeRunner({"du": du, "osascript": lambda a: Result(0, "Delete\n") if "display dialog" in " ".join(a) else Result(0)})
        space.free(self.settings(), self.state(), runner, item.id, home=self.home)
        self.assertEqual(sorted(p.name for p in (self.home / "NoteVault-safety-copies").iterdir()), ["2026-12-21-b"])


class DeleteYoursTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="reaper-home-")).resolve()
        (self.home / "EvernoteExport/notebooks").mkdir(parents=True)
        (self.home / "EvernoteExport/en_backup.db").write_text("x")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def runner(self, answer="Delete", git=""):
        return FakeRunner({"du": du, "git": Result(0, git),
                           "osascript": lambda a: Result(0, answer + "\n") if "display dialog" in " ".join(a) else Result(0)})

    def dialog(self, runner):
        return next(c for c in runner.calls if c[0] == "osascript" and "display dialog" in " ".join(c))[-3]

    def test_asks_are_you_sure_then_deletes(self):
        runner = self.runner()
        space.delete_path(self.settings(), self.state(), runner, str(self.home / "EvernoteExport"), home=self.home)
        self.assertFalse((self.home / "EvernoteExport").exists())
        self.assertTrue(self.dialog(runner).startswith("Are you sure?\n\nDelete ~/EvernoteExport for good? It frees about 2.0 GB. "
                                                       "It isn't moved to the Bin and can't be undone."))
        self.assertIn("find space: freed 2.0 GB from ~/EvernoteExport", self.state().log_file.read_text())

    def test_not_now_keeps_it(self):
        space.delete_path(self.settings(), self.state(), self.runner("Not now"), str(self.home / "EvernoteExport"), home=self.home)
        self.assertTrue((self.home / "EvernoteExport").exists())

    def test_a_repository_says_what_is_lost(self):
        (self.home / "scraper/.git").mkdir(parents=True)
        runner = self.runner("Not now", git=" M notes.md\n")
        space.delete_path(self.settings(), self.state(), runner, str(self.home / "scraper"), home=self.home)
        self.assertIn("It's a git repository with changes that aren't committed: they'll be lost.", self.dialog(runner))

    def test_never_outside_home_or_what_apps_manage(self):
        why = lambda rel: space.why_not_delete(self.home / rel, self.home, self.dir)
        self.assertIsNone(why("EvernoteExport"))
        self.assertEqual(space.why_not_delete(Path("/etc"), self.home, self.dir), "it is outside your home folder")
        self.assertEqual(space.why_not_delete(self.home, self.home, self.dir), "it is your home folder or a hidden folder")
        self.assertEqual(why(".ssh"), "it is your home folder or a hidden folder")
        self.assertEqual(why("Documents"), "macOS manages that folder")
        self.assertEqual(why("Library/Application Support/Claude"), "an app manages it")
        self.assertEqual(why("Pictures/Photos Library.photoslibrary"), "an app manages it")
        self.assertEqual(why("gone"), "it is no longer there")
        (self.home / "link").symlink_to(self.home / "EvernoteExport")
        self.assertEqual(why("link"), "it is no longer there")      # a link is never followed
        self.assertEqual(space.why_not_delete(self.dir.parent, self.dir.parent, self.dir), "it is your home folder or a hidden folder")
        runner = self.runner()
        space.delete_path(self.settings(), self.state(), runner, str(self.home / "Documents"), home=self.home)
        self.assertFalse(any(c[0] == "osascript" and "display dialog" in " ".join(c) for c in runner.calls))


class PlanTest(ReaperDirTest):
    def disk(self):
        return Disk(239362496, 7062496, 97)

    def test_how_much_to_free(self):
        disk = self.disk()
        self.assertEqual(plan.needed_kb(disk, 88), (239362496 - 7062496) - 239362496 * 88 // 100)
        self.assertEqual(plan.needed_kb(disk, 0), 0)
        self.assertEqual(plan.needed_kb(Disk(100, 50, 50), 88), 0)
        self.assertEqual(plan.pct_after(disk, 0), 97)

    def save(self, *items):
        space.save(self.state(), list(items), NOW)

    def test_steps_go_safe_restart_check_then_yours(self):
        self.write("candidates.tsv", "caches-idle\tauto\t300000\tApp caches (apps not open)\t-\n")
        self.save(Suggestion("place:vscode-caches", "delete", GB, "VS Code caches", "", "tools"),
                  Suggestion("copies:/h/x", "delete", 5 * GB, "x · 4 older copies", "", "files", paths=["/h/x/a"]),
                  Suggestion("claude", "reveal", 20 * GB, "Claude desktop app data", "", "tools"))
        home = Path("/h")
        self.write("diskmap.json", json.dumps({"scanned_at": int(NOW), "sizes": {
            "/h": 60 * GB, "/h/EvernoteExport": 5 * GB, "/h/git_repos": 11 * GB, "/h/git_repos/scraper": 3 * GB,
            "/h/x": 6 * GB, "/h/Library": 30 * GB, "/h/.cache": 3 * GB}, "own": {}}))
        s = self.settings(TARGET_USED_PCT=88)
        got = [(st.group, st.label, st.kb // GB) for st in plan.steps(s, self.state(), self.disk(), 3600, home)]
        self.assertEqual(got, [
            ("safe", "Routine clean-up: caches of closed apps, Homebrew, simulators", 0),
            ("safe", "VS Code caches", 1),
            ("restart", "Restart the Mac · swap files are deleted when it restarts", 3),
            ("check", "x · 4 older copies", 5),
            ("yours", "~/EvernoteExport · your folder", 5),
            ("yours", "~/git_repos/scraper · your folder", 3)])         # projects folders show what's inside
        self.assertEqual([x.label for x in plan.not_counted(self.state())], ["Claude desktop app data"])

    def test_menu_plan_stops_at_the_target(self):
        self.save(Suggestion("place:vscode-caches", "delete", 2 * GB, "VS Code caches", "", "tools"),
                  Suggestion("claude", "reveal", 20 * GB, "Claude desktop app data", "", "tools"),
                  Suggestion("app:/Applications/Keynote.app", "reveal", GB, "Keynote · never opened", "", "apps"))
        runner = fake_mac(swap="3686.00M", total="3686.00M", df=LOW_DF)
        lines = Menu(self.settings(TARGET_USED_PCT=88), self.state(), runner, "py", "e", live=False).render()
        t = [l.split(" | ")[0] for l in lines]
        i = t.index("--Get to 88% · free 20.7 GB")
        self.assertEqual(t[i + 1:i + 5], [
            "--1. ✅ VS Code caches · 2.0 GB → 96% · delete…",
            "--2. 🔄 Restart the Mac · swap files are deleted when it restarts · 3.6 GB → 94% · restart…",
            "--3. 📁 Keynote · never opened · 1.0 GB → 94% · show in Finder",
            "--All of this gets you to 94%. Scan again or see Where the space goes for more"])
        self.assertEqual(t[i + 5], "--Not counted: Claude desktop app data · 20.0 GB · only its own app can clear it · details…")
        self.assertIn("param2=--restart", lines[i + 2])
        self.assertFalse(any("Swap files take" in l for l in t))     # the plan has the restart instead

    def test_the_plan_says_when_it_reaches_the_target(self):
        self.save(Suggestion("place:vscode-caches", "delete", 25 * GB, "VS Code caches", "", "tools"))
        lines = Menu(self.settings(TARGET_USED_PCT=88), self.state(), fake_mac(swap="100.00M", df=LOW_DF), "py", "e", live=False).render()
        t = [l.split(" | ")[0] for l in lines]
        i = t.index("--Get to 88% · free 20.7 GB")
        self.assertEqual(t[i + 1:i + 3], ["--1. ✅ VS Code caches · 25.0 GB → 86% · delete…", "--That gets you to 86%"])

    def test_progress_since_the_fullest_point(self):
        total = 239362496
        full = Disk(total, 7 * GB, 97)
        better = Disk(total, 12 * GB, 94)
        self.assertEqual(plan.progress(self.state(), full, 88), (0, total - 7 * GB - total * 88 // 100))
        done, need = plan.progress(self.state(), better, 88)
        self.assertEqual(done, 5 * GB)
        self.assertEqual(plan.bar(done, need), "\u25b0\u25b0\u25b1\u25b1\u25b1\u25b1\u25b1\u25b1\u25b1\u25b1")
        self.assertIsNone(plan.progress(self.state(), Disk(total, 40 * GB, 83), 88))     # target reached: forgotten
        self.assertFalse((self.dir / plan.START_FILE).exists())

    def test_where_a_delete_leaves_you(self):
        s = self.settings(TARGET_USED_PCT=88)
        self.assertEqual(plan.to_go_text(s, Disk(239362496, 12 * GB, 94)), " Now 94% full · 15.4 GB to go to 88%.")
        self.assertEqual(plan.to_go_text(s, Disk(239362496, 40 * GB, 82)), " Now 82% full: under your 88% target.")

    def test_menu_shows_progress(self):
        plan.progress(self.state(), Disk(239362496, 2 * GB, 99), 88)        # the fullest point
        lines = Menu(self.settings(TARGET_USED_PCT=88), self.state(), fake_mac(swap="100.00M", df=LOW_DF), "py", "e", live=False).render()
        t = [l.split(" | ")[0] for l in lines]
        i = t.index("--Get to 88% · free 20.7 GB")
        self.assertTrue(t[i + 1].startswith("--\u25b0") and "freed 4.7 GB of 25.4 GB so far · keep going" in t[i + 1], t[i + 1])

    def test_restart_counts_the_swap_files_not_just_what_is_in_use(self):
        lines = Menu(self.settings(TARGET_USED_PCT=88), self.state(), fake_mac(swap="3686.00M", total="12288.00M", df=LOW_DF),
                     "py", "e", live=False).render()
        self.assertTrue(any("Restart the Mac · swap files are deleted when it restarts · 12.0 GB" in l for l in lines))

    def test_under_the_target_the_push_is_forgotten(self):
        plan.progress(self.state(), Disk(239362496, 2 * GB, 99), 88)
        Menu(self.settings(TARGET_USED_PCT=99), self.state(), fake_mac(), "py", "e", live=False).render()
        self.assertFalse((self.dir / plan.START_FILE).exists())

    def test_no_plan_below_the_target(self):
        lines = Menu(self.settings(TARGET_USED_PCT=99), self.state(), fake_mac(), "py", "e", live=False).render()
        self.assertFalse(any("Get to" in l for l in lines))
