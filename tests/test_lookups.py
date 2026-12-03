"""Tests for the disk map, editor extensions, Spotlight lookups, simulator runtimes and processes."""

import json
import os
import plistlib
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from mac_reaper import diskmap, editors, processes, space, spotlight
from mac_reaper.runner import FakeRunner, Result

from helpers import NOW, ReaperDirTest

DAY = 86400


class HomeTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="reaper-home-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()


# ---------------------------------------------------------------------- disk map

APFS = plistlib.dumps({"Containers": [
    {"Volumes": [{"Name": "Other disk", "Roles": ["Data"], "DeviceIdentifier": "disk9s1", "CapacityInUse": 10 ** 9}]},
    {"Volumes": [
        {"Name": "Macintosh HD", "Roles": ["System"], "DeviceIdentifier": "disk3s1", "CapacityInUse": 12 * 2 ** 30},
        {"Name": "Data", "Roles": ["Data"], "DeviceIdentifier": "disk3s5", "CapacityInUse": 190 * 2 ** 30},
        {"Name": "VM", "Roles": ["VM"], "DeviceIdentifier": "disk3s6", "CapacityInUse": 9 * 2 ** 30},
        {"Name": "Preboot", "Roles": ["Preboot"], "DeviceIdentifier": "disk3s2", "CapacityInUse": 6 * 2 ** 30},
        {"Name": "Recovery", "Roles": ["Recovery"], "DeviceIdentifier": "disk3s3", "CapacityInUse": 2 ** 30},
    ]}]}).decode()
DF = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk3s5 239362496 1 12976440 95% /System/Volumes/Data\n"


class DiskMapTest(HomeTest):
    def test_volumes_of_the_startup_container(self):
        runner = FakeRunner({"diskutil apfs list -plist": Result(0, APFS), "df": Result(0, DF)})
        self.assertEqual(diskmap.volumes(runner), [
            ("Your files and apps", 190 * 2 ** 20), ("macOS", 12 * 2 ** 20), ("Swap and sleep image", 9 * 2 ** 20),
            ("macOS startup and recovery", 7 * 2 ** 20)])

    def test_volumes_when_diskutil_fails(self):
        self.assertEqual(diskmap.volumes(FakeRunner({"diskutil": Result(1), "df": Result(0, DF)})), [])
        self.assertEqual(diskmap.volumes(FakeRunner({"diskutil": Result(0, "not a plist"), "df": Result(0, DF)})), [])

    def test_snapshots(self):
        out = ("Snapshots for disk /:\ncom.apple.TimeMachine.2026-12-02-101500.local\n"
               "com.apple.TimeMachine.2026-11-30-090000.local\n")
        self.assertEqual(diskmap.snapshots(FakeRunner({"tmutil": Result(0, out)})), ["2026-11-30", "2026-12-02"])

    def test_measure_counts_unreadable_folders(self):
        runner = FakeRunner({"du": Result(1, "100\t/h/a\n300\t/h\n", "du: /h/Mail: Operation not permitted\n")})
        self.assertEqual(diskmap.measure(runner, Path("/h")), ({"/h/a": 100, "/h": 300}, 1))

    def sample(self, at, sizes, baseline=None):
        data = {"scanned_at": at, "volumes": [("macOS", 12 * 2 ** 20)], "snapshots": [], "roots": [str(self.home)],
                "sizes": sizes, "unreadable": 0}
        if baseline is not None:
            data["baseline"] = baseline
        return data

    def test_baseline_is_kept_about_a_week(self):
        h = str(self.home)
        diskmap.save(self.state(), self.sample(NOW - 10 * DAY, {h: 1}))
        diskmap.save(self.state(), self.sample(NOW - 5 * DAY, {h: 2}))
        self.assertEqual(diskmap.load(self.state())["baseline"]["sizes"], {h: 1})
        diskmap.save(self.state(), self.sample(NOW, {h: 3}))
        self.assertEqual(diskmap.load(self.state())["baseline"]["sizes"], {h: 2})

    def test_growth_names_the_folder_that_grew(self):
        h = str(self.home)
        lib, claude, docs = h + "/Library", h + "/Library/Claude", h + "/Documents"
        current = self.sample(NOW, {h: 100 * 2 ** 20, lib: 60 * 2 ** 20, claude: 30 * 2 ** 20, docs: 10 * 2 ** 20},
                              baseline={"scanned_at": NOW - 6 * DAY,
                                        "sizes": {h: 96 * 2 ** 20, lib: 57 * 2 ** 20, claude: 27 * 2 ** 20, docs: 10 * 2 ** 20}})
        self.assertEqual(diskmap.growth(current), [(claude, 3 * 2 ** 20)])

    def test_menu_lines(self):
        h = str(self.home)
        sizes = {h: 150 * 2 ** 20, h + "/Library": 60 * 2 ** 20, h + "/Library/Application Support": 30 * 2 ** 20,
                 h + "/Pictures": 4 * 2 ** 20, h + "/small": 2 ** 10, "/Applications": 30 * 2 ** 20,
                 "/Applications/Xcode.app": 14 * 2 ** 20}
        current = dict(self.sample(NOW - 120, sizes), roots=[h, "/Applications"], snapshots=["2026-11-30"],
                       unreadable=3)
        lines = diskmap.menu_lines(current, self.home, NOW, lambda p: "REVEAL(%s)" % p)
        self.assertEqual(lines, [
            "macOS · 12.0 GB | size=12",
            "Time Machine snapshots on this Mac · 1, oldest 2026-11-30 | size=12",
            "---",
            "Home folder · 150.0 GB | bash=/usr/bin/true terminal=false",
            "--Library · 60.0 GB | bash=/usr/bin/true terminal=false",
            "----Application Support · 30.0 GB | REVEAL(%s/Library/Application Support)" % h,
            "--Pictures · 4.0 GB | REVEAL(%s/Pictures)" % h,
            "/Applications · 30.0 GB | bash=/usr/bin/true terminal=false",
            "--Xcode.app · 14.0 GB | REVEAL(/Applications/Xcode.app)",
            "---",
            "Measured 2 min ago · 3 folders macOS keeps private weren't counted | size=12"])

    def test_scan_measures_each_root_that_exists(self):
        (self.home / "a").mkdir()
        runner = FakeRunner({"du": lambda args: Result(0, "5\t%s/a\n9\t%s\n" % (args[-1], args[-1])),
                             "diskutil": Result(1), "df": Result(0, DF), "tmutil": Result(1)})
        result = diskmap.scan(runner, self.home, NOW)
        self.assertIn(str(self.home), result["roots"])
        self.assertEqual(result["sizes"][str(self.home)], 9)
        self.assertNotIn("/opt/nothing-here", result["roots"])


# ---------------------------------------------------------------------- editor extensions

class EditorsTest(HomeTest):
    def install(self, ext_id, main=True, deps=(), installed=NOW - 60 * DAY):
        folder = "%s-1.0.0" % ext_id
        where = self.home / ".vscode/extensions" / folder
        where.mkdir(parents=True)
        package = {"name": ext_id.split(".")[1], "displayName": ext_id.upper(), "extensionDependencies": list(deps)}
        if main:
            package["main"] = "./out/main.js"
        (where / "package.json").write_text(json.dumps(package))
        (where / "big").write_bytes(b"x" * 1000)
        self.entries.append({"identifier": {"id": ext_id}, "relativeLocation": folder,
                             "metadata": {"installedTimestamp": installed * 1000}})
        (self.home / ".vscode/extensions/extensions.json").write_text(json.dumps(self.entries))

    def log(self, session, *ids):
        folder = self.home / "Library/Application Support/Code/logs" / session / "window1/exthost"
        folder.mkdir(parents=True)
        (folder / "exthost.log").write_text("".join(
            "2026-11-30 10:00:00.000 [info] ExtensionService#_doActivateExtension %s, startup: false, "
            "activationEvent: 'onLanguage:python'\n" % i for i in ids))

    def setUp(self):
        super().setUp()
        self.entries = []

    def test_unused_extensions_from_the_logs(self):
        self.install("ms-python.python")
        self.install("redhat.java")
        self.install("vscjava.vscode-java-debug", deps=["redhat.java"])
        self.install("theme.only", main=False)
        self.install("new.thing", installed=NOW)
        self.install("dep.needed")
        self.install("uses.dep", deps=["dep.needed"])
        self.log("20261125T090000", "ms-python.python")
        self.log("20261130T090000", "uses.dep", "ms-python.python")
        used, oldest = editors.activations(self.home / "Library/Application Support/Code/logs")
        self.assertEqual(used, {"ms-python.python", "uses.dep"})
        self.assertEqual(time.strftime("%Y-%m-%d", time.localtime(oldest)), "2026-11-25")
        idle = editors.unused(editors.installed(self.home / ".vscode/extensions"), used, oldest)
        self.assertEqual(sorted(e.id for e in idle), ["redhat.java", "vscjava.vscode-java-debug"])
        self.assertEqual(editors.uninstall_order(idle), ["vscjava.vscode-java-debug", "redhat.java"])

    def test_suggestion_runs_the_editors_own_uninstall(self):
        self.install("redhat.java")
        self.install("ms-python.python")
        self.log("20261125T090000", "ms-python.python")
        runner = FakeRunner({"du": lambda a: Result(0, "".join("307200\t%s\n" % p for p in a[2:]))}, programs=["code"])
        found = editors.suggestions(runner, self.home)
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertEqual(item.label, "VS Code · 1 extensions not used since 25 Nov")
        self.assertEqual(item.commands, [["/opt/homebrew/bin/code", "--uninstall-extension", "redhat.java"]])
        self.assertEqual(item.kb, 307200)
        self.assertEqual(space.safety(item), "check")

    def test_nothing_suggested_without_logs(self):
        self.install("redhat.java")
        self.assertEqual(editors.suggestions(FakeRunner({}), self.home), [])

    def test_free_runs_each_uninstall(self):
        item = space.Suggestion("editor:code-unused", "command", 1, "VS Code · 2", "d", "tools",
                                command=["code", "--uninstall-extension", "a.b"],
                                commands=[["code", "--uninstall-extension", "a.b"], ["code", "--uninstall-extension", "c.d"]])
        space.save(self.state(), [item], NOW)
        runner = FakeRunner({"osascript": lambda a: Result(0, "Run\n") if "display dialog" in " ".join(a) else Result(0),
                             "code": Result(0), "df": Result(1)})
        space.free(self.settings(), self.state(), runner, "editor:code-unused", home=self.home)
        self.assertIn(["code", "--uninstall-extension", "c.d"], runner.calls)
        dialog = next(c for c in runner.calls if c[0] == "osascript")
        self.assertIn("This runs: code --uninstall-extension, for each of the 2", dialog[-3])


# ---------------------------------------------------------------------- Spotlight and runtimes

class SpotlightTest(HomeTest):
    def file(self, rel, mb, days):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\1" * (mb * 1048576))
        os.utime(path, (NOW - days * DAY, NOW - days * DAY))
        return str(path)

    def test_large_files(self):
        old = self.file("Documents/old.mov", 2, 100)
        recent = self.file("Documents/recent.mov", 2, 1)
        opened = self.file("Downloads/opened.dmg", 2, 100)
        lib = self.file("Library/thing.bin", 2, 100)
        mods = self.file("proj/node_modules/x.bin", 2, 100)
        runner = FakeRunner({
            "mdfind": Result(0, "\n".join([old, recent, opened, lib, mods]) + "\n"),
            "mdls": lambda a: Result(0, "2026-11-30 10:00:00 +0000" if a[-1] == opened else "(null)")})
        found = spotlight.large_files(self.settings(LARGE_FILE_MB=1), runner, self.home, NOW)
        self.assertEqual([(x.label, x.kind) for x in found], [("old.mov · in Documents", "reveal")])
        self.assertIn("never opened", found[0].detail)
        self.assertEqual(runner.calls[0], ["mdfind", "-onlyin", str(self.home), "kMDItemFSSize > 1048576"])

    def test_large_files_without_spotlight(self):
        self.assertIsNone(spotlight.large_files(self.settings(), FakeRunner({"mdfind": Result(1)}), self.home, NOW))

    def test_idle_apps(self):
        apps = self.home / "Applications"
        for name in ("Old.app", "Busy.app", "Never.app", "SwiftBar.app", "Old.app/Contents/Helper.app"):
            (apps / name).mkdir(parents=True)
        os.utime(apps / "Never.app", (NOW - 400 * DAY, NOW - 400 * DAY))
        listed = "\n".join(str(apps / n) for n in ("Old.app", "Busy.app", "Never.app", "SwiftBar.app",
                                                   "Old.app/Contents/Helper.app"))
        used = {"Old.app": "2026-01-02 10:00:00 +0000", "Busy.app": "2026-12-01 10:00:00 +0000"}
        runner = FakeRunner({"mdfind": Result(0, listed + "\n"),
                             "mdls": lambda a: Result(0, used.get(os.path.basename(a[-1]), "(null)")),
                             "du": lambda a: Result(0, "".join("512000\t%s\n" % p for p in a[2:]))})
        found = spotlight.idle_apps(self.settings(), runner, NOW, str(apps))
        self.assertEqual(sorted(x.label for x in found), ["Never · never opened", "Old · last opened 334 days ago"])
        self.assertTrue(all(x.kind == "reveal" and x.kb == 512000 for x in found))

    def test_runtimes(self):
        listing = {
            "A1": {"identifier": "A1", "runtimeIdentifier": "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
                   "lastUsedAt": "2026-12-02T16:23:01Z", "sizeBytes": 9 * 2 ** 30, "deletable": True},
            "B2": {"identifier": "B2", "runtimeIdentifier": "com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4",
                   "sizeBytes": 8 * 2 ** 30, "deletable": True},
            "C3": {"identifier": "C3", "runtimeIdentifier": "com.apple.CoreSimulator.SimRuntime.watchOS-11-0",
                   "lastUsedAt": "2026-01-01T00:00:00Z", "sizeBytes": 2 ** 30, "deletable": False},
        }
        runner = FakeRunner({"/opt/homebrew/bin/xcrun simctl runtime list -j": Result(0, json.dumps(listing))},
                            programs=["xcrun"])
        found = spotlight.runtimes(self.settings(), runner, NOW)
        self.assertEqual([(x.label, x.kb, x.command[-1]) for x in found],
                         [("iOS 27.2 (iPhone19-4) simulator runtime · never used", 8 * 2 ** 20, "B2")])
        self.assertEqual(found[0].command, ["/opt/homebrew/bin/xcrun", "simctl", "runtime", "delete", "B2"])
        self.assertEqual(space.safety(found[0]), "check")

    def test_runtime_names(self):
        self.assertEqual(spotlight.runtime_name("com.apple.CoreSimulator.SimRuntime.iOS-18-1"), "iOS 18.1")
        self.assertEqual(spotlight.runtime_name("odd"), "odd")


# ---------------------------------------------------------------------- processes

PS = (" 100     1  50000 3-01:00:00 /Applications/Visual Studio Code.app/Contents/MacOS/Electron\n"
      " 101   100 900000 3-00:59:00 /Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)\n"
      " 102   101 950000 3-00:58:00 /Users/x/.vscode/extensions/redhat.java-1.58.0-darwin-arm64/jre/21/bin/java\n"
      " 103   100 400000 3-00:59:00 /Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Renderer).app/Contents/MacOS/Code Helper (Renderer)\n"
      " 200     1  20000 5-00:00:00 /System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal\n"
      " 201   200   2000 5-00:00:00 /usr/bin/login\n"
      " 202   201   3000 5-00:00:00 /bin/zsh\n"
      " 203   202 300000 2-03:00:00 /opt/homebrew/bin/node\n"
      " 204   202 200000    10:00 /opt/homebrew/bin/node\n"
      " 300     1 1900000 1-00:00:00 /System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/com.apple.Virtualization.VirtualMachine\n"
      " 301     1   9000 1-00:00:00 /opt/homebrew/bin/limactl\n"
      " 400   101 120000 3-00:00:00 /opt/homebrew/Cellar/python@3.13/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python\n")
ARGS = (" 102 /Users/x/.vscode/extensions/redhat.java-1.58.0-darwin-arm64/jre/21/bin/java -jar server.jar\n"
        " 203 node /Users/x/git_repos/website/node_modules/.bin/vite\n"
        " 400 /opt/homebrew/bin/python3 /Users/x/.vscode/extensions/ms-python.vscode-pylance-2025.1.1/dist/server.js\n")


class ProcessesTest(HomeTest):
    def runner(self):
        return FakeRunner({"ps -axo pid=,ppid=,rss=,etime=,comm=": Result(0, PS),
                           "ps -axo pid=,args=": Result(0, ARGS), "top": Result(1),
                           "lsof": Result(0, "p203\nfcwd\nn/Users/x/git_repos/website\n"),
                           "sysctl -n kern.boottime": Result(0, "{ sec = 1764000000, usec = 0 } Mon Nov 24\n")})

    def test_etime(self):
        self.assertEqual([processes.parse_etime(t) for t in ("05:06", "04:05:06", "3-04:05:06")],
                         [306, 14706, 273906])

    def test_helpers_and_language_servers_add_up_under_the_app(self):
        apps, dev = processes.group(processes.read(self.runner()), {"redhat.java-1.58.0-darwin-arm64": "Java"}, 2)
        by_name = {a.name: a for a in apps}
        code = by_name["Visual Studio Code"]
        self.assertEqual(code.mb, int((50000 + 900000 + 950000 + 400000 + 120000) / 1024))
        self.assertEqual(code.path, "/Applications/Visual Studio Code.app")
        self.assertEqual([label for label, _ in code.parts],
                         ["Java (extension)", "extensions", "windows and tabs", "ms-python.vscode-pylance (extension)"])
        self.assertEqual(processes._part_label(processes.Proc(1, 0, 1, "/Applications/Visual Studio Code.app/Contents/MacOS/Code",
                                                              "", 0), "Visual Studio Code",
                                               "/Applications/Visual Studio Code.app", {}), "main")
        self.assertEqual(processes._part_label(processes.Proc(1, 0, 1, "/Applications/Visual Studio Code.app/Contents/"
                                                              "Frameworks/Code Helper.app/Contents/MacOS/Code Helper", "", 0),
                                               "Visual Studio Code", "/Applications/Visual Studio Code.app", {}),
                         "background helpers")
        self.assertIn("colima virtual machine", by_name)
        self.assertNotIn("node", [a.name for a in apps if a.parts])
        self.assertEqual([(p.pid, p.comm) for p in dev], [(203, "/opt/homebrew/bin/node")])

    def test_virtual_machine_names(self):
        def procs(*names):
            return {i: processes.Proc(i, 1, 1, "/x/" + n, "", 0) for i, n in enumerate(names, start=2)}
        self.assertEqual(processes._vm_owner(procs("limactl", "Claude")), "colima virtual machine")
        self.assertEqual(processes._vm_owner(procs("com.docker.backend")), "Docker Desktop virtual machine")
        self.assertEqual(processes._vm_owner(procs("Claude")), "Claude workspace virtual machine")
        self.assertEqual(processes._vm_owner(procs("zsh")), "virtual machine")

    def test_snapshot_names_the_project(self):
        data = processes.snapshot(self.runner(), self.home, NOW, 2)
        self.assertEqual(data["dev"], [{"pid": 203, "started": int(NOW) - (2 * 86400 + 3 * 3600), "program": "node",
                                        "project": "website", "mb": 292, "age": 2 * 86400 + 3 * 3600}])
        self.assertEqual(data["booted"], 1764000000)

    def test_refresh_keeps_a_recent_snapshot(self):
        runner = self.runner()
        processes.refresh(self.state(), runner, self.home, 2)
        calls = len(runner.calls)
        processes.refresh(self.state(), runner, self.home, 2)
        self.assertEqual(len(runner.calls), calls)

    def test_still_running_drops_what_has_stopped(self):
        data = {"at": 1, "booted": 1, "apps": [
            {"name": "Visual Studio Code", "mb": 5000, "path": "/Applications/Visual Studio Code.app", "parts": []},
            {"name": "Google Chrome", "mb": 698, "path": "/Applications/Google Chrome.app", "parts": []},
            {"name": "iOS Simulator", "mb": 2900, "path": "-", "parts": []},
            {"name": "colima virtual machine", "mb": 1900, "path": "-", "parts": []},
            {"name": "WindowServer", "mb": 380, "path": "-", "parts": []}],
            "dev": [{"pid": 203, "program": "node"}, {"pid": 999, "program": "node"}]}
        runner = FakeRunner({"ps -axo pid=,comm=": Result(0, " 836 /Applications/Visual Studio Code.app/Contents/MacOS/Code\n"
                                                               " 203 /opt/homebrew/bin/node\n")})
        kept = processes.still_running(data, runner)
        self.assertEqual([a["name"] for a in kept["apps"]], ["Visual Studio Code", "WindowServer"])
        self.assertEqual([d["pid"] for d in kept["dev"]], [203])
        self.assertEqual(len(data["apps"]), 5)
        self.assertIs(processes.still_running(data, FakeRunner({"ps": Result(1)})), data)

    def test_still_running_keeps_a_simulator_and_vm_that_run(self):
        data = {"apps": [{"name": "iOS Simulator", "mb": 1, "path": "-"},
                         {"name": "Claude workspace virtual machine", "mb": 1, "path": "-"}], "dev": []}
        runner = FakeRunner({"ps -axo pid=,comm=": Result(0, " 5 /x/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/News\n"
                                                               " 6 /System/x/com.apple.Virtualization.VirtualMachine\n")})
        self.assertEqual(len(processes.still_running(data, runner)["apps"]), 2)

    def test_wait_until_gone(self):
        answers = iter([" 1 /Applications/X.app/Contents/MacOS/X\n", " 2 /bin/zsh\n"])
        runner = FakeRunner({"ps -axo pid=,comm=": lambda a: Result(0, next(answers))})
        naps = []
        self.assertTrue(processes.wait_until_gone(runner, path="/Applications/X.app", sleep=naps.append))
        self.assertEqual(naps, [0.5])
        still = FakeRunner({"ps -axo pid=,comm=": Result(0, " 7 /bin/zsh\n")})
        self.assertFalse(processes.wait_until_gone(still, pid=7, seconds=1, sleep=lambda s: None))

    def test_friendly_names_for_macos_processes(self):
        procs = {1: processes.Proc(1, 0, 0, "/sbin/launchd", "", 0),
                 9: processes.Proc(9, 1, 1600, "/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/"
                                                "com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent", "", 10)}
        apps, _ = processes.group(procs, {}, 2)
        self.assertEqual(apps[0].name, "Web pages in Safari and other apps")

    def test_stopping_forgets_the_snapshot(self):
        self.write("apps.json", "{}")
        started = int(NOW) - 3600
        runner = self.stop_runner("01:00:00")
        runner.table["ps -axo pid=,comm="] = Result(0, " 1 /sbin/launchd\n")
        processes.stop(self.settings(), self.state(), runner, 203, started)
        self.assertFalse((self.dir / "apps.json").exists())

    def stop_runner(self, etime, comm="/opt/homebrew/bin/node", button="Stop"):
        return FakeRunner({"ps -o etime=,comm= -p 203": Result(0, "%s %s\n" % (etime, comm)), "kill": Result(0),
                           "osascript": lambda a: Result(0, button + "\n") if "display dialog" in " ".join(a) else Result(0)})

    def test_stop_checks_it_is_the_same_process_and_asks(self):
        started = int(NOW) - 3600
        runner = self.stop_runner("01:00:00")
        self.assertTrue(processes.stop(self.settings(), self.state(), runner, 203, started))
        self.assertIn(["kill", "203"], runner.calls)
        for runner in (self.stop_runner("00:05:00"), self.stop_runner("01:00:00", "/usr/bin/ssh"),
                       self.stop_runner("01:00:00", button="Not now")):
            with self.subTest():
                self.assertFalse(processes.stop(self.settings(), self.state(), runner, 203, started))
                self.assertNotIn(["kill", "203"], runner.calls)


if __name__ == "__main__":
    unittest.main()
