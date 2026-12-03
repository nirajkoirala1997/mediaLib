"""Offline reverse geocoder: GeoNames, numpy only, no network.

Data on the SSD in photolib/geo/ (GeoNames, CC BY 4.0, https://www.geonames.org):
  cities1000.zip, admin1CodesASCII.txt, countryInfo.txt  (sources, as downloaded)
  places.npz + places.tsv                                 (built on first use from the sources)

name(lat, lon) -> {"place", "state", "country", "km"}: a recognisable town when one is close,
otherwise the nearest village, otherwise just the state.
"""
import csv
import io
import zipfile

import numpy as np

from .db import APP, ROOT

# GeoNames reference data (public, CC BY 4.0, ~19 MB): bundled next to app/ like vendor/, so grouping and its
# tests work without the SSD; the SSD's photolib/geo is the fallback.
GEO = next((d for d in (APP.parent / "geo", ROOT / "geo") if (d / "countryInfo.txt").is_file()), ROOT / "geo")
R_KM = 6371.0
TOWN_POP, TOWN_KM = 15000, 8.0       # prefer a town this big if it is this close...
TOWN_BONUS_KM = 3.0                  # ...counting it this much closer per 10x population (Kolkata beats Dum Dum)
NEAR_KM = 15.0                       # otherwise the nearest place within this
STATE_KM = 60.0                      # beyond this nothing is named but the state/country

_idx = None


def build():
    """GeoNames text -> places.npz (coords, population) + places.tsv (name, state, country)."""
    countries, admin1 = {}, {}
    for line in (GEO / "countryInfo.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            f = line.split("\t")
            countries[f[0]] = f[4]
    for line in (GEO / "admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        admin1[f[0]] = f[1]
    lat, lon, pop, rows = [], [], [], []
    with zipfile.ZipFile(GEO / "cities1000.zip") as z, z.open("cities1000.txt") as raw:
        for f in csv.reader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
            lat.append(float(f[4])); lon.append(float(f[5])); pop.append(int(f[14] or 0))
            rows.append((f[2] or f[1], admin1.get(f"{f[8]}.{f[10]}", ""), countries.get(f[8], f[8])))
    np.savez(GEO / "places.npz", lat=np.array(lat, np.float32), lon=np.array(lon, np.float32),
             pop=np.array(pop, np.int64))
    with open(GEO / "places.tsv", "w", encoding="utf-8") as out:
        for r in rows:
            out.write("\t".join(x.replace("\t", " ") for x in r) + "\n")


def available():
    """GeoNames is optional (setup's "geo": false, or not downloaded yet): without it there are no place names."""
    return ((GEO / "places.npz").is_file() and (GEO / "places.tsv").is_file()) or all(
        (GEO / f).is_file() for f in ("countryInfo.txt", "admin1CodesASCII.txt", "cities1000.zip"))


NO_PLACE = {"place": None, "state": None, "country": None, "km": None}


def _load():
    global _idx
    if _idx is None:
        if not (GEO / "places.npz").exists():
            build()
        d = np.load(GEO / "places.npz")
        la, lo = np.radians(d["lat"].astype(np.float64)), np.radians(d["lon"].astype(np.float64))
        xyz = np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], 1)
        with open(GEO / "places.tsv", encoding="utf-8") as f:
            names = [line.rstrip("\n").split("\t") for line in f]
        _idx = (xyz, d["pop"], names)
    return _idx


def _km(xyz, lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    p = np.array([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)])
    return R_KM * np.arccos(np.clip(xyz @ p, -1, 1))


def km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km (scalars or numpy arrays)."""
    la1, la2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * R_KM * np.arcsin(np.sqrt(np.minimum(1, a)))


def name(lat, lon):
    """Nearest town (or "near …", or only the state when far from any town). NO_PLACE without the GeoNames data."""
    if _idx is None and not available():
        return dict(NO_PLACE)
    xyz, pop, names = _load()
    d = _km(xyz, lat, lon)
    town = np.where(pop >= TOWN_POP, d - TOWN_BONUS_KM * np.log10(np.maximum(pop, 1) / TOWN_POP), np.inf)
    i = int(np.argmin(town))
    if town[i] > TOWN_KM:
        i = int(np.argmin(d))
    place, state, country = names[i]
    if d[i] > STATE_KM:
        return {"place": None, "state": state, "country": country, "km": float(d[i])}
    if d[i] > NEAR_KM:
        place = f"near {place}"
    return {"place": place, "state": state, "country": country, "km": round(float(d[i]), 1)}


if __name__ == "__main__":
    import sys
    print(name(float(sys.argv[1]), float(sys.argv[2])))
