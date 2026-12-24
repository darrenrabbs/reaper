import datetime as dt

from mac_reaper import activity

from helpers import NOW, ReaperDirTest

LOG = """2026-12-02 09:00:00 check: 93% full, 15.5 GB free, swap 6508 MB, memory tight (pressure 2)
2026-12-02 09:01:00 NOTIFY [Mac Reaper: memory is tight] Swap 7847 MB and rising.
2026-12-02 15:00:00 watch: installed, every 30 minutes
2026-12-02 15:30:00 find space: 9 suggestions, 33.8 GB, took 41 s
2026-12-02 15:30:01 watch: asking: Disk 92% full · 18.2 GB free.  Grew since the last check: • Ollama models · up 1.9 GB
2026-12-02 15:31:00 find space: freed 4.0 GB from colima virtual machine
2026-12-02 15:31:30 find space: kept /Users/x/app/build because git tracks files in it
2026-12-02 15:32:00 menu action: --app /Applications/Google\\ Chrome.app finished, the app has quit
2026-12-02 15:40:00 find space: code --uninstall-extension a.b failed: boom
2026-12-02 16:00:00 watch: scanned, nothing grew
2026-12-02 16:05:00 cleared (auto): Old Homebrew downloads and versions, freed 3.2 GB
2026-12-02 16:05:30 cleared (auto): Unavailable iOS simulators, freed 0 MB
"""


class ActivityTest(ReaperDirTest):
    def test_events_in_plain_words_newest_first(self):
        self.write("reaper.log", LOG)
        texts = [(e.icon, e.text) for e in activity.events(self.state())]
        self.assertEqual(texts, [
            ("trash", "Freed 3.2 GB · Old Homebrew downloads and versions"),
            ("eye", "Watcher scanned: nothing grew"),
            ("exclamationmark.triangle", "Failed: code --uninstall-extension a.b"),
            ("xmark.circle", "Quit Google Chrome"),
            ("questionmark.circle", "Kept /Users/x/app/build: git tracks files in it"),
            ("trash", "Freed 4.0 GB · colima virtual machine"),
            ("bell", "Watcher asked you: Disk 92% full · 18.2 GB free"),
            ("magnifyingglass", "Scanned: 33.8 GB you could free (41 s)"),
            ("eye", "Watcher switched on"),
            ("bell", "Warned: memory is tight")])

    def test_repeats_fold_into_the_newest(self):
        self.write("reaper.log", """2026-12-03 17:51:29 NOTIFY [Mac Reaper: memory critical] Swap 10856 MB and rising. Close apps now or the Mac may freeze: Visual Studio Code 7485 MB, com.apple.Virtualization.VirtualMachine 4302 MB
2026-12-03 18:25:45 NOTIFY [Mac Reaper: memory is tight] Swap 8625 MB. Biggest: Visual Studio Code 7396 MB, Claude 1551 MB
2026-12-03 19:28:25 watch: installed, every 30 minutes
2026-12-03 21:12:09 NOTIFY [Mac Reaper: memory is tight] Swap 9938 MB. Biggest: Visual Studio Code 9820 MB, Claude 1711 MB
2026-12-03 21:15:17 watch: installed, every 30 minutes
2026-12-03 21:16:28 watch: installed, every 30 minutes
2026-12-03 21:30:00 menu: background check was 25 min late; started it
""")
        got = [(e.when.strftime("%H:%M"), e.text, e.count, e.first and e.first.strftime("%H:%M"))
               for e in activity.events(self.state())]
        self.assertEqual(got, [
            ("21:30", "Background check was late: started it", 1, None),
            ("21:16", "Watcher switched on", 3, "19:28"),
            ("21:12", "Warned: memory is tight · Visual Studio Code 9.6 GB", 2, "18:25"),
            ("17:51", "Warned: memory critical · Visual Studio Code 7.3 GB", 1, None)])

    def test_warning_text(self):
        self.assertEqual(activity.warning_text("disk is low", "96% full, 8.7 GB free. Cleared 211 MB."),
                         "Warned: disk is low · 96% full, 8.7 GB free")
        self.assertEqual(activity.warning_text("memory critical", "Close apps now: com.apple.Virtualization.VirtualMachine 4302 MB"),
                         "Warned: memory critical")
        self.assertEqual(activity.warning_text("memory critical", "may freeze: com.apple.Virtualization.VirtualMachine 4302 MB"),
                         "Warned: memory critical · Virtual machine 4.2 GB")

    def test_find_and_details(self):
        self.write("reaper.log", LOG)
        message = activity.find(self.state(), "2026-12-02 09:01:00")
        self.assertEqual(message, "NOTIFY [Mac Reaper: memory is tight] Swap 7847 MB and rising.")
        self.assertEqual(activity.details(message), "Warned: memory is tight\n\nSwap 7847 MB and rising.")
        self.assertIsNone(activity.find(self.state(), "2026-12-02 09:00:00"))     # a check line isn't shown
        self.assertIsNone(activity.find(self.state(), "2026-12-02 09:01:01"))

    def test_limit_and_empty_log(self):
        self.assertEqual(activity.events(self.state()), [])
        self.write("reaper.log", LOG)
        self.assertEqual(len(activity.events(self.state(), limit=3)), 3)

    def test_when(self):
        now = dt.datetime(2026, 12, 3, 10, 0)
        self.assertEqual(activity.when_text(dt.datetime(2026, 12, 3, 9, 5), now), "09:05")
        self.assertEqual(activity.when_text(dt.datetime(2026, 12, 1, 9, 5), now), "Tue 09:05")
        self.assertEqual(activity.when_text(dt.datetime(2026, 11, 1, 9, 5), now), "1 Nov")
