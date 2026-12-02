import unittest

from mac_reaper import system
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.state import AppMemory

from helpers import PS, TOP, ReaperDirTest, fake_mac


class SwapTest(unittest.TestCase):
    def test_units(self):
        self.assertEqual(system.parse_swapusage("total = 7168.00M  used = 6333.25M  free = 834.75M  (encrypted)"), 6333)
        self.assertEqual(system.parse_swapusage("total = 8.00G  used = 1.50G  free = 6.50G"), 1536)
        self.assertEqual(system.parse_swapusage("total = 1024.00K  used = 512.00K  free = 512.00K"), 0)

    def test_missing_or_garbled(self):
        self.assertIsNone(system.parse_swapusage(""))
        self.assertIsNone(system.parse_swapusage("used = lots"))

    def test_failed_command(self):
        self.assertIsNone(system.swap_used_mb(FakeRunner({"sysctl": Result(1)})))


class PressureTest(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(system.pressure_level(fake_mac(pressure="4")), 4)
        self.assertIsNone(system.pressure_level(FakeRunner({"sysctl": Result(1)})))


class MemoryUsedTest(unittest.TestCase):
    def test_from_free_percentage(self):
        self.assertEqual(system.memory_used_pct(fake_mac(mem_free="23")), 77)
        self.assertEqual(system.memory_used_pct(fake_mac(mem_free="100")), 0)

    def test_unknown(self):
        self.assertIsNone(system.memory_used_pct(FakeRunner({"memory_pressure": Result(1)})))
        self.assertIsNone(system.memory_used_pct(FakeRunner({"memory_pressure": Result(0, "nothing useful\n")})))


class MemStateTest(ReaperDirTest):
    def test_pressure_decides_when_known(self):
        s = self.settings()
        self.assertEqual(system.mem_state(12000, 1, s), "fine")
        self.assertEqual(system.mem_state(0, 2, s), "tight")
        self.assertEqual(system.mem_state(0, 4, s), "critical")

    def test_swap_thresholds_when_pressure_unknown(self):
        s = self.settings()
        self.assertEqual(system.mem_state(100, None, s), "fine")
        self.assertEqual(system.mem_state(4096, None, s), "tight")
        self.assertEqual(system.mem_state(10240, None, s), "critical")


class DiskTest(ReaperDirTest):
    def test_reads_df(self):
        disk = system.read_disk(fake_mac())
        self.assertEqual(disk, system.Disk(239362496, 12976440, 94))

    def test_df_failure_reads_as_unknown(self):
        disk = system.read_disk(FakeRunner({"df": Result(1)}))
        self.assertFalse(disk.ok)
        self.assertEqual(disk.pct, 0)

    def test_low_and_critical(self):
        s = self.settings()
        self.assertTrue(system.is_low(system.Disk(100, 9 * 1048576, 90), s))
        self.assertFalse(system.is_low(system.Disk(100, 11 * 1048576, 90), s))
        self.assertTrue(system.is_crit(system.Disk(100, 4 * 1048576, 90), s))
        self.assertFalse(system.is_crit(system.Disk(100, 6 * 1048576, 90), s))

    def test_percentage_trigger(self):
        s = self.settings(WARN_USED_PCT=90)
        self.assertTrue(system.is_low(system.Disk(100, 50 * 1048576, 91), s))


class GroupMemoryTest(unittest.TestCase):
    def setUp(self):
        self.rows = system.group_memory(TOP, PS)
        self.by_name = {r.name: r for r in self.rows}

    def test_helpers_add_up_under_their_app(self):
        self.assertEqual(self.by_name["Visual Studio Code"].mb, 1398)

    def test_biggest_first(self):
        self.assertEqual([r.name for r in self.rows][:3], ["Visual Studio Code", "Claude", "WindowServer"])

    def test_which_apps_can_be_quit(self):
        self.assertEqual(self.by_name["Visual Studio Code"].path, "/Applications/Visual Studio Code.app")
        self.assertEqual(self.by_name["Calculator"].path, "/System/Applications/Calculator.app")
        self.assertEqual(self.by_name["SwiftBar"].path, "-")
        self.assertEqual(self.by_name["WindowServer"].path, "-")

    def test_simulator_processes_add_up_to_one_entry(self):
        sim = "/private/var/run/com.apple.security.cryptexd/mnt/x/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot"
        ps = ("  10 100 %s/Applications/News.app/News\n"
              "  11 100 %s/Applications/UnityPosterApp.app/UnityPosterApp\n"
              "  12 100 %s/System/Library/CoreServices/SpringBoard.app/SpringBoard\n"
              "  13 100 /Applications/Claude.app/Contents/MacOS/Claude\n") % (sim, sim, sim)
        top = "PID MEM\n10 373M\n11 276M\n12 163M\n13 500M\n"
        rows = system.group_memory(top, ps)
        self.assertEqual(rows, [AppMemory(812, "iOS Simulator", "-"), AppMemory(500, "Claude", "/Applications/Claude.app")])

    def test_merge_simulator_rows_written_by_bash(self):
        rows = [AppMemory(5782, "Visual Studio Code", "/Applications/Visual Studio Code.app"),
                AppMemory(373, "News", "/private/var/run/com.apple.security.cryptexd/mnt/x/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/Applications/News.app"),
                AppMemory(300, "Music", "/Applications/Music.app"),
                AppMemory(276, "UnityPosterApp", "/private/var/run/com.apple.security.cryptexd/mnt/x/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/Applications/UnityPosterApp.app"),
                AppMemory(163, "SpringBoard", "-")]
        self.assertEqual([(r.mb, r.name) for r in system.merge_simulator(rows)],
                         [(5782, "Visual Studio Code"), (649, "iOS Simulator"), (300, "Music"), (163, "SpringBoard")])
        self.assertEqual(system.merge_simulator(rows[:1]), rows[:1])

    def test_under_1_mb_is_dropped(self):
        self.assertNotIn("Finder", self.by_name)

    def test_falls_back_to_resident_memory_without_top(self):
        rows = {r.name: r for r in system.group_memory("", PS)}
        self.assertEqual(rows["Visual Studio Code"].mb, (197000 + 356000) // 1024)

    def test_top_memory_text(self):
        rows = [AppMemory(1984, "Visual Studio Code", "-"), AppMemory(897, "Claude", "-")]
        self.assertEqual(system.top_memory(rows, 5), "Visual Studio Code 1984 MB, Claude 897 MB")


class OtherChecksTest(unittest.TestCase):
    def test_colima_only_when_its_vm_runs(self):
        on = FakeRunner({"pgrep -f limactl": Result(0)}, programs=["colima"])
        off = FakeRunner({"pgrep -f limactl": Result(1)}, programs=["colima"])
        self.assertEqual(system.colima_running(on), "/opt/homebrew/bin/colima")
        self.assertIsNone(system.colima_running(off))
        self.assertIsNone(system.colima_running(FakeRunner({})))

    def test_plugin_dir(self):
        runner = FakeRunner({"defaults": Result(0, "/Users/x/swiftbar\n")})
        self.assertEqual(system.plugin_dir(runner), "/Users/x/swiftbar")
        self.assertEqual(system.plugin_dir(FakeRunner({"defaults": Result(1)})), "")
