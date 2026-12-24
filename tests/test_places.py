import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mac_reaper import places, space
from mac_reaper.runner import FakeRunner, Result
from mac_reaper.space import Suggestion

from helpers import NOW, ReaperDirTest


def du(args):
    return Result(0, "".join("204800\t%s\n" % p for p in args[2:] if os.path.exists(p)))


class PlacesTest(ReaperDirTest):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="reaper-home-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def mk(self, *rels):
        for rel in rels:
            (self.home / rel).mkdir(parents=True, exist_ok=True)
            (self.home / rel / "f").write_text("x")

    def found(self, programs=()):
        runner = FakeRunner({"du": du}, programs=programs)
        return {x.id: x for x in places.suggestions(runner, self.home)}

    def test_old_extension_versions(self):
        ext = ".vscode/extensions/"
        self.mk(ext + "openai.chatgpt-26.5.1-darwin-arm64", ext + "openai.chatgpt-26.10.0-darwin-arm64",
                ext + "github.vscode-pull-request-github-0.118.0", ext + "github.vscode-pull-request-github-0.120.1",
                ext + "github.vscode-pull-request-github-0.119.2", ext + "ms-python.python-2025.1.0")
        old = [p.name for p in places.old_versions(self.home / ".vscode/extensions", places._EXTENSION)]
        self.assertEqual(old, ["github.vscode-pull-request-github-0.118.0", "github.vscode-pull-request-github-0.119.2",
                               "openai.chatgpt-26.5.1-darwin-arm64"])
        item = self.found()["place:vscode-old"]
        self.assertEqual((item.kind, item.kb, item.label), ("delete", 3 * 204800, "VS Code · old extension versions · 3"))
        self.assertEqual(self.found()["place:vscode-extensions"].label, "VS Code extensions · 6 installed")

    def test_old_jetbrains_and_device_support(self):
        self.mk("Library/Application Support/JetBrains/PyCharm2025.1", "Library/Application Support/JetBrains/PyCharm2025.2",
                "Library/Application Support/JetBrains/IntelliJIdea2025.2", "Library/Application Support/JetBrains/Toolbox",
                "Library/Developer/Xcode/iOS DeviceSupport/iPhone17,1 26.0 (23A341)",
                "Library/Developer/Xcode/iOS DeviceSupport/iPhone17,1 26.1 (23B85)",
                "Library/Developer/Xcode/iOS DeviceSupport/iPad14,1 26.0 (23A341)")
        found = self.found()
        self.assertEqual([Path(p).name for p in found["place:jetbrains-old"].paths], ["PyCharm2025.1"])
        self.assertEqual([Path(p).name for p in found["place:ios-device-support"].paths], ["iPhone17,1 26.0 (23A341)"])

    def test_caches_use_the_tools_own_command(self):
        self.mk(".cache/uv", ".gradle/caches", "go/pkg/mod", ".cache/huggingface")
        with mock.patch.object(places, "_GO_DIRS", ()):
            found = self.found(programs=["uv"])
        self.assertEqual((found["place:uv"].kind, found["place:uv"].command), ("command", ["/opt/homebrew/bin/uv", "cache", "clean"]))
        self.assertEqual((found["place:gradle"].kind, found["place:gradle"].paths), ("delete", [str(self.home / ".gradle/caches")]))
        self.assertEqual(found["place:go"].kind, "reveal")
        self.assertIn("go isn't installed", found["place:go"].detail)
        self.assertEqual(found["place:huggingface"].kind, "reveal")
        self.assertNotIn("place:maven", found)

    def test_a_folder_macos_protects_does_not_stop_the_scan(self):
        self.mk(".gradle/caches")
        real = os.path.isdir

        def isdir(path):
            if "MobileSync" in str(path):
                return False          # what os.path.isdir says when macOS refuses access
            return real(path)
        with mock.patch.object(Path, "is_dir", side_effect=PermissionError("Operation not permitted")), \
                mock.patch.object(Path, "is_symlink", side_effect=PermissionError("Operation not permitted")), \
                mock.patch("os.path.isdir", side_effect=isdir):
            self.assertEqual(sorted(self.found()), ["place:gradle"])

    def test_still_deletable(self):
        ext = ".vscode/extensions/"
        self.mk(ext + "a.b-1.0.0", ext + "a.b-1.1.0", ".gradle/caches", "go/pkg/mod", "Documents/x")
        ok = places.still_deletable
        self.assertIsNone(ok(self.home / ext / "a.b-1.0.0", self.home))
        self.assertEqual(ok(self.home / ext / "a.b-1.1.0", self.home), "it is now the newest version, or the one in use")
        self.assertIsNone(ok(self.home / ".gradle/caches", self.home))
        self.assertEqual(ok(self.home / "go/pkg/mod", self.home), "it isn't one of the known places")
        self.assertEqual(ok(self.home / "Documents/x", self.home), "it isn't one of the known places")
        self.assertEqual(ok(self.home / ".m2/repository", self.home), "it is no longer a folder")
        (self.home / "link").symlink_to(self.home / ".gradle")
        self.assertEqual(ok(self.home / "link/caches", self.home), "its path goes through a link")

    def test_free_deletes_old_versions_after_ok(self):
        ext = ".vscode/extensions/"
        self.mk(ext + "a.b-1.0.0", ext + "a.b-1.1.0")
        item = self.found()["place:vscode-old"]
        space.save(self.state(), [item], NOW)
        runner = FakeRunner({"du": du, "osascript": lambda args: Result(0, "Delete\n") if "display dialog" in " ".join(args) else Result(0)})
        freed = space.free(self.settings(), self.state(), runner, "place:vscode-old", home=self.home)
        self.assertEqual(freed, 204800)
        self.assertFalse((self.home / ext / "a.b-1.0.0").exists())
        self.assertTrue((self.home / ext / "a.b-1.1.0").exists())


    def test_editor_caches_only_while_the_editor_is_closed(self):
        code = "Library/Application Support/Code/"
        self.mk(code + "CachedData", code + "Cache", code + "User/History", code + "logs")
        item = self.found()["place:vscode-caches"]
        self.assertEqual(sorted(Path(p).name for p in item.paths), ["Cache", "CachedData"])    # not history or logs
        self.assertEqual(item.label, "VS Code caches")
        self.assertIsNone(places.still_deletable(self.home / code / "Cache", self.home, FakeRunner({"pgrep": Result(1)})))

        running = FakeRunner({"du": du, "pgrep": Result(0, "836\n")})
        item = {x.id: x for x in places.suggestions(running, self.home)}["place:vscode-caches"]
        self.assertEqual(item.label, "VS Code caches · quit it first")
        self.assertEqual(places.still_deletable(self.home / code / "Cache", self.home, running), "VS Code is open; quit it first")

    def test_saved_state_of_folders_that_are_gone(self):
        ws = self.home / "Library/Application Support/Code/User/workspaceStorage"
        project = self.home / "git_repos/kept"
        project.mkdir(parents=True)
        for name, uri in (("gone1", "file://%s/git_repos/deleted%%20app" % self.home), ("kept", "file://%s" % project),
                          ("remote", "vscode-remote://ssh-remote+box/home/x")):
            (ws / name).mkdir(parents=True)
            (ws / name / "workspace.json").write_text('{"folder": "%s"}' % uri)
        (ws / "nojson").mkdir()
        self.assertEqual([p.name for p in places.gone_workspaces(ws)], ["gone1"])
        item = self.found()["workspaces:vscode"]
        self.assertEqual((item.kind, item.label), ("delete", "VS Code · saved state of 1 folders that no longer exist"))
        self.assertEqual(space.safety(item), "check")
        self.assertIsNone(places.still_deletable(ws / "gone1", self.home))
        (self.home / "git_repos/deleted app").mkdir()
        self.assertEqual(places.still_deletable(ws / "gone1", self.home),
                         "its folder is back: %s/git_repos/deleted app" % self.home)
        self.assertEqual(places.still_deletable(ws / "kept", self.home), "its folder is back: %s" % project)

    def test_old_claude_code_versions_keep_the_one_in_use(self):
        versions = self.home / ".local/share/claude/versions"
        versions.mkdir(parents=True)
        for v in ("2.0.9", "2.0.10", "2.0.11", "2.1.0"):
            (versions / v).write_text("binary")
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/bin/claude").symlink_to(versions / "2.0.11")
        item = self.found()["place:claude-code-old"]
        self.assertEqual(sorted(Path(p).name for p in item.paths), ["2.0.10", "2.0.9"])
        self.assertIsNone(places.still_deletable(versions / "2.0.9", self.home))
        self.assertEqual(places.still_deletable(versions / "2.0.11", self.home), "it is now the newest version, or the one in use")

        space.save(self.state(), [item], NOW)
        runner = FakeRunner({"du": du, "osascript": lambda args: Result(0, "Delete\n") if "display dialog" in " ".join(args) else Result(0)})
        space.free(self.settings(), self.state(), runner, "place:claude-code-old", home=self.home)
        self.assertEqual(sorted(p.name for p in versions.iterdir()), ["2.0.11", "2.1.0"])


if __name__ == "__main__":
    unittest.main()
