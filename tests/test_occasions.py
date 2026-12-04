"""Occasion vocabulary (photolib/occasions.py): names by region, clue words, festival date fit.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import unittest
from datetime import date

from photolib import occasions as oc


class OccasionTests(unittest.TestCase):
    def test_vocabulary_is_consistent(self):
        keys = [o.key for o in oc.OCCASIONS]
        self.assertEqual(len(keys), len(set(keys)))
        years = json.loads(oc.FESTIVALS_JSON.read_text(encoding="utf-8"))["years"]
        for o in oc.OCCASIONS:
            self.assertIn(o.kind, (oc.FESTIVAL, oc.LIFE, oc.OUTING), o.key)
            self.assertIn("", o.names, o.key)
            self.assertTrue(o.prompts and o.words, o.key)
            self.assertEqual(o.festival is not None, o.kind == oc.FESTIVAL, o.key)
            if o.festival:                                   # every festival has dates in (nearly) every year
                n = sum(o.festival in years[y] for y in years)
                self.assertGreaterEqual(n, len(years) - 1, o.key)

    def test_region_decides_the_name(self):
        self.assertEqual(oc.region_of("Sikkim", "India", 27.33), oc.NEPALI)
        self.assertEqual(oc.region_of("West Bengal", "India", 27.04), oc.NEPALI)       # Darjeeling
        self.assertEqual(oc.region_of("West Bengal", "India", 26.71), oc.INDIA)        # Siliguri, the plains
        self.assertEqual(oc.region_of("Bagmati Province", "Nepal", 27.7), oc.NEPALI)
        self.assertEqual(oc.region_of("Delhi", "India", 28.6), oc.INDIA)
        self.assertIsNone(oc.region_of("Thimphu", "Bhutan", 27.5))
        self.assertEqual(oc.name("tihar", oc.region_of("Sikkim", "India", 27.3)), "Tihar")
        self.assertEqual(oc.name("tihar", oc.INDIA), "Diwali")
        self.assertEqual(oc.name("dashain", oc.INDIA), "Dussehra")
        self.assertEqual(oc.name("janai_purnima", oc.INDIA), "Raksha Bandhan")
        self.assertEqual(oc.name("tihar"), "Tihar")                                    # unknown place: home
        self.assertEqual(oc.name("losar", oc.INDIA), "Losar")

    def test_text_hits(self):
        self.assertEqual(oc.text_hits("dashain", "शुभ विजया दशमी २०८१\nHappy Dashain"), ["विजया दशमी", "dashain"])
        self.assertEqual(oc.text_hits("birthday", "HAPPY BIRTHDAY MIRA"), ["happy birthday"])
        self.assertEqual(oc.text_hits("tihar", "Shubha Deepawali"), ["deepawali"])
        # Whole words only for Latin clues: "holiday" is not Holi, "theatre" is not Teej.
        self.assertEqual(oc.text_hits("holi", "Happy holidays from Gangtok"), [])
        self.assertIn("dzongri", oc.text_hits("trek", "Trekking permit, Dzongri"))
        self.assertNotIn("trek", oc.text_hits("trek", "Trekking permit"))             # "trek" inside "Trekking"
        self.assertIn("trekking", oc.text_hits("trek", "Trekking permit"))
        self.assertEqual(oc.text_hits("monastery", "RUMTEK  MONASTERY"), ["rumtek", "monastery"])
        self.assertEqual(oc.text_hits("wedding", ""), [])

    def test_festival_fit(self):
        d = date.fromisoformat
        self.assertEqual(oc.festival_fit("dashain", [d("2024-10-12")]), "main")          # Vijaya Dashami
        self.assertEqual(oc.festival_fit("dashain", [d("2024-10-05")]), "window")        # Navratri, before tika
        self.assertIsNone(oc.festival_fit("dashain", [d("2024-03-12")]))
        self.assertEqual(oc.festival_fit("tihar", [d("2024-11-01")]), "main")            # a day after Lakshmi Puja
        self.assertEqual(oc.festival_fit("new_year", [d("2024-12-31")]), "main")          # filed under 2025
        self.assertEqual(oc.festival_fit("losoong", [d("2024-12-31")]), "main")
        self.assertEqual(oc.festival_fit("pang_lhabsol", [d("2024-09-17"), d("2024-09-18")]), "main")
        self.assertIsNone(oc.festival_fit("pang_lhabsol", [d("2024-08-19")]))           # Bhutan's / leap month
        self.assertIsNone(oc.festival_fit("holi", []))
        on = dict(oc.festivals_on(d("2024-10-12")))
        self.assertEqual(on.get("dashain"), "main")
        self.assertNotIn("tihar", on)


if __name__ == "__main__":
    unittest.main()
