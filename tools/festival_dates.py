"""Compute festival dates for photolib/festivals.json (occasion labels: a festival label needs the date to fit).

    python3 tools/festival_dates.py                 writes photolib/festivals.json for 2000-2035
    python3 tools/festival_dates.py --show 2025     prints one year's dates

Developer tool, numpy only (the app reads the JSON and never runs this). Dates are computed, never typed in:
  - Sun and Moon: low-precision series from Meeus, "Astronomical Algorithms" (ch. 25 and the main terms of
    ch. 47); good to ~0.01 deg, i.e. a few minutes in the time a tithi starts.
  - Tithi: the Moon's elongation from the Sun in 12-degree steps (1-15 bright half, 16-30 dark, 30 = new moon),
    taken at sunrise in Gangtok (IST), as calendars do ("udaya tithi"). Lakshmi Puja and Holika Dahan take the
    tithi at sunset instead (both are evening rites).
  - Months: amanta (new moon to new moon), named after the sidereal sign (Lahiri ayanamsa) the Sun enters during
    them; a month without such an entry is a leap (adhik) month and holds no festivals.
  - Tibetan calendar (Phugpa, as used in Sikkim): Tibetan month k is the lunar month in which the Sun's *mean*
    longitude passes TIBETAN_MONTH_1 + 30(k-1); a month in which it passes none is a leap month and repeats the next
    number (festivals keep to the ordinary month, which comes second). This reproduces the Phugpa leap months
    (every 32-33 months, the number dropping by 3: ..., 2021 10th, 2024 7th, 2027 4th) and every published Sikkim
    date we have to within a day (tests/test_festivals.py). Marked "basis": "tibetan".
Every date is checked against published dates in tests/test_festivals.py; matching in the app allows a day either
side, so a one-day difference between traditions (hills and plains, Nepal and Sikkim) does not matter.
"""
import argparse
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "photolib" / "festivals.json"
LAT, LON, TZ_H = 27.3389, 88.6065, 5.5          # Gangtok, IST
J2000 = 2451545.0
UNIX_JD = 2440587.5                             # 1970-01-01 00:00 UT
D2R = math.pi / 180

# Amanta month names, by the sidereal sign the Sun enters during the month (0 = Mesha/Aries).
MONTHS = ("Chaitra", "Vaishakha", "Jyeshtha", "Ashadha", "Shravana", "Bhadrapada",
          "Ashvina", "Kartika", "Margashirsha", "Pausha", "Magha", "Phalguna")
# Tibetan month 1 (Losar): the lunar month in which the Sun's mean tropical longitude passes this value.
# Fitted to published Losar, Saga Dawa, Pang Lhabsol and Lhabab Duechen dates 2010-2030: every value from 343.0 to
# 344.0 matches all of them to within a day; this is the middle.
TIBETAN_MONTH_1 = 343.5


# ---------- Sun and Moon ----------

def _t(jd):
    return (np.asarray(jd, float) - J2000) / 36525.0


def sun_longitude(jd):
    """Apparent geocentric longitude of the Sun, degrees (Meeus 25, low accuracy)."""
    t = _t(jd)
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = (357.52911 + 35999.05029 * t - 0.0001537 * t * t) * D2R
    c = ((1.914602 - 0.004817 * t - 0.000014 * t * t) * np.sin(m) + (0.019993 - 0.000101 * t) * np.sin(2 * m)
         + 0.000289 * np.sin(3 * m))
    om = (125.04 - 1934.136 * t) * D2R
    return (l0 + c - 0.00569 - 0.00478 * np.sin(om)) % 360


# (D, M, M', F, coefficient in 1e-6 degrees): the largest terms of Meeus table 47.A (Moon's longitude).
_MOON = (
    (0, 0, 1, 0, 6288774), (2, 0, -1, 0, 1274027), (2, 0, 0, 0, 658314), (0, 0, 2, 0, 213618),
    (0, 1, 0, 0, -185116), (0, 0, 0, 2, -114332), (2, 0, -2, 0, 58793), (2, -1, -1, 0, 57066),
    (2, 0, 1, 0, 53322), (2, -1, 0, 0, 45758), (0, 1, -1, 0, -40923), (1, 0, 0, 0, -34720),
    (0, 1, 1, 0, -30383), (2, 0, 0, -2, 15327), (0, 0, 1, 2, -12528), (0, 0, 1, -2, 10980),
    (4, 0, -1, 0, 10675), (0, 0, 3, 0, 10034), (4, 0, -2, 0, 8548), (2, 1, -1, 0, -7888),
    (2, 1, 0, 0, -6766), (1, 0, -1, 0, -5163), (1, 1, 0, 0, 4987), (2, -1, 1, 0, 4036),
    (2, 0, 2, 0, 3994), (4, 0, 0, 0, 3861), (2, 0, -3, 0, 3665), (0, 1, -2, 0, -2689),
    (2, 0, -1, 2, -2602), (2, -1, -2, 0, 2390), (1, 0, 1, 0, -2348), (2, -2, 0, 0, 2236),
    (0, 1, 2, 0, -2120), (0, 2, 0, 0, -2069),
)


def moon_longitude(jd):
    """Geocentric longitude of the Moon, degrees (Meeus 47, main terms; nutation left out: it cancels in
    the elongation)."""
    t = _t(jd)
    lp = 218.3164477 + 481267.88123421 * t - 0.0015786 * t ** 2 + t ** 3 / 538841 - t ** 4 / 65194000
    d = (297.8501921 + 445267.1114034 * t - 0.0018819 * t ** 2 + t ** 3 / 545868 - t ** 4 / 113065000) * D2R
    m = (357.5291092 + 35999.0502909 * t - 0.0001536 * t ** 2 + t ** 3 / 24490000) * D2R
    mp = (134.9633964 + 477198.8675055 * t + 0.0087414 * t ** 2 + t ** 3 / 69699 - t ** 4 / 14712000) * D2R
    f = (93.2720950 + 483202.0175233 * t - 0.0036539 * t ** 2 - t ** 3 / 3526000 + t ** 4 / 863310000) * D2R
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    s = np.zeros_like(t)
    for kd, km, kmp, kf, c in _MOON:
        s = s + c * e ** abs(km) * np.sin(kd * d + km * m + kmp * mp + kf * f)
    a1 = (119.75 + 131.849 * t) * D2R
    a2 = (53.09 + 479264.290 * t) * D2R
    s = s + 3958 * np.sin(a1) + 1962 * np.sin(lp * D2R - f) + 318 * np.sin(a2)
    return (lp + s / 1e6) % 360


def mean_sun_longitude(jd):
    """The Sun's mean longitude (no equation of centre), degrees: the Tibetan calendar steps its months by it."""
    t = _t(jd)
    return (280.46646 + 36000.76983 * t + 0.0003032 * t * t) % 360


def elongation(jd):
    return (moon_longitude(jd) - sun_longitude(jd)) % 360


def ayanamsa(jd):
    """Lahiri (Chitrapaksha) ayanamsa, degrees: 23.853 at J2000, precessing 50.29 arcseconds a year."""
    return 23.85306 + 1.396971 * _t(jd)


def sidereal_sun(jd):
    return (sun_longitude(jd) - ayanamsa(jd)) % 360


def tithi(jd):
    """1..30: 1-15 the bright half (15 = full moon), 16-30 the dark half (30 = new moon)."""
    return (np.floor(elongation(jd) / 12.0) + 1).astype(int)


# ---------- sunrise and sunset ----------

def _sun_event(day_jd0, rising):
    """UT Julian date of sunrise (rising) or sunset in Gangtok on the civil (IST) day starting at day_jd0
    (its 00:00 IST as a JD). Standard altitude -0.833 deg; two iterations are plenty."""
    jd = day_jd0 + (6.0 if rising else 18.0) / 24
    for _ in range(3):
        t = _t(jd)
        lam = sun_longitude(jd) * D2R
        eps = (23.439291 - 0.0130042 * t) * D2R
        ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360
        dec = math.asin(math.sin(eps) * math.sin(lam))
        gmst = (280.46061837 + 360.98564736629 * (jd - J2000)) % 360
        ha_now = (gmst + LON - ra + 180) % 360 - 180            # hour angle now, degrees
        cos_h0 = ((math.sin(-0.833 * D2R) - math.sin(LAT * D2R) * math.sin(dec))
                  / (math.cos(LAT * D2R) * math.cos(dec)))
        h0 = math.degrees(math.acos(max(-1.0, min(1.0, cos_h0))))
        target = -h0 if rising else h0
        jd += ((target - ha_now + 180) % 360 - 180) / 360.98564736629
    return jd


def civil_jd0(d):
    """JD (UT) of 00:00 IST on date d."""
    return UNIX_JD + (d - date(1970, 1, 1)).days - TZ_H / 24


def civil_date(jd):
    return date(1970, 1, 1) + timedelta(days=math.floor(jd - UNIX_JD + TZ_H / 24))


# ---------- crossings: new moons and sankrantis ----------

def _crossings(func, jd0, jd1, step, period):
    """Times in [jd0, jd1) at which func (degrees, increasing, mod 360) passes a multiple of `period`,
    as (jd, index of the multiple)."""
    jds = np.arange(jd0, jd1, step)
    v = np.degrees(np.unwrap(np.radians(func(jds))))          # continuous, so 359 -> 0 counts as a crossing
    k = np.floor(v / period).astype(int)
    n = int(round(360 / period))
    out = []
    for i in np.nonzero(k[1:] != k[:-1])[0]:
        a, b = jds[i], jds[i + 1]
        target = (k[i + 1] * period) % 360
        for _ in range(40):                                    # bisection to well under a minute
            mid = (a + b) / 2
            if (float(func(mid)) - target) % 360 < 180:        # already past the target
                b = mid
            else:
                a = mid
        out.append((b, int(k[i + 1]) % n))
    return out


def lunar_months(y0, y1):
    """[{start, end (UT JDs), name, adhik, sign}] for amanta months overlapping years y0..y1."""
    jd0, jd1 = civil_jd0(date(y0 - 1, 11, 1)), civil_jd0(date(y1 + 1, 3, 1))
    moons = [t for t, k in _crossings(elongation, jd0, jd1, 0.5, 360.0)]
    sank = _crossings(sidereal_sun, jd0, jd1, 0.5, 30.0)
    months = []
    for a, b in zip(moons, moons[1:]):
        signs = [s for t, s in sank if a <= t < b]
        months.append({"start": a, "end": b, "signs": signs})
    for i, m in enumerate(months):
        if m["signs"]:
            m["name"], m["adhik"] = MONTHS[m["signs"][0]], False
        else:                                                  # no sankranti: leap month, named after the next
            nxt = next((n["signs"][0] for n in months[i + 1:] if n["signs"]), None)
            m["name"], m["adhik"] = (MONTHS[nxt] if nxt is not None else None), True
    return months, sank


# ---------- the calendar ----------

class Calendar:
    """Civil days with tithi at sunrise and sunset and their amanta month, for years y0..y1 (plus margins)."""

    def __init__(self, y0, y1):
        self.months, self.sank = lunar_months(y0, y1)
        self.days = {}
        d, end = date(y0 - 1, 11, 15), date(y1 + 1, 2, 15)
        while d <= end:
            jd0 = civil_jd0(d)
            rise, sset = _sun_event(jd0, True), _sun_event(jd0, False)
            self.days[d] = {"rise_t": int(tithi(rise)), "set_t": int(tithi(sset)),
                            "rise_m": self._month(rise), "set_m": self._month(sset)}
            d += timedelta(days=1)
        self.tib = self._tibetan_numbers()

    def _tibetan_numbers(self):
        """[(Tibetan month number 1..12, leap)] per lunar month (see TIBETAN_MONTH_1)."""
        nums = []
        for m in self.months:
            jds = np.linspace(m["start"], m["end"], 60)
            v = np.degrees(np.unwrap(np.radians(mean_sun_longitude(jds))))
            k = np.floor((v - TIBETAN_MONTH_1) / 30).astype(int)
            passed = k[1:][k[1:] != k[:-1]]
            nums.append([int(passed[0]) % 12 + 1, False] if len(passed) else [None, True])
        for i, (n, leap) in enumerate(nums):
            if n is None:                                      # leap: takes the number of the month after it
                nums[i][0] = next((x for x, _ in nums[i + 1:] if x), None)
        return [tuple(x) for x in nums]

    def _month(self, jd):
        for i, m in enumerate(self.months):
            if m["start"] <= jd < m["end"]:
                return i
        return None

    def month_index(self, name, year):
        """The ordinary (not leap) month called `name` that starts in `year` (by IST date), or None.
        Pausha can start in December or January: callers pick the year they mean."""
        for i, m in enumerate(self.months):
            if m["name"] == name and not m["adhik"] and civil_date(m["start"]).year == year:
                return i
        return None

    def day_of(self, mi, t, at="rise"):
        """The civil day observing tithi t of month mi: the first day whose sunrise (or sunset) falls in it;
        when the tithi falls between two sunrises (a skipped tithi), the day it starts on."""
        days = sorted(d for d, v in self.days.items() if v[f"{at}_m"] == mi)
        for d in days:
            if self.days[d][f"{at}_t"] == t:
                return d
        m = self.months[mi]                                    # skipped: find when tithi t begins
        jds = np.arange(m["start"], m["end"], 1 / 96)
        hit = np.nonzero(tithi(jds) == t)[0]
        return civil_date(jds[hit[0]]) if len(hit) else None

    def tithi_day(self, month, year, t, at="rise"):
        mi = self.month_index(month, year)
        return self.day_of(mi, t, at) if mi is not None else None

    def sankranti(self, sign, year):
        """IST date on which the Sun enters sidereal sign `sign` (0 = Mesha) in `year`."""
        for t, s in self.sank:
            if s == sign and civil_date(t).year == year:
                return civil_date(t)
        return None

    def tibetan_month(self, n, year):
        """Index of the ordinary Tibetan month n of the Tibetan year whose Losar falls in Gregorian `year`."""
        start = next((i for i, m in enumerate(self.months)
                      if self.tib[i] == (1, False) and civil_date(m["start"]).year == year), None)
        if start is None:
            return None
        for i in range(start, min(start + 14, len(self.months))):
            if self.tib[i] == (n, False):
                return i
        return None

    def tibetan_day(self, n, day, year):
        mi = self.tibetan_month(n, year)
        return self.day_of(mi, day) if mi is not None else None

    def tibetan_month_end(self, n, year):
        """The last day of ordinary Tibetan month n: the day before the next month's first sunrise."""
        mi = self.tibetan_month(n, year)
        if mi is None:
            return None
        return civil_date(self.months[mi]["end"])


def _span(first, last, main, basis):
    if first is None or last is None:
        return None
    return {"first": first.isoformat(), "last": last.isoformat(), "main": sorted({d.isoformat() for d in main if d}),
            "basis": basis}


def festivals_for(cal, y):
    """{festival key: span} for one Gregorian year. Keys match photolib/occasions.py."""
    td, sk, tb = cal.tithi_day, cal.sankranti, cal.tibetan_day
    out = {}
    # Dashain / Navratri: Ashvina bright 1 (Ghatasthapana) to 15 (Kojagrat Purnima); 10 is Vijaya Dashami.
    g, vd, kp = td("Ashvina", y, 1), td("Ashvina", y, 10), td("Ashvina", y, 15)
    out["dashain"] = _span(g, kp, [vd, td("Ashvina", y, 7), td("Ashvina", y, 8), td("Ashvina", y, 9)], "lunar")
    # Tihar / Diwali: Ashvina dark 13 (Kaag Tihar, Dhanteras) to Kartika bright 2 (Bhai Tika). Lakshmi Puja on the
    # day the new moon holds at sunset.
    mi = cal.month_index("Ashvina", y)
    if mi is not None and mi + 1 < len(cal.months):
        first, lp = cal.day_of(mi, 28), cal.day_of(mi, 30, at="set")
        bt = cal.day_of(mi + 1, 2)
        out["tihar"] = _span(first, bt, [lp, bt], "lunar")
        # Chhath: Kartika bright 4 (Nahay Khay) to the morning after bright 6: the evening offering on 6, the
        # sunrise offering the next morning (whatever tithi that morning has).
        s6 = cal.day_of(mi + 1, 6)
        usha = s6 + timedelta(days=1) if s6 else None
        out["chhath"] = _span(cal.day_of(mi + 1, 4), usha, [s6, usha], "lunar")
    # Holi: Holika Dahan on the evening the Phalguna full moon holds at sunset; colours the next day
    # (the hills play on the full-moon day itself, the plains the day after).
    hd = td("Phalguna", y, 15, at="set")
    out["holi"] = _span(hd, hd + timedelta(days=1) if hd else None, [hd, hd + timedelta(days=1) if hd else None], "lunar")
    # Teej: Bhadrapada bright 2 (dar khane) to 5 (Rishi Panchami); Haritalika Teej on 3.
    out["teej"] = _span(td("Bhadrapada", y, 2), td("Bhadrapada", y, 5), [td("Bhadrapada", y, 3)], "lunar")
    # Ganesh Chaturthi: Bhadrapada bright 4 to 14 (Anant Chaturdashi).
    gc = td("Bhadrapada", y, 4)
    out["ganesh_chaturthi"] = _span(gc, td("Bhadrapada", y, 14), [gc], "lunar")
    # Janai Purnima / Raksha Bandhan: the Shravana full moon.
    jp = td("Shravana", y, 15)
    out["janai_purnima"] = _span(jp, jp, [jp], "lunar")
    # Sonam Lhosar: Magha bright 1.
    sl = td("Magha", y, 1)
    out["sonam_lhosar"] = _span(sl, sl, [sl], "lunar")
    # Solar: Maghe Sankranti (Sun into Makara), Nepali New Year (into Mesha), Tamu Lhosar (Poush 15).
    ms = sk(9, y)
    out["maghe_sankranti"] = _span(ms, ms + timedelta(days=1) if ms else None, [ms], "solar")
    ny = sk(0, y)
    out["nepali_new_year"] = _span(ny, ny + timedelta(days=1) if ny else None, [ny, ny + timedelta(days=1) if ny else None], "solar")
    ds = sk(8, y)
    if ds:
        tl = ds + timedelta(days=15)
        out["tamu_lhosar"] = _span(tl - timedelta(days=1), tl + timedelta(days=1), [tl], "solar")
    # Fixed dates.
    out["christmas"] = _span(date(y, 12, 24), date(y, 12, 25), [date(y, 12, 25)], "fixed")
    out["new_year"] = _span(date(y - 1, 12, 31), date(y, 1, 1), [date(y, 1, 1)], "fixed")
    return {k: v for k, v in out.items() if v}


def tibetan_festivals(cal, ty):
    """{festival key: span} for the Tibetan year whose Losar falls in Gregorian year ty (Sikkim, Phugpa).
    Losar 1/1-1/3, Bumchu 1/14-15, Saga Dawa 4/15, Drukpa Tshechi 6/4, Pang Lhabsol 7/15, Lhabab Duechen 9/22,
    Losoong/Namsoong at the end of the 10th month (published Sikkim dates fall on its last days, just before the
    new moon, not on a fixed day number)."""
    tb, out = cal.tibetan_day, {}
    lo = tb(1, 1, ty)
    out["losar"] = _span(lo, lo + timedelta(days=2) if lo else None, [lo], "tibetan")
    b14, b15 = tb(1, 14, ty), tb(1, 15, ty)
    out["bumchu"] = _span(b14, b15, [b14, b15], "tibetan")
    for key, (mn, dn) in {"saga_dawa": (4, 15), "drukpa_tshechi": (6, 4), "pang_lhabsol": (7, 15),
                          "lhabab_duechen": (9, 22)}.items():
        d = tb(mn, dn, ty)
        out[key] = _span(d, d, [d], "tibetan")
    end = cal.tibetan_month_end(10, ty)
    if end:
        out["losoong"] = _span(end - timedelta(days=2), end + timedelta(days=1), [end - timedelta(days=1), end],
                               "tibetan")
    return {k: v for k, v in out.items() if v}


def build(y0=2000, y1=2035):
    """{"years": {"2025": {festival key: span}}}: a span is filed under the year its own calendar year began, so
    each festival appears once a year: Tibetan festivals under the year of that Tibetan year's Losar (Losoong can
    fall in the following January), New Year under the year of its 1 January."""
    cal = Calendar(y0, y1)
    years = {str(y): festivals_for(cal, y) for y in range(y0, y1 + 1)}
    for ty in range(y0, y1 + 1):
        years[str(ty)].update(tibetan_festivals(cal, ty))
    for y in years:
        years[y] = dict(sorted(years[y].items(), key=lambda kv: kv[1]["first"]))
    return {"about": "Festival dates for occasion labels, computed by tools/festival_dates.py for Gangtok (IST). "
                     "basis: lunar (tithi at sunrise, amanta months, leap months skipped), solar (sidereal "
                     "sankranti, Lahiri), tibetan (Phugpa months by the mean Sun, leap months modelled), fixed. "
                     "first/last: the festival's days; main: its principal day(s). Checked against published dates "
                     "in tests/test_festivals.py.",
            "version": 1, "location": {"name": "Gangtok", "lat": LAT, "lon": LON, "tz_hours": TZ_H},
            "years": years}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="festival_dates")
    ap.add_argument("--from", dest="y0", type=int, default=2000)
    ap.add_argument("--to", dest="y1", type=int, default=2035)
    ap.add_argument("--show", type=int, help="print one year instead of writing the file")
    a = ap.parse_args(argv)
    if a.show:
        data = build(a.show, a.show)["years"][str(a.show)]
        for k, v in data.items():
            print(f"{k:18} {v['first']} .. {v['last']}  main {', '.join(v['main'])}  ({v['basis']})")
        return
    data = build(a.y0, a.y1)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({a.y0}-{a.y1})")


if __name__ == "__main__":
    main()
