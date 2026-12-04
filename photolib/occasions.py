"""Occasions an event or trip can be labelled with: festivals, life events and outings (the occasion-labels plan).

This module is the vocabulary only: what each occasion is called where, what it looks like (image prompts), what
words on banners and signs point to it, and when festivals fall (festivals.json, computed by
tools/festival_dates.py). Scoring an event against it comes in the next step.

  OCCASIONS, BY_KEY          the list, and by key
  region_of(...)             "nepali" (Sikkim, Darjeeling and Kalimpong hills, Nepal) | "india" | None
  name(key, region)          "Tihar" in Gangtok, "Diwali" in Delhi
  text_hits(key, text)       the clue words found in a photo's OCR text
  festival_fit(key, days)    "main" | "window" | None: whether an event's days fit a festival that year

Regions: Sikkim is in India but mostly Nepali-speaking, so the country can't pick the name of a festival that two
traditions share (the Navratri days are Dashain there, Diwali is Tihar, Raksha Bandhan is Janai Purnima). An
event with no known place counts as HOME_REGION.
"""
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

FESTIVALS_JSON = Path(__file__).with_name("festivals.json")
NEPALI, INDIA = "nepali", "india"
HOME_REGION = NEPALI                 # the library's home: Sikkim
HILLS_LAT = 26.8                     # West Bengal north of this is the Darjeeling-Kalimpong hills (Siliguri is 26.7)
SLACK_DAYS = 1                       # traditions differ by a day: hills and plains, sunrise and evening rules

FESTIVAL, LIFE, OUTING = "festival", "life", "outing"
FAMILY, CROWD, PERSON = "family", "crowd", "person"

# Image prompts every occasion has to beat: a photo counts towards an occasion only if it matches the occasion's
# prompts clearly better than these (and the junk ones).
GENERIC_PROMPTS = ("a photo of people", "a group photo of people standing", "a photo of a street",
                   "a photo of a room", "a landscape photo", "a photo of food")
JUNK_PROMPTS = ("a screenshot of a phone screen", "a photo of a document or receipt", "a meme with text")


@dataclass(frozen=True)
class Occasion:
    key: str
    kind: str                        # festival | life | outing
    names: dict                      # region -> name; "" key is the name everywhere else
    prompts: tuple                   # what its photos look like, for the image model
    words: tuple                     # clue words on banners, cakes, cards, signs (matched case-blind)
    festival: str | None = None      # key in festivals.json: the label needs its date to fit
    faces: str | None = None         # which faces count as a clue: FAMILY (several named people), CROWD (many faces
                                     # in many photos) or PERSON (one named person in most photos: a birthday)
    min_days: int = 1                # a trek is a trip, not an afternoon
    regions: tuple = ()              # held only in these regions (a Sikkim festival is not one in Guwahati); an
                                     # event with no known region counts as home (HOME_REGION). () = anywhere

    @property
    def needs_person(self):
        """A birthday is someone's: it needs one named person in most photos, and is named after them."""
        return self.faces == PERSON

    def held_in(self, region):
        return not self.regions or (region or HOME_REGION) in self.regions


def _o(key, kind, names, prompts, words, **kw):
    if isinstance(names, str):
        names = {"": names}
    return Occasion(key, kind, names, tuple(prompts), tuple(words), **kw)


OCCASIONS = (
    # ---------- festivals (each needs its date) ----------
    _o("dashain", FESTIVAL, {NEPALI: "Dashain", INDIA: "Dussehra", "": "Dashain"},
       ["people receiving red tika on the forehead from elders", "a family in red and yellow clothes with jamara grass",
        "a Hindu goddess Durga idol in a decorated pandal"],
       ["विजया दशमी", "बिजया दशमी", "दशैं", "दशैँ", "dashain", "dasain", "vijaya dashami", "bijaya dashami",
        "navratri", "durga puja", "dussehra", "dasara"], festival="dashain", faces=FAMILY),
    _o("tihar", FESTIVAL, {NEPALI: "Tihar", INDIA: "Diwali", "": "Tihar"},
       ["rows of lit oil lamps and diyas at night", "a colourful rangoli pattern on the floor",
        "marigold garlands and festive lights on a house", "a sister putting tika on her brother's forehead"],
       ["तिहार", "भाइटीका", "भाई टीका", "दीपावली", "tihar", "bhai tika", "bhaitika", "bhai dooj", "deusi", "bhailo",
        "diwali", "deepawali", "deepavali", "laxmi puja", "lakshmi puja"], festival="tihar", faces=FAMILY),
    _o("holi", FESTIVAL, "Holi",
       ["people with coloured powder on their faces and clothes", "friends throwing coloured powder at Holi"],
       ["होली", "फागु", "holi", "fagu purnima"], festival="holi", faces=CROWD),
    _o("teej", FESTIVAL, "Teej",
       ["women in red saris dancing together", "women in red saris queueing at a temple"],
       ["तीज", "teej"], festival="teej", faces=CROWD),
    _o("chhath", FESTIVAL, "Chhath",
       ["women standing in a river at sunset holding offerings", "baskets of fruit offerings by a pond at dawn"],
       ["छठ", "chhath", "chhat puja"], festival="chhath", faces=FAMILY),
    _o("janai_purnima", FESTIVAL, {NEPALI: "Janai Purnima", INDIA: "Raksha Bandhan", "": "Janai Purnima"},
       ["a sister tying a rakhi on her brother's wrist", "a sacred yellow thread tied on a wrist"],
       ["जनै पूर्णिमा", "जनै", "राखी", "janai purnima", "rakhi", "raksha bandhan"], festival="janai_purnima", faces=FAMILY),
    _o("ganesh_chaturthi", FESTIVAL, "Ganesh Chaturthi",
       ["a decorated Ganesh idol", "a procession carrying a Ganesh idol"],
       ["गणेश चतुर्थी", "गणेश", "ganesh chaturthi", "ganpati", "ganapati bappa"], festival="ganesh_chaturthi", faces=CROWD),
    _o("losar", FESTIVAL, "Losar",
       ["people in traditional Tibetan and Sikkimese dress with khada scarves", "prayer flags and a monastery celebration",
        "a table of khapse and new year offerings"],
       ["ल्होसार", "losar", "lhosar", "tashi delek"], festival="losar", faces=FAMILY),
    _o("sonam_lhosar", FESTIVAL, "Sonam Lhosar",
       ["people in traditional Tamang dress dancing", "a Tamang selo dance with damphu drums"],
       ["सोनाम ल्होसार", "sonam lhosar", "sonam losar"], festival="sonam_lhosar", regions=(NEPALI,), faces=FAMILY),
    _o("tamu_lhosar", FESTIVAL, "Tamu Lhosar",
       ["people in traditional Gurung dress at a cultural programme"],
       ["तमु ल्होसार", "tamu lhosar", "tamu losar"], festival="tamu_lhosar", regions=(NEPALI,), faces=FAMILY),
    _o("losoong", FESTIVAL, "Losoong",
       ["masked chaam dancers in a monastery courtyard", "archery competition in traditional dress"],
       ["losoong", "namsoong", "loosong"], festival="losoong", regions=(NEPALI,), faces=CROWD),
    _o("saga_dawa", FESTIVAL, "Saga Dawa",
       ["a Buddhist procession carrying holy books through town", "many butter lamps lit in a monastery"],
       ["saga dawa"], festival="saga_dawa", regions=(NEPALI,), faces=CROWD),
    _o("pang_lhabsol", FESTIVAL, "Pang Lhabsol",
       ["masked warrior dancers at a palace monastery", "a Buddhist mask dance with a crowd watching"],
       ["pang lhabsol", "lhabsol", "pangtoed"], festival="pang_lhabsol", regions=(NEPALI,), faces=CROWD),
    _o("bumchu", FESTIVAL, "Bumchu",
       ["pilgrims crowding a hilltop monastery"], ["bumchu", "bhumchu", "tashiding"], festival="bumchu", regions=(NEPALI,), faces=CROWD),
    _o("drukpa_tshechi", FESTIVAL, "Drukpa Tshechi",
       ["pilgrims climbing to a cave monastery"], ["drukpa tshechi", "drukpa tsheshi", "tshechi"],
       festival="drukpa_tshechi", regions=(NEPALI,), faces=CROWD),
    _o("lhabab_duechen", FESTIVAL, "Lhabab Duechen",
       ["many butter lamps lit in a monastery", "monks praying in a monastery hall"],
       ["lhabab", "duechen", "duchen"], festival="lhabab_duechen", regions=(NEPALI,), faces=CROWD),
    _o("maghe_sankranti", FESTIVAL, "Maghe Sankranti",
       ["a winter fair by a river", "a feast of sweet potatoes, yam, ghee and chaku"],
       ["माघे संक्रान्ति", "माघे", "maghe sankranti", "makar sankranti", "maghi"], festival="maghe_sankranti", faces=FAMILY),
    _o("nepali_new_year", FESTIVAL, "Nepali New Year",
       ["a new year celebration with a crowd in a town square"],
       ["नयाँ वर्ष", "नववर्ष", "naya barsha", "nepali new year"], festival="nepali_new_year", regions=(NEPALI,), faces=CROWD),
    _o("christmas", FESTIVAL, "Christmas",
       ["a decorated Christmas tree with lights", "a street decorated with Christmas lights"],
       ["merry christmas", "christmas", "क्रिसमस"], festival="christmas", faces=FAMILY),
    _o("new_year", FESTIVAL, "New Year's Eve",
       ["fireworks in the night sky", "a new year's eve party with a countdown"],
       ["happy new year", "new year"], festival="new_year", faces=CROWD),
    # ---------- life events ----------
    _o("wedding", LIFE, "Wedding",
       ["a bride and groom at a wedding", "a wedding mandap decorated with flowers", "a wedding reception stage",
        "a bride with sindoor and red bridal dress"],
       ["शुभ विवाह", "विवाह", "wedding", "weds", "reception", "marriage", "shubh vivah"], faces=CROWD),
    _o("birthday", LIFE, "Birthday",
       ["a birthday cake with lit candles", "a birthday party with balloons"],
       ["happy birthday", "जन्मदिन", "birthday", "bday"], faces=PERSON),
    _o("puja", LIFE, "Puja",
       ["a priest performing a Hindu ritual with a fire", "offerings arranged for a puja",
        "a boy with a shaved head at a bratabandha ceremony", "a baby being fed rice at a pasni ceremony"],
       ["पूजा", "व्रतबन्ध", "ब्रतबन्ध", "पास्नी", "puja", "pooja", "bratabandha", "pasni", "annaprashan", "griha pravesh"], faces=CROWD),
    _o("graduation", LIFE, "Graduation",
       ["graduates in gowns and caps", "a convocation ceremony"], ["convocation", "graduation"], faces=CROWD),
    # ---------- outings ----------
    _o("snow", OUTING, "Snow and high passes",
       ["snow covered mountains and a frozen lake", "people playing in snow on a high mountain road"],
       ["tsomgo", "changu", "nathula", "nathu la", "gurudongmar", "yumthang", "zero point", "lachung", "lachen",
        "baba mandir"]),
    _o("trek", OUTING, "Trek",
       ["hikers with backpacks on a mountain trail", "a trekking camp below snow peaks"],
       ["goechala", "dzongri", "sandakphu", "trek", "trekking", "base camp"], min_days=2),
    _o("monastery", OUTING, "Monastery visit",
       ["a Buddhist monastery with prayer wheels", "monks in maroon robes at a monastery"],
       ["rumtek", "pemayangtse", "enchey", "tashiding", "ralang", "monastery", "gompa"]),
    _o("tea_garden", OUTING, "Tea garden",
       ["rows of green tea bushes on a hillside"], ["tea estate", "tea garden", "temi"]),
    _o("temple", OUTING, "Temple visit",
       ["a Hindu temple with bells and a crowd of devotees"], ["मन्दिर", "mandir", "temple", "dham"]),
    _o("lake_river", OUTING, "Lake or river",
       ["people by a lake", "people by a river in the hills"], ["lake", "river", "khola", "tso"]),
    _o("picnic", OUTING, "Picnic",
       ["a group having a picnic on the grass", "cooking outdoors at a picnic spot"], ["picnic", "पिकनिक"]),
    _o("concert", OUTING, "Concert",
       ["a crowd at a concert with a stage and lights"], ["concert", "music festival", "live in concert"], faces=CROWD),
    _o("school_event", OUTING, "School event",
       ["children performing on a school stage", "students in uniform at a school function"],
       ["annual day", "prize distribution", "school", "parents day"], faces=CROWD),
    _o("sports_day", OUTING, "Sports day",
       ["children running a race on a school field", "a football match on a field"],
       ["sports day", "sports meet", "tournament"], faces=CROWD),
)
BY_KEY = {o.key: o for o in OCCASIONS}


# ---------- names and regions ----------

def region_of(state=None, country=None, lat=None):
    """NEPALI for Nepal, Sikkim and the Darjeeling-Kalimpong hills; INDIA for the rest of India; None otherwise
    (unknown place, another country)."""
    if country == "Nepal" or state == "Sikkim":
        return NEPALI
    if state == "West Bengal" and lat is not None and lat >= HILLS_LAT:
        return NEPALI
    if country == "India":
        return INDIA
    return None


def name(key, region=None):
    """The occasion's name in a region (HOME_REGION when unknown)."""
    names = BY_KEY[key].names
    return names.get(region or HOME_REGION) or names[""]


# ---------- clue words ----------

def _has_devanagari(s):
    return any("ऀ" <= ch <= "ॿ" for ch in s)


@lru_cache(maxsize=None)
def _patterns(key):
    """(word, compiled pattern): Latin words as whole words, Devanagari as plain text (word boundaries break on
    Devanagari vowel signs)."""
    out = []
    for w in BY_KEY[key].words:
        if _has_devanagari(w):
            out.append((w, re.compile(re.escape(w))))
        else:
            out.append((w, re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, w.split())) + r"(?![^\W_])",
                                      re.IGNORECASE)))
    return tuple(out)


def text_hits(key, text):
    """The clue words of occasion `key` found in `text` (one photo's OCR text), in list order. A longer clue
    that contains a shorter one ("विजया दशमी" and "दशमी") is reported once."""
    if not text:
        return []
    hits = [w for w, rx in _patterns(key) if rx.search(text)]
    return [w for w in hits if not any(w != o and w.lower() in o.lower() for o in hits)]


# ---------- festival dates ----------

@lru_cache(maxsize=1)
def _festivals():
    return json.loads(FESTIVALS_JSON.read_text(encoding="utf-8"))["years"]


def festival_span(key, year):
    """{"first", "last", "main", "basis"} of festival `key` in a Gregorian year, or None."""
    return _festivals().get(str(year), {}).get(key)


def festival_fit(key, days, slack=SLACK_DAYS):
    """How an event's days fit festival `key`: "main" when one of them is within `slack` days of a main day,
    "window" when one falls within the festival's span (widened by `slack`), else None. days: dates."""
    days = sorted(set(days))
    if not days:
        return None
    best = None
    for year in sorted({d.year + k for d in days for k in (-1, 0, 1)}):   # spans can cross a year end
        s = festival_span(key, year)
        if not s:
            continue
        mains = [date.fromisoformat(m) for m in s["main"]]
        if any(abs((d - m).days) <= slack for d in days for m in mains):
            return "main"
        first = date.fromisoformat(s["first"]) - timedelta(days=slack)
        last = date.fromisoformat(s["last"]) + timedelta(days=slack)
        if any(first <= d <= last for d in days):
            best = "window"
    return best


def festivals_on(day, slack=SLACK_DAYS):
    """[(festival key, "main" | "window")] for one day: what an event on that day could be."""
    return [(o.key, f) for o in OCCASIONS if o.festival and (f := festival_fit(o.festival, [day], slack))]
