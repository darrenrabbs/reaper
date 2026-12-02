import contextlib
import io

from mac_reaper import __version__
from mac_reaper.cli import main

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
        self.assertTrue(out.startswith("94% | templateImage="))
        code, out, _ = self.run_cli("--status")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Disk:       94% full"))

    def test_commands_not_ported_yet_say_so(self):
        for args in (("--approve", "npm"), ("--snooze", "60"), ()):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 3)
                self.assertIn("Use mac-reaper.sh", err)

    def test_unknown_flag_shows_usage(self):
        code, out, _ = self.run_cli("--bogus")
        self.assertEqual(code, 2)
        self.assertIn("--status", out)
