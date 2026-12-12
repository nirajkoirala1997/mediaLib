"""Settings page (P3.3): folder roles saved to config.json from the app. A throwaway library in a temp folder,
loaded in a fresh copy of the package (like test_mirror.py): never the real config or drive.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
CONFIG = {"lib_dir": "Pix", "sources": ["dump"], "handmade": ["Trips"], "inbox_dir": "New"}
SB = P = _saved = None


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-settings-"))
    (SB / "photolib").mkdir()
    (SB / "photolib/config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    for d in ("dump", "Trips", "New", "organised", ".photolib-trash", "Phone 2", "Family"):
        (SB / "Pix" / d).mkdir(parents=True)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.settings, photolib.upload  # noqa: F401
    P = photolib
    assert P.db.VOLUME in (SB, SB.resolve()), P.db.VOLUME


def tearDownModule():
    if _saved:
        for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
            del sys.modules[m]
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


class Settings(unittest.TestCase):
    def setUp(self):
        P.settings.save({"sources": ["dump"], "handmade": ["Trips"], "inbox_dir": "New", "auto_organise": False})

    def saved(self):
        return json.loads((SB / "photolib/config.json").read_text())

    def test_view_lists_top_folders_with_roles(self):
        v = P.settings.view()
        self.assertEqual({f["name"]: f["role"] for f in v["folders"]},
                         {"dump": "source", "Family": None, "New": "inbox", "Phone 2": None, "Trips": "handmade"})
        self.assertEqual(v["lib_dir"], "Pix")

    def test_save_applies_writes_and_says_when_to_regroup(self):
        r = P.settings.save({"sources": ["dump", "Phone 2"], "handmade": ["Trips", "Family"]})
        self.assertTrue(r["regroup"])
        self.assertEqual(self.saved()["sources"], ["dump", "Phone 2"])
        self.assertIn("Phone 2", P.config.SOURCES)
        self.assertIn("Family", P.config.HANDMADE)
        self.assertFalse(P.settings.save({"auto_organise": True})["regroup"])
        self.assertTrue(P.config.AUTO)
        self.assertEqual(self.saved()["targets"], [])                         # other keys kept

    def test_inbox_moves_and_uploads_follow(self):
        P.settings.save({"inbox_dir": "Phone 2"})
        self.assertEqual(P.config.INBOX_DIR, "Phone 2")
        self.assertEqual(P.upload.INBOX, "Pix/Phone 2")
        self.assertIn("Phone 2", P.config.SOURCES)                           # the Inbox is always a source
        self.assertNotIn("Phone 2", self.saved()["sources"])
        P.settings.save({"inbox_dir": "Uploads"})                             # a new name: made at once
        self.assertTrue((SB / "Pix/Uploads").is_dir())
        P.settings.save({"inbox_dir": "New"})
        (SB / "Pix/Uploads").rmdir()

    def test_refuses_photolibs_own_folders_and_unknown_ones(self):
        E = P.settings.SettingsError
        for body in ({"sources": ["organised"]}, {"handmade": ["organised"]}, {"sources": [".photolib-trash"]},
                     {"inbox_dir": "organised"}, {"sources": ["nope"]}, {"sources": ["dump"], "handmade": ["dump"]},
                     {"inbox_dir": "Trips"}, {"lib_dir": "Other"}, {"targets": []}, {"auto_organise": "yes"},
                     {"sources": "dump"}):
            with self.assertRaises(E, msg=body):
                P.settings.save(body)
        self.assertEqual(self.saved()["sources"], ["dump"])                  # nothing written

    def test_missing_listed_folder_is_kept(self):
        P.settings.save({"sources": ["dump", "Phone 2"]})
        os.rename(SB / "Pix/Phone 2", SB / "Pix/elsewhere")
        try:
            v = P.settings.view()
            self.assertIn({"name": "Phone 2", "role": "source", "missing": True}, v["folders"])
            P.settings.save({"sources": ["dump", "Phone 2"], "auto_organise": False})   # still allowed
        finally:
            os.rename(SB / "Pix/elsewhere", SB / "Pix/Phone 2")

    def test_never_from_a_phone(self):
        import photolib.server as s
        for path in ("/api/settings", "/api/settings/regroup"):
            self.assertIsNone(s.PHONE_GET.match(path))
            self.assertIsNone(s.PHONE_GET_ADMIN.match(path))
            self.assertNotIn(path, s.PHONE_POST_ADMIN)


if __name__ == "__main__":
    unittest.main()
