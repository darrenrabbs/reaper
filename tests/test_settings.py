from mac_reaper.settings import DEFAULTS, Settings, parse_config

from helpers import ReaperDirTest


class SettingsTest(ReaperDirTest):
    def test_defaults_when_nothing_is_set(self):
        s = Settings.load(self.dir, environ={})
        for key, value in DEFAULTS.items():
            self.assertEqual(getattr(s, key), value)

    def test_environment_overrides_defaults(self):
        s = Settings.load(self.dir, environ={"WARN_FREE_GB": "20", "KEEP_CACHES": "a:b"})
        self.assertEqual(s.WARN_FREE_GB, 20)
        self.assertEqual(s.KEEP_CACHES, "a:b")

    def test_config_file_overrides_environment_like_sourcing_it_did(self):
        self.write("config", "WARN_FREE_GB=8\n")
        s = Settings.load(self.dir, environ={"WARN_FREE_GB": "20"})
        self.assertEqual(s.WARN_FREE_GB, 8)

    def test_commented_lines_are_ignored(self):
        self.write("config", "#WARN_FREE_GB=3        # act when free disk drops below this\n")
        self.assertEqual(Settings.load(self.dir, environ={}).WARN_FREE_GB, 10)

    def test_inline_comments_quotes_and_export(self):
        self.write("config", 'CRIT_FREE_GB=4   # urgent\nKEEP_CACHES="ms-playwright:JetBrains"\nexport ASK_MIN_MB=50\n')
        s = Settings.load(self.dir, environ={})
        self.assertEqual((s.CRIT_FREE_GB, s.KEEP_CACHES, s.ASK_MIN_MB), (4, "ms-playwright:JetBrains", 50))

    def test_bad_number_keeps_the_default(self):
        self.write("config", "SWAP_WARN_MB=lots\n")
        self.assertEqual(Settings.load(self.dir, environ={}).SWAP_WARN_MB, 4096)

    def test_unknown_keys_are_ignored(self):
        self.assertEqual(parse_config("NOT_A_SETTING=1\nWARN_FREE_GB=9\n"), {"WARN_FREE_GB": "9"})

    def test_reaper_dir_comes_from_the_environment(self):
        self.assertEqual(Settings.load(environ={}).dir, self.dir)
