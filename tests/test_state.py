from mac_reaper.state import AppMemory, State

from helpers import NOW, ReaperDirTest


class StateTest(ReaperDirTest):
    def test_candidates_and_sums(self):
        self.write("candidates.tsv",
                   "npm\tauto\t13584\tnpm download cache\t-\n"
                   "brew\tauto\t-1\tOld Homebrew downloads and versions\t-\n"
                   "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        st = self.state()
        self.assertEqual(st.candidates()[1].kb, -1)
        self.assertEqual(st.sum_class("auto"), (13584, 2))
        self.assertEqual(st.sum_class("confirm"), (1572864, 1))

    def test_totals_by_day_week_and_ever(self):
        self.write("history.tsv",
                   "2026-12-02 11:09\tauto\t1000\tbrew\tOld Homebrew\n"
                   "2026-11-28 10:00\tauto\t200\tnpm\tnpm\n"
                   "2026-11-25 10:00\tauto\t30\tnpm\tnpm\n"
                   "2026-11-01 10:00\tauto\t4\tnpm\tnpm\n")
        self.assertEqual(self.state().totals(), (1000, 1230, 1234))

    def test_snooze(self):
        st = self.state()
        self.assertEqual(st.snooze(), (False, ""))
        self.write(".snooze", "%d\tWed 18:00\n" % (NOW + 60))
        self.assertEqual(st.snooze(), (True, "Wed 18:00"))
        self.write(".snooze", "%d\tWed 15:00\n" % (NOW - 60))
        self.assertEqual(st.snooze(), (False, "Wed 15:00"))
        self.write(".snooze", "garbage\n")
        self.assertFalse(st.snooze()[0])

    def test_stamp(self):
        self.write(".stamp-check", "%d\n" % NOW)
        self.assertEqual(self.state().stamp("check"), int(NOW))
        self.assertIsNone(self.state().stamp("missing"))

    def test_memory_round_trip(self):
        rows = [AppMemory(1984, "Visual Studio Code", "/Applications/Visual Studio Code.app"), AppMemory(319, "WindowServer", "-")]
        st = self.state()
        st.write_memory(rows)
        self.assertEqual(st.memory(), rows)
        self.assertEqual((self.dir / "memory.tsv").read_text(),
                         "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n319\tWindowServer\t-\n")

    def test_log_appends_a_timestamped_line(self):
        st = self.state()
        st.log("check: 94% full", echo=False)
        self.assertEqual(st.log_tail(1), ["2026-12-02 16:15:00 check: 94% full"])


class DiskTrendTest(ReaperDirTest):
    def test_samples_at_most_every_ten_minutes(self):
        clock = [NOW]
        state = State(self.dir, clock=lambda: clock[0])
        for step, free in ((0, 9000000), (300, 8900000), (600, 8800000), (1200, 8000000)):
            clock[0] = NOW + step
            state.add_disk_sample(free, 5000)
        self.assertEqual(state.disk_samples(), [(int(NOW), 9000000, 5000), (int(NOW) + 600, 8800000, 5000),
                                                (int(NOW) + 1200, 8000000, 5000)])

    def test_old_samples_are_dropped(self):
        self.write("disk.tsv", "%d\t1\t1\n%d\t2\t2\n" % (NOW - 8 * 86400 - 700, NOW - 86400))
        self.state().add_disk_sample(3, 3)
        self.assertEqual([r[1] for r in self.state().disk_samples()], [2, 3])

    def test_trend_over_the_last_hour(self):
        rows = [(NOW - 7200, 9000000, 1000), (NOW - 3000, 8500000, 2000), (NOW - 600, 7000000, 3000), (NOW, 6000000, 3500)]
        self.write("disk.tsv", "".join("%d\t%d\t%d\n" % r for r in rows))
        self.assertEqual(self.state().disk_trend(), (2500000, 1500, 50))

    def test_no_trend_without_twenty_minutes_of_samples(self):
        self.write("disk.tsv", "%d\t9000000\t1\n%d\t1\t1\n" % (NOW - 600, NOW))
        self.assertIsNone(self.state().disk_trend())
        self.write("disk.tsv", "garbage\n")
        self.assertIsNone(self.state().disk_trend())
