from mac_reaper import simulator
from mac_reaper.runner import FakeRunner, Result

from helpers import ReaperDirTest

SIM = "/private/var/run/x/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot"


class ShutdownTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.write("memory.tsv", "2000\tVisual Studio Code\t/Applications/Visual Studio Code.app\n"
                                 "373\tNews\t%s/Applications/News.app\n276\tUnityPosterApp\t%s/Applications/U.app\n"
                                 % (SIM, SIM))

    def runner(self, button, shutdown=Result(0)):
        runner = FakeRunner({"osascript": lambda args: Result(0, button + "\n") if "display dialog" in " ".join(args)
                             else Result(0), "xcrun simctl shutdown all": shutdown}, programs=["xcrun"])
        return runner

    def log(self):
        return (self.dir / "reaper.log").read_text()

    def test_shuts_down_after_ok(self):
        runner = self.runner("Shut down")
        self.assertTrue(simulator.shutdown(self.settings(), self.state(), runner))
        self.assertIn(["xcrun", "simctl", "shutdown", "all"], runner.calls)
        dialog = next(c for c in runner.calls if c[0] == "osascript")
        self.assertIn("They are using about 649 MB of memory.", dialog[-3])
        self.assertEqual(dialog[-2], "Shut down")
        self.assertIn("simulators: shut down, about 649 MB of memory", self.log())

    def test_not_now_leaves_them_running(self):
        runner = self.runner("Not now")
        self.assertFalse(simulator.shutdown(self.settings(), self.state(), runner))
        self.assertNotIn(["xcrun", "simctl", "shutdown", "all"], runner.calls)
        self.assertIn("not shut down (you said not now)", self.log())

    def test_failure_is_reported(self):
        runner = self.runner("Shut down", Result(1, "", "boom"))
        self.assertFalse(simulator.shutdown(self.settings(), self.state(), runner))
        self.assertIn("xcrun simctl shutdown all failed: boom", self.log())
        self.assertIn("didn't shut down", runner.calls[-1][-1])

    def test_without_xcode_tools(self):
        runner = FakeRunner({"osascript": Result(0)})
        self.assertFalse(simulator.shutdown(self.settings(), self.state(), runner))
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("quit the Simulator app", runner.calls[0][-1])
