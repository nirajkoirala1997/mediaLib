"""Festival dates (photolib/festivals.json) against published dates.

The file is computed by tools/festival_dates.py, never typed in. These are the dates calendars and the Government of
Sikkim published, collected in December 2026 (sources below). Years where the published sources disagree with each
other are left out. A computed festival passes when a published day is within a day of one of its main days: the
app allows a day either side when it matches an event, because traditions differ by a day (hills and plains,
udaya and pradosh rules).

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
DATA = APP / "photolib" / "festivals.json"

# (festival key, published day, source)
PUBLISHED = [
    # Dussehra / Vijaya Dashami: calendarific.com (2010-2016), templesinindiainfo.com and drikpanchang.com (2017-2030),
    # calendardate.com (2005). 2030: drikpanchang says 5 Oct, others 6 Oct; either is within a day.
    *[("dashain", d, "Vijaya Dashami") for d in (
        "2005-10-12", "2010-10-17", "2011-10-06", "2012-10-24", "2013-10-13", "2014-10-03", "2015-10-22",
        "2016-10-11", "2017-09-30", "2018-10-19", "2019-10-08", "2020-10-25", "2021-10-15", "2022-10-05",
        "2023-10-24", "2024-10-12", "2025-10-02", "2026-10-20", "2027-10-09", "2028-09-27", "2029-10-16",
        "2030-10-06")],
    # Diwali, Lakshmi Puja: calendardate.com (2005), drikpanchang.com (2020), others from holiday lists (2021-2025).
    *[("tihar", d, "Lakshmi Puja") for d in (
        "2005-11-01", "2020-11-14", "2021-11-04", "2022-10-24", "2023-11-12", "2024-11-01", "2025-10-20")],
    # Holi, the day of colours (Rangwali Holi / Dhulandi): templesinindiainfo.com, 2018-2030.
    *[("holi", d, "Rangwali Holi") for d in (
        "2018-03-02", "2019-03-21", "2020-03-10", "2021-03-29", "2022-03-18", "2023-03-08", "2024-03-25",
        "2025-03-14", "2026-03-04", "2027-03-22", "2028-03-11", "2029-03-01", "2030-03-20")],
    # Raksha Bandhan / Janai Purnima: calendarific.com and timeanddate.com; conflicting years left out.
    *[("janai_purnima", d, "Raksha Bandhan") for d in (
        "2010-08-24", "2011-08-13", "2012-08-02", "2014-08-10", "2015-08-29", "2016-08-18", "2017-08-07",
        "2020-08-03", "2022-08-11", "2023-08-30", "2024-08-19", "2026-08-28", "2028-08-05", "2029-08-23")],
    # Losar: dalailama.com and Xinhua (2010), Svante Janson, "Tibetan calendar mathematics" (2015, 2016, 2019,
    # 2028-2030), Government of Sikkim holiday lists (2023, 2024), calcal R package (2025-2027).
    *[("losar", d, "Losar") for d in (
        "2010-02-14", "2015-02-19", "2016-02-09", "2019-02-05", "2023-02-21", "2024-02-10", "2025-02-28",
        "2026-02-18", "2027-02-07", "2028-02-26", "2029-02-14", "2030-03-05")],
    ("sonam_lhosar", "2024-02-10", "Sikkim holiday list 2024"),
    ("bumchu", "2023-03-07", "Sikkim holiday list 2023"),
    ("maghe_sankranti", "2024-01-15", "Sikkim holiday list 2024"),
    ("tamu_lhosar", "2024-12-30", "Sikkim holiday list 2024"),
    # Saga Dawa: Sikkim holiday lists and news (2019 travel report, 2023, 2024, 2025).
    *[("saga_dawa", d, "Saga Dawa") for d in ("2019-06-17", "2023-06-04", "2024-05-23", "2025-06-11")],
    # Pang Lhabsol: Sikkim holiday list (2023), Raj Bhavan Sikkim (2024), PTI and the state press release (2025).
    *[("pang_lhabsol", d, "Pang Lhabsol") for d in ("2023-08-31", "2024-09-18", "2025-09-07")],
    # Lhabab Duechen in Sikkim (Bhutan's calendar differs: 24 Oct 2024): Sikkim holiday lists 2023, 2024; 2025 from
    # a Tibetan Buddhist centre's calendar.
    *[("lhabab_duechen", d, "Lhabab Duechen") for d in ("2023-11-04", "2024-11-22", "2025-11-11")],
    # Losoong / Namsoong: Sikkim holiday list 2024 (31 Dec).
    ("losoong", "2024-12-31", "Sikkim holiday list 2024"),
]


def _load():
    return json.loads(DATA.read_text(encoding="utf-8"))


class FestivalDatesTests(unittest.TestCase):
    def test_published_dates_match(self):
        years = _load()["years"]
        misses = []
        for key, day, what in PUBLISHED:
            d = date.fromisoformat(day)
            span = years.get(str(d.year), {}).get(key)
            if span is None:                                    # e.g. a Losoong filed under the year it began
                span = years.get(str(d.year - 1), {}).get(key)
            if span is None:
                misses.append(f"{key} {day}: not in the file")
                continue
            near = min(abs((date.fromisoformat(m) - d).days) for m in span["main"])
            if near > 1:
                misses.append(f"{key} {day} ({what}): computed {span['main']}")
        self.assertEqual(misses, [])

    def test_every_year_has_the_main_festivals(self):
        years = _load()["years"]
        self.assertEqual(sorted(years), [str(y) for y in range(2000, 2036)])
        for y, fs in years.items():
            for key in ("dashain", "tihar", "holi", "losar", "saga_dawa", "pang_lhabsol", "maghe_sankranti"):
                self.assertIn(key, fs, f"{key} missing in {y}")

    def test_spans_are_well_formed(self):
        for y, fs in _load()["years"].items():
            for key, s in fs.items():
                first, last = date.fromisoformat(s["first"]), date.fromisoformat(s["last"])
                self.assertLessEqual(first, last, f"{key} {y}")
                self.assertLess((last - first).days, 20, f"{key} {y}")
                self.assertTrue(s["main"], f"{key} {y}")
                for m in s["main"]:
                    self.assertTrue(first <= date.fromisoformat(m) <= last, f"{key} {y} main {m}")
                self.assertIn(s["basis"], ("lunar", "solar", "tibetan", "fixed"))

    def test_order_within_the_autumn(self):
        """Dashain, then Tihar, then Chhath, every year: a leap month put in the wrong place would break this."""
        for y, fs in _load()["years"].items():
            self.assertLess(fs["dashain"]["last"], fs["tihar"]["first"], y)
            self.assertLess(fs["tihar"]["last"], fs["chhath"]["last"], y)
            gap = (date.fromisoformat(fs["tihar"]["main"][0]) - date.fromisoformat(fs["dashain"]["first"])).days
            self.assertTrue(25 <= gap <= 35, f"{y}: Lakshmi Puja {gap} days after Ghatasthapana")

    def test_file_matches_the_tool(self):
        """The bundled file is exactly what tools/festival_dates.py computes (nobody edited dates by hand)."""
        sys.path.insert(0, str(APP / "tools"))
        try:
            import festival_dates
        finally:
            sys.path.pop(0)
        self.assertEqual(festival_dates.build(2000, 2035), _load())


if __name__ == "__main__":
    unittest.main()
