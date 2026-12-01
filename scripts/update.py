#!/usr/bin/env python3
"""Pobiera nadchodzące wydarzenia w Warszawie i przypisuje je do dzielnic.

Źródła (bez płatnego API, tylko biblioteka standardowa Pythona 3):
  - bywa.my – repertuar teatrów, domów kultury, muzeów, klubów i bibliotek
    (dzielnica i adres są już w danych)
  - publiczne strony Songkick (JSON-LD MusicEvent) dla metra Warszawa
  - publiczne listy koncertów KupBilecik (JSON-LD MusicEvent)
  - Baza Imprez Masowych m.st. Warszawy (adresy)

Użycie (z katalogu repozytorium):

    python3 scripts/update.py

Zapisuje:
    data/events.json
    data/events.csv
    data/venues.json      – słownik miejsce/adres/kod pocztowy → dzielnica
    data/geocode.json     – pamięć podręczna Nominatim

Jeśli któreś źródło nie odpowie, zostają jego poprzednie (przyszłe) wydarzenia.
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
JSON_PATH = DATA_DIR / "events.json"
CSV_PATH = DATA_DIR / "events.csv"
VENUES_PATH = DATA_DIR / "venues.json"
GEOCODE_PATH = DATA_DIR / "geocode.json"

TZ = ZoneInfo("Europe/Warsaw")
HORIZON_DAYS = 56  # ok. 8 tygodni
REQUEST_DELAY_SEC = 0.8
REQUEST_RETRIES = 2
NOMINATIM_DELAY_SEC = 1.05
KUPBILECIK_MAX_PAGES = 40
SONGKICK_METRO_ID = 31787
SONGKICK_METRO_SLUG = "poland-warsaw"
KUPBILECIK_CITY_ID = 3

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
NOMINATIM_UA = (
    "wydarzenia-warszawa/1.0 "
    "(https://github.com/Woland-IT/wydarzenia-warszawa; "
    "public GitHub Pages calendar)"
)

MONTH_SLUG = {
    1: "january", 2: "february", 3: "march", 4: "april",
    5: "may", 6: "june", 7: "july", 8: "august",
    9: "september", 10: "october", 11: "november", 12: "december",
}

DISTRICTS: list[dict[str, str]] = [
    {"id": "bemowo", "name": "Bemowo"},
    {"id": "bialoleka", "name": "Białołęka"},
    {"id": "bielany", "name": "Bielany"},
    {"id": "mokotow", "name": "Mokotów"},
    {"id": "ochota", "name": "Ochota"},
    {"id": "praga-poludnie", "name": "Praga-Południe"},
    {"id": "praga-polnoc", "name": "Praga-Północ"},
    {"id": "rembertow", "name": "Rembertów"},
    {"id": "srodmiescie", "name": "Śródmieście"},
    {"id": "targowek", "name": "Targówek"},
    {"id": "ursus", "name": "Ursus"},
    {"id": "ursynow", "name": "Ursynów"},
    {"id": "wawer", "name": "Wawer"},
    {"id": "wesola", "name": "Wesoła"},
    {"id": "wilanow", "name": "Wilanów"},
    {"id": "wlochy", "name": "Włochy"},
    {"id": "wola", "name": "Wola"},
    {"id": "zoliborz", "name": "Żoliborz"},
]
DISTRICT_IDS = {d["id"] for d in DISTRICTS}
DISTRICT_BY_ID = {d["id"]: d for d in DISTRICTS}
NIEUSTALONA = "nieustalona"

CATEGORIES: list[dict[str, str]] = [
    {"id": "koncert", "name": "Muzyka"},
    {"id": "teatr", "name": "Teatr"},
    {"id": "wystawa", "name": "Wystawy"},
    {"id": "festiwal", "name": "Festiwale"},
    {"id": "targi", "name": "Targi i jarmarki"},
    {"id": "sport", "name": "Sport i plener"},
    {"id": "spotkania", "name": "Spotkania i warsztaty"},
    {"id": "kino", "name": "Kino"},
    {"id": "inne", "name": "Inne"},
]

# Normalizacja nazw dzielnic i popularnych osiedli / części Warszawy.
DISTRICT_ALIASES: dict[str, str] = {
    "bemowo": "bemowo",
    "białołęka": "bialoleka",
    "bialoleka": "bialoleka",
    "bielany": "bielany",
    "mokotów": "mokotow",
    "mokotow": "mokotow",
    "ochota": "ochota",
    "praga-południe": "praga-poludnie",
    "praga południe": "praga-poludnie",
    "praga-poludnie": "praga-poludnie",
    "praga-płd.": "praga-poludnie",
    "praga-płd": "praga-poludnie",
    "praga płd.": "praga-poludnie",
    "praga płd": "praga-poludnie",
    "praga-północ": "praga-polnoc",
    "praga północ": "praga-polnoc",
    "praga-polnoc": "praga-polnoc",
    "praga-płn.": "praga-polnoc",
    "praga-płn": "praga-polnoc",
    "praga płn.": "praga-polnoc",
    "praga płn": "praga-polnoc",
    "rembertów": "rembertow",
    "rembertow": "rembertow",
    "śródmieście": "srodmiescie",
    "srodmiescie": "srodmiescie",
    "stare miasto": "srodmiescie",
    "nowe miasto": "srodmiescie",
    "powiśle": "srodmiescie",
    "powisle": "srodmiescie",
    "muranów": "srodmiescie",
    "muranow": "srodmiescie",
    "targówek": "targowek",
    "targowek": "targowek",
    "ursus": "ursus",
    "ursynów": "ursynow",
    "ursynow": "ursynow",
    "wawer": "wawer",
    "wesoła": "wesola",
    "wesola": "wesola",
    "wilanów": "wilanow",
    "wilanow": "wilanow",
    "włochy": "wlochy",
    "wlochy": "wlochy",
    "wola": "wola",
    "żoliborz": "zoliborz",
    "zoliborz": "zoliborz",
    # osiedla / części miasta (Nominatim i adresy)
    "saska kępa": "praga-poludnie",
    "saska kepa": "praga-poludnie",
    "gocław": "praga-poludnie",
    "goclaw": "praga-poludnie",
    "gocławek": "praga-poludnie",
    "kamionek": "praga-poludnie",
    "grochów": "praga-poludnie",
    "grochow": "praga-poludnie",
    "praga": "praga-polnoc",
    "praga północne centrum": "praga-polnoc",
    "nowa praga": "praga-polnoc",
    "stara praga": "praga-polnoc",
    "szmulowizna": "praga-polnoc",
    "pelcowizna": "praga-polnoc",
    "tarchomin": "bialoleka",
    "nowodwory": "bialoleka",
    "brzeziny": "bialoleka",
    "chocianów": "bialoleka",
    "młociny": "bielany",
    "mlociny": "bielany",
    "marymont": "bielany",
    "piaski": "bielany",
    "chomiczówka": "bielany",
    "wawrzyszew": "bielany",
    "służewiec": "mokotow",
    "sluzewiec": "mokotow",
    "służew": "mokotow",
    "sluzew": "mokotow",
    "sadyba": "mokotow",
    "steyny": "mokotow",
    "ksawerów": "mokotow",
    "czerniaków": "mokotow",
    "czerniakow": "mokotow",
    "siekierki": "mokotow",
    "filtry": "ochota",
    "rakowiec": "ochota",
    "szczęśliwice": "ochota",
    "stara ochota": "ochota",
    "mirów": "wola",
    "mirow": "wola",
    "koło": "wola",
    "kolo": "wola",
    "ulrychów": "wola",
    "młynów": "wola",
    "czołgi": "wola",
    "kabaty": "ursynow",
    "natolin": "ursynow",
    "imielin": "ursynow",
    "pyry": "ursynow",
    "grabów": "ursynow",
    "międzylesie": "wawer",
    "miedzylesie": "wawer",
    "anín": "wawer",
    "anin": "wawer",
    "falenica": "wawer",
    "rąbień": "wawer",
    "miedzeszyn": "wawer",
    "radowa": "wawer",
    "marysin wawerski": "wawer",
    "kawęczyn": "rembertow",
    "kaweczyn": "rembertow",
    "okęcie": "wlochy",
    "okecie": "wlochy",
    "raków": "wlochy",
    "salomea": "wlochy",
    "ops": "wlochy",
    "czesławice": "wesola",
    "stara miłosna": "wesola",
    "wesoła-centrum": "wesola",
    "powsin": "wilanow",
    "kępa zawadowska": "wilanow",
    "morysin": "wilanow",
    "górny mokotów": "mokotow",
    "dolny mokotów": "mokotow",
    "śródmieście północne": "srodmiescie",
    "śródmieście południowe": "srodmiescie",
}

# Ręczne przypisania częstych sal i stadionów (gdy źródło nie podaje dzielnicy).
KNOWN_VENUES: dict[str, str] = {
    "torwar": "srodmiescie",
    "hala torwar": "srodmiescie",
    "hala cos torwar": "srodmiescie",
    "cos torwar": "srodmiescie",
    "torwar i": "srodmiescie",
    "stadion narodowy": "praga-poludnie",
    "pge narodowy": "praga-poludnie",
    "pge narodowy warszawa": "praga-poludnie",
    "expo xxi": "wola",
    "warszawskie centrum expo xxi": "wola",
    "global expo": "bialoleka",
    "arena ursynów": "ursynow",
    "hala arena ursynów": "ursynow",
    "hala ursynów": "ursynow",
    "stadion scs aktywna warszawa": "zoliborz",
    "stadion polonii": "zoliborz",
    "polonia warszawa": "zoliborz",
    "klub stodoła": "mokotow",
    "stodoła": "mokotow",
    "palladium": "srodmiescie",
    "teatr palladium": "srodmiescie",
    "progreso hall": "wola",
    "hydrozagadka": "praga-polnoc",
    "powiększenie": "srodmiescie",
    "teatr wielki": "srodmiescie",
    "teatr wielki - opera narodowa": "srodmiescie",
    "teatr wielki opera narodowa": "srodmiescie",
    "teatr muzyczny roma": "wola",
    "teatr roma": "wola",
    "kongresowa": "srodmiescie",
    "sala kongresowa": "srodmiescie",
    "pkin": "srodmiescie",
    "pałac kultury i nauki": "srodmiescie",
    "studio koncertowe polskiego radia": "mokotow",
    "agot": "srodmiescie",
    "niebo": "srodmiescie",
    "chmury": "praga-polnoc",
    "skład butelek": "praga-polnoc",
    "jasna 1": "srodmiescie",
    "klub spaeti": "praga-polnoc",
    "prawia": "mokotow",
    "żółty balonik": "srodmiescie",
    "sala koncertowa fryderyk": "srodmiescie",
    "fryderyk": "srodmiescie",
    "stara galeria zpaf": "srodmiescie",
    "chopin point": "srodmiescie",
    "pałac staszica": "srodmiescie",
    "palac staszica": "srodmiescie",
    "dom technika not": "srodmiescie",
    "not": "srodmiescie",
    "teatr polski": "srodmiescie",
    "teatr polski im. arnolda szyfmana": "srodmiescie",
    "filharmonia narodowa": "srodmiescie",
    "warsaw national philharmonic": "srodmiescie",
    "klub hybrydy": "srodmiescie",
    "hybrydy": "srodmiescie",
    "2koła": "wola",
    "2kola": "wola",
    "loft44": "zoliborz",
    "pracovnia": "zoliborz",
    "pracovnia art-club": "zoliborz",
    "muzeum wojska polskiego": "zoliborz",
    "pawilon południowy muzeum wojska polskiego": "zoliborz",
    "centrum e10": "targowek",
    "tawerna korsarz": "wola",
    "teatr scena współczesna": "wlochy",
    "sala prowincjalska": "srodmiescie",
    "klasztor oo. dominikanów": "srodmiescie",
}

# Kody, które pewnie wskazują dzielnicę (uzupełniane też z bywa.my).
KNOWN_POSTCODES: dict[str, str] = {
    "00-043": "srodmiescie",
    "00-227": "srodmiescie",
    "00-252": "srodmiescie",
    "00-327": "srodmiescie",
    "00-330": "srodmiescie",
    "00-901": "srodmiescie",
    "00-950": "srodmiescie",
    "01-165": "wola",
    "01-221": "wola",
    "01-519": "zoliborz",
    "01-797": "zoliborz",
    "03-219": "targowek",
    "02-222": "wlochy",
}

CSV_FIELDS = [
    "date", "date_to", "time", "title", "category", "venue", "address",
    "district", "url", "source", "free", "kids", "festival",
]

_last_request_at = 0.0
_last_nominatim_at = 0.0


def log(*args: Any) -> None:
    print(*args, file=sys.stderr, flush=True)


def fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("ł", "l")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


KNOWN_VENUES_FOLD = {fold(key): district for key, district in KNOWN_VENUES.items()}


def today() -> date:
    return datetime.now(TZ).date()


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1


def months_to_fetch(start: date, end: date) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = add_months(y, m, 1)
    return out


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"Ostrzeżenie: nie udało się odczytać {path} ({exc})")
        return default


def fetch_url(url: str, timeout: int = 40, headers: dict[str, str] | None = None) -> str:
    global _last_request_at
    last_error: Exception | None = None
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
    }
    if headers:
        req_headers.update(headers)
    for attempt in range(1, REQUEST_RETRIES + 1):
        wait = REQUEST_DELAY_SEC - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                _last_request_at = time.monotonic()
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError, urllib.error.HTTPError) as exc:
            _last_request_at = time.monotonic()
            last_error = exc
            log(f"Ostrzeżenie: {url} próba {attempt}/{REQUEST_RETRIES} nieudana ({exc})")
            if attempt < REQUEST_RETRIES:
                time.sleep(1.5 * attempt)
    assert last_error is not None
    raise last_error


def normalize_district(value: str | None) -> str | None:
    if not value:
        return None
    key = re.sub(r"\s+", " ", value).strip().lower()
    key = key.replace("dzielnica ", "")
    if key in DISTRICT_ALIASES:
        return DISTRICT_ALIASES[key]
    folded = fold(key)
    for alias, district_id in DISTRICT_ALIASES.items():
        if fold(alias) == folded:
            return district_id
    return None


def empty_store() -> dict[str, Any]:
    return {"venues": {}, "addresses": {}, "postcodes": {}}


def load_store() -> dict[str, Any]:
    store = load_json(VENUES_PATH, empty_store())
    if not isinstance(store, dict):
        return empty_store()
    store.setdefault("venues", {})
    store.setdefault("addresses", {})
    store.setdefault("postcodes", {})
    return store


def remember(store: dict[str, Any], kind: str, key: str, district: str, **extra: Any) -> None:
    if not key or district not in DISTRICT_IDS:
        return
    entry = {"district": district}
    entry.update({k: v for k, v in extra.items() if v})
    store[kind][key] = entry


def remember_venue(store: dict[str, Any], name: str, district: str, address: str = "") -> None:
    key = fold(name)
    if len(key) < 3:
        return
    remember(store, "venues", key, district, name=name, address=address)
    # krótsza nazwa bez prefiksu typu "klub", "hala"
    short = re.sub(
        r"^(klub|hala|teatr|centrum|dom kultury|ck|osir|ośrodek)\s+",
        "",
        key,
    )
    if short != key and len(short) >= 3:
        store["venues"].setdefault(short, {"district": district, "name": name})


def remember_address(store: dict[str, Any], address: str, district: str, postcode: str = "") -> None:
    key = fold(re.sub(r"\b\d{2}\s*[-–]\s*\d{3}\b", "", address or ""))
    key = re.sub(r"\b(warszawa|poland|polska)\b", "", key).strip()
    if len(key) < 5:
        return
    remember(store, "addresses", key, district, address=address, postcode=postcode)
    if postcode:
        remember(store, "postcodes", postcode, district)


def extract_postcode(text: str) -> str:
    m = re.search(r"\b(\d{2})\s*[-–]\s*(\d{3})\b", text or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def district_from_store(store: dict[str, Any], venue: str, address: str) -> str | None:
    venue_key = fold(venue)
    if venue_key in store["venues"]:
        d = store["venues"][venue_key].get("district")
        if d in DISTRICT_IDS:
            return d
    if venue_key in KNOWN_VENUES_FOLD:
        return KNOWN_VENUES_FOLD[venue_key]
    for key, district_id in KNOWN_VENUES_FOLD.items():
        if len(key) >= 5 and (key in venue_key or (len(venue_key) >= 8 and venue_key in key)):
            return district_id
    for key, entry in store["venues"].items():
        if len(key) >= 10 and key in venue_key:
            d = entry.get("district")
            if d in DISTRICT_IDS:
                return d
    addr_key = fold(re.sub(r"\b\d{2}\s*[-–]\s*\d{3}\b", "", address or ""))
    addr_key = re.sub(r"\b(warszawa|poland|polska)\b", "", addr_key).strip()
    if addr_key in store["addresses"]:
        d = store["addresses"][addr_key].get("district")
        if d in DISTRICT_IDS:
            return d
    postcode = extract_postcode(address)
    if postcode and postcode in store["postcodes"]:
        d = store["postcodes"][postcode].get("district")
        if d in DISTRICT_IDS:
            return d
    if postcode and postcode in KNOWN_POSTCODES:
        return KNOWN_POSTCODES[postcode]
    # typowe kody śródmiejskie 00-0xx … 00-3xx
    if postcode.startswith("00-") and postcode[3:4] in "0123":
        return "srodmiescie"
    # dzielnica wpisana w adresie / nazwie miejsca
    blob = f"{venue} {address}"
    for alias, district_id in DISTRICT_ALIASES.items():
        if re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", blob, flags=re.I):
            # pomijamy zbyt ogólne aliasy przy skanowaniu tekstu
            if alias in {"praga", "piaski"}:
                continue
            return district_id
    return None


def nominatim_district(query: str, cache: dict[str, Any]) -> str | None:
    """Geokodowanie tylko jako ostateczność; wynik trafia do data/geocode.json."""
    global _last_nominatim_at
    key = fold(query)
    if not key or len(key) < 8:
        return None
    cached = cache.get(key)
    if isinstance(cached, dict) and cached.get("district") in DISTRICT_IDS:
        return cached["district"]
    # puste albo nieudane wyniki próbujemy ponownie (lepsze zapytanie)
    if isinstance(cached, dict) and cached.get("display"):
        return None
    wait = NOMINATIM_DELAY_SEC - (time.monotonic() - _last_nominatim_at)
    if wait > 0:
        time.sleep(wait)
    # same street + postcode works better than venue name + address
    params = {
        "q": query,
        "format": "jsonv2",
        "addressdetails": "1",
        "countrycodes": "pl",
        "limit": "1",
    }
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": NOMINATIM_UA, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            _last_nominatim_at = time.monotonic()
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        _last_nominatim_at = time.monotonic()
        log(f"Nominatim: błąd dla {query!r} ({exc})")
        cache[key] = {"district": None, "error": str(exc), "fetched_at": today().isoformat()}
        return None
    district = None
    display = ""
    if payload:
        item = payload[0]
        display = item.get("display_name") or ""
        addr = item.get("address") or {}
        for field in (
            "city_district", "suburb", "borough", "quarter",
            "neighbourhood", "city", "town",
        ):
            district = normalize_district(addr.get(field) or "")
            if district:
                break
        if not district:
            district = normalize_district(display)
    cache[key] = {
        "district": district,
        "display": display,
        "fetched_at": today().isoformat(),
        "query": query,
    }
    return district


def assign_district(
    store: dict[str, Any],
    cache: dict[str, Any],
    venue: str,
    address: str,
    hinted: str | None = None,
    allow_geocode: bool = True,
) -> str:
    d = normalize_district(hinted) if hinted else None
    if not d:
        d = district_from_store(store, venue, address)
    if not d and allow_geocode:
        street = re.sub(r"\s+", " ", address or "").strip().strip(",")
        if street:
            query = street if re.search(r"warszaw", street, re.I) else street + ", Warszawa, Polska"
        else:
            query = ", ".join(p for p in (venue, "Warszawa, Polska") if p)
        if street or (venue and fold(venue) not in {"warszawa", "warsaw"}):
            d = nominatim_district(query, cache)
    if d:
        if venue:
            remember_venue(store, venue, d, address)
        if address:
            remember_address(store, address, d, extract_postcode(address))
        return d
    return NIEUSTALONA


def make_event(
    *,
    event_date: str,
    title: str,
    category: str,
    venue: str,
    source: str,
    time_: str = "",
    date_to: str = "",
    address: str = "",
    district: str = NIEUSTALONA,
    url: str = "",
    free: bool = False,
    kids: bool = False,
    festival: str = "",
) -> dict[str, Any]:
    return {
        "date": event_date,
        "date_to": date_to or "",
        "time": time_ or "",
        "title": title,
        "category": category,
        "venue": venue or "",
        "address": address or "",
        "district": district if district in DISTRICT_IDS else NIEUSTALONA,
        "url": url or "",
        "source": source,
        "free": bool(free),
        "kids": bool(kids),
        "festival": festival or "",
    }


# ---------------------------------------------------------------------------
# Kategorie
# ---------------------------------------------------------------------------
TARGI_RE = re.compile(
    r"\b(targi|jarmark|kiermasz|giełda|targowisk|christmas market|pchli targ)\b",
    re.I,
)
SPORT_RE = re.compile(
    r"\b(mecz|turniej|bieg|maraton|półmaraton|sportow|lig[ai]|puchar|"
    r"koszykówk|piłk[ai]|siatkówk|żeglug|wioślar|kolarsk|tenis|"
    r"joga|pilates|nordic walking|grzybobranie| festyn )\b",
    re.I,
)
FEST_RE = re.compile(r"\b(festiwal|fest\.|festival)\b", re.I)


def classify_bywa(item: dict[str, Any], is_exhibition: bool = False) -> str:
    title = item.get("tytul") or ""
    warstwa = (item.get("warstwa") or "").lower()
    rodzaj = (item.get("rodzaj") or "").lower()
    pod = (item.get("pod") or "").lower()
    festiwal = item.get("festiwal") or ""
    blob = f"{title} {festiwal} {pod}"
    if TARGI_RE.search(blob):
        return "targi"
    if is_exhibition or warstwa == "sztuka" or rodzaj in {"wernisaz", "wernisaż"} or pod == "wernisaz":
        return "wystawa"
    if pod == "festiwal" or (festiwal and FEST_RE.search(festiwal + " festiwal")):
        # zachowaj rodzaj bazowy, jeśli to cykl seansów/spektakli festiwalowych
        if warstwa == "kino" or rodzaj == "film":
            return "kino"
        if warstwa == "teatr" or rodzaj == "spektakl":
            return "teatr"
        if warstwa == "muzyka" or rodzaj == "koncert":
            return "koncert"
        return "festiwal"
    if FEST_RE.search(title) and warstwa in {"", "spotkania"}:
        return "festiwal"
    if SPORT_RE.search(blob) and warstwa in {"spotkania", ""}:
        return "sport"
    if warstwa == "muzyka" or rodzaj in {"koncert", "impreza"} or pod in {"koncert", "impreza"}:
        return "koncert"
    if warstwa == "teatr" or rodzaj == "spektakl" or pod in {"spektakl", "opera", "standup"}:
        return "teatr"
    if warstwa == "kino" or rodzaj == "film" or pod in {"pokaz", "seans"}:
        return "kino"
    if warstwa == "spotkania" or rodzaj in {"warsztaty", "spotkanie", "oprowadzanie", "spacer", "wydarzenie"}:
        return "spotkania"
    return "inne"


def classify_mass(character: str, title: str) -> str:
    blob = f"{character} {title}".lower()
    if "sport" in blob:
        return "sport"
    if TARGI_RE.search(blob):
        return "targi"
    if FEST_RE.search(blob):
        return "festiwal"
    if re.search(r"koncert|tour|disco|impreza|dj\b|muzyk", blob, re.I):
        return "koncert"
    return "inne"


# ---------------------------------------------------------------------------
# Źródło: bywa.my
# ---------------------------------------------------------------------------
def parse_bywa_dane(page_html: str) -> dict[str, Any]:
    marker = "const DANE = "
    start = page_html.find(marker)
    if start < 0:
        raise RuntimeError("bywa.my: nie znaleziono obiektu DANE")
    data, _end = json.JSONDecoder().raw_decode(page_html, start + len(marker))
    if not isinstance(data, dict) or "terminy" not in data:
        raise RuntimeError("bywa.my: nieoczekiwany kształt danych")
    return data


def source_bywamy(start: date, end: date, store: dict[str, Any], cache: dict[str, Any]) -> list[dict[str, Any]]:
    page = fetch_url("https://bywa.my/")
    data = parse_bywa_dane(page)
    generated = data.get("wygenerowano") or ""
    terminy = data.get("terminy") or []
    wystawy = data.get("wystawy") or []
    miejsca = data.get("miejsca") or []
    kody = data.get("kody") or {}
    log(f"bywa.my: wygenerowano {generated}, {len(terminy)} terminów, {len(wystawy)} wystaw, {len(miejsca)} miejsc")

    for place in miejsca:
        name = (place.get("nazwa") or "").strip()
        district = normalize_district(place.get("dzielnica") or "")
        if name and district:
            remember_venue(store, name, district)
    for short, full in kody.items():
        postcode = extract_postcode(full or "")
        # dzielnicę dopiszemy, gdy pojawi się w terminie
        if postcode:
            store["postcodes"].setdefault(postcode, {})

    events: list[dict[str, Any]] = []
    skipped_seans = 0
    for item in terminy:
        raw_date = item.get("data") or ""
        try:
            when = date.fromisoformat(raw_date)
        except ValueError:
            continue
        if when < start or when > end:
            continue
        rodzaj = (item.get("rodzaj") or "").lower()
        pod = (item.get("pod") or "").lower()
        warstwa = (item.get("warstwa") or "").lower()
        # typowe seanse kinowe rozdymają listę; zostawiamy pokazy specjalne i festiwale
        if (rodzaj == "film" or pod == "seans" or warstwa == "kino") and pod in {"", "seans"}:
            if not item.get("festiwal") and pod != "pokaz":
                skipped_seans += 1
                continue
        title = (item.get("tytul") or "").strip()
        venue = (item.get("miejsce") or "").strip()
        if not title:
            continue
        room = (item.get("sala") or "").strip()
        if room and room.lower() not in venue.lower():
            # sala zostaje w adresie / opisie miejsca, nie w tytule
            pass
        address = (item.get("adres") or "").strip()
        full_address = kody.get(address) or address
        if item.get("festiwal") and FEST_RE.search(item["festiwal"]) is None:
            # nazwa cyklu, niekoniecznie festiwal
            pass
        district = assign_district(
            store, cache, venue, full_address,
            hinted=item.get("dzielnica") or "",
            allow_geocode=False,
        )
        events.append(make_event(
            event_date=when.isoformat(),
            time_=(item.get("godz") or "").strip(),
            title=title,
            category=classify_bywa(item),
            venue=venue,
            address=full_address,
            district=district,
            url=(item.get("url") or "").strip(),
            source="bywa.my",
            free=bool(item.get("wolny")),
            kids=bool(item.get("dzieci")),
            festival=(item.get("festiwal") or "").strip(),
        ))

    for item in wystawy:
        title = (item.get("tytul") or "").strip()
        venue = (item.get("miejsce") or "").strip()
        if not title:
            continue
        try:
            od = date.fromisoformat(item["od"]) if item.get("od") else start
        except ValueError:
            od = start
        try:
            do = date.fromisoformat(item["do"]) if item.get("do") else end
        except ValueError:
            do = end
        if do < start or od > end:
            continue
        shown_from = max(od, start)
        address = (item.get("sala") or "").strip()
        # wystawy często nie mają ulicy w polu adresu; spróbuj z kodów miejsc
        district = assign_district(
            store, cache, venue, address,
            hinted=item.get("dzielnica") or "",
            allow_geocode=False,
        )
        events.append(make_event(
            event_date=shown_from.isoformat(),
            date_to=do.isoformat(),
            title=title,
            category="wystawa",
            venue=venue,
            address=address,
            district=district,
            url=(item.get("url") or "").strip(),
            source="bywa.my",
            free=bool(item.get("wolny")),
            kids=bool(item.get("dzieci")),
            festival=(item.get("festiwal") or "").strip(),
        ))

    log(f"bywa.my: {len(events)} wydarzeń w oknie (pominięto {skipped_seans} seansów kinowych)")
    if not events:
        raise RuntimeError("bywa.my: brak wydarzeń w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: Baza Imprez Masowych
# ---------------------------------------------------------------------------
MASS_URL = "https://xyz.um.warszawa.pl/B/Bezpieczna/Widget/widget.php"


def parse_mass_html(page_html: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, flags=re.I | re.S):
        cells = [
            re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cell))).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)
        ]
        if len(cells) < 5:
            continue
        when, location, _n, character, info = cells[:5]
        rows.append({
            "when": when,
            "location": location,
            "character": character,
            "title": info.strip().strip('"'),
        })
    return rows


def source_mass_events(start: date, end: date, store: dict[str, Any], cache: dict[str, Any]) -> list[dict[str, Any]]:
    collected: list[dict[str, str]] = []
    # Parametr month/year bywa blokowany stroną „Proszę czekać…”.
    # Adres bez parametrów zwykle oddaje bieżący miesiąc.
    page = ""
    for attempt in range(1, 4):
        page = fetch_url(MASS_URL)
        if not ("Proszę czekać" in page and "setTimeout" in page):
            break
        log(f"Imprezy masowe: bramka JS, ponawiam ({attempt}/3)")
        time.sleep(4 * attempt)
    if "Proszę czekać" in page and "setTimeout" in page:
        raise RuntimeError("Baza Imprez Masowych: bramka JS, brak listy")
    rows = parse_mass_html(page)
    log(f"Imprezy masowe (bieżący miesiąc): {len(rows)} pozycji")
    if not rows:
        raise RuntimeError("Baza Imprez Masowych: pusta lista")
    collected.extend(rows)

    events: list[dict[str, Any]] = []
    for row in collected:
        m = re.match(
            r"(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?",
            row["when"],
        )
        if not m:
            continue
        when = date.fromisoformat(m.group(1))
        if when < start or when > end:
            continue
        title = (row["title"] or "").strip() or "Impreza masowa"
        location = row["location"]
        # spróbuj oddzielić salę od ulicy
        venue, address = location, location
        for sep in [", ", " przy ", " ul. ", " ul "]:
            if sep in location:
                left, right = location.split(sep, 1)
                if re.search(r"\d", right) or right.lower().startswith("ul"):
                    venue, address = left.strip(), (sep.strip() + " " + right).strip(" ,")
                    if address.lower().startswith("przy "):
                        address = right.strip()
                break
        district = assign_district(store, cache, venue, address, allow_geocode=True)
        events.append(make_event(
            event_date=when.isoformat(),
            time_=m.group(2) or "",
            title=title,
            category=classify_mass(row["character"], title),
            venue=venue,
            address=address,
            district=district,
            url=MASS_URL,
            source="Imprezy masowe",
        ))
    log(f"Imprezy masowe: {len(events)} wydarzeń w oknie")
    return events


# ---------------------------------------------------------------------------
# Źródła koncertowe: Songkick + KupBilecik
# ---------------------------------------------------------------------------
def parse_json_ld_blocks(page_html: str) -> list[Any]:
    blocks = re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page_html,
        flags=re.I | re.S,
    )
    out: list[Any] = []
    for block in blocks:
        try:
            out.append(json.loads(block))
        except json.JSONDecodeError:
            continue
    return out


def _as_types(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if value is None:
        return []
    return [str(value)]


def extract_music_events(page_html: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, list):
            for item in obj:
                walk(item)
            return
        if not isinstance(obj, dict):
            return
        types = _as_types(obj.get("@type"))
        if "MusicEvent" in types:
            key = str(obj.get("@id") or obj.get("url") or id(obj))
            if key not in seen:
                seen.add(key)
                events.append(obj)
        for value in obj.values():
            if isinstance(value, (dict, list)):
                walk(value)

    for data in parse_json_ld_blocks(page_html):
        walk(data)
    return events


def pagination_last_page(page_html: str) -> int:
    pages = [int(num) for num in re.findall(r"[?&]page=(\d+)", page_html)]
    return max(pages) if pages else 1


def parse_start(start: str | None) -> tuple[date | None, str]:
    if not start:
        return None, ""
    start = start.strip()
    try:
        if "T" in start:
            dt = datetime.fromisoformat(start)
            return dt.date(), dt.strftime("%H:%M")
        return date.fromisoformat(start[:10]), ""
    except ValueError:
        try:
            return date.fromisoformat(start[:10]), ""
        except ValueError:
            return None, ""


def jsonld_location(raw: dict[str, Any]) -> tuple[str, str, str]:
    """Zwraca (nazwa miejsca, adres, miejscowość)."""
    location = raw.get("location") if isinstance(raw.get("location"), dict) else {}
    name = (location.get("name") or "").strip()
    address = location.get("address") or {}
    street = city = postcode = ""
    if isinstance(address, dict):
        street = (address.get("streetAddress") or "").strip()
        city = (address.get("addressLocality") or "").strip()
        postcode = (address.get("postalCode") or "").strip()
    elif isinstance(address, str):
        street = address.strip()
    parts = [p for p in (street, postcode, city) if p]
    full = ", ".join(parts)
    if name.lower() in {"warsaw", "warszawa", (city or "").lower()}:
        name = ""
    return name, full, city


def jsonld_title(raw: dict[str, Any]) -> str:
    raw_name = (raw.get("name") or "").strip()
    title = raw_name.rsplit(" @ ", 1)[0].strip() if " @ " in raw_name else raw_name
    performers: list[str] = []
    seen: set[str] = set()
    perf = raw.get("performer") or []
    if isinstance(perf, dict):
        perf = [perf]
    if isinstance(perf, list):
        for item in perf:
            if not isinstance(item, dict):
                continue
            name = (item.get("name") or "").strip()
            key = name.lower()
            if not name or key in {"winiary bookings", "galicja productions"} or key in seen:
                continue
            seen.add(key)
            performers.append(name)
    if title and re.search(r"festival|\bfest\b|\d{4}", title, flags=re.I):
        return title
    if performers:
        return ", ".join(performers)
    return title or "Koncert"


def is_comedy(title: str, venue: str) -> bool:
    blob = f"{title} {venue}".lower()
    if re.search(r"\bstand[\s-]?up\b|\bkabaret\b", blob):
        return True
    if "comedy" in blob and "red mic" in blob:
        return True
    return False


def concert_from_jsonld(raw: dict[str, Any], source: str, start: date, end: date) -> dict[str, Any] | None:
    venue, address, city = jsonld_location(raw)
    if city and fold(city) not in {"warszawa", "warsaw"}:
        return None
    event_date, event_time = parse_start(raw.get("startDate"))
    if event_date is None or event_date < start or event_date > end:
        return None
    url = (raw.get("url") or "").strip()
    if url.startswith("http://"):
        url = "https://" + url[7:]
    url = url.split("?", 1)[0]
    title = jsonld_title(raw)
    if is_comedy(title, venue):
        return None
    if not title:
        return None
    category = "festiwal" if FEST_RE.search(title) else "koncert"
    return make_event(
        event_date=event_date.isoformat(),
        time_=event_time,
        title=title,
        category=category,
        venue=venue,
        address=address,
        district=NIEUSTALONA,  # uzupełniane później
        url=url,
        source=source,
    )


def source_songkick(start: date, end: date) -> list[dict[str, Any]]:
    base = f"https://www.songkick.com/metro-areas/{SONGKICK_METRO_ID}-{SONGKICK_METRO_SLUG}"
    collected: list[dict[str, Any]] = []
    failures = 0
    months = months_to_fetch(start, end)
    for year, month in months:
        url = f"{base}/{MONTH_SLUG[month]}-{year}"
        try:
            page = fetch_url(url)
            raw_events = extract_music_events(page)
            log(f"Songkick {MONTH_SLUG[month]}-{year}: {len(raw_events)} wydarzeń w JSON-LD")
            for raw in raw_events:
                ev = concert_from_jsonld(raw, "Songkick", start, end)
                if ev:
                    collected.append(ev)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            log(f"Songkick {MONTH_SLUG[month]}-{year}: błąd ({exc})")
    if failures == len(months) and not collected:
        raise RuntimeError("Songkick: nie udało się pobrać żadnego miesiąca")
    # unikalność po URL
    by_url = {ev["url"] or json.dumps(ev, ensure_ascii=False): ev for ev in collected}
    log(f"Songkick: {len(by_url)} koncertów w oknie")
    return list(by_url.values())


def kupbilecik_url(page: int, start: date, end: date) -> str:
    query = {
        "qc": str(KUPBILECIK_CITY_ID),
        "qcd": "1",
        "qds": start.isoformat(),
        "qde": end.isoformat(),
    }
    if page > 1:
        query["page"] = str(page)
    return "https://www.kupbilecik.pl/pl/concerts?" + urllib.parse.urlencode(query)


def source_kupbilecik(start: date, end: date) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    first_url = kupbilecik_url(1, start, end)
    first_page = fetch_url(first_url)
    last_page = min(pagination_last_page(first_page), KUPBILECIK_MAX_PAGES)
    raw_first = extract_music_events(first_page)
    log(f"KupBilecik: {len(raw_first)} wydarzeń na stronie 1/{last_page}")
    collected.extend(raw_first)
    failures = 0
    for page_no in range(2, last_page + 1):
        url = kupbilecik_url(page_no, start, end)
        try:
            page = fetch_url(url)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            log(f"KupBilecik strona {page_no}: błąd ({exc})")
            continue
        raw_events = extract_music_events(page)
        if not raw_events:
            log(f"KupBilecik strona {page_no}: brak wydarzeń, przerywam")
            break
        collected.extend(raw_events)
    if failures and not collected:
        raise RuntimeError("KupBilecik: nie udało się pobrać listy koncertów")
    events: list[dict[str, Any]] = []
    by_url: dict[str, dict[str, Any]] = {}
    for raw in collected:
        ev = concert_from_jsonld(raw, "KupBilecik", start, end)
        if ev and ev["url"]:
            by_url[ev["url"]] = ev
        elif ev:
            events.append(ev)
    events.extend(by_url.values())
    log(f"KupBilecik: {len(events)} koncertów w oknie")
    return events


# ---------------------------------------------------------------------------
# Scalanie, deduplikacja, zapis
# ---------------------------------------------------------------------------
def similar(left: str, right: str) -> bool:
    a, b = fold(left), fold(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if a in b or b in a:
        return min(len(a), len(b)) >= 8
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return False
    inter = len(sa & sb)
    return inter >= 2 and inter / len(sa | sb) >= 0.7


def is_duplicate(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["date"] != b["date"]:
        return False
    if not similar(a["title"], b["title"]):
        return False
    # to samo lub bardzo podobne miejsce; puste miejsce nie blokuje
    if a["venue"] and b["venue"] and not similar(a["venue"], b["venue"]):
        # czasem jedno źródło ma salę, drugie tylko dzielnicową instytucję – porównaj adres
        if a["address"] and b["address"] and similar(a["address"], b["address"]):
            return True
        return False
    return True


SOURCE_RANK = {"bywa.my": 3, "Imprezy masowe": 2, "KupBilecik": 1, "Songkick": 1}


def better(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Wybiera kompletniejszy rekord i uzupełnia braki z drugiego."""
    ra, rb = SOURCE_RANK.get(a["source"], 0), SOURCE_RANK.get(b["source"], 0)
    primary, secondary = (a, b) if ra >= rb else (b, a)
    out = dict(primary)
    for key in ("url", "address", "time", "venue", "festival"):
        if not out.get(key) and secondary.get(key):
            out[key] = secondary[key]
    if out["district"] == NIEUSTALONA and secondary["district"] != NIEUSTALONA:
        out["district"] = secondary["district"]
    out["free"] = bool(primary.get("free") or secondary.get("free"))
    out["kids"] = bool(primary.get("kids") or secondary.get("kids"))
    return out


def merge_events(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for group in groups:
        for ev in group:
            found = None
            for i, existing in enumerate(merged):
                if is_duplicate(existing, ev):
                    found = i
                    break
            if found is None:
                merged.append(ev)
            else:
                merged[found] = better(merged[found], ev)
    merged.sort(key=lambda e: (e["date"], e["time"] or "99:99", fold(e["title"])))
    return merged


def previous_by_source(payload: Any) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    if not isinstance(payload, dict):
        return out
    for ev in payload.get("events") or []:
        if not isinstance(ev, dict) or not ev.get("source"):
            continue
        out.setdefault(ev["source"], []).append(ev)
    return out


def keep_future(events: list[dict[str, Any]], start: date, end: date) -> list[dict[str, Any]]:
    kept = []
    for ev in events:
        try:
            when = date.fromisoformat(ev.get("date") or "")
        except ValueError:
            continue
        date_to = ev.get("date_to") or ""
        try:
            until = date.fromisoformat(date_to) if date_to else when
        except ValueError:
            until = when
        if until < start or when > end:
            continue
        if when < start and until >= start:
            ev = dict(ev)
            ev["date"] = start.isoformat()
        kept.append(ev)
    return kept


def fetch_or_previous(
    name: str,
    fetcher,
    previous: list[dict[str, Any]],
    start: date,
    end: date,
    failed: list[str],
    used: list[str],
) -> list[dict[str, Any]]:
    try:
        events = fetcher()
        used.append(name)
        return events
    except Exception as exc:  # noqa: BLE001
        log(f"Źródło {name} nieudane: {exc}")
        failed.append(name)
        kept = keep_future(previous, start, end)
        if kept:
            log(f"  zostawiam {len(kept)} wcześniejszych wydarzeń z {name}")
            used.append(name + " (poprzednie dane)")
        return kept


def write_csv(events: list[dict[str, Any]]) -> None:
    with CSV_PATH.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for ev in events:
            row = dict(ev)
            row["free"] = "tak" if ev.get("free") else ""
            row["kids"] = "tak" if ev.get("kids") else ""
            writer.writerow(row)


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    start = today()
    end = start + timedelta(days=HORIZON_DAYS)
    store = load_store()
    geocode = load_json(GEOCODE_PATH, {})
    if not isinstance(geocode, dict):
        geocode = {}
    previous = previous_by_source(load_json(JSON_PATH, {}))
    failed: list[str] = []
    used: list[str] = []

    bywa = fetch_or_previous(
        "bywa.my",
        lambda: source_bywamy(start, end, store, geocode),
        previous.get("bywa.my") or [],
        start, end, failed, used,
    )
    mass = fetch_or_previous(
        "Imprezy masowe",
        lambda: source_mass_events(start, end, store, geocode),
        previous.get("Imprezy masowe") or [],
        start, end, failed, used,
    )
    songkick = fetch_or_previous(
        "Songkick",
        lambda: source_songkick(start, end),
        previous.get("Songkick") or [],
        start, end, failed, used,
    )
    kupbilecik = fetch_or_previous(
        "KupBilecik",
        lambda: source_kupbilecik(start, end),
        previous.get("KupBilecik") or [],
        start, end, failed, used,
    )

    # Dzielnice dla koncertów (po zasileniu słownika przez bywa.my).
    for ev in list(songkick) + list(kupbilecik):
        ev["district"] = assign_district(
            store, geocode, ev.get("venue") or "", ev.get("address") or "",
            hinted=ev.get("district") if ev.get("district") != NIEUSTALONA else None,
            allow_geocode=True,
        )

    events = merge_events([bywa, mass, songkick, kupbilecik])

    counts: dict[str, int] = {d["id"]: 0 for d in DISTRICTS}
    counts[NIEUSTALONA] = 0
    for ev in events:
        counts[ev["district"]] = counts.get(ev["district"], 0) + 1
    source_counts: dict[str, int] = {}
    for ev in events:
        source_counts[ev["source"]] = source_counts.get(ev["source"], 0) + 1

    payload = {
        "updated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "count": len(events),
        "districts": DISTRICTS,
        "categories": CATEGORIES,
        "sources_used": used,
        "sources_failed": failed,
        "source_counts": source_counts,
        "district_counts": counts,
        "events": events,
    }
    JSON_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    write_csv(events)
    VENUES_PATH.write_text(
        json.dumps(store, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    GEOCODE_PATH.write_text(
        json.dumps(geocode, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    log(
        f"Zapisano {len(events)} wydarzeń ({start.isoformat()} – {end.isoformat()})"
    )
    log("Źródła:", ", ".join(used) or "brak")
    if failed:
        log("Nieudane:", ", ".join(failed))
    log("Według źródła:", source_counts)
    named = [f"{DISTRICT_BY_ID[d]['name']} {n}" for d, n in counts.items() if d in DISTRICT_BY_ID and n]
    log("Dzielnice:", ", ".join(named))
    log(f"Nieustalona: {counts.get(NIEUSTALONA, 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
