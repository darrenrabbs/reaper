import os
import json

from mac_reaper import __version__
from mac_reaper.menu import Menu
from mac_reaper.runner import Result

from helpers import NOW, ReaperDirTest, fake_mac

PY = "/usr/bin/python3"
ENTRY = "/Users/x/.mac-reaper/reaper.py"


def CALM_SWAP():
    """A Mac with little in swap, so the disk menu has no swap note at the top."""
    return fake_mac(swap="500.00M", total="512.00M")


def text(lines):
    """The visible text of each menu line, without its SwiftBar settings."""
    return [line.split(" | ")[0] for line in lines]


class MenuTest(ReaperDirTest):
    def menu(self, runner=None, **settings):
        return Menu(self.settings(**settings), self.state(), runner or fake_mac(), PY, ENTRY, live=False)

    def lines(self, runner=None, **kw):
        return self.menu(runner, **kw).render()

    # ---------------------------------------------------------------- menu bar title

    def test_title_shows_disk_and_memory_with_their_own_icons(self):
        title = self.lines()[0]
        self.assertTrue(title.startswith(":internaldrive: 94%  :memorychip: 77% | templateImage=iVBOR"))
        self.assertIn("symbolize=true", title)

    def test_title_choices(self):
        self.assertTrue(self.lines(MENU_TITLE="disk")[0].startswith(":internaldrive: 94% | "))
        self.assertTrue(self.lines(MENU_TITLE="memory")[0].startswith(":memorychip: 77% | "))
        self.assertTrue(self.lines(MENU_TITLE="icon")[0].startswith(" | templateImage="))

    def test_title_falls_back_to_the_memory_state_without_a_percentage(self):
        runner = fake_mac(memory_pressure=Result(1))
        self.assertTrue(self.lines(runner)[0].startswith(":internaldrive: 94%  :memorychip: tight | "))

    def test_title_color_follows_the_worse_of_disk_and_memory(self):
        calm = fake_mac(pressure="1", swap="100.00M")
        self.assertNotIn("color=", self.lines(calm, WARN_FREE_GB=5, CRIT_FREE_GB=2)[0])
        self.assertIn("color=#FF9F0A", self.lines(calm, WARN_FREE_GB=20, CRIT_FREE_GB=5)[0])
        self.assertIn("color=#FF453A", self.lines(calm, WARN_FREE_GB=20, CRIT_FREE_GB=15)[0])
        self.assertIn("color=#FF9F0A", self.lines(fake_mac(pressure="2"), WARN_FREE_GB=5, CRIT_FREE_GB=2)[0])
        self.assertIn("color=#FF453A", self.lines(fake_mac(pressure="4"), WARN_FREE_GB=5, CRIT_FREE_GB=2)[0])

    def test_title_shows_snooze(self):
        self.write(".snooze", "%d\tWed 18:00\n" % (NOW + 600))
        self.assertTrue(self.lines()[0].startswith(":internaldrive: 94%  :memorychip: 77%  zz | "))

    # ---------------------------------------------------------------- disk section

    def test_disk_line_opens_a_submenu(self):
        lines = self.lines()
        self.assertEqual(lines[2], ":internaldrive: Disk 94% full · 12.4 GB free | bash=/usr/bin/true terminal=false symbolize=true")
        self.assertTrue(lines[3].startswith("--"))
        self.assertIn("--Disk report · 215.9 GB of 228.3 GB used | bash=/usr/bin/python3 param1=/Users/x/.mac-reaper/reaper.py "
                      "param2=--report terminal=false refresh=true sfimage=chart.pie", lines)

    def test_a_fast_drop_in_free_space_is_explained(self):
        free = 12976440
        self.write("disk.tsv", "%d\t%d\t3000\n" % (NOW - 3000, free + 2516582))
        lines = self.lines()
        self.assertTrue(lines[2].startswith(":internaldrive: Disk 94% full · 12.4 GB free · down 2.4 GB | "))
        self.assertEqual(text(lines[3:7]), ["--Free space down 2.4 GB in the last hour",
                                            "--2.4 GB of that is swap: memory written to disk. Quitting an app gives it back.",
                                            "--Swap files take 7.0 GB of this disk; a restart gives it back",
                                            "-----"])

    def test_swap_on_disk_only_when_it_is_over_a_gigabyte(self):
        self.assertIn("--Swap files take 7.0 GB of this disk; a restart gives it back", text(self.lines()))
        self.assertFalse(any("Swap files take" in l for l in self.lines(fake_mac(swap="500.00M", total="512.00M"))))

    def test_a_drop_that_is_not_swap(self):
        self.write("disk.tsv", "%d\t%d\t5530\n" % (NOW - 1800, 12976440 + 1572864))
        t = text(self.lines())
        self.assertEqual(t[3:5], ["--Free space down 1.5 GB in the last 30 min",
                                  "--Not swap: files are growing. Find more space shows what grew since the last scan."])

    def test_small_drops_are_not_mentioned(self):
        self.write("disk.tsv", "%d\t%d\t5530\n" % (NOW - 3000, 12976440 + 500000))
        self.assertEqual(self.lines()[2].split(" | ")[0], ":internaldrive: Disk 94% full · 12.4 GB free")
        self.assertEqual(len(self.state().disk_samples()), 2)

    def test_nothing_to_clear(self):
        self.assertEqual(text(self.lines(CALM_SWAP()))[3:8], ["--Free up space… · pick from a list, press Enter", "-----",
                                                             "--Nothing to clear right now", "-----", "--Find more space…"])
        pick = self.lines(CALM_SWAP())[3]
        self.assertIn("param2=--pick terminal=false refresh=true sfimage=sparkles", pick)

    def test_clear_items_sit_in_the_disk_submenu(self):
        self.write("candidates.tsv",
                   "npm\tauto\t13584\tnpm download cache\t-\n"
                   "brew\tauto\t-1\tOld Homebrew downloads and versions\t-\n"
                   "simulators\tauto\t-1\tUnavailable iOS simulators\t-\n"
                   "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        lines = self.lines(CALM_SWAP())
        self.assertEqual(text(lines[5:14]), ["--Needs your OK · 1.5 GB", "--Caches of open apps · 1.5 GB · open now: Code",
                                             "--Clear all of these…", "-----", "--Safe to clear · 13 MB",
                                             "--npm download cache · 13 MB",
                                             "--Clear all safe items now, plus 2 clean-up commands", "-----",
                                             "--Find more space…"])
        self.assertIn("sfimage=trash", lines[7])
        self.assertIn("param2=--approve param3=caches-open", lines[6])

    def test_only_safe_items(self):
        self.write("candidates.tsv", "npm\tauto\t13584\tnpm download cache\t-\nbrew\tauto\t-1\tbrew\t-\n")
        self.assertEqual(text(self.lines(CALM_SWAP()))[5:8], ["--Safe to clear · 13 MB", "--npm download cache · 13 MB",
                                                   "--Clear all safe items now, plus 1 clean-up command"])

    def test_find_space_before_any_scan(self):
        line = next(l for l in self.lines() if l.startswith("--Find more space"))
        self.assertEqual(line, "--Find more space… | bash=/usr/bin/python3 param1=/Users/x/.mac-reaper/reaper.py "
                               "param2=--find-space terminal=false refresh=true sfimage=magnifyingglass")

    def test_find_space_lists_the_last_scan_one_level_deeper(self):
        items = [
            {"id": "simulators", "kind": "command", "kb": 6081740, "label": "iOS simulators", "detail": "d",
             "category": "tools", "paths": [], "command": ["xcrun", "simctl", "delete", "all"]},
            {"id": "build:/Users/x/git_repos/myapp", "kind": "delete", "kb": 1153433, "label": "myapp · build output",
             "detail": "d", "category": "projects", "paths": ["/Users/x/git_repos/myapp/ios/build-sim"], "command": []},
            {"id": "claude", "kind": "reveal", "kb": 16357785, "label": "Claude desktop app data", "detail": "d",
             "category": "tools", "paths": ["/Users/x/Library/Application Support/Claude"], "command": []},
        ]
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW) - 3 * 3600, "items": items}))
        t = text(self.lines())
        i = t.index("--Find more space · 22.5 GB")
        self.assertEqual(t[i + 1:i + 11], ["----Safe to delete · comes back by itself · 1.1 GB",
                                           "----:checkmark.shield.fill: myapp · build output · 1.1 GB · delete…", "-------",
                                           "----Check first · needs a reinstall or loses data · 5.8 GB",
                                           "----:exclamationmark.triangle.fill: iOS simulators · 5.8 GB · remove…", "-------",
                                           "----Your call · opens in Finder · 15.6 GB",
                                           "----:folder: Claude desktop app data · 15.6 GB · show in Finder", "-------",
                                           "----Scan again · last scan 3 hours ago"])
        lines = self.lines()
        free = next(l for l in lines if l.startswith("----:checkmark.shield.fill: myapp"))
        self.assertIn('param2=--free param3=build:/Users/x/git_repos/myapp terminal', free)
        self.assertTrue(free.endswith("refresh=true symbolize=true sfcolor=#30D158"))
        warn = next(l for l in lines if l.startswith("----:exclamationmark"))
        self.assertTrue(warn.endswith("symbolize=true sfcolor=#FF9F0A"))
        self.assertTrue(next(l for l in lines if l.startswith("----:folder:")).endswith("symbolize=true"))

    def test_colons_in_a_label_are_not_read_as_symbols(self):
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW), "items": [
            {"id": "ollama:qwen3:4b", "kind": "command", "kb": 2621440, "label": "Ollama model qwen3:4b:q8", "detail": "d",
             "category": "tools", "paths": [], "command": ["ollama", "rm", "qwen3:4b"]}]}))
        line = next(l for l in self.lines() if "Ollama model" in l)
        self.assertTrue(line.startswith("----:exclamationmark.triangle.fill: Ollama model qwen3\u22364b\u2236q8 · 2.5 GB"))
        self.assertIn("param3=ollama:qwen3:4b", line)

    def test_scan_in_progress(self):
        self.write(".scanning", "%d\t%d\n" % (NOW - 20, os.getpid()))
        lines = self.lines()
        self.assertIn("  :hourglass: | ", lines[0])
        self.assertEqual(text(lines)[lines.index(next(l for l in lines if l.startswith("--Looking")))],
                         "--Looking for space you could free… started 20 s ago")
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW) - 600, "items": []}))
        t = text(self.lines())
        i = t.index("--Find more space · scanning…")
        self.assertEqual(t[i + 1], "----Scanning now · started 20 s ago · you'll get a notification")

    def test_a_stale_scan_marker_is_ignored(self):
        self.write(".scanning", "%d\t%d\n" % (NOW - 3600, os.getpid()))
        self.assertNotIn(":hourglass:", self.lines()[0])

    def test_find_space_with_nothing_found(self):
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW), "items": []}))
        t = text(self.lines())
        i = t.index("--Find more space · nothing big found")
        self.assertEqual(t[i + 1], "----Scan again · last scan just now")

    # ---------------------------------------------------------------- memory section

    def test_memory_line_wording(self):
        line = next(l for l in self.lines() if ":memorychip: Memory" in l)
        self.assertEqual(line, ":memorychip: Memory 77% used · tight · swap 5.4 GB | bash=/usr/bin/true terminal=false symbolize=true")
        fine = next(l for l in self.lines(fake_mac(pressure="1")) if ":memorychip: Memory" in l)
        self.assertTrue(fine.startswith(":memorychip: Memory 77% used · fine now · 5.4 GB still in swap | "))
        calm = next(l for l in self.lines(fake_mac(swap="100.00M", pressure="1", mem_free="60")) if ":memorychip: Memory" in l)
        self.assertTrue(calm.startswith(":memorychip: Memory 40% used · fine · swap 100 MB | "))

    def memory_submenu(self, runner=None):
        lines = self.lines(runner)
        i = next(n for n, l in enumerate(lines) if l.startswith(":memorychip: Memory"))
        sub = []
        for line in lines[i + 1:]:
            if line == "---" or not line.startswith("--"):
                break
            sub.append(line)
        return sub

    def test_apps_that_can_be_quit_come_first(self):
        self.write("memory.tsv", "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n"
                                 "1900\tcom.apple.Virtualization.VirtualMachine\t-\n"
                                 "1200\tClaude\t/Applications/Claude.app\n319\tWindowServer\t-\n")
        sub = self.memory_submenu()
        self.assertEqual(text(sub), ["--Quit an app to free memory", "--Visual Studio Code · 1.9 GB · quit…",
                                     "--Claude · 1.2 GB · quit…", "-----", "--Also using memory",
                                     "--com.apple.Virtualization.VirtualMachine · 1.9 GB", "--WindowServer · 319 MB",
                                     "-----", "--Memory report"])
        self.assertEqual(sub[1], '--Visual Studio Code · 1.9 GB · quit… | bash=/usr/bin/python3 '
                                 'param1=/Users/x/.mac-reaper/reaper.py param2=--app '
                                 'param3="/Applications/Visual Studio Code.app" terminal=false refresh=true sfimage=xmark.circle')

    def test_simulator_apps_become_one_shut_down_line(self):
        sim = "/private/var/run/x/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot"
        self.write("memory.tsv", "5782\tVisual Studio Code\t/Applications/Visual Studio Code.app\n"
                                 "373\tNews\t%s/Applications/News.app\n"
                                 "276\tUnityPosterApp\t%s/Applications/UnityPosterApp.app\n" % (sim, sim))
        sub = self.memory_submenu()
        self.assertEqual(text(sub)[:3], ["--Quit an app to free memory", "--Visual Studio Code · 5.6 GB · quit…",
                                         "--iOS Simulator · 649 MB · shut down…"])
        self.assertEqual(sub[2], "--iOS Simulator · 649 MB · shut down… | bash=/usr/bin/python3 "
                                 "param1=/Users/x/.mac-reaper/reaper.py param2=--shutdown-simulators "
                                 "terminal=false refresh=true sfimage=iphone")
        self.assertFalse(any("UnityPosterApp" in l or "News" in l for l in sub))

    def test_apps_title_when_memory_is_fine(self):
        self.write("memory.tsv", "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n")
        self.assertEqual(text(self.memory_submenu(fake_mac(pressure="1", swap="100.00M")))[0], "--Apps using the most memory")

    def test_without_a_snapshot_only_the_report(self):
        self.assertEqual(text(self.memory_submenu()), ["--Memory report"])

    def test_colima_stop_only_when_running(self):
        runner = fake_mac(**{"pgrep -f limactl": Result(0)})
        runner.programs.add("colima")
        self.assertEqual(self.memory_submenu(runner)[0], "--Stop colima to free memory | bash=/opt/homebrew/bin/colima "
                                                         "param1=stop terminal=false refresh=true sfimage=stop.circle")
        self.assertFalse(any("Stop colima" in l for l in self.lines()))

    def live_menu(self, runner=None, **snap):
        data = {"at": int(NOW), "apps": [], "dev": [], "booted": None}
        data.update(snap)
        self.write("apps.json", json.dumps(data))
        return Menu(self.settings(), self.state(), runner or fake_mac(), PY, ENTRY).render()

    def test_an_app_with_parts_opens_a_submenu(self):
        lines = self.live_menu(apps=[{"name": "Visual Studio Code", "mb": 5800, "path": "/Applications/Visual Studio Code.app",
                                      "parts": [["Java (extension)", 1900], ["extensions", 1200]]}])
        i = next(n for n, l in enumerate(lines) if l.startswith("--Visual Studio Code · 5.7 GB"))
        self.assertIn("bash=/usr/bin/true", lines[i])
        self.assertEqual(text(lines[i + 1:i + 6]), ["----Quit Visual Studio Code…", "-------", "----What's using it",
                                                    "----Java (extension) · 1.9 GB", "----extensions · 1.2 GB"])
        self.assertIn('param2=--app param3="/Applications/Visual Studio Code.app"', lines[i + 1])

    def test_swap_on_a_low_disk_offers_restart_or_quitting_the_biggest_app(self):
        low = Result(0, "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                        "/dev/disk3s5 239362496 233000000 6000000 98% /System/Volumes/Data\n")
        lines = self.live_menu(runner=fake_mac(swap="3686.00M", total="3686.00M", df=low),
                               apps=[{"name": "Visual Studio Code", "mb": 6553, "path": "/Applications/Visual Studio Code.app", "parts": []}])
        t = text(lines)
        i = t.index("--Swap files take 3.6 GB of this disk")
        self.assertEqual(t[i + 1:i + 3], ["--Restart to get back about 3.6 GB · swap files are deleted when the Mac restarts",
                                          "--Or quit Visual Studio Code (6.4 GB) so swap can shrink · quit…"])
        self.assertIn('param2=--app param3="/Applications/Visual Studio Code.app"', lines[i + 2])

    def test_nothing_measured_to_clear_offers_only_the_commands(self):
        self.write("candidates.tsv", "caches-idle\tauto\t0\tApp caches (apps not open)\t-\n"
                                     "brew\tauto\t-1\tOld Homebrew downloads and versions\t-\n"
                                     "simulators\tauto\t-1\tUnavailable iOS simulators\t-\n")
        t = text(self.lines())
        i = t.index("--Safe to clear · nothing measured")
        self.assertEqual(t[i + 1], "--Run the routine clean-up: Old Homebrew downloads and versions, Unavailable iOS simulators")
        self.assertFalse(any("App caches (apps not open) · 0 MB" in l for l in t))

    def test_the_colima_vm_can_be_stopped_from_its_line(self):
        runner = fake_mac(**{"pgrep -f limactl": Result(0)})
        runner.programs.add("colima")
        lines = self.live_menu(runner, apps=[{"name": "colima virtual machine", "mb": 1900, "path": "-", "parts": []}])
        self.assertIn("--colima virtual machine · 1.9 GB · stop… | bash=/opt/homebrew/bin/colima param1=stop "
                      "terminal=false refresh=true sfimage=stop.circle", lines)
        self.assertFalse(any("Stop colima to free memory" in l for l in lines))

    def test_programs_left_running(self):
        lines = self.live_menu(dev=[{"pid": 203, "started": 1764000000, "program": "node", "project": "website",
                                     "mb": 300, "age": 2 * 86400 + 3600}])
        self.assertIn("--Left running from a terminal | size=12", lines)
        self.assertIn("--node · website · 300 MB · running 2 days · stop… | bash=/usr/bin/python3 "
                      "param1=/Users/x/.mac-reaper/reaper.py param2=--stop-process param3=203 param4=1764000000 "
                      "terminal=false refresh=true sfimage=stop.circle", lines)

    def test_an_app_that_has_quit_leaves_the_menu_at_once(self):
        lines = self.live_menu(apps=[{"name": "Google Chrome", "mb": 698, "path": "/Applications/Google Chrome.app",
                                      "parts": [["windows and tabs", 500], ["main", 198]]},
                                     {"name": "Claude", "mb": 1900, "path": "/Applications/Claude.app", "parts": []}],
                               dev=[{"pid": 4242, "started": 1, "program": "node", "project": "x", "mb": 300, "age": 9000}])
        self.assertFalse(any("Google Chrome" in l for l in lines))
        self.assertTrue(any(l.startswith("--Claude · 1.9 GB · quit…") for l in lines))
        self.assertFalse(any("Left running from a terminal" in l for l in lines))

    def test_busy_shows_at_the_top_and_in_the_menu_bar(self):
        self.write(".busy", "%d\t%d\tDeleting colima virtual machine\n" % (NOW - 20, os.getpid()))
        lines = self.lines()
        self.assertIn("  :trash: | ", lines[0])
        self.assertEqual(lines[2], "Deleting colima virtual machine… · 20 s | size=13 sfimage=trash")
        self.assertEqual(lines[3], "---")

    def test_activity_submenu(self):
        self.write("reaper.log", "2026-12-02 15:31:00 find space: freed 4.0 GB from colima virtual machine\n")
        self.write(".watch-last", "%d\tscanned, nothing grew\n" % (NOW - 300))
        from unittest import mock
        from mac_reaper import watch
        with mock.patch.object(watch, "plist_path", return_value=self.write("agent.plist", "x")):
            t = text(self.lines())
        i = t.index("Activity · watcher looked 5 min ago")
        self.assertEqual(t[i + 1:i + 6], ["--Watcher every 30 min · last look 5 min ago · scanned, nothing grew", "-----",
                                          "--15:31 · Freed 4.0 GB · colima virtual machine", "-----", "--Open the full log"])

    def test_activity_lines_can_be_clicked(self):
        self.write("reaper.log", "2026-12-02 11:00:00 NOTIFY [Mac Reaper: memory is tight] Swap 8625 MB. Biggest: Visual Studio Code 7396 MB\n"
                                 "2026-12-02 15:30:00 NOTIFY [Mac Reaper: memory is tight] Swap 9938 MB. Biggest: Visual Studio Code 9820 MB\n")
        self.write(".stamp-check", "%d\n" % (NOW - 240))
        lines = self.lines()
        check = next(l for l in lines if l.startswith("--Background check every"))
        self.assertTrue(check.startswith("--Background check every 10 min · last ran 4 min ago | bash=/bin/launchctl param1=kickstart"))
        warned = next(l for l in lines if "Warned" in l)
        self.assertTrue(warned.startswith("--15:30 · Warned: memory is tight · Visual Studio Code 9.6 GB · 2× since 11:00 | "), warned)
        self.assertIn('param2=--event param3="2026-12-02 15:30:00"', warned)

    def test_activity_offers_to_switch_the_watcher_on(self):
        t = text(self.lines())
        i = t.index("Activity · watcher off")
        self.assertTrue(t[i + 1].startswith("--Switch the watcher on"))
        self.assertIn("param2=--install-watch", next(l for l in self.lines() if l.startswith("--Switch the watcher on")))

    def test_restart_hint(self):
        rows = "".join("%d\t9000000\t6000\n" % (NOW - m * 60) for m in (170, 120, 60, 10))
        self.write("disk.tsv", rows)
        lines = self.live_menu(booted=int(NOW) - 6 * 86400)
        self.assertIn("--Restart recommended · swap has stayed above 4.0 GB for 3 hours, up 6 days · gives back 5.4 GB of disk", text(lines))
        self.write("disk.tsv", rows.replace("\t6000\n", "\t100\n", 1))
        self.assertNotIn("--Restart recommended · swap has stayed above 4.0 GB for 3 hours, up 6 days · gives back 5.4 GB of disk",
                         text(self.live_menu(booted=int(NOW) - 6 * 86400)))

    def test_where_the_space_goes(self):
        self.write("diskmap.json", json.dumps({"scanned_at": int(NOW) - 60, "volumes": [["macOS", 12 * 2 ** 20]],
                                               "snapshots": [], "roots": ["/Applications"], "unreadable": 0,
                                               "sizes": {"/Applications": 30 * 2 ** 20}}))
        t = text(self.lines(CALM_SWAP()))
        i = t.index("--Where the space goes · 215.9 GB used")
        self.assertEqual(t[i + 1:i + 4], ["----macOS · 12.0 GB", "-------", "----/Applications · 30.0 GB"])

    # ---------------------------------------------------------------- history and controls


    def test_history_newest_first(self):
        self.write("history.tsv", "2026-12-01 10:00\tauto\t13584\tnpm\tnpm download cache\n"
                                  "2026-12-02 11:11\tapproved\t1629000\tcaches-open\tCaches of open apps\n")
        t = text(self.lines())
        i = next(n for n, l in enumerate(t) if l.startswith("Cleared today"))
        self.assertEqual(t[i:i + 3], ["Cleared today 1.6 GB · 7 days 1.6 GB", "--All time 1.6 GB", "-----"])
        self.assertEqual(t[i + 3:i + 5], ["--2026-12-02 11:11 · Caches of open apps · 1.6 GB",
                                          "--2026-12-01 10:00 · npm download cache · 13 MB"])

    def test_nothing_cleared_yet(self):
        self.assertIn("--Nothing cleared yet", text(self.lines()))

    def test_snooze_choices_and_resume(self):
        self.assertIn("--For 4 hours", text(self.lines()))
        self.write(".snooze", "%d\tWed 18:00\n" % (NOW + 600))
        self.assertIn("Warnings snoozed until Wed 18:00 · click to resume", text(self.lines()))

    def test_last_check_age(self):
        for ago, expected in ((20, "just now"), (9 * 60, "9 min ago"), (3 * 3600, "3 hours ago"), (3 * 86400, "3 days ago")):
            with self.subTest(ago=ago):
                self.write(".stamp-check", "%d\n" % (NOW - ago))
                self.assertIn("--Last background check %s | size=12" % expected, self.lines())

    def test_settings_log_and_version(self):
        lines = self.lines()
        i = lines.index("More | bash=/usr/bin/true terminal=false sfimage=ellipsis.circle")
        self.assertEqual(text(lines[i + 1:i + 5]), ["--Full report", "--Rescan now", "--Settings", "--Log"])
        self.assertIn("--Settings | bash=/usr/bin/open param1=-t param2=%s/config terminal=false" % self.dir, lines)
        self.assertIn("--Log | bash=/usr/bin/open param1=-t param2=%s/reaper.log terminal=false" % self.dir, lines)
        self.assertEqual(lines[-1], "--Mac Reaper %s (Python) | size=12" % __version__)

    def test_every_submenu_line_has_an_action(self):
        self.write("candidates.tsv", "npm\tauto\t13584\tnpm download cache\t-\n")
        self.write("memory.tsv", "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n")
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW), "items": []}))
        lines = self.lines()
        for i, line in enumerate(lines[1:-1], start=1):
            depth = (len(line) - len(line.lstrip("-"))) // 2
            nxt = lines[i + 1]
            if line.lstrip("-") and not line.lstrip("-").startswith("-") and nxt.startswith("--" * (depth + 1)) \
                    and not nxt.startswith("--" * (depth + 1) + "-"):
                with self.subTest(line=line.split(" | ")[0]):
                    self.assertIn("bash=", line)

    def test_menu_is_short(self):
        self.write("candidates.tsv", "npm\tauto\t13584\tnpm download cache\t-\n")
        self.write("memory.tsv", "1984\tVisual Studio Code\t/Applications/Visual Studio Code.app\n")
        top = [l for l in self.lines() if not l.startswith("--") and l != "---"]
        self.assertLessEqual(len(top), 8)


class StatusTest(ReaperDirTest):
    def test_status_text(self):
        self.write("candidates.tsv", "npm\tauto\t13584\tnpm download cache\t-\n"
                                     "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        self.write("reaper.log", "2026-12-02 16:05:33 check: 93% full\n")
        out = Menu(self.settings(), self.state(), fake_mac(), PY, ENTRY).status()
        self.assertEqual(out[0], "Disk:       94% full, 12.4 GB free of 228.3 GB   (acts below 10 GB free)")
        self.assertEqual(out[1], "Memory:     tight (pressure 2), swap 5530 MB, 77% of memory in use")
        self.assertTrue(out[2].startswith("Top memory: Visual Studio Code 1398 MB, Claude 1022 MB"))
        self.assertIn("Schedule:   not installed", out)
        self.assertIn("SwiftBar:   plugin not installed", out)
        self.assertIn("safe              13 MB  npm download cache", out)
        self.assertIn("needs OK         1.5 GB  Caches of open apps  (open now: Code)", out)
        self.assertEqual(out[-2:], ["--- last log lines ---", "2026-12-02 16:05:33 check: 93% full"])

    def test_status_lists_the_last_scan(self):
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW) - 120, "items": [
            {"id": "colima", "kind": "command", "kb": 4194304, "label": "colima virtual machine", "detail": "d",
             "category": "tools", "paths": [], "command": ["colima", "delete", "-f"]}]}))
        out = Menu(self.settings(), self.state(), fake_mac(), PY, ENTRY).status()
        i = out.index("--- could free more (scanned 2 min ago) ---")
        self.assertEqual(out[i + 1], "command          4.0 GB  colima virtual machine")

    def test_status_writes_the_memory_snapshot(self):
        Menu(self.settings(), self.state(), fake_mac(), PY, ENTRY).status()
        self.assertTrue((self.dir / "memory.tsv").read_text().startswith("1398\tVisual Studio Code\t/Applications/"))


class RobustnessTest(ReaperDirTest):
    """The menu is drawn every minute: it must never fail, whatever state the files are in."""

    FILES = ("candidates.tsv", "history.tsv", "memory.tsv", "suggestions.json", "diskmap.json", "apps.json",
             "disk.tsv", ".snooze", ".stamp-check", ".scanning", "config")

    def render(self, runner):
        os.environ.pop("MAC_REAPER_STRICT", None)
        menu = Menu(self.settings(), self.state(), runner, PY, ENTRY)
        lines = menu.render()
        self.assertTrue(lines[0].startswith((":internaldrive:", ":memorychip:", " |")))
        self.assertTrue(lines[-1].startswith("--Mac Reaper"))
        menu.status()
        return lines

    def test_garbage_in_every_file(self):
        for junk in ("", "garbage\n", "\t\t\t\n", "{\"items\": 5}", "[1, 2]", "{\"apps\": [{\"name\": 1}], \"at\": 99999999999}",
                     "1\t2\n", "\x00\xff\n"):
            with self.subTest(junk=junk):
                for name in self.FILES:
                    (self.dir / name).write_text(junk, encoding="utf-8", errors="replace")
                self.render(fake_mac())

    def test_every_command_failing(self):
        from mac_reaper.runner import FakeRunner
        self.render(FakeRunner({}))

    def test_odd_names_and_paths(self):
        self.write("memory.tsv", '500\tMy "App" | Pro\t/Applications/My "App" | Pro.app\n300\t\t-\n')
        self.write("suggestions.json", json.dumps({"scanned_at": int(NOW), "items": [
            {"id": "file:/Users/x/a|b.iso", "kind": "reveal", "kb": 2 ** 21, "label": 'a|b "c".iso · in x', "detail": "d",
             "category": "files", "paths": ["/Users/x/a|b.iso"], "command": []}]}))
        for line in self.render(fake_mac()):
            self.assertLessEqual(line.count(" | "), 1, line)
