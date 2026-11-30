"""Präzise Orbits (SP3) und Satellitenuhren (CLK) der ESA – frei verfügbar ohne Anmeldung.

Quelle: https://navigation-office.esa.int/products/gnss-products/<GPS-Woche>/
Dateien: ESA0OPSFIN_<JJJJ><DOY>0000_01D_05M_ORB.SP3.gz  (Final)
         ESA0OPSFIN_<JJJJ><DOY>0000_01D_30S_CLK.CLK.gz
         ESA0OPSRAP_...                                  (Rapid, Ersatz solange Final fehlt)
Die Dateien sind identisch mit denen im NASA-CDDIS-Archiv.
"""
from __future__ import annotations

import gzip
import os
import re
import shutil
from datetime import date, datetime, timedelta

import bev  # http_get, download
from i18n import tr

ESA_BASE = os.environ.get("ESA_BASE", "https://navigation-office.esa.int/products/gnss-products")
GPS_EPOCH = date(1980, 1, 6)
SYS_NAMES = {"G": "GPS", "R": "GLONASS", "E": "Galileo", "C": "BeiDou", "J": "QZSS", "I": "NavIC", "S": "SBAS"}
_LISTING = {}  # Woche -> (zeitpunkt, set(dateinamen))
_FILE_RE = re.compile(r'href="(ESA0OPS(?:FIN|RAP)_\d{11}_01D_\w{3}_(?:ORB\.SP3|CLK\.CLK)\.gz)"')


def gps_week(d: date):
    n = (d - GPS_EPOCH).days
    return n // 7, n % 7


def week_listing(week: int, max_age_s: float = 600):
    now = datetime.now()
    hit = _LISTING.get(week)
    if hit and (now - hit[0]).total_seconds() < max_age_s:
        return hit[1]
    html = bev.http_get(f"{ESA_BASE}/{week}/", timeout=30).decode("utf-8", "replace")
    files = set(_FILE_RE.findall(html))
    _LISTING[week] = (now, files)
    return files


def products_for_day(d: date, files):
    y, doy = d.year, d.timetuple().tm_yday
    out = {}
    for kind in ("FIN", "RAP"):
        sp3 = sorted(f for f in files if f.startswith(f"ESA0OPS{kind}_{y}{doy:03d}0000_01D_") and f.endswith("ORB.SP3.gz"))
        clk = sorted(f for f in files if f.startswith(f"ESA0OPS{kind}_{y}{doy:03d}0000_01D_") and f.endswith("CLK.CLK.gz"))
        out[kind] = {"sp3": sp3[0] if sp3 else None, "clk": clk[0] if clk else None}
    return out


def availability(days):
    """Liste je Tag: Woche, Final/Rapid verfügbar, Dateinamen."""
    res = []
    for d in sorted(set(days)):
        wk, dow = gps_week(d)
        row = {"date": d.isoformat(), "doy": d.timetuple().tm_yday, "week": wk, "dow": dow,
               "final": False, "rapid": False, "files": {}, "error": ""}
        try:
            prods = products_for_day(d, week_listing(wk))
            row["files"] = prods
            row["final"] = bool(prods["FIN"]["sp3"] and prods["FIN"]["clk"])
            row["rapid"] = bool(prods["RAP"]["sp3"] and prods["RAP"]["clk"])
        except Exception as e:  # noqa: BLE001
            row["error"] = tr("ESA-Server nicht erreichbar: ", "ESA server unreachable: ") + str(e)
        if row["final"]:
            row["status"] = "final"
        elif row["rapid"]:
            row["status"] = "rapid"
        else:
            row["status"] = "none"
        # Erfahrungswert: ESA-Finals erscheinen ca. 3–5 Tage nach dem Messtag
        row["expected"] = (d + timedelta(days=5)).isoformat()
        res.append(row)
    return res


def gunzip(src: str, dst: str):
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return dst
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp"
    with gzip.open(src, "rb") as a, open(tmp, "wb") as b:
        shutil.copyfileobj(a, b, 1 << 20)
    os.replace(tmp, dst)
    return dst


# --------------------------------------------------------------------------------------
# Analyse
# --------------------------------------------------------------------------------------

def analyse_sp3(path: str):
    """Satelliten/Systeme im SP3-Header und Vollständigkeit der Bahnwerte je Satellit."""
    opener = gzip.open if path.endswith(".gz") else open
    sats, n_epochs, first, last = [], 0, None, None
    valid = {}
    with opener(path, "rt", encoding="ascii", errors="replace") as fh:
        n_hdr_sats = None
        for line in fh:
            if line.startswith("+ "):
                if n_hdr_sats is None:
                    n_hdr_sats = int(line[2:6])
                sats += [line[9 + 3 * i: 12 + 3 * i] for i in range(17)]
            elif line.startswith("*"):
                n_epochs += 1
                t = line[3:31].split()
                ts = datetime(int(t[0]), int(t[1]), int(t[2]), int(t[3]), int(t[4]), int(float(t[5])))
                first = first or ts
                last = ts
            elif line.startswith("P") and n_epochs:
                sat = line[1:4].replace(" ", "0")
                try:
                    x, y, z = float(line[4:18]), float(line[18:32]), float(line[32:46])
                    ok = not (x == 0 and y == 0 and z == 0) and abs(x) < 999999
                except ValueError:
                    ok = False
                valid[sat] = valid.get(sat, 0) + (1 if ok else 0)
            elif line.startswith("EOF"):
                break
    sats = [s.replace(" ", "0") for s in sats if s.strip() and s.strip("0 ")][: n_hdr_sats or None]
    by_sys = {}
    for s in sats:
        by_sys.setdefault(s[0], []).append(s)
    incomplete = sorted(s for s in sats if valid.get(s, 0) < n_epochs)
    return {"sats": sats, "by_sys": {k: len(v) for k, v in sorted(by_sys.items())}, "epochs": n_epochs,
            "first": first.isoformat(sep=" ") if first else None, "last": last.isoformat(sep=" ") if last else None,
            "incomplete": incomplete}


def analyse_clk(path: str):
    opener = gzip.open if path.endswith(".gz") else open
    sats = []
    with opener(path, "rt", encoding="ascii", errors="replace") as fh:
        for line in fh:
            lab = line[60:].strip()
            if lab == "PRN LIST":
                sats += line[:60].split()
            elif lab == "END OF HEADER":
                break
    by_sys = {}
    for s in sats:
        by_sys[s[0]] = by_sys.get(s[0], 0) + 1
    return {"sats": sats, "by_sys": dict(sorted(by_sys.items()))}


def coverage_report(sp3_info, clk_info, rover_sats_by_day):
    """Vergleicht Rover-Satelliten (je Tag) mit SP3/CLK."""
    sp3_set, clk_set = set(sp3_info["sats"]), set(clk_info["sats"]) if clk_info else set()
    rover = set(rover_sats_by_day or [])
    rover_sys = sorted({s[0] for s in rover})
    missing_sys = [s for s in rover_sys if s not in sp3_info["by_sys"]]
    missing_orb = sorted(s for s in rover if s not in sp3_set and s[0] not in missing_sys)
    missing_clk = sorted(s for s in rover if clk_info and s not in clk_set and s[0] not in missing_sys)
    return {"rover_systems": rover_sys, "missing_systems": missing_sys,
            "missing_orbit_sats": missing_orb, "missing_clock_sats": missing_clk,
            "all_ok": not missing_sys and not missing_orb and not missing_clk}
