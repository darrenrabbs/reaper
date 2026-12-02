from mac_reaper.menu import Menu
from mac_reaper.runner import Result

from helpers import NOW, ReaperDirTest, fake_mac

PY = "/usr/bin/python3"
ENTRY = "/Users/x/.mac-reaper/reaper.py"


class MenuTest(ReaperDirTest):
    def menu(self, runner=None, **settings):
        return Menu(self.settings(**settings), self.state(), runner or fake_mac(), PY, ENTRY)

    def lines(self, **kw):
        return self.menu(**kw).render()

    def test_title_shows_percentage_and_icon(self):
        title = self.lines()[0]
        self.assertTrue(title.startswith("94% | templateImage=iVBOR"))

    def test_title_color_when_low_and_critical(self):
        self.assertIn("color=#FF9F0A", self.lines(WARN_FREE_GB=20, CRIT_FREE_GB=5)[0])
        self.assertIn("color=#FF453A", self.lines(WARN_FREE_GB=20, CRIT_FREE_GB=15)[0])
        self.assertNotIn("color=", self.lines(WARN_FREE_GB=5, CRIT_FREE_GB=2)[0])

    def test_title_shows_today_cleared_and_snooze(self):
        self.write("history.tsv", "2026-12-02 11:09\tauto\t989000\tbrew\tOld Homebrew downloads and versions\n")
        self.write(".snooze", "%d\tWed 18:00\n" % (NOW + 600))
        self.assertTrue(self.lines()[0].startswith("94%  ↓965 MB  zz | "))

    def test_actions_run_python_with_the_entry_file(self):
        disk = self.lines()[2]
        self.assertEqual(disk, "Disk 94% full · 12.4 GB free of 228.3 GB | bash=/usr/bin/python3 "
                               "param1=/Users/x/.mac-reaper/reaper.py param2=--report terminal=false refresh=true")

    def test_memory_list_offers_quit_for_ordinary_apps(self):
        self.write("memory.tsv", "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n319\tWindowServer\t-\n")
        lines = self.lines()
        self.assertIn('--Visual Studio Code · 1.9 GB · quit… | bash=/usr/bin/python3 param1=/Users/x/.mac-reaper/reaper.py '
                      'param2=--app param3="/Applications/Visual Studio Code.app" terminal=false refresh=true', lines)
        self.assertIn("--WindowServer · 319 MB", lines)

    def test_memory_line_wording(self):
        self.assertIn("Memory tight · swap 5.4 GB", self.lines()[3])
        fine = self.menu(fake_mac(swap="5530.25M", pressure="1")).render()[3]
        self.assertTrue(fine.startswith("Memory fine now · 5.4 GB still in swap | "))
        calm = self.menu(fake_mac(swap="100.00M", pressure="1")).render()[3]
        self.assertTrue(calm.startswith("Memory fine · swap 100 MB | "))

    def test_colima_stop_only_when_running(self):
        runner = fake_mac(**{"pgrep -f limactl": Result(0)})
        runner.programs.add("colima")
        self.assertIn("--Stop colima to free memory | bash=/opt/homebrew/bin/colima param1=stop terminal=false refresh=true",
                      self.menu(runner).render())
        self.assertFalse(any("Stop colima" in l for l in self.lines()))

    def test_history_newest_first(self):
        self.write("history.tsv", "2026-12-01 10:00\tauto\t13584\tnpm\tnpm download cache\n"
                                  "2026-12-02 11:11\tapproved\t1629000\tcaches-open\tCaches of open apps\n")
        lines = self.lines()
        start = next(i for i, l in enumerate(lines) if l.startswith("Cleared today"))
        self.assertEqual(lines[start + 1:start + 3], ["--2026-12-02 11:11 · Caches of open apps · 1.6 GB",
                                                      "--2026-12-01 10:00 · npm download cache · 13 MB"])

    def test_nothing_cleared_and_nothing_to_clear(self):
        lines = self.lines()
        self.assertIn("--Nothing cleared yet", lines)
        self.assertIn("Nothing to clear right now", lines)

    def test_candidate_sections(self):
        self.write("candidates.tsv",
                   "npm\tauto\t13584\tnpm download cache\t-\n"
                   "brew\tauto\t-1\tOld Homebrew downloads and versions\t-\n"
                   "simulators\tauto\t-1\tUnavailable iOS simulators\t-\n"
                   "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        text = [l.split(" | ")[0] for l in self.lines()]
        i = text.index("Needs your OK · 1.5 GB")
        self.assertEqual(text[i:i + 4], ["Needs your OK · 1.5 GB", "Caches of open apps · 1.5 GB · open now: Code",
                                         "Clear all of these…", "---"])
        j = text.index("Safe to clear · 13 MB")
        self.assertEqual(text[j:j + 4], ["Safe to clear · 13 MB", "npm download cache · 13 MB",
                                         "Clear all safe items now, plus 2 clean-up commands", "---"])

    def test_snooze_choices_and_resume(self):
        text = [l.split(" | ")[0] for l in self.lines()]
        self.assertIn("--For 4 hours", text)
        self.write(".snooze", "%d\tWed 18:00\n" % (NOW + 600))
        self.assertIn("Warnings snoozed until Wed 18:00 · click to resume", [l.split(" | ")[0] for l in self.lines()])

    def test_last_check_age(self):
        for ago, expected in ((20, "just now"), (9 * 60, "9 min ago"), (3 * 3600, "3 hours ago")):
            with self.subTest(ago=ago):
                self.write(".stamp-check", "%d\n" % (NOW - ago))
                self.assertIn("Last background check %s | size=12" % expected, self.lines())

    def test_settings_and_log_open_in_a_text_editor(self):
        lines = self.lines()
        self.assertIn("Settings | bash=/usr/bin/open param1=-t param2=%s/config terminal=false" % self.dir, lines)
        self.assertEqual(lines[-1], "Log | bash=/usr/bin/open param1=-t param2=%s/reaper.log terminal=false" % self.dir)


class StatusTest(ReaperDirTest):
    def test_status_text(self):
        self.write("candidates.tsv", "npm\tauto\t13584\tnpm download cache\t-\n"
                                     "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        self.write("reaper.log", "2026-12-02 16:05:33 check: 93% full\n")
        out = Menu(self.settings(), self.state(), fake_mac(), PY, ENTRY).status()
        self.assertEqual(out[0], "Disk:       94% full, 12.4 GB free of 228.3 GB   (acts below 10 GB free)")
        self.assertEqual(out[1], "Memory:     tight (pressure 2), swap 5530 MB")
        self.assertTrue(out[2].startswith("Top memory: Visual Studio Code 1398 MB, Claude 1022 MB"))
        self.assertIn("Schedule:   not installed", out)
        self.assertIn("SwiftBar:   plugin not installed", out)
        self.assertIn("safe              13 MB  npm download cache", out)
        self.assertIn("needs OK         1.5 GB  Caches of open apps  (open now: Code)", out)
        self.assertEqual(out[-2:], ["--- last log lines ---", "2026-12-02 16:05:33 check: 93% full"])

    def test_status_writes_the_memory_snapshot(self):
        Menu(self.settings(), self.state(), fake_mac(), PY, ENTRY).status()
        self.assertTrue((self.dir / "memory.tsv").read_text().startswith("1398\tVisual Studio Code\t/Applications/"))
