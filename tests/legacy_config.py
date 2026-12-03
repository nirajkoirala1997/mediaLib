"""The folder settings the older tests were written against (dumps and hand-made folders of the original
library). Without a config.json there are no sources, so tests that need them use this fixture.

  import legacy_config                     # in-process tests: applied on import
  legacy_config.write(SB / "photolib")     # sandbox tests: config.json in the sandbox's data folder
"""
import json
from pathlib import Path

from photolib import config, db  # noqa: F401  (db loads the real config.json first; this overrides it)

SETTINGS = {
    "lib_dir": "Photos",
    "sources": ["camera_dump", "old phone", "iphone_backup"],
    "handmade": ["Travel", "Wedding", "Life_moments", "Around_town", "Odds_and_ends", "College_days",
                 "Weekend_trip"],
    "inbox_dir": "Inbox",
}


def apply():
    config.apply(config.read_dict(SETTINGS))


def write(data_dir):
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    (Path(data_dir) / "config.json").write_text(json.dumps(SETTINGS, indent=2), encoding="utf-8")


apply()
