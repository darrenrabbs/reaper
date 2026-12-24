import unittest

from mac_reaper.fmt import clean, gb, human


class HumanTest(unittest.TestCase):
    def test_sizes_match_the_bash_wording(self):
        cases = {
            -1: "size unknown", 0: "0 MB", 1: "under 1 MB", 1023: "under 1 MB",
            1024: "1 MB", 13584: "13 MB", 1048575: "1023 MB",
            1048576: "1.0 GB", 1677722: "1.6 GB", 16357785: "15.6 GB",
        }
        for kb, text in cases.items():
            with self.subTest(kb=kb):
                self.assertEqual(human(kb), text)

    def test_gb_has_one_decimal(self):
        self.assertEqual(gb(12976440), "12.4")
        self.assertEqual(gb(0), "0.0")


class CleanTest(unittest.TestCase):
    def test_removes_characters_that_break_rows_and_menu_lines(self):
        self.assertEqual(clean('a\tb|c"d\\e\nf\rg'), "abcdefg")

    def test_leaves_ordinary_text(self):
        self.assertEqual(clean("Visual Studio Code · 2.0 GB"), "Visual Studio Code · 2.0 GB")
