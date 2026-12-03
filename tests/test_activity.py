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
        texts = [(icon, text) for _, icon, text in activity.events(self.state())]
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

    def test_limit_and_empty_log(self):
        self.assertEqual(activity.events(self.state()), [])
        self.write("reaper.log", LOG)
        self.assertEqual(len(activity.events(self.state(), limit=3)), 3)

    def test_when(self):
        now = dt.datetime(2026, 12, 3, 10, 0)
        self.assertEqual(activity.when_text(dt.datetime(2026, 12, 3, 9, 5), now), "09:05")
        self.assertEqual(activity.when_text(dt.datetime(2026, 12, 1, 9, 5), now), "Tue 09:05")
        self.assertEqual(activity.when_text(dt.datetime(2026, 11, 1, 9, 5), now), "1 Nov")
