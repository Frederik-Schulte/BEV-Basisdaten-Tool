"""Zugriff auf das BEV/APOS-RINEX-Archiv (STAC-Katalog + Download)."""
from __future__ import annotations

import json
import math
import os
import shutil
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from i18n import tr

BASE = os.environ.get("BEV_BASE", "https://data.bev.gv.at/download/RINEX/RDH1")
UA = {"User-Agent": "BEV-Basisdaten-Tool/1.2"}

# Produkte, die das BEV direkt bereitstellt
PRODUCTS = {
    "01S": {"label": "1 s – Stundendateien (ca. 60 Tage verfügbar)",
            "label_en": "1 s – hourly files (approx. 60 days available)", "period": "01H", "step": timedelta(hours=1)},
    "30S": {"label": "30 s – Tagesdateien (ganzes Jahr verfügbar)",
            "label_en": "30 s – daily files (full year available)", "period": "01D", "step": timedelta(days=1)},
}

# Fallback-Stationsliste (Koordinaten aus dem STAC-Katalog, Stand 2026-10)
FALLBACK_STATIONS = {
    "AMST": (14.870977, 48.122241), "DIEN": (13.03417, 47.389058), "DLBG": (15.213151, 46.813515),
    "DOER": (15.273308, 47.549512), "FLDB": (15.882516, 46.953093), "FLDK": (9.580598, 47.231345),
    "FRST": (14.503357, 48.508733), "GMUE": (14.986788, 48.771979), "GRAZ": (15.493476, 47.067127),
    "GRZ2": (15.493476, 47.067127), "HBLT": (12.857568, 47.065322), "HKB2": (13.771336, 47.377326),
    "HOR2": (15.646647, 48.663329), "INBK": (11.345324, 47.264052), "KOP2": (10.115602, 46.973962),
    "KRBG": (10.626818, 47.146226), "KTZ2": (12.359455, 47.418238), "LECH": (10.139076, 47.224054),
    "MAEG": (16.907551, 48.26514), "MRDF": (16.053036, 47.820097), "MSTB": (16.609796, 48.569907),
    "MUEN": (11.832342, 47.421113), "NSDL": (16.835363, 47.951957), "OBWT": (16.212931, 47.289207),
    "OTTE": (15.212726, 48.424336), "PAT2": (11.46018, 47.208), "PFA3": (9.784659, 47.515313),
    "POEL": (14.578346, 47.220736), "RIED": (13.48638, 48.203414), "ROHR": (13.995354, 48.569833),
    "SBG2": (13.110405, 47.803372), "SIA2": (12.420318, 46.747154), "SNDF": (16.166682, 48.444605),
    "SPDR": (13.495188, 46.79683), "STPO": (15.632919, 48.203111), "TAM2": (13.812927, 47.12832),
    "TRF2": (15.858907, 47.927961), "VKLB": (13.651776, 48.005138), "VLCH": (13.85045, 46.607027),
    "VLKM": (14.626061, 46.661407), "WEZE": (15.789998, 47.426868), "WIEN": (16.373078, 48.218854),
    "WING": (14.302184, 47.722896),
}
NON_OBS = {"BRDC"}  # Navigationsdaten, keine Referenzstation


def product_label(key: str) -> str:
    p = PRODUCTS.get(key, {})
    return tr(p.get("label", ""), p.get("label_en", p.get("label", "")))


def http_get(url: str, timeout: float = 30, retries: int = 2) -> bytes:
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(1.5 * (i + 1))
    raise last


def get_json(url: str):
    return json.loads(http_get(url).decode("utf-8"))


def doy(t: datetime) -> int:
    return t.timetuple().tm_yday


def day_collection_url(product: str, t: datetime) -> str:
    y, d = t.year, doy(t)
    return f"{BASE}/{product}/stac/by_date/{product}_date_{y}/{product}_date_{y}_{d:03d}/collection.json"


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def list_stations(product: str, t: datetime, cache_file: str | None = None):
    """Stationen, die am Tag t im Produkt vorhanden sind.

    Rückgabe: (liste[{code, lon, lat}], quelle_text)
    """
    coords = dict(FALLBACK_STATIONS)
    if cache_file and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as fh:
                coords.update({k: tuple(v) for k, v in json.load(fh).items()})
        except Exception:  # noqa: BLE001
            pass
    try:
        col = get_json(day_collection_url(product, t))
    except Exception as exc:  # noqa: BLE001
        lst = [{"code": c, "lon": xy[0], "lat": xy[1]} for c, xy in sorted(coords.items())]
        return lst, tr(f"BEV-Katalog nicht erreichbar ({exc}); gespeicherte Stationsliste verwendet",
                       f"BEV catalogue unreachable ({exc}); using stored station list")
    codes = []
    for link in col.get("links", []):
        if link.get("rel") in ("child", "item"):
            title = link.get("title") or ""
            href = link.get("href", "")
            code = None
            if title.count("-") >= 2:
                code = title.split("-")[1]
            else:  # Item-Link ohne Titel: ..._DOY_CODE.json
                code = href.rstrip("/").split("/")[-1].replace(".json", "").split("_")[-1]
            if code and code not in NON_OBS and len(code) == 4:
                codes.append(code)
    missing = [c for c in codes if c not in coords]
    if missing:
        # Koordinaten neuer Stationen aus der Stations-Collection nachladen
        base = day_collection_url(product, t).rsplit("/", 1)[0]
        for c in missing:
            try:
                if product == "30S":
                    j = get_json(f"{base}/{product}_date_{t.year}_{doy(t):03d}_{c}.json")
                    lon, lat = j["geometry"]["coordinates"][:2]
                else:
                    j = get_json(f"{base}/{product}_date_{t.year}_{doy(t):03d}_{c}/collection.json")
                    bb = j["extent"]["spatial"]["bbox"][0]
                    lon, lat = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
                coords[c] = (lon, lat)
            except Exception:  # noqa: BLE001
                pass
        if cache_file:
            try:
                with open(cache_file, "w", encoding="utf-8") as fh:
                    json.dump({k: v for k, v in coords.items() if k not in FALLBACK_STATIONS}, fh)
            except Exception:  # noqa: BLE001
                pass
    lst = [{"code": c, "lon": coords.get(c, (None, None))[0], "lat": coords.get(c, (None, None))[1]}
           for c in sorted(set(codes))]
    return lst, tr(f"BEV-Katalog {product}, {t:%Y-%m-%d} (DOY {doy(t):03d}): {len(lst)} Stationen",
                   f"BEV catalogue {product}, {t:%Y-%m-%d} (DOY {doy(t):03d}): {len(lst)} stations")


def expected_filename(station: str, product: str, t: datetime, country: str = "AUT") -> str:
    period = PRODUCTS[product]["period"]
    hhmm = f"{t.hour:02d}00" if product == "01S" else "0000"
    return f"{station}00{country}_R_{t.year}{doy(t):03d}{hhmm}_{period}_{product}_MO.crx.gz"


def expected_url(station: str, product: str, t: datetime, country: str = "AUT") -> str:
    return (f"{BASE}/{product}/rinex3/{t.year}/{doy(t):03d}/{station}/"
            + expected_filename(station, product, t, country))


def plan_slots(start: datetime, end: datetime, product: str):
    """Alle Stunden- bzw. Tagesbeginne, deren Datei [start, end] berührt."""
    step = PRODUCTS[product]["step"]
    if product == "01S":
        t = start.replace(minute=0, second=0, microsecond=0)
    else:
        t = start.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    while t <= end:
        out.append(t)
        t += step
    return out


def _station_day_assets(station: str, product: str, day: datetime):
    """{slot_start(datetime): url} laut STAC für eine Station und einen Tag."""
    base = day_collection_url(product, day).rsplit("/", 1)[0]
    pre = f"{product}_date_{day.year}_{doy(day):03d}_{station}"
    assets = {}
    if product == "30S":
        j = get_json(f"{base}/{pre}.json")
        for name, a in j.get("assets", {}).items():
            if ".crx" in name or ".rnx" in name:
                assets[day.replace(hour=0, minute=0, second=0, microsecond=0)] = a["href"]
        return assets
    col = get_json(f"{base}/{pre}/collection.json")
    hours = []
    for link in col.get("links", []):
        if link.get("rel") == "item":
            stem = link["href"].rstrip("/").split("/")[-1].replace(".json", "")
            try:
                hours.append(int(stem.split("_")[-1]))
            except ValueError:
                pass
    country = "AUT"
    if hours:  # Ländercode/Namensschema aus einem Item übernehmen
        try:
            item = get_json(f"{base}/{pre}/{pre}_{hours[0]:02d}.json")
            name = next(k for k in item.get("assets", {}) if ".crx" in k or ".rnx" in k)
            country = name[6:9]
        except Exception:  # noqa: BLE001
            pass
    for h in hours:
        t = day.replace(hour=h, minute=0, second=0, microsecond=0)
        assets[t] = expected_url(station, product, t, country)
    return assets


def check_availability(station: str, product: str, slots):
    """Rückgabe {slot: url|None}. Prüft über den STAC-Katalog (1 Anfrage je Tag)."""
    by_day = {}
    for s in slots:
        by_day.setdefault(s.date(), []).append(s)
    result = {}
    errors = []

    def one(day):
        try:
            return day, _station_day_assets(station, product, datetime.combine(day, datetime.min.time())), None
        except urllib.error.HTTPError as e:
            return day, {}, None if e.code in (403, 404) else str(e)
        except Exception as e:  # noqa: BLE001
            return day, None, str(e)

    with ThreadPoolExecutor(max_workers=6) as ex:
        for day, assets, err in ex.map(one, list(by_day)):
            for s in by_day[day]:
                if assets is None:  # Katalog nicht erreichbar -> URL nach Schema annehmen
                    result[s] = expected_url(station, product, s)
                else:
                    result[s] = assets.get(s)
            if err:
                errors.append(f"{day}: {err}")
    return result, errors


def download(url: str, target: str, progress=None, timeout: float = 60) -> tuple[str, int]:
    """Lädt url nach target (atomar über .part). Rückgabe (status, bytes)."""
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return tr("vorhanden", "cached"), os.path.getsize(target)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part = target + ".part"
    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as fh:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    buf = r.read(1 << 16)
                    if not buf:
                        break
                    fh.write(buf)
                    got += len(buf)
                    if progress:
                        progress(got, total)
            if total and got != total:
                raise IOError(tr("unvollständig", "incomplete") + f" ({got}/{total} bytes)")
            shutil.move(part, target)
            return tr("geladen", "downloaded"), got
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (403, 404):
                break
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(2 * (attempt + 1))
    if os.path.exists(part):
        try:
            os.remove(part)
        except OSError:
            pass
    raise IOError(tr("Download fehlgeschlagen: ", "Download failed: ") + str(last_err))
