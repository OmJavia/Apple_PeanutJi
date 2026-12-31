"""Get fresh Google Maps places from Apify. Run by hand, because every search costs money:

    python places.py              asks first, then runs one search (at most $4)
    python places.py --run ID     collects a search that was already paid for
"""
import json
import math
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd

import config as c

API = "https://api.apify.com/v2"
MAX_USD, MAX_PLACES = 4, 1000
MAX_KM = 8  # further than this from every area centre is outside the sales area

# buyer type: (what to search, words in the shop's name, words in Google's category)
SEARCH = {
    "Kirana and wholesale": (["kirana store", "wholesale grocery"], r"kirana|किराना|general stores?\b|provision|wholesale|traders",
                             r"grocer|general store|wholesal|convenience|flour|dry fruit"),
    "Departmental": (["supermarket", "departmental store", "organic food store"],
                     r"department|super ?market|hyper ?market|\bd ?mart\b|mega mart|organic", r"supermarket|department store|hypermarket|organic|health food"),
    "Namkeen and sweets": (["namkeen shop", "sweet shop"], r"namk[ei]+n|sweet|mitha+i|mishtan|नमकीन|मिठाई|मिष्ठान",
                           r"sweet|namkeen|snack|confection|candy|dessert"),
    "Mess/tiffin/caterers": (["tiffin service", "mess", "caterer"], r"\bmess\b|tiffin|टिफ|cater|bhojnalay", r"cater|tiffin|box lunch"),
    "Hostels": (["hostel"], r"hostel|\bpg\b", r"hostel|dormitor|paying guest"),
    "Schools": (["school"], r"school|vidyalaya|विद्यालय", r"school"),
    "Canteens": (["canteen"], r"canteen", r"canteen"),
}
SKIP = {  # reason: words in the name or category
    "army or government mess": r"\b(csd|urc|ncc|army|military|infantry|bayonet|regiment|hq|bsf|crpf|ngo mess|pi mess|yo mess)\b"
                               r"|canteen services|station canteen|government office|liquor",
    "not a food buyer": r"cloth|textile|furniture|fashion|shoppers stop|electronic|plastic|poly fab|stationery|khad beej|seed supplier|fertili[sz]er"
                        r"|(driving|music|dance|art|swim\w*|language|karate|yoga|computer) (school|class)|coaching",
    "no shop name": r"^(canteen|mess|school|hostel|kirana store)? ?\||^[0-9A-Z]{4}\+[0-9A-Z]{2,3}\b",
}
AREA = {"type": "MultiPolygon", "coordinates": [  # longitude first: Indore with Rau, then Mhow with Pithampur
    [[[75.79, 22.63], [75.95, 22.63], [75.95, 22.82], [75.79, 22.82], [75.79, 22.63]]],
    [[[75.65, 22.53], [75.79, 22.53], [75.79, 22.625], [75.65, 22.625], [75.65, 22.53]]]]}


def token():
    file = Path.home() / ".apify_token"
    found = os.environ.get("APIFY_TOKEN") or (file.read_text().strip() if file.exists() else "")
    return found or sys.exit("No Apify token. Save it in the file .apify_token in your home folder first.")


def call(path, body=None):
    request = urllib.request.Request(API + path, data=json.dumps(body).encode() if body else None, headers={
        "Authorization": f"Bearer {token()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as answer:
        return json.load(answer)


def start():
    terms = [t for searches, *_ in SEARCH.values() for t in searches]
    run = call(f"/acts/compass~crawler-google-places/runs?maxTotalChargeUsd={MAX_USD}", {
        "searchStringsArray": terms, "maxCrawledPlacesPerSearch": MAX_PLACES // len(terms), "language": "en",
        "customGeolocation": AREA})
    return run["data"]["id"]


def wait(run_id):
    while True:
        run = call(f"/actor-runs/{run_id}?waitForFinish=60")["data"]
        print(f"  {run['status']}: {run.get('statusMessage') or ''}", flush=True)
        if run["status"] not in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
            return run
        time.sleep(1)


def nearest(lat, lon):
    """(km, area) of the closest area centre. Flat-earth distance is accurate enough inside one city."""
    return min((math.hypot((lat - la) * 110.6, (lon - lo) * 111.3 * math.cos(math.radians(la))), area)
               for area, la, lo, *_ in c.PLACES)


def buyer_type(item):
    """The shop's name decides first, because Google's categories are often wrong here. None when nothing fits."""
    title, labels = item.get("title") or "", " | ".join([item.get("categoryName") or "", *(item.get("categories") or [])])
    for position, words in ((1, title), (2, labels)):
        fits = [k for k, rule in SEARCH.items() if re.search(rule[position], words, re.I)]
        if fits:
            return next((k for k in fits if item.get("searchString") in SEARCH[k][0]), fits[0])
    return None


def whole(phone):
    """Google sometimes holds a number with a digit missing. It cannot be dialled, so leave it out."""
    return phone if re.fullmatch(r"\d{10,12}", re.sub(r"^\+91|\D", "", phone or "")) else None


def clean(items):
    """(places to keep, why the others were left out)"""
    rows, out, seen = [], dict.fromkeys(["closed", "found twice", "outside the 13 areas", *SKIP, "not one of the 7 buyer types"], 0), set()
    for item in items:
        spot, kind = item.get("location") or {}, buyer_type(item)
        about = f"{(item.get('title') or '').strip()} | {item.get('categoryName') or ''}"
        skip = next((why for why, words in SKIP.items() if re.search(words, about, re.I)), None)
        if item.get("permanentlyClosed") or item.get("temporarilyClosed"):
            out["closed"] += 1
        elif item.get("placeId") in seen:
            out["found twice"] += 1
        elif not spot.get("lat") or nearest(spot["lat"], spot["lng"])[0] > MAX_KM:
            out["outside the 13 areas"] += 1
        elif skip or not kind:
            out[skip or "not one of the 7 buyer types"] += 1
        else:
            rows.append({"place_id": item["placeId"], "name": item["title"].strip(), "type": kind,
                         "area": nearest(spot["lat"], spot["lng"])[1], "lat": spot["lat"], "lon": spot["lng"],
                         "category": item.get("categoryName"), "address": item.get("address"), "phone": whole(item.get("phone")),
                         "rating": item.get("totalScore"), "reviews": item.get("reviewsCount"),
                         "map": f"https://www.google.com/maps/place/?q=place_id:{item['placeId']}"})
            seen.add(item["placeId"])
    return pd.DataFrame(rows), out


def main():
    if "--run" in sys.argv:
        run_id = sys.argv[sys.argv.index("--run") + 1]
    else:
        if "--yes" not in sys.argv and input(f"One search costs up to ${MAX_USD}. Type yes to start: ").strip().lower() != "yes":
            sys.exit("Nothing was started.")
        run_id = start()
        print(f"Search {run_id} started. If this stops, collect it with: python places.py --run {run_id}", flush=True)
    run = wait(run_id)
    fields = "searchString,title,categoryName,categories,address,phone,location,placeId,totalScore,reviewsCount," \
             "permanentlyClosed,temporarilyClosed"
    items = call(f"/datasets/{run['defaultDatasetId']}/items?clean=true&fields={fields}")
    print(f"Search {run['status']}, cost ${run.get('usageTotalUsd') or 0:.2f}, {len(items)} places found.")
    places, out = clean(items)
    if places.empty:
        sys.exit("Nothing usable came back, so no file was saved.")
    print("Left out:", ", ".join(f"{n} {why}" for why, n in out.items()))
    limit = MAX_PLACES // sum(len(s) for s, *_ in SEARCH.values())
    full = [t for t, n in pd.Series([i.get("searchString") for i in items]).value_counts().items() if n >= limit]
    if full:
        print(f"These searches reached their limit of {limit}, so there are more places than shown: {', '.join(full)}")
    file = c.DATA / f"places_{datetime.fromisoformat(run['startedAt']).astimezone(c.TZ).date()}.csv"
    file.parent.mkdir(exist_ok=True)
    places.sort_values(["area", "type", "name"]).to_csv(file, index=False, encoding="utf-8-sig")  # Excel needs the BOM for Hindi
    print(f"Saved {len(places)} shops in {file.name}:")
    for kind in c.PLACE_TYPES:
        print(f"  {kind}: {(places['type'] == kind).sum()}")


if __name__ == "__main__":
    main()
