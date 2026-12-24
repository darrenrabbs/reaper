import os
import os
from pathlib import Path
from unittest import mock

from mac_reaper import space, watch
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion

from helpers import NOW, ReaperDirTest

LOW = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
       "/dev/disk3s5 239362496 1 6500000 97% /System/Volumes/Data\n")
FINE = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
        "/dev/disk3s5 239362496 1 40000000 83% /System/Volumes/Data\n")
GB = 2 ** 20


def item(sid, kind, gb, label, grown_gb=0):
    x = Suggestion(sid, kind, int(gb * GB), label, "d", "tools", command=["t"] if kind == "command" else [])
    x.grown_kb = int(grown_gb * GB)
    return x


class WatchTest(ReaperDirTest):
    def runner(self, df=FINE, button="Not now"):
        return FakeRunner({"df": Result(0, df), "osascript": lambda a: Result(0, button + "\n")
                           if "display dialog" in " ".join(a) else Result(0)})

    def run_watch(self, runner, found, **settings):
        with mock.patch.object(space, "find_space", return_value=found) as find, \
                mock.patch.object(space, "pick_and_free") as pick:
            result = watch.run(self.settings(**settings), self.state(), runner, home=self.dir)
        return result, find, pick

    def dialog(self, runner):
        return next((c for c in runner.calls if "display dialog" in " ".join(c)), None)

    def test_a_recent_scan_and_a_fine_disk_do_nothing(self):
        space.save(self.state(), [], NOW - 600)
        result, find, _ = self.run_watch(self.runner(), [])
        self.assertEqual(result, "nothing to do")
        find.assert_not_called()

    def test_an_old_scan_is_redone_quietly_when_nothing_grew(self):
        space.save(self.state(), [], NOW - 3 * 3600)
        runner = self.runner()
        result, find, _ = self.run_watch(runner, [item("colima", "command", 4, "colima")])
        self.assertEqual(result, "scanned, nothing grew")
        self.assertIsNone(self.dialog(runner))

    def test_growth_asks_and_review_opens_the_list(self):
        runner = self.runner(button="Review…")
        found = [item("ollama", "reveal", 7.8, "Ollama models", grown_gb=5.5), item("place:uv", "command", 0.9, "uv package cache")]
        result, _, pick = self.run_watch(runner, found)
        self.assertEqual(result, "asked, reviewed")
        message = self.dialog(runner)[-3]
        self.assertIn("Grew since the last check:\n• Ollama models · up 5.5 GB", message)
        self.assertIn("You could free 921 MB here, 921 MB of it safe to delete now.", message)
        pick.assert_called_once()
        self.assertFalse(pick.call_args.kwargs["rescan"])

    def test_a_low_disk_asks_even_without_growth(self):
        space.save(self.state(), [], NOW - 60)
        runner = self.runner(df=LOW)
        result, find, _ = self.run_watch(runner, [item("colima", "command", 4, "colima virtual machine")])
        self.assertEqual(result, "asked, not now")
        find.assert_called_once()
        self.assertEqual(self.dialog(runner)[-3], "Disk 97% full · 6.2 GB free.\n\nYou could free 4.0 GB here, but each item "
                                                  "needs a reinstall or loses data. Review the list?\nThe top of the Disk menu has a step-by-step plan to get more back.")

    def test_it_waits_between_questions_and_respects_snooze(self):
        found = [item("x", "delete", 2, "x", grown_gb=2)]
        self.write(".stamp-watch", "%d\n" % (NOW - 600))
        self.assertEqual(self.run_watch(self.runner(), found)[0], "scanned, asked recently")
        os.remove(self.dir / ".stamp-watch")
        self.write(".stamp-ask", "%d\n" % (NOW - 600))
        self.assertEqual(self.run_watch(self.runner(), found)[0], "scanned, asked recently")
        os.remove(self.dir / ".stamp-ask")
        self.write(".snooze", "%d\tlater\n" % (NOW + 3600))
        self.assertEqual(self.run_watch(self.runner(), found)[0], "scanned, snoozed")

    def test_the_disk_map_is_redone_once_a_day(self):
        self.write("diskmap.json", '{"scanned_at": %d}' % (NOW - 3600))
        _, find, _ = self.run_watch(self.runner(df=LOW), [])
        self.assertFalse(find.call_args.kwargs["with_map"])
        self.write("diskmap.json", '{"scanned_at": %d}' % (NOW - 2 * 86400))
        _, find, _ = self.run_watch(self.runner(df=LOW), [])
        self.assertTrue(find.call_args.kwargs["with_map"])

    def test_install_writes_the_agent(self):
        runner = FakeRunner({"launchctl": Result(0)})
        with mock.patch.object(watch, "plist_path", return_value=self.dir / "agent.plist"):
            self.assertTrue(watch.install(self.settings(), self.state(), runner, "/opt/homebrew/bin/python3",
                                          "/Users/x/.mac-reaper/mac-reaper.pyz"))
            text = (self.dir / "agent.plist").read_text()
            self.assertIn("<string>/opt/homebrew/bin/python3</string><string>/Users/x/.mac-reaper/mac-reaper.pyz</string>"
                          "<string>--watch</string>", text)
            self.assertIn("<integer>1800</integer>", text)
            watch.uninstall(self.state(), runner)
            self.assertFalse((self.dir / "agent.plist").exists())
        self.assertTrue(runner.calls[1][:2] == ["launchctl", "bootstrap"])


class HealTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.write("mac-reaper.sh", "#!/bin/bash\n")

    def test_all_well_does_nothing(self):
        self.write(".stamp-check", "%d\n" % (NOW - 300))
        runner = FakeRunner({"launchctl": Result(0)})
        self.assertIsNone(watch.heal_background_check(self.settings(), self.state(), runner))
        self.assertEqual(len(runner.calls), 1)

    def test_a_dropped_job_is_scheduled_again(self):
        runner = FakeRunner({"launchctl": lambda a: Result(113, "", "Could not find service") if a[1] == "print" else Result(0)})
        with mock.patch.object(watch, "check_plist_path", return_value=self.dir / "check.plist"):
            done = watch.heal_background_check(self.settings(), self.state(), runner)
        self.assertEqual(done, "background check wasn't scheduled; scheduled it again")
        self.assertIn("<string>/bin/bash</string><string>%s</string>" % (self.dir / "mac-reaper.sh"),
                      (self.dir / "check.plist").read_text())
        self.assertEqual(runner.calls[1][:2], ["launchctl", "bootstrap"])

    def test_an_overdue_check_runs_now(self):
        self.write(".stamp-check", "%d\n" % (NOW - 3600))
        runner = FakeRunner({"launchctl": Result(0), "/bin/bash": Result(0)})
        done = watch.heal_background_check(self.settings(), self.state(), runner)
        self.assertEqual(done, "background check was 60 min overdue; ran it")
        self.assertIn(["/bin/bash", str(self.dir / "mac-reaper.sh")], runner.calls)

    def test_the_menu_warns_when_it_is_overdue(self):
        from mac_reaper.menu import Menu
        from helpers import fake_mac
        self.write(".stamp-check", "%d\n" % (NOW - 3600))
        lines = Menu(self.settings(), self.state(), fake_mac(), "py", "e", live=False).render()
        texts = [l.split(" | ")[0] for l in lines]
        self.assertIn("Activity · background check stopped", texts)
        self.assertIn("--Background check hasn't run since 15:15 · click to run it now", texts)
        line = next(l for l in lines if l.startswith("--Background check hasn't run"))
        self.assertIn("bash=/bin/launchctl param1=kickstart param2=gui/%d/local.mac-reaper" % os.getuid(), line)

    def test_a_check_the_menu_just_started_is_not_run_twice(self):
        self.write(".stamp-check", "%d\n" % (NOW - 3600))
        self.write(".stamp-kick-check", "%d\n" % (NOW - 60))
        runner = FakeRunner({"launchctl": Result(0), "/bin/bash": Result(0)})
        self.assertIsNone(watch.heal_background_check(self.settings(), self.state(), runner))
        self.assertNotIn(["/bin/bash", str(self.dir / "mac-reaper.sh")], runner.calls)


class KeepRunningTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.write("mac-reaper.sh", "#!/bin/bash\n")
        self.uid = os.getuid()

    def kicks(self, runner):
        return [c[2] for c in runner.calls if c[:2] == ["launchctl", "kickstart"]]

    def test_on_time_jobs_are_left_alone(self):
        self.write(".stamp-check", "%d\n" % (NOW - 600))
        runner = FakeRunner({"launchctl": Result(0)})
        self.assertEqual(watch.keep_running(self.settings(), self.state(), runner), [])
        self.assertEqual(runner.calls, [])

    def test_a_late_check_is_started_once_per_interval(self):
        self.write(".stamp-check", "%d\n" % (NOW - 25 * 60))
        runner = FakeRunner({"launchctl": Result(0)})
        state = self.state()
        self.assertEqual(watch.keep_running(self.settings(), state, runner), ["check"])
        self.assertEqual(self.kicks(runner), ["gui/%d/local.mac-reaper" % self.uid])
        self.assertIn("menu: background check was 25 min late; started it", state.log_file.read_text())
        self.assertEqual(watch.keep_running(self.settings(), state, runner), [])
        self.assertEqual(len(self.kicks(runner)), 1)

    def test_a_check_launchd_lost_is_scheduled_again(self):
        self.write(".stamp-check", "%d\n" % (NOW - 25 * 60))
        runner = FakeRunner({"launchctl": lambda a: Result(0) if a[1] == "bootstrap" else Result(113, "", "Could not find service")})
        watch.keep_running(self.settings(), self.state(), runner)
        self.assertIn(["launchctl", "bootstrap", "gui/%d" % self.uid, str(watch.check_plist_path())], runner.calls)

    def test_a_late_watcher_is_started(self):
        self.write(".stamp-check", "%d\n" % (NOW - 60))
        self.write(".watch-last", "%d\tnothing to do\n" % (NOW - 75 * 60))
        watch.plist_path().parent.mkdir(parents=True, exist_ok=True)
        watch.plist_path().write_text("x")
        runner = FakeRunner({"launchctl": Result(0)})
        state = self.state()
        self.assertEqual(watch.keep_running(self.settings(), state, runner), ["watch"])
        self.assertEqual(self.kicks(runner), ["gui/%d/local.mac-reaper.watch" % self.uid])
        self.assertIn("menu: watcher was 75 min late; started it", state.log_file.read_text())

    def test_a_watcher_that_is_off_is_left_off(self):
        self.write(".watch-last", "%d\tnothing to do\n" % (NOW - 75 * 60))
        runner = FakeRunner({"launchctl": Result(0)})
        self.assertEqual(watch.keep_running(self.settings(), self.state(), runner), [])
