"""The web scripts are plain <script> files sharing one global scope: a top-level name defined in two of
them silently replaces the first (this once broke organize.js's confirm dialog). Keep them unique.

Run:  ./run.command unittest discover -s app/tests -v
"""
import re
import unittest
from collections import defaultdict

from photolib import server

TOP = re.compile(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:const|let|var)\s+(.+?)\s*=", re.M)


def top_level_names(src):
    names = []
    for m in TOP.finditer(src):
        if m.group(1):
            names.append(m.group(1))
        else:   # const A = …, B = …  /  const { a, b } = …
            decl = m.group(2)
            if decl.startswith("{") or decl.startswith("["):
                names += re.findall(r"[A-Za-z_$][\w$]*", decl)
            else:
                names.append(decl.split()[0])
    return names


class WebGlobals(unittest.TestCase):
    def test_no_top_level_name_is_defined_twice(self):
        where = defaultdict(list)
        for f in sorted(server.WEB.glob("*.js")):
            src = f.read_text()
            # Only the first line of each multi-name const counts here; enough to catch functions and main consts.
            for n in top_level_names(src):
                where[n].append(f.name)
        clashes = {n: fs for n, fs in where.items() if len(fs) > 1}
        self.assertEqual(clashes, {})


    def test_power_button_quits_through_the_shutdown_endpoint(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        self.assertIn('id="power"', html)
        self.assertIn('id="stopped"', html)
        self.assertIn('fetch("/api/shutdown", { method: "POST"', js)

    def test_mobile_shell_has_every_element_the_shared_modules_use(self):
        """mobile.html reuses photos.js & co. unchanged, so it must keep their element ids;
        a missing one is a null at load time on the phone only, which nothing else would catch."""
        mobile = (server.WEB / "mobile.html").read_text()
        ids = set(re.findall(r'id="([^"]+)"', mobile))
        shared = ("photos", "organize", "organised", "memories", "stories", "albums", "people", "places", "upload", "mobile", "hidden", "personal", "datefix")
        for name in shared:
            self.assertIn(f'src="/web/{name}.js"', mobile, name)
            used = set(re.findall(r'\$\("#([A-Za-z][\w-]*)', (server.WEB / f"{name}.js").read_text()))
            self.assertEqual(used - ids, set(), name)
            # the viewer's parts are found by class inside .lightbox (P3.8's .lb-strip missing froze the phone page)
            lb = set(re.findall(r'\$\("\.([A-Za-z][\w-]*)", LB\.el\)', (server.WEB / f"{name}.js").read_text()))
            self.assertEqual({c for c in lb if f'class="{c}"' not in mobile}, set(), name)
        for cls in ("lightbox", "topbar"):
            self.assertIn(f'class="{cls}', mobile.replace('class="topbar m-top', 'class="topbar'), cls)


class PhonePicker(unittest.TestCase):
    """iOS WebKit hands Safari the original HEIC only when accept is empty, "*/*" or holds "image/*"; named image
    types make it ask Photos for "Compatible" and every photo is converted to JPEG after the picker's Done."""

    def test_phone_picker_keeps_image_wildcard(self):
        js = (server.WEB / "mobile.js").read_text()
        accept = re.search(r'#up-files"\)\.accept = "([^"]*)"', js)
        self.assertTrue(accept, "mobile.js sets #up-files accept")
        self.assertIn("image/*", accept.group(1).split(","))

    def test_every_phone_uploads_two_at_a_time(self):
        self.assertIn('UP.handheld = M.session === "phone"', (server.WEB / "mobile.js").read_text())
        self.assertIn("UP.phone || UP.handheld ? 2 : 6", (server.WEB / "upload.js").read_text())


if __name__ == "__main__":
    unittest.main()
