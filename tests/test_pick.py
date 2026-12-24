import json

from mac_reaper import dialogs, space
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion

from helpers import NOW, ReaperDirTest


def item(sid, kind, gb, label):
    return Suggestion(sid, kind, int(gb * 2 ** 20), label, "d", "tools",
                      command=["tool", sid] if kind == "command" else [])


ITEMS = [item("place:gradle", "delete", 1.2, "Gradle caches"), item("colima", "command", 4.0, "colima virtual machine"),
         item("place:uv", "command", 0.9, "uv package cache"), item("claude", "reveal", 16.9, "Claude desktop app data"),
         item("deps:/x/node_modules", "delete", 0.3, "website · node_modules")]


class PickTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        space.save(self.state(), ITEMS, NOW - 60)
        self.write("candidates.tsv", "caches-idle\tauto\t234496\tApp caches (apps not open)\t-\n"
                                     "caches-open\tconfirm\t1572864\tCaches of open apps\topen now: Code\n")
        self.write("mac-reaper.sh", "#!/bin/bash\n")

    def runner(self, choose, confirm="Delete"):
        def osascript(args):
            script = " ".join(args)
            if "choose from list" in script:
                lines = args[args.index("end run") + 3:]
                return Result(0, "\n".join(line for line in lines if choose(line)) + "\n") if choose else Result(0, "\n")
            if "display dialog" in script:
                return Result(0, confirm + "\n")
            return Result(0)
        return FakeRunner({"osascript": osascript, "/bin/bash": Result(0), "tool": Result(0), "df": Result(1), "open": Result(0)})

    def test_the_list_puts_safe_things_first_and_ticks_them(self):
        lines, actions, ticked = space.pick_list(self.state(), space.load(self.state())[1])
        self.assertEqual(lines, ["1. \u2705 Routine clean-up: app caches, Homebrew and simulators · 229 MB",
                                 "2. \u2705 Gradle caches · 1.2 GB", "3. \u2705 uv package cache · 921 MB",
                                 "4. \u26a0\ufe0f Caches of apps that are open now · 1.5 GB",
                                 "5. \u26a0\ufe0f colima virtual machine · 4.0 GB",
                                 "6. \u26a0\ufe0f website · node_modules · 307 MB"])
        self.assertEqual(ticked, 3)
        self.assertNotIn("Claude", " ".join(lines))

    def test_enter_on_the_ticked_safe_items_runs_them_without_more_questions(self):
        runner = self.runner(lambda line: "\u2705" in line)
        space.pick_and_free(self.settings(), self.state(), runner)
        dialog = next(c for c in runner.calls if "choose from list" in " ".join(c))
        self.assertEqual(dialog[dialog.index("end run") + 2], "3")
        self.assertIn(["/bin/bash", str(self.dir / "mac-reaper.sh"), "--clean-safe"], runner.calls)
        self.assertIn(["tool", "place:uv"], runner.calls)
        self.assertNotIn(["tool", "colima"], runner.calls)
        self.assertFalse(any("display dialog" in " ".join(c) for c in runner.calls))
        left = [x.id for x in space.load(self.state())[1]]
        self.assertNotIn("place:uv", left)
        self.assertIn("colima", left)

    def test_ticking_a_risky_item_asks_once_more(self):
        runner = self.runner(lambda line: "colima" in line or "open now" in line, confirm="Delete")
        space.pick_and_free(self.settings(), self.state(), runner)
        dialog = next(c for c in runner.calls if "display dialog" in " ".join(c))
        self.assertIn("colima virtual machine", dialog[-3])
        self.assertIn(["tool", "colima"], runner.calls)
        self.assertIn(["/bin/bash", str(self.dir / "mac-reaper.sh"), "--approve-all", "--yes"], runner.calls)

    def test_not_now_at_the_check_deletes_nothing(self):
        runner = self.runner(lambda line: True, confirm="Not now")
        space.pick_and_free(self.settings(), self.state(), runner)
        self.assertFalse(any(c[0] in ("tool", "/bin/bash") for c in runner.calls))

    def test_not_now_on_the_list_deletes_nothing(self):
        runner = self.runner(None)
        space.pick_and_free(self.settings(), self.state(), runner)
        self.assertFalse(any(c[0] in ("tool", "/bin/bash") for c in runner.calls))
        self.assertIn("pick list: nothing chosen", (self.dir / "reaper.log").read_text())

    def test_an_old_scan_is_refreshed_first(self):
        space.save(self.state(), ITEMS, NOW - 7 * 3600)
        runner = self.runner(None)
        from unittest import mock
        with mock.patch.object(space, "find_space", return_value=ITEMS[:1]) as find:
            space.pick_and_free(self.settings(), self.state(), runner)
        find.assert_called_once()

    def test_pick_dialog(self):
        runner = FakeRunner({"osascript": Result(0, "2. b\nnot offered\n")})
        self.assertEqual(dialogs.pick(runner, "p", ["1. a", "2. b"], 1), ["2. b"])
        self.assertEqual(runner.calls[0][-4:], ["p", "1", "1. a", "2. b"])
        self.assertEqual(dialogs.pick(FakeRunner({"osascript": Result(1)}), "p", ["1. a"], 1), [])
        self.assertEqual(dialogs.pick(FakeRunner({}), "p", [], 0), [])
