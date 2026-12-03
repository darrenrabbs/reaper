import contextlib
import io
import os

from mac_reaper import __version__
from mac_reaper.cli import main, python_for_actions

from mac_reaper.runner import Result

from helpers import ReaperDirTest, fake_mac


class CliTest(ReaperDirTest):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), runner=fake_mac())
        return code, out.getvalue(), err.getvalue()

    def test_version(self):
        self.assertEqual(self.run_cli("--version"), (0, __version__ + "\n", ""))

    def test_menu_and_status_run(self):
        code, out, _ = self.run_cli("--menu")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(":internaldrive: 94%  :memorychip: 77% | templateImage="))
        code, out, _ = self.run_cli("--status")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Disk:       94% full"))

    def test_commands_not_ported_yet_go_to_the_bash_version(self):
        script = self.write("mac-reaper.sh", "#!/bin/bash\n")
        for args in (("--approve", "npm"), ("--snooze", "60"), ()):
            with self.subTest(args=args):
                calls = []
                with contextlib.redirect_stdout(io.StringIO()):
                    code = main(list(args), runner=fake_mac(), execv=lambda path, a: calls.append((path, a)))
                self.assertEqual(code, 0)
                self.assertEqual(calls, [("/bin/bash", ["/bin/bash", str(script)] + list(args))])

    def test_quitting_an_app_refreshes_the_menu_once_it_has_gone(self):
        script = self.write("mac-reaper.sh", "#!/bin/bash\n")
        self.write("apps.json", "{}")
        runner = fake_mac(**{"/bin/bash": Result(0), "open": Result(0)})
        with contextlib.redirect_stdout(io.StringIO()):
            code = main(["--app", "/Applications/Google Chrome.app"], runner=runner,
                        execv=lambda *a: self.fail("should not replace the process"))
        self.assertEqual(code, 0)
        self.assertIn(["/bin/bash", str(script), "--app", "/Applications/Google Chrome.app"], runner.calls)
        self.assertIn(["open", "-g", "swiftbar://refreshplugin?name=mac-reaper"], runner.calls)
        self.assertFalse((self.dir / "apps.json").exists())
        self.assertIn("--app /Applications/Google Chrome.app finished, the app has quit", (self.dir / "reaper.log").read_text())

    def test_without_the_bash_version_it_says_so(self):
        code, out, err = self.run_cli("--approve", "npm")
        self.assertEqual(code, 3)
        self.assertIn("was not found", err)

    def test_ported_commands_never_reach_bash(self):
        self.write("mac-reaper.sh", "#!/bin/bash\n")
        calls = []
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--menu"], runner=fake_mac(), execv=lambda path, a: calls.append(a))
            main(["--status"], runner=fake_mac(), execv=lambda path, a: calls.append(a))
        self.assertEqual(calls, [])

    def test_unknown_flag_shows_usage(self):
        code, out, _ = self.run_cli("--bogus")
        self.assertEqual(code, 2)
        self.assertIn("--status", out)


class PythonForActionsTest(ReaperDirTest):
    """Menu actions should survive a Homebrew Python upgrade."""

    def setUp(self):
        super().setUp()
        self._saved_python = os.environ.pop("MAC_REAPER_PYTHON", None)
        # A fake Homebrew layout: a versioned interpreter and the stable link to it.
        cellar = self.dir / "Cellar" / "python@3.15" / "3.15.0" / "bin"
        cellar.mkdir(parents=True)
        self.versioned = cellar / "python3.15"
        self.versioned.write_text("")
        self.stable = self.dir / "bin" / "python3"
        self.stable.parent.mkdir()
        self.stable.symlink_to(self.versioned)

    def tearDown(self):
        if self._saved_python is not None:
            os.environ["MAC_REAPER_PYTHON"] = self._saved_python
        super().tearDown()

    def test_prefers_the_stable_link_to_the_running_interpreter(self):
        self.assertEqual(python_for_actions(str(self.versioned), (str(self.stable),)), str(self.stable))

    def test_keeps_the_running_interpreter_when_no_link_points_at_it(self):
        other = self.dir / "pyenv-python3.12"
        other.write_text("")
        self.assertEqual(python_for_actions(str(other), (str(self.stable),)), str(other))

    def test_skips_links_that_do_not_exist(self):
        missing = str(self.dir / "nowhere" / "python3")
        self.assertEqual(python_for_actions(str(self.versioned), (missing, str(self.stable))), str(self.stable))

    def test_environment_override_wins(self):
        os.environ["MAC_REAPER_PYTHON"] = "/custom/python3"
        self.assertEqual(python_for_actions(str(self.versioned), (str(self.stable),)), "/custom/python3")
