"""Keyboard shortcut sheet (P1.4): the table in web/shortcuts.js matches the keys the page handles.

Run:  ./run.command unittest discover -s app/tests -v
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

# (section, key in the table) -> (file, text that handles it). A shortcut added to the table needs a line here,
# and one removed from the handlers makes its line fail: the sheet can't drift from the code.
HANDLED = {
    ("Everywhere", "/"): ("photos.js", 'e.key === "/"'),
    ("Everywhere", "Esc"): ("photos.js", 'e.key === "Escape" || e.key === "Backspace"'),
    ("Everywhere", "+ / −"): ("photos.js", 'e.key === "+"'),
    ("Everywhere", "?"): ("shortcuts.js", 'e.key !== "?"'),
    ("Selecting", "MOD A"): ("organize.js", 'mod && e.key.toLowerCase() === "a"'),
    ("Selecting", "Esc"): ("organize.js", '(SEL.size || FSEL.size) && e.key === "Escape"'),
    ("Selecting", "M"): ("organize.js", 'SEL.size && e.key.toLowerCase() === "m"'),
    ("Selecting", "TRASH"): ("organize.js", "const trashKey"),
    ("Selecting", "MOD Z"): ("organize.js", 'mod && e.key.toLowerCase() === "z"'),
    ("Viewer", "← →"): ("photos.js", 'e.key === "ArrowLeft") { show(LB.i - 1)'),
    ("Viewer", "I"): ("photos.js", 'e.key === "i") toggleInfo()'),
    ("Viewer", "Z"): ("photos.js", 'e.key.toLowerCase() === "z") setLBZoom'),
    ("Viewer", "S"): ("photos.js", 'e.key.toLowerCase() === "s") toggleSlideshow()'),
    ("Viewer", "F"): ("photos.js", 'e.key.toLowerCase() === "f") setRate'),
    ("Viewer", "0 – 5"): ("photos.js", 'e.key >= "0" && e.key <= "5"'),
    ("Viewer", "R"): ("photos.js", 'e.key === "r" && !S.D.v[LB.i]) rotateCurrent(90)'),
    ("Viewer", "⇧R or L"): ("photos.js", '(e.key === "R" || e.key === "l")'),
    ("Viewer", "W"): ("photos.js", 'e.key === "w") showFaces()'),
    ("Viewer", "M"): ("organize.js", 'e.key.toLowerCase() === "m" && !mod && !readOnly()) { e.preventDefault(); e.stopImmediatePropagation(); openPicker([S.D.id[LB.i]])'),
    ("Viewer", "TRASH"): ("organize.js", "!LB.el.hidden ? [S.D.id[LB.i]]"),
    ("Videos in the viewer", "Space"): ("photos.js", 'if (vid) vid.paused ? vid.play()'),
    ("Videos in the viewer", "M"): ("photos.js", 'if (vid && e.key === "m") { vid.muted = !vid.muted'),
    ("Videos in the viewer", "← →"): ("photos.js", 'seekLBVideo(vid, e.key === "ArrowLeft" ? -5 : 5)'),
    ("Videos in the viewer", "⇧← ⇧→"): ("photos.js", '!e.shiftKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")'),
    ("Videos in the viewer", "⇧M"): ("organize.js", 'if (e.key === "m" && lbMedia.querySelector("video")) return;'),
    ("Stories", "Space"): ("stories.js", 'k === " "'),
    ("Stories", "← →"): ("stories.js", 'k === "ArrowLeft") stPrevSlide()'),
    ("Stories", "F"): ("stories.js", 'k.toLowerCase() === "f"'),
    ("Stories", "M"): ("stories.js", 'k.toLowerCase() === "m") stMute()'),
    ("Stories", "Esc"): ("stories.js", 'k === "Escape") stClose()'),
}


def table():
    """(section, key) pairs from SHORTCUTS in shortcuts.js."""
    js = (WEB / "shortcuts.js").read_text()
    body = js[js.index("const SHORTCUTS = ["):js.index("];\n", js.index("const SHORTCUTS = ["))]
    out, section = [], None
    for line in body.splitlines():
        m = re.match(r'\s*\["([^"]+)", \[$', line)
        if m:
            section = m[1]
            continue
        m = re.match(r'\s*\["([^"]+)", "[^"]+"\],?$', line)
        if m:
            out.append((section, m[1]))
    return out


class Shortcuts(unittest.TestCase):
    def test_table_lists_exactly_the_handled_keys(self):
        self.assertEqual(sorted(table()), sorted(HANDLED))

    def test_every_listed_key_is_still_handled(self):
        for (sec, key), (f, text) in HANDLED.items():
            self.assertIn(text, (WEB / f).read_text(), f"{sec} {key}: not found in {f}")

    def test_sheet_is_loaded_and_has_a_button(self):
        html = (WEB / "index.html").read_text()
        self.assertIn('<script src="/web/shortcuts.js"></script>', html)
        self.assertIn('id="shortcuts"', html)
        self.assertLess(html.index("/web/stories.js"), html.index("/web/shortcuts.js"))   # uses STP


if __name__ == "__main__":
    unittest.main()
