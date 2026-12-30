"""The boot script, the picker and the CSS must agree before the first paint."""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"


class ThemeFamilies(unittest.TestCase):
    def test_boot_and_picker_cover_the_same_modes(self):
        boot = (WEB / "themeboot.js").read_text(encoding="utf-8")
        picker = (WEB / "photos.js").read_text(encoding="utf-8")
        pairs = boot.split("const THEME_FAMILIES = [")[1].split("];")[0]
        keys = re.findall(r'"([a-z-]+)"', pairs)
        menu = picker.split("const THEMES = [")[1].split("];")[0]
        self.assertCountEqual(keys, re.findall(r'\["([a-z-]+)",', menu))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(keys, [
            "oasis-day", "oasis-dusk", "analog-day", "analog-dusk", "cafe-day", "cafe-dusk",
            "oled-day", "oled", "slate-day", "slate",
        ])
        css = (WEB / "tokens.css").read_text(encoding="utf-8")
        for key in keys:
            self.assertIn(f'[data-theme="{key}"]', css)
