"""clip.available() when onnxruntime can't load (e.g. Windows without the VC++ runtime): no models, one message."""
import contextlib
import io
import sys
import unittest
from unittest import mock

from photolib import clip


class RuntimeMissing(unittest.TestCase):
    def setUp(self):
        self._saved = (clip._runtime_error, clip._runtime_checked)
        clip._runtime_error, clip._runtime_checked = None, False

    def tearDown(self):
        clip._runtime_error, clip._runtime_checked = self._saved

    def test_no_models_and_one_message(self):
        err = io.StringIO()
        with mock.patch.dict(sys.modules, {"onnxruntime": None}), contextlib.redirect_stderr(err):
            self.assertEqual(clip.available(), [])
            self.assertEqual(clip.available(), [])
            self.assertIsNone(clip.get())
        self.assertEqual(err.getvalue().count("onnxruntime doesn't load"), 1)
        self.assertIn("onnxruntime", clip.runtime_error())

    def test_present_runtime_is_not_an_error(self):
        with mock.patch.dict(sys.modules, {"onnxruntime": mock.MagicMock()}):
            self.assertIsNone(clip.runtime_error())


if __name__ == "__main__":
    unittest.main()
