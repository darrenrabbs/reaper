import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from mac_reaper import dialogs, space
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion

from helpers import NOW, ReaperDirTest

DAY = 86400


def du(sizes=None, default=204800):
    """A fake du -sk: a fixed size for each path that exists."""
    sizes = sizes or {}

    def answer(args):
        paths = args[2:]
        return Result(0, "".join("%d\t%s\n" % (sizes.get(Path(p).name, default), p) for p in paths if os.path.exists(p)))
    return answer


def git(tracked=()):
    """A fake git ls-files: reports a file for folders named in `tracked`."""
    def answer(args):
        rel = args[-1]
        return Result(0, rel + "/file\n" if Path(rel).name in tracked else "")
    return answer


class Home(ReaperDirTest):
    """A temporary home folder with ~/git_repos, ages set relative to NOW."""

    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="reaper-home-")).resolve()
        self.repos = self.home / "git_repos"
        self.repos.mkdir()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def make(self, rel, days=0, files=("x",)):
        folder = self.repos / rel
        folder.mkdir(parents=True, exist_ok=True)
        for name in files:
            (folder / name).write_text("data")
        self.age(folder, days)
        return folder

    def repo(self, name, days=0):
        (self.repos / name / ".git").mkdir(parents=True, exist_ok=True)
        (self.repos / name / ".git" / "index").write_text("")
        self.age(self.repos / name / ".git" / "index", days)
        self.age(self.repos / name, days)
        return self.repos / name

    @staticmethod
    def age(path, days):
        when = NOW - days * DAY
        targets = [path] + (list(path.iterdir()) if path.is_dir() else [])
        for p in targets:
            os.utime(p, (when, when), follow_symlinks=False)

    def runner(self, tracked=(), sizes=None, **extra):
        table = {"du": du(sizes), "git": git(tracked)}
        table.update(extra)
        return FakeRunner(table)


class ClassifyTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(space.classify("node_modules"), "deps")
        self.assertEqual(space.classify(".venv"), "deps")
        self.assertEqual(space.classify("DerivedData"), "build")
        self.assertEqual(space.classify("build-sim"), "build")
        self.assertEqual(space.classify("build"), "build")
        self.assertIsNone(space.classify("build-archive"))
        self.assertIsNone(space.classify("build-archive-2026"))
        self.assertEqual(space.classify("_to_delete"), "aside")
        self.assertIsNone(space.classify("src"))

    def test_ollama_list(self):
        runner = FakeRunner({"ollama list": Result(0, "NAME          ID              SIZE      MODIFIED\n"
                                                      "qwen3:4b      e55aed6fe643    2.5 GB    3 weeks ago\n"
                                                      "tiny:latest   1234            850 MB    2 days ago\n"
                                                      "odd           abcd            ?         now\n")})
        self.assertEqual(space.ollama_models(runner), [("qwen3:4b", 2621440), ("tiny:latest", 870400)])


class WalkTest(Home):
    def test_finds_candidates_without_going_into_them(self):
        self.make("app/node_modules/pkg/node_modules")
        self.make("app/.git/build")
        self.make("app/a/b/c/d/e/build")
        self.make("app/src/.mypy_cache")
        (self.repos / "app" / "link").symlink_to(self.repos / "app" / "src")
        found = sorted(str(p.relative_to(self.repos)) for p, _ in space.walk(self.repos))
        self.assertEqual(found, ["app/node_modules", "app/src/.mypy_cache"])


class ProjectSuggestionsTest(Home):
    def scan(self, runner, **settings):
        return space.project_suggestions(self.settings(**settings), runner, [self.repos], NOW)

    def test_build_output_is_grouped_by_project_and_filtered(self):
        self.repo("myapp")
        self.make("myapp/ios/build-sim", days=5)
        self.make("myapp/ios/build-runner", days=3)
        self.make("myapp/ios/build-store", days=0)
        self.make("myapp/ios/build-archive", days=90)
        self.make("myapp/ios/export", days=90, files=("App.xcarchive",))
        self.make("myapp/docs/build", days=30)
        self.make("loose/build", days=30)
        found = self.scan(self.runner(tracked=("build",), sizes={"build-sim": 774144, "build-runner": 102400}))
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertEqual(item.id, "build:%s" % (self.repos / "myapp"))
        self.assertEqual(item.label, "myapp · build output")
        self.assertEqual(item.kb, 774144 + 102400)
        self.assertEqual([Path(p).name for p in item.paths], ["build-sim", "build-runner"])
        self.assertIn("ios/build-sim · 756 MB · built 5 days ago", item.detail)

    def test_dependencies_only_in_idle_projects(self):
        self.repo("notes-api", days=59)
        self.make("notes-api/infra/.venv", days=59)
        self.age(self.repos / "notes-api", 59)
        self.repo("busy", days=1)
        self.make("busy/node_modules", days=40)
        found = self.scan(self.runner())
        self.assertEqual([x.label for x in found], ["notes-api · infra/.venv"])
        self.assertIn("Nothing has changed in notes-api for 59 days", found[0].detail)
        self.assertIn("pip install", found[0].detail)

    def test_set_aside_folders(self):
        self.repo("cmb", days=0)
        self.make("cmb/_to_delete/worktrees", days=0)
        found = self.scan(self.runner())
        self.assertEqual([(x.id, x.label) for x in found],
                         [("aside:%s" % (self.repos / "cmb/_to_delete"), "cmb/_to_delete · set aside to delete")])

    def test_tracked_set_aside_folder_is_left(self):
        self.repo("cmb")
        self.make("cmb/_to_delete")
        self.assertEqual(self.scan(self.runner(tracked=("_to_delete",))), [])

    def test_git_failure_keeps_the_folder(self):
        self.repo("app")
        self.make("app/build-sim", days=9)
        self.assertEqual(self.scan(self.runner(git=Result(128, "", "fatal"))), [])


class StillDeletableTest(Home):
    def check(self, folder, runner=None):
        return space.still_deletable(runner or self.runner(), folder, self.home, [self.repos])

    def test_safe_folder(self):
        self.repo("app")
        self.assertIsNone(self.check(self.make("app/build-sim")))
        self.assertIsNone(self.check(self.make("app/_to_delete/old/stuff")))

    def test_reasons(self):
        self.repo("app")
        gone = self.repos / "app/build-gone"
        self.assertEqual(self.check(gone), "it is no longer a folder")
        (self.repos / "app/build-link").symlink_to(self.make("app/src"))
        self.assertEqual(self.check(self.repos / "app/build-link"), "it is no longer a folder")
        (self.repos / "linked").symlink_to(self.repos / "app")
        self.make("app/build-x")
        self.assertEqual(self.check(self.repos / "linked/build-x"), "its path goes through a link")
        other = Path(tempfile.mkdtemp(prefix="reaper-out-")).resolve()
        self.addCleanup(shutil.rmtree, other, True)
        (other / "build-sim").mkdir()
        self.assertEqual(self.check(other / "build-sim"), "it is outside your home folder")
        (self.home / "Documents/build-sim").mkdir(parents=True)
        self.assertEqual(self.check(self.home / "Documents/build-sim"), "it is outside the project folders")
        self.assertEqual(self.check(self.make("app/src")), "its name no longer matches")
        self.assertEqual(self.check(self.make("app/build-old", files=("v1.xcarchive",))), "it holds a release archive")
        self.assertEqual(self.check(self.make("loose/build")), "it isn't in a git repository")
        self.assertEqual(self.check(self.make("app/build"), self.runner(tracked=("build",))), "git tracks files in it")


class ToolAndFileSuggestionsTest(Home):
    def test_tools(self):
        (self.home / "Library/Developer/CoreSimulator/Devices").mkdir(parents=True)
        (self.home / "Library/Application Support/Claude").mkdir(parents=True)
        runner = self.runner(sizes={"Devices": 6081740, "Claude": 16357785},
                             **{"ollama list": Result(0, "NAME ID SIZE MODIFIED\nqwen3:4b e55 2.5 GB 3 weeks ago\n")})
        runner.programs.update({"xcrun", "ollama"})
        found = {x.id: x for x in space.tool_suggestions(runner, self.home)}
        self.assertEqual(set(found), {"simulators", "claude", "ollama:qwen3:4b"})
        self.assertEqual((found["simulators"].kind, found["simulators"].command), ("command", ["xcrun", "simctl", "delete", "all"]))
        self.assertEqual((found["claude"].kind, found["claude"].kb), ("reveal", 16357785))
        self.assertEqual(found["ollama:qwen3:4b"].command, ["ollama", "rm", "qwen3:4b"])

    def test_ollama_models_are_shown_when_ollama_is_not_running(self):
        (self.home / ".ollama/models").mkdir(parents=True)
        runner = self.runner(sizes={"models": 2411724}, **{"ollama list": Result(1, "", "could not connect to ollama")})
        runner.programs.add("ollama")
        found = space.tool_suggestions(runner, self.home)
        self.assertEqual([(x.id, x.kind, x.kb) for x in found], [("ollama", "reveal", 2411724)])
        self.assertIn("isn't running", found[0].detail)

    def test_simulators_without_xcode_are_only_shown(self):
        (self.home / "Library/Developer/CoreSimulator/Devices").mkdir(parents=True)
        found = space.tool_suggestions(self.runner(), self.home)
        self.assertEqual([(x.id, x.kind) for x in found], [("simulators", "reveal")])

    def test_large_old_files(self):
        downloads = self.home / "Downloads"
        (downloads / "deep/er").mkdir(parents=True)
        for name, days in (("old.dmg", 40), ("new.dmg", 2), ("deep/er/old.iso", 40)):
            (downloads / name).write_bytes(b"\0" * 2 * 1048576)
            os.utime(downloads / name, (NOW - days * DAY, NOW - days * DAY))
        with open(downloads / "in-icloud.mov", "wb") as fh:
            fh.truncate(5 * 1048576)
        os.utime(downloads / "in-icloud.mov", (NOW - 90 * DAY, NOW - 90 * DAY))
        (downloads / "small.zip").write_bytes(b"\0" * 1000)
        os.utime(downloads / "small.zip", (NOW - 90 * DAY, NOW - 90 * DAY))
        s = self.settings(LARGE_FILE_MB=1, LARGE_FILE_DIRS="~/Downloads:~/Nowhere")
        found = sorted(x.label for x in space.file_suggestions(s, self.home, NOW))
        self.assertEqual(found, ["old.dmg · in Downloads", "old.iso · in Downloads"])

    def test_scan_filters_small_items_and_sorts(self):
        self.repo("a")
        self.make("a/build-x", days=9)
        self.repo("b")
        self.make("b/build-y", days=9)
        self.make("b/build-z", days=9)
        runner = self.runner(sizes={"build-x": 50000, "build-y": 100000, "build-z": 30000})
        s = self.settings(SUGGEST_MIN_MB=100, LARGE_FILE_DIRS="")
        found = space.scan(s, runner, home=self.home, now=NOW)
        self.assertEqual([(x.label, x.kb) for x in found], [("b · build output", 130000)])


class FreeTest(Home):
    def save(self, *items):
        space.save(self.state(), list(items), NOW - 60)

    def left(self):
        return [x.id for x in space.load(self.state())[1]]

    def dialog(self, button):
        return {"osascript": lambda args: Result(0, button + "\n") if "display dialog" in " ".join(args) else Result(0)}

    def delete_item(self, *folders):
        return Suggestion(id="build:app", kind="delete", kb=204800, label="app · build output", detail="d",
                          category="projects", paths=[str(f) for f in folders])

    def test_delete_after_ok(self):
        self.repo("app")
        a, b = self.make("app/build-a"), self.make("app/build-b")
        self.save(self.delete_item(a, b), Suggestion("simulators", "command", 1, "iOS simulators", "d", "tools"))
        runner = self.runner(**self.dialog("Delete"))
        freed = space.free(self.settings(), self.state(), runner, "build:app", home=self.home)
        self.assertEqual(freed, 409600)
        self.assertFalse(a.exists() or b.exists())
        self.assertEqual(self.left(), ["simulators"])
        self.assertEqual((self.dir / "history.tsv").read_text(),
                         "2026-12-02 16:15\tapproved\t409600\tspace:projects\tapp · build output\n")
        dialog = next(c for c in runner.calls if c[0] == "osascript")
        self.assertTrue(dialog[-3].startswith("Delete app · build output (200 MB)?"))
        self.assertEqual(dialog[-2:], ["Delete", "120"])

    def test_not_now_keeps_everything(self):
        self.repo("app")
        a = self.make("app/build-a")
        self.save(self.delete_item(a))
        freed = space.free(self.settings(), self.state(), self.runner(**self.dialog("Not now")), "build:app", home=self.home)
        self.assertEqual(freed, 0)
        self.assertTrue(a.exists())
        self.assertEqual(self.left(), ["build:app"])
        self.assertFalse((self.dir / "history.tsv").exists())

    def test_folder_that_changed_since_the_scan_is_not_deleted(self):
        self.repo("app")
        real = self.make("app/src")
        (self.repos / "app/build-a").symlink_to(real)
        self.save(self.delete_item(self.repos / "app/build-a"))
        runner = self.runner(**self.dialog("Delete"))
        self.assertEqual(space.free(self.settings(), self.state(), runner, "build:app", home=self.home), 0)
        self.assertTrue((real / "x").exists())
        self.assertFalse(any("display dialog" in " ".join(c) for c in runner.calls))
        notice = next(c for c in runner.calls if c[0] == "osascript")
        self.assertIn("Left app · build output alone: it is no longer a folder", notice[-1])
        self.assertIn("nothing deleted for app · build output: it is no longer a folder", (self.dir / "reaper.log").read_text())
        self.assertEqual(self.left(), [])

    def test_a_partly_changed_item_always_asks_and_names_what_it_keeps(self):
        self.repo("app")
        a, b = self.make("app/build-a"), self.make("app/build-b")
        self.save(self.delete_item(a, b))
        runner = self.runner(tracked=("build-b",), **self.dialog("Delete"))
        space.free(self.settings(), self.state(), runner, "build:app", home=self.home, ask=False)
        dialog = next(c for c in runner.calls if "display dialog" in " ".join(c))
        self.assertIn("These will be kept, because they changed since the scan:", dialog[-3])
        self.assertIn("build-b: git tracks files in it", dialog[-3])
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())

    def test_busy_while_deleting_and_clear_afterwards(self):
        self.repo("app")
        a = self.make("app/build-a")
        self.save(self.delete_item(a))
        seen = []

        def du(args):
            seen.append(self.state().busy())
            return Result(0, "204800\t%s\n" % args[-1])
        runner = self.runner(du=du, **self.dialog("Delete"))
        space.free(self.settings(), self.state(), runner, "build:app", home=self.home)
        self.assertEqual([b[1] for b in seen if b], ["Deleting app · build output"])
        self.assertIsNone(self.state().busy())
        self.assertGreaterEqual(sum(1 for c in runner.calls if c[:2] == ["open", "-g"]), 2)

    def test_a_command_for_something_already_gone_counts_as_done(self):
        self.save(Suggestion("editor:code-unused", "command", 1, "VS Code · 2", "d", "tools", command=["code"],
                             commands=[["code", "--uninstall-extension", "a.b"], ["code", "--uninstall-extension", "c.d"]]))
        runner = self.runner(df=Result(1), code=lambda a: Result(1, "", "Extension 'c.d' is not installed.")
                             if a[-1] == "c.d" else Result(0), **self.dialog("Run"))
        space.free(self.settings(), self.state(), runner, "editor:code-unused", home=self.home)
        log = (self.dir / "reaper.log").read_text()
        self.assertIn("code --uninstall-extension c.d: already gone", log)
        self.assertNotIn("failed", log)
        self.assertEqual(self.left(), [])

    def test_only_the_safe_folders_are_deleted(self):
        self.repo("app")
        a, b = self.make("app/build-a"), self.make("app/build-b")
        self.save(self.delete_item(a, b))
        runner = self.runner(tracked=("build-b",), **self.dialog("Delete"))
        self.assertEqual(space.free(self.settings(), self.state(), runner, "build:app", home=self.home), 204800)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertIn("kept %s because git tracks files in it" % b, (self.dir / "reaper.log").read_text())

    def test_command_after_ok(self):
        frees = iter([1000000, 7000000, 7000000])
        df = lambda args: Result(0, "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                                    "/dev/disk3s5 239362496 1 %d 95%% /\n" % next(frees))
        self.save(Suggestion("simulators", "command", 6081740, "iOS simulators", "Deletes every simulator.", "tools",
                             command=["xcrun", "simctl", "delete", "all"]))
        runner = self.runner(df=df, **{"xcrun simctl delete all": Result(0)}, **self.dialog("Run"))
        self.assertEqual(space.free(self.settings(), self.state(), runner, "simulators", home=self.home), 6000000)
        self.assertIn(["xcrun", "simctl", "delete", "all"], runner.calls)
        self.assertIn("This runs: xcrun simctl delete all", next(c for c in runner.calls if c[0] == "osascript")[-3])
        self.assertIn("\tspace:tools\tiOS simulators", (self.dir / "history.tsv").read_text())
        self.assertEqual(self.left(), [])

    def test_command_not_run_without_ok(self):
        self.save(Suggestion("colima", "command", 1, "colima", "d", "tools", command=["colima", "delete", "-f"]))
        runner = self.runner(**self.dialog("Not now"))
        space.free(self.settings(), self.state(), runner, "colima", home=self.home)
        self.assertNotIn(["colima", "delete", "-f"], runner.calls)
        self.assertEqual(self.left(), ["colima"])

    def test_failed_command_is_reported_and_kept(self):
        self.save(Suggestion("colima", "command", 1, "colima", "d", "tools", command=["colima", "delete", "-f"]))
        runner = self.runner(df=Result(1), **{"colima delete -f": Result(1, "", "boom")}, **self.dialog("Run"))
        space.free(self.settings(), self.state(), runner, "colima", home=self.home)
        self.assertIn("colima delete -f failed: boom", (self.dir / "reaper.log").read_text())
        self.assertEqual(self.left(), ["colima"])

    def test_reveal_explains_then_opens_finder(self):
        self.save(Suggestion("claude", "reveal", 1048576, "Claude", "Clear caches in the app.", "tools",
                             paths=["/Users/x/Library/Application Support/Claude"]))
        runner = self.runner(open=Result(0), **self.dialog("Show in Finder"))
        self.assertEqual(space.free(self.settings(), self.state(), runner, "claude", home=self.home), 0)
        self.assertEqual(runner.calls[0][-3:], ["Claude (1.0 GB)\n\nClear caches in the app.", "Show in Finder", "120"])
        self.assertEqual(runner.calls[1], ["open", "-R", "/Users/x/Library/Application Support/Claude"])
        self.assertEqual(self.left(), ["claude"])

    def test_reveal_not_now(self):
        self.save(Suggestion("claude", "reveal", 1, "Claude", "d", "tools", paths=["/x"]))
        runner = self.runner(**self.dialog("Not now"))
        space.free(self.settings(), self.state(), runner, "claude", home=self.home)
        self.assertNotIn(["open", "-R", "/x"], runner.calls)

    def test_growth_since_the_previous_scan(self):
        old = [Suggestion("a", "delete", 100, "a", "d", "projects"), Suggestion("b", "delete", 500, "b", "d", "projects")]
        new = [Suggestion("a", "delete", 300, "a", "d", "projects"), Suggestion("c", "delete", 50, "c", "d", "projects")]
        space.note_growth(new, old)
        self.assertEqual([x.grown_kb for x in new], [200, 50])
        fresh = [Suggestion("a", "delete", 300, "a", "d", "projects")]
        space.note_growth(fresh, [])
        self.assertEqual(fresh[0].grown_kb, 0)

    def test_unknown_suggestion(self):
        runner = self.runner(osascript=Result(0))
        self.assertEqual(space.free(self.settings(), self.state(), runner, "gone", home=self.home), 0)
        self.assertIn("out of date", runner.calls[0][-1])

    def test_load_survives_a_broken_file(self):
        self.write("suggestions.json", "{not json")
        self.assertEqual(space.load(self.state()), (None, []))
        self.write("suggestions.json", json.dumps({"scanned_at": 5, "items": [{"id": "x"}]}))
        self.assertEqual(space.load(self.state()), (None, []))


class DialogsTest(unittest.TestCase):
    def test_confirm_passes_text_as_arguments(self):
        runner = FakeRunner({"osascript": Result(0, "Delete\n")})
        self.assertTrue(dialogs.confirm(runner, 'Delete "odd" \\ name?', "Delete", 60))
        self.assertEqual(runner.calls[0][-3:], ['Delete "odd" \\ name?', "Delete", "60"])

    def test_anything_but_ok_is_no(self):
        for answer in (Result(0, "Not now\n"), Result(0, "\n"), Result(1, "", "User canceled. (-128)")):
            with self.subTest(answer=answer):
                self.assertFalse(dialogs.confirm(FakeRunner({"osascript": answer}), "m", "Delete"))

    def test_notify(self):
        runner = FakeRunner({"osascript": Result(0)})
        dialogs.notify(runner, "Mac Reaper", "Found 3 GB")
        self.assertEqual(runner.calls[0][-2:], ["Mac Reaper", "Found 3 GB"])


if __name__ == "__main__":
    unittest.main()


class FindSpaceTest(Home):
    def test_marks_the_scan_and_refreshes_the_menu(self):
        seen = []
        runner = self.runner(open=lambda args: seen.append((self.dir / ".scanning").exists()) or Result(0),
                             osascript=Result(0))
        s = self.settings(PROJECT_DIRS=str(self.repos), LARGE_FILE_DIRS="")
        with mock.patch.object(space, "scan", return_value=[]):
            space.find_space(s, self.state(), runner, quiet=True)
        self.assertEqual(seen, [True, False])
        self.assertIn(["open", "-g", "swiftbar://refreshplugin?name=mac-reaper"], runner.calls)
        self.assertFalse((self.dir / ".scanning").exists())

    def test_a_second_scan_waits_for_the_first(self):
        self.write(".scanning", "%d\t%d\n" % (NOW - 5, os.getpid()))
        with mock.patch.object(space, "scan") as scan:
            self.assertEqual(space.find_space(self.settings(), self.state(), self.runner(), quiet=True), [])
        scan.assert_not_called()

    def test_the_marker_goes_even_when_the_scan_fails(self):
        with mock.patch.object(space, "scan", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                space.find_space(self.settings(), self.state(), self.runner(), quiet=True)
        self.assertFalse((self.dir / ".scanning").exists())

    def test_safety(self):
        def s(sid, kind="delete"):
            return space.safety(Suggestion(sid, kind, 1, "l", "d", "tools"))
        self.assertEqual([s("build:/x"), s("place:gradle"), s("place:uv", "command"), s("deps:/x/node_modules"),
                          s("aside:/x"), s("simulators", "command"), s("colima", "command"), s("ollama:q", "command"),
                          s("place:vscode-extensions", "reveal"), s("claude", "reveal")],
                         ["safe", "safe", "safe", "check", "check", "check", "check", "check", "look", "look"])
