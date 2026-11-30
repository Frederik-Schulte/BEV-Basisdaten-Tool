"""BEV-Basisdaten-Tool – lokaler Webserver + Ablaufsteuerung.

Start: python app/server.py  (unter Windows über start.bat)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # nötig für Embedded-Python

import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import bev
import orbits
import process
import rinex
from i18n import get_lang, set_lang, tr

VERSION = "1.2"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.path.dirname(APP_DIR)
STATIC = os.path.join(APP_DIR, "static")
CONFIG = os.path.join(TOOL_DIR, "config.json")
STATION_CACHE = os.path.join(TOOL_DIR, "stations_cache.json")

DEFAULTS = {
    "inputs": [],
    "output_dir": "",
    "station": "INBK",
    "product": "01S",
    "buffer_min": 10,
    "engine": "python",
    "delete_temp": True,
    "workers": 4,
    "orbits_rapid_fallback": False,
    "lang": "",  # "" = Browsersprache verwenden
}

STATE = {"scan": [], "lock": threading.Lock()}
JOB = {"running": False, "cancel": False, "phase": "", "done": 0, "total": 0, "log": [], "results": [], "orbits": [],
       "started": None, "finished": None, "report": None, "error": None}
LAST_SEEN = {"t": time.time()}


def st_ok_notes():
    return tr("OK mit Hinweisen", "OK with notes")


def st_error():
    return tr("FEHLER", "ERROR")


# --------------------------------------------------------------------------------------
# Konfiguration
# --------------------------------------------------------------------------------------

def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG, "r", encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG, "w", encoding="utf-8") as fh:
            json.dump({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, fh, indent=2, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------------------
# Datei-Dialoge (Windows: PowerShell / WinForms)
# --------------------------------------------------------------------------------------

def _ps(script: str) -> list[str]:
    if os.name != "nt":
        raise RuntimeError(tr("Dateidialog nur unter Windows verfügbar – Pfad bitte manuell eintragen.",
                              "File dialog only available on Windows – please enter the path manually."))
    full = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;" \
           "Add-Type -AssemblyName System.Windows.Forms;" \
           "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;$f.ShowInTaskbar=$false;" + script
    res = subprocess.run(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", full],
                         capture_output=True, creationflags=0x08000000)
    out = res.stdout.decode("utf-8", "replace")
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _psq(s: str) -> str:
    return "'" + (s or "").replace("'", "''") + "'"


def pick_files(initial: str = ""):
    title = tr("RINEX-Beobachtungsdateien wählen", "Select RINEX observation files")
    allf = tr("Alle Dateien", "All files")
    script = ("$d=New-Object System.Windows.Forms.OpenFileDialog;$d.Multiselect=$true;"
              f"$d.Title={_psq(title)};"
              f"$d.Filter={_psq('RINEX Obs (*.??o;*.rnx;*.obs)|*.??o;*.??O;*.rnx;*.obs|' + allf + ' (*.*)|*.*')};"
              f"if(Test-Path {_psq(initial)}){{$d.InitialDirectory={_psq(initial)}}};"
              "if($d.ShowDialog($f) -eq 'OK'){$d.FileNames}")
    return _ps(script)


def pick_folder(initial: str = "", title: str = ""):
    title = title or tr("Ordner wählen", "Select folder")
    script = ("$d=New-Object System.Windows.Forms.FolderBrowserDialog;$d.ShowNewFolderButton=$true;"
              f"$d.Description={_psq(title)};"
              f"if(Test-Path {_psq(initial)}){{$d.SelectedPath={_psq(initial)}}};"
              "if($d.ShowDialog($f) -eq 'OK'){$d.SelectedPath}")
    return _ps(script)


def open_in_explorer(path: str):
    if os.name == "nt":
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# --------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------

def parse_dt(s):
    return datetime.fromisoformat(s) if s else None


def groups_from_scan(scan):
    groups = {}
    for f in scan:
        if f.get("error") or not f.get("first"):
            continue
        g = groups.setdefault(f["group"], {"name": f["group"], "files": [], "first": None, "last": None,
                                           "lat": [], "lon": []})
        g["files"].append(f)
        a, b = parse_dt(f["first"]), parse_dt(f["last"])
        g["first"] = a if g["first"] is None or a < g["first"] else g["first"]
        g["last"] = b if g["last"] is None or b > g["last"] else g["last"]
        if f.get("lat") is not None:
            g["lat"].append(f["lat"])
            g["lon"].append(f["lon"])
    return groups


def window(g, buffer_min):
    buf = timedelta(minutes=float(buffer_min or 0))
    return g["first"] - buf, g["last"] + buf


def fmt_window(ws, we):
    """'2026-08-28 06:10:00 – 08:35:00' bzw. mit Datum am Ende, wenn über Mitternacht."""
    end = f"{we:%H:%M:%S}" if we.date() == ws.date() else f"{we:%Y-%m-%d %H:%M:%S}"
    return f"{ws:%Y-%m-%d %H:%M:%S} – {end}"


def log(msg, level="info"):
    line = {"t": datetime.now().strftime("%H:%M:%S"), "msg": msg, "level": level}
    with STATE["lock"]:
        JOB["log"].append(line)
        if len(JOB["log"]) > 3000:
            del JOB["log"][:500]
    print(f"[{line['t']}] {msg}", flush=True)


def safe_name(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in s) or "Gruppe"


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


# --------------------------------------------------------------------------------------
# Planung
# --------------------------------------------------------------------------------------

def build_plan(body):
    cfg = load_config()
    station = body.get("station") or cfg["station"]
    product = body.get("product") or cfg["product"]
    buffer_min = body.get("buffer_min", cfg["buffer_min"])
    selected = set(body.get("groups") or [])
    groups = groups_from_scan(STATE["scan"])
    plan = []
    all_slots = set()
    for name, g in sorted(groups.items(), key=lambda kv: kv[1]["first"]):
        if selected and name not in selected:
            continue
        ws, we = window(g, buffer_min)
        slots = bev.plan_slots(ws, we, product)
        plan.append({"group": name, "ws": ws, "we": we, "slots": slots})
        all_slots.update(slots)
    avail, errors = bev.check_availability(station, product, sorted(all_slots))
    out = []
    for p in plan:
        files = [{"slot": s.isoformat(sep=" "), "url": avail.get(s),
                  "name": (avail.get(s) or bev.expected_url(station, product, s)).rsplit("/", 1)[-1]}
                 for s in p["slots"]]
        out.append({"group": p["group"], "ws": p["ws"].isoformat(sep=" "), "we": p["we"].isoformat(sep=" "),
                    "files": files, "n": len(files), "missing": sum(1 for f in files if not f["url"])})
    return {"station": station, "product": product, "buffer_min": buffer_min, "plan": out, "errors": errors}


# --------------------------------------------------------------------------------------
# Hauptablauf
# --------------------------------------------------------------------------------------

def run_job(body):
    cfg = load_config()
    for k in DEFAULTS:
        if k in body:
            cfg[k] = body[k]
    save_config(cfg)
    out_dir = cfg["output_dir"]
    mode = body.get("mode", "all")  # all | bev | orbits
    try:
        if not out_dir:
            raise ValueError(tr("Kein Zielordner gewählt", "No output folder selected"))
        if not groups_from_scan(STATE["scan"]):
            raise ValueError(tr("Keine Rover-Dateien eingelesen", "No rover files loaded"))
        os.makedirs(out_dir, exist_ok=True)
        JOB["report"] = protocol_path(out_dir)
        if mode in ("all", "bev"):
            run_bev(cfg, body, out_dir)
        if mode in ("all", "orbits"):
            run_orbits(cfg, body, out_dir)
        results, orb_results = JOB["results"], JOB["orbits"]
        msg = []
        if results:
            n_ok = sum(1 for r in results if r["status"].startswith("OK"))
            n_hint = sum(1 for r in results if r["status"] == st_ok_notes())
            msg.append(tr(f"{n_ok}/{len(results)} Gruppen erstellt", f"{n_ok}/{len(results)} groups created")
                       + (tr(f" ({n_hint} mit Hinweisen)", f" ({n_hint} with notes)") if n_hint else ""))
        if orb_results:
            n_o = sum(1 for r in orb_results if r["status"].startswith("OK"))
            msg.append(tr(f"Orbits/Uhren für {n_o}/{len(orb_results)} Tag(e)",
                          f"orbits/clocks for {n_o}/{len(orb_results)} day(s)"))
        good = all(r["status"] == "OK" for r in results + orb_results)
        log(tr("Fertig: ", "Done: ") + "; ".join(msg) + tr(". Protokoll: ", ". Report: ") + JOB["report"],
            "ok" if good else "warn")
    except InterruptedError:
        log(tr("Abgebrochen.", "Cancelled."), "warn")
    except Exception as e:  # noqa: BLE001
        JOB["error"] = str(e)
        log(tr("Fehler: ", "Error: ") + str(e), "error")
        traceback.print_exc()
    finally:
        if JOB.get("report"):
            try:
                write_protocol(JOB["report"], JOB["results"], cfg, JOB["orbits"], mode,
                               set(body.get("groups") or []))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        JOB["running"] = False
        JOB["phase"] = tr("fertig", "finished")
        JOB["finished"] = datetime.now().isoformat(sep=" ", timespec="seconds")


def run_bev(cfg, body, out_dir):
    station, product = cfg["station"], cfg["product"]
    dl_dir = os.path.join(out_dir, "_download")
    tmp_dir = os.path.join(out_dir, "_temp")
    JOB["phase"] = tr("Verfügbarkeit prüfen", "Checking availability")
    log(tr(f"Station {station}, Produkt {product}, Puffer {cfg['buffer_min']} min → {out_dir}",
           f"Station {station}, product {product}, buffer {cfg['buffer_min']} min → {out_dir}"))
    plan = build_plan({"station": station, "product": product, "buffer_min": cfg["buffer_min"],
                       "groups": body.get("groups")})
    for e in plan["errors"]:
        log(tr("Katalog: ", "Catalogue: ") + e, "warn")
    if not plan["plan"]:
        raise ValueError(tr("Keine Gruppe ausgewählt", "No group selected"))

    # 1) Download (Dateien über Gruppen hinweg nur einmal)
    needed = {}
    for p in plan["plan"]:
        for f in p["files"]:
            if f["url"]:
                needed[f["url"]] = f
    JOB["phase"] = tr("Download Basisdaten", "Downloading base data")
    JOB["done"], JOB["total"] = 0, len(needed)
    local = {}

    def target_for(url):
        parts = url.split("/")  # .../rinex3/YYYY/DOY/STAT/file
        return os.path.join(dl_dir, station, parts[-4], parts[-3], parts[-1])

    with ThreadPoolExecutor(max_workers=int(cfg.get("workers") or 4)) as ex:
        futs = {ex.submit(bev.download, url, target_for(url)): url for url in needed}
        for fut in as_completed(futs):
            url = futs[fut]
            name = url.rsplit("/", 1)[-1]
            try:
                status, size = fut.result()
                local[url] = target_for(url)
                log(f"{name}: {status} ({size / 1e6:.1f} MB)")
            except Exception as e:  # noqa: BLE001
                log(f"{name}: {e}", "error")
            JOB["done"] += 1
            if JOB["cancel"]:
                ex.shutdown(cancel_futures=True)
                raise InterruptedError
    # 2) Je Gruppe: entpacken, mergen, zuschneiden
    JOB["phase"] = tr("Entpacken & Zusammenführen", "Decompressing & merging")
    JOB["done"], JOB["total"] = 0, len(plan["plan"])
    results = []
    for p in plan["plan"]:
        if JOB["cancel"]:
            raise InterruptedError
        res = process_group(p, local, tmp_dir, out_dir, station, product, cfg)
        results.append(res)
        JOB["results"] = list(results)
        JOB["done"] += 1
    if cfg.get("delete_temp") and os.path.isdir(tmp_dir):
        shutil.rmtree(tmp_dir, ignore_errors=True)
        log(tr("Temporäre RINEX-Stundendateien gelöscht (Downloads bleiben in _download erhalten)",
               "Temporary RINEX files deleted (downloads are kept in _download)"))
    return results


def _iter_days(f):
    d, d1 = parse_dt(f["first"]).date(), parse_dt(f["last"]).date()
    while d <= d1:
        yield d
        d += timedelta(days=1)


def rover_days(selected=None):
    """{datum: set(satelliten)} aus den eingelesenen Rover-Dateien (ausgewählte Gruppen)."""
    days = {}
    for f in STATE["scan"]:
        if f.get("error") or not f.get("first") or (selected and f["group"] not in selected):
            continue
        for d in _iter_days(f):
            days.setdefault(d, set()).update(f.get("sats") or [])
    return days


def day_groups(selected=None):
    """{datum: [gruppen]} – in welche Gruppenordner die Orbits eines Tages gehören."""
    out = {}
    for f in STATE["scan"]:
        if f.get("error") or not f.get("first") or (selected and f["group"] not in selected):
            continue
        for d in _iter_days(f):
            if f["group"] not in out.setdefault(d, []):
                out[d].append(f["group"])
    return out


def run_orbits(cfg, body, out_dir):
    days = rover_days(set(body.get("groups") or []))
    JOB["phase"] = tr("Orbits & Uhren (ESA)", "Orbits & clocks (ESA)")
    JOB["done"], JOB["total"] = 0, len(days)
    log(tr(f"Präzise Orbits/Uhren (ESA) für {len(days)} Tag(e)", f"Precise orbits/clocks (ESA) for {len(days)} day(s)"))
    dl_dir = os.path.join(out_dir, "_download", "ESA")
    groups_of_day = day_groups(set(body.get("groups") or []))
    sysn = lambda s: orbits.SYS_NAMES.get(s, s)  # noqa: E731
    out = []
    for row in orbits.availability(days):
        if JOB["cancel"]:
            raise InterruptedError
        d = row["date"]
        res = {"date": d, "week": row["week"], "doy": row["doy"], "product": "", "sp3": "", "clk": "",
               "sp3_systems": {}, "clk_systems": {}, "coverage": None, "status": "", "notes": []}
        if row["error"]:
            res["status"] = st_error()
            res["notes"].append(row["error"])
        elif row["final"]:
            res["product"] = "FIN"
        elif row["rapid"] and cfg.get("orbits_rapid_fallback"):
            res["product"] = "RAP"
            res["notes"].append(tr("Final noch nicht verfügbar – Rapid-Produkt verwendet",
                                   "Final not yet available – rapid product used"))
        else:
            res["status"] = tr("nicht verfügbar", "not available")
            res["notes"].append(tr(f"Final noch nicht veröffentlicht (erwartet ca. ab {row['expected']})",
                                   f"Final not yet published (expected from approx. {row['expected']})"))
        if res["product"]:
            files = row["files"][res["product"]]
            try:
                local = {}
                grps = sorted(groups_of_day.get(datetime.fromisoformat(d).date(), []))
                for key in ("sp3", "clk"):
                    name = files[key]
                    gz = os.path.join(dl_dir, str(row["week"]), name)
                    status, size = bev.download(f"{orbits.ESA_BASE}/{row['week']}/{name}", gz)
                    log(f"{name}: {status} ({size / 1e6:.1f} MB)")
                    # entpackt in jeden Gruppenordner dieses Tages (neben die Basisstationsdaten)
                    for g in grps:
                        p = orbits.gunzip(gz, os.path.join(out_dir, safe_name(g), name[:-3]))
                        local.setdefault(key, p)
                    if key not in local:  # keine Gruppe -> direkt in den Zielordner
                        local[key] = orbits.gunzip(gz, os.path.join(out_dir, name[:-3]))
                res["folders"] = [os.path.join(out_dir, safe_name(g)) for g in grps] or [out_dir]
                log(tr(f"[{d}] SP3/CLK abgelegt in: ", f"[{d}] SP3/CLK stored in: ")
                    + ", ".join(safe_name(g) for g in grps))
                sp3 = orbits.analyse_sp3(local["sp3"])
                clk = orbits.analyse_clk(local["clk"])
                cov = orbits.coverage_report(sp3, clk, days[datetime.fromisoformat(d).date()])
                res.update(sp3=local["sp3"], clk=local["clk"], sp3_systems=sp3["by_sys"],
                           clk_systems=clk["by_sys"], coverage=cov, sp3_epochs=sp3["epochs"])
                if cov["missing_systems"]:
                    res["notes"].append(tr("System(e) ohne präzise Bahnen: ", "System(s) without precise orbits: ")
                                        + ", ".join(sysn(s) for s in cov["missing_systems"]))
                if cov["missing_orbit_sats"]:
                    res["notes"].append(tr("Satelliten ohne SP3-Bahn: ", "Satellites without SP3 orbit: ")
                                        + " ".join(cov["missing_orbit_sats"]))
                if cov["missing_clock_sats"]:
                    res["notes"].append(tr("Satelliten ohne Uhr: ", "Satellites without clock: ")
                                        + " ".join(cov["missing_clock_sats"]))
                if sp3["incomplete"]:
                    res["notes"].append(tr("Lückenhafte Bahnwerte: ", "Incomplete orbit records: ")
                                        + " ".join(sp3["incomplete"]))
                ok = cov["all_ok"] and not sp3["incomplete"] and res["product"] == "FIN"
                res["status"] = "OK" if ok else st_ok_notes()
                sys_txt = ", ".join(f"{sysn(k)} {v}" for k, v in sp3["by_sys"].items())
                log(f"[{d}] {res['product']}: SP3 {sys_txt}; " + tr("Rover-Systeme ", "rover systems ")
                    + (", ".join(sysn(s) for s in cov["rover_systems"]) or "–") + " → "
                    + (tr("alle abgedeckt", "all covered") if cov["all_ok"] else "; ".join(res["notes"])),
                    "ok" if ok else "warn")
            except Exception as e:  # noqa: BLE001
                res["status"] = st_error()
                res["notes"].append(str(e))
                log(tr(f"[{d}] Orbit-Download fehlgeschlagen: {e}", f"[{d}] Orbit download failed: {e}"), "error")
        else:
            log(f"[{d}] {res['status'] or st_error()}: {'; '.join(res['notes'])}", "warn")
        out.append(res)
        JOB["orbits"] = list(out)
        JOB["done"] += 1
    return out


def process_group(p, local, tmp_dir, out_dir, station, product, cfg):
    name = p["group"]
    ws, we = parse_dt(p["ws"]), parse_dt(p["we"])
    res = {"group": name, "window": fmt_window(ws, we), "files_needed": p["n"],
           "files_missing": [], "output": "", "epochs": 0, "first": "", "last": "", "status": "", "notes": []}
    log(tr(f"[{name}] Zeitfenster {res['window']} – {p['n']} Datei(en)",
           f"[{name}] time window {res['window']} – {p['n']} file(s)"))
    rnx = []
    for f in p["files"]:
        url = f["url"]
        if not url or url not in local:
            res["files_missing"].append(f["name"])
            continue
        gz = local[url]
        out = os.path.join(tmp_dir, os.path.basename(gz).replace(".crx.gz", ".rnx").replace(".gz", ""))
        try:
            process.decompress(gz, out)
            rnx.append(out)
        except Exception as e:  # noqa: BLE001
            res["files_missing"].append(f["name"])
            log(f"[{name}] {os.path.basename(gz)}: {e}", "error")
    if res["files_missing"]:
        log(tr(f"[{name}] fehlende Dateien: ", f"[{name}] missing files: ") + ", ".join(res["files_missing"]), "warn")
    if not rnx:
        res["status"] = tr("FEHLER: keine Basisdaten", "ERROR: no base data")
        return res
    st9 = os.path.basename(rnx[0])[:9]
    grp_dir = os.path.join(out_dir, safe_name(name))
    try:
        if cfg.get("engine") == "convbin":
            stats = merge_convbin(rnx, ws, we, grp_dir, st9, product, name)
        else:
            tmp_out = os.path.join(grp_dir, "_merge.tmp.rnx")
            stats = process.merge_rinex3(
                rnx, tmp_out, ws, we, log=log,
                extra_comments=[f"Rover group: {name}"[:60], f"Window: {ws:%Y-%m-%d %H:%M:%S} - {we:%H:%M:%S} GPS"])
            final = os.path.join(grp_dir, process.long_name(st9, stats["first"], stats["last"], product))
            os.replace(tmp_out, final)
            stats["output"] = final
        for w in stats.get("warnings", []):
            log(f"[{name}] {w}", "warn")
            res["notes"].append(w)
        info, issues = process.verify_rinex3(stats["output"])
        res.update(output=stats["output"], epochs=info.n_epochs,
                   first=info.first.isoformat(sep=" ") if info.first else "",
                   last=info.last.isoformat(sep=" ") if info.last else "")
        if info.gaps:
            issues.append(tr(f"{len(info.gaps)} Lücke(n), größte {max(g[2] for g in info.gaps):.0f} s",
                             f"{len(info.gaps)} gap(s), largest {max(g[2] for g in info.gaps):.0f} s"))
        cover = []
        if info.first and info.first > ws + timedelta(seconds=30):
            cover.append(tr(f"Basisdaten beginnen erst {info.first:%H:%M:%S}", f"Base data only start at {info.first:%H:%M:%S}"))
        if info.last and info.last < we - timedelta(seconds=30):
            cover.append(tr(f"Basisdaten enden bereits {info.last:%H:%M:%S}", f"Base data already end at {info.last:%H:%M:%S}"))
        issues += cover
        res["notes"] += issues
        res["status"] = "OK" if not issues and not res["files_missing"] else st_ok_notes()
        log(f"[{name}] → {os.path.basename(stats['output'])}: {info.n_epochs} " + tr("Epochen", "epochs")
            + f" ({res['first'][11:]} – {res['last'][11:]})" + (f"; {'; '.join(issues)}" if issues else ""),
            "ok" if res["status"] == "OK" else "warn")
    except Exception as e:  # noqa: BLE001
        res["status"] = f"{st_error()}: {e}"
        log(tr(f"[{name}] Merge fehlgeschlagen: {e}", f"[{name}] merge failed: {e}"), "error")
        traceback.print_exc()
    return res


def merge_convbin(rnx, ws, we, grp_dir, st9, product, name):
    exe = process.find_exe("convbin")
    if not exe:
        raise RuntimeError(tr("convbin nicht gefunden (bin\\convbin.exe)", "convbin not found (bin\\convbin.exe)"))
    os.makedirs(grp_dir, exist_ok=True)
    out = os.path.join(grp_dir, process.long_name(st9, ws, we, product).replace(".rnx", "_convbin.rnx"))
    inputs_dir = os.path.dirname(rnx[0])
    # convbin expandiert Platzhalter selbst -> nur die Dateien dieser Gruppe in einen eigenen Ordner kopieren
    sub = os.path.join(inputs_dir, "_convbin_" + safe_name(name))
    os.makedirs(sub, exist_ok=True)
    for f in os.listdir(sub):
        os.remove(os.path.join(sub, f))
    for f in rnx:
        shutil.copyfile(f, os.path.join(sub, os.path.basename(f)))
    cmd = [exe, os.path.join(sub, "*.rnx"), "-r", "rinex", "-v", "3.04", "-od", "-os",
           "-ts", ws.strftime("%Y/%m/%d"), ws.strftime("%H:%M:%S"),
           "-te", we.strftime("%Y/%m/%d"), we.strftime("%H:%M:%S"), "-o", out]
    log(f"[{name}] RTKLIB: {' '.join(os.path.basename(c) if os.sep in c else c for c in cmd)}")
    r = subprocess.run(cmd, capture_output=True, **process._no_window())
    shutil.rmtree(sub, ignore_errors=True)
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError(tr("convbin fehlgeschlagen: ", "convbin failed: ") + r.stderr.decode("latin-1", "replace")[-300:])
    return {"output": out, "warnings": [tr("convbin (RTKLIB 2.4.3) übernimmt nur die ihm bekannten Signale",
                                           "convbin (RTKLIB 2.4.3) only keeps the signals it knows")]}


def protocol_path(out_dir):
    return os.path.join(out_dir, f"{tr('BEV_Protokoll', 'BEV_Report')}_{datetime.now():%Y%m%d_%H%M%S}.log")


def write_protocol(path, results, cfg, orb_results, mode, selected=None):
    """Ein Protokoll je Lauf: Einstellungen, Rover-Dateien, Ablauf, Zusammenfassung."""
    sep = "=" * 100
    sysf = lambda d: ", ".join(f"{orbits.SYS_NAMES.get(k, k)} {v}" for k, v in d.items()) or "–"  # noqa: E731
    modes = {"all": tr("Basisdaten + Orbits", "Base data + orbits"),
             "bev": tr("nur Basisdaten (BEV)", "base data only (BEV)"),
             "orbits": tr("nur Orbits & Uhren (ESA)", "orbits & clocks only (ESA)")}
    L = [sep, tr(f"BEV Basisdaten-Tool v{VERSION} – Protokoll", f"BEV Base Data Tool v{VERSION} – Report"), sep,
         tr("Erstellt:        ", "Created:         ") + f"{datetime.now():%Y-%m-%d %H:%M:%S}",
         tr("Modus:           ", "Mode:            ") + modes.get(mode, mode),
         tr("Zielordner:      ", "Output folder:   ") + str(cfg.get("output_dir"))]
    if mode in ("all", "bev"):
        L += [tr("Referenzstation: ", "Reference stn.:  ") + str(cfg.get("station")),
              tr("BEV-Produkt:     ", "BEV product:     ") + f"{cfg.get('product')} ({bev.product_label(cfg.get('product'))})",
              tr("Zeitpuffer:      ", "Time buffer:     ") + f"±{cfg.get('buffer_min')} min",
              tr("Merge-Verfahren: ", "Merge method:    ")
              + (tr("verlustfrei (Python)", "lossless (Python)") if cfg.get("engine") != "convbin" else "RTKLIB convbin")]
    if mode in ("all", "orbits"):
        L += [tr("Orbits/Uhren:    ESA navigation-office (Final", "Orbits/clocks:   ESA navigation office (final")
              + (tr(", Rapid als Ersatz", ", rapid as fallback") if cfg.get("orbits_rapid_fallback") else "") + ")"]

    L += ["", "-" * 100, tr("ROVER-DATEIEN", "ROVER FILES"), "-" * 100]
    groups = groups_from_scan(STATE["scan"])
    for name, g in sorted(groups.items(), key=lambda kv: kv[1]["first"]):
        if selected and name not in selected:
            continue
        L.append(f"[{name}]  {fmt_window(g['first'], g['last'])} GPS")
        for f in g["files"]:
            L.append(f"    {f['name']:<34s} {f.get('marker') or '':<12s} {f.get('receiver') or '':<16s} "
                     f"{f['first'][11:19]}–{f['last'][11:19]}  {f.get('n_epochs') or '':>6} {tr('Ep.', 'ep.')}  "
                     f"{(str(f.get('interval')) + ' s') if f.get('interval') else '':>6}  "
                     f"{tr('Systeme', 'Systems')} {''.join(f.get('systems') or [])}  "
                     f"{tr('Sat.', 'Sats')} {len(f.get('sats') or [])}")
            L.append(f"        {f['path']}")

    L += ["", "-" * 100, tr("ABLAUF", "LOG"), "-" * 100]
    with STATE["lock"]:
        L += [f"[{ln['t']}] {ln['level'].upper():5s} {ln['msg']}" for ln in JOB["log"]]

    if results:
        L += ["", "-" * 100, tr("ZUSAMMENFASSUNG BASISDATEN", "SUMMARY BASE DATA"), "-" * 100]
        for r in results:
            L += [f"[{r['group']}]  {r['status']}",
                  tr("    Zeitfenster (GPS): ", "    Window (GPS):      ") + r["window"],
                  tr("    Stundendateien:    ", "    Station files:     ") + f"{r['files_needed']} "
                  + tr("benötigt", "required")
                  + ((tr(", fehlend: ", ", missing: ") + ", ".join(r["files_missing"])) if r["files_missing"]
                     else tr(", alle vorhanden", ", all available")),
                  tr("    Ergebnis:          ", "    Result:            ") + (r["output"] or "–"),
                  tr("    Epochen:           ", "    Epochs:            ")
                  + f"{r['epochs']}  ({r['first'][11:]} – {r['last'][11:]})"]
            L += [tr("    Hinweis:           ", "    Note:              ") + n for n in r["notes"]]
    if orb_results:
        L += ["", "-" * 100, tr("ZUSAMMENFASSUNG ORBITS & UHREN (ESA)", "SUMMARY ORBITS & CLOCKS (ESA)"), "-" * 100]
        for r in orb_results:
            cov = r.get("coverage") or {}
            L += [f"[{r['date']}]  " + tr("GPS-Woche", "GPS week") + f" {r['week']}, DOY {r['doy']:03d}  –  {r['status']}",
                  tr("    Produkt:       ", "    Product:       ") + (r["product"] or "–"),
                  f"    SP3:           {r['sp3'] or '–'}",
                  f"    CLK:           {r['clk'] or '–'}",
                  tr("    Abgelegt in:   ", "    Stored in:     ") + (", ".join(r.get("folders") or []) or "–"),
                  tr("    Systeme SP3:   ", "    Systems SP3:   ") + sysf(r["sp3_systems"]),
                  tr("    Systeme CLK:   ", "    Systems CLK:   ") + sysf(r["clk_systems"])]
            if cov:
                if cov["all_ok"]:
                    verdict = tr("alle abgedeckt", "all covered")
                elif cov["missing_systems"]:
                    verdict = tr("System(e) fehlen!", "system(s) missing!")
                else:
                    verdict = tr("alle Systeme abgedeckt, einzelne Satelliten fehlen",
                                 "all systems covered, some satellites missing")
                L.append(tr("    Rover-Systeme: ", "    Rover systems: ")
                         + ", ".join(orbits.SYS_NAMES.get(x, x) for x in cov["rover_systems"]) + f"  →  {verdict}")
            L += [tr("    Hinweis:       ", "    Note:          ") + n for n in r["notes"]]
    L.append("")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return path


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # ruhig
        pass

    def _send(self, code, data, ctype="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else json.dumps(data, default=str, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):  # noqa: N802
        LAST_SEEN["t"] = time.time()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/state":
                return self._send(200, {"config": load_config(), "scan": STATE["scan"], "version": VERSION,
                                        "products": {k: bev.product_label(k) for k in bev.PRODUCTS},
                                        "convbin": bool(process.find_exe("convbin")),
                                        "crx2rnx": bool(process.find_exe("crx2rnx")),
                                        "tool_dir": TOOL_DIR, "lang": get_lang()})
            if u.path == "/api/stations":
                product = q.get("product", ["01S"])[0]
                date = q.get("date", [None])[0]
                t = datetime.fromisoformat(date) if date else datetime.now(timezone.utc).replace(tzinfo=None)
                lst, src = bev.list_stations(product, t, STATION_CACHE)
                return self._send(200, {"stations": lst, "source": src})
            if u.path == "/api/orbits":
                sel = set(q.get("groups", [""])[0].split("|")) - {""}
                days = rover_days(sel)
                rows = orbits.availability(days)
                for r in rows:
                    r["rover_systems"] = sorted({s[0] for s in days[datetime.fromisoformat(r["date"]).date()]})
                return self._send(200, {"days": rows})
            if u.path == "/api/job":
                since = int(q.get("since", ["0"])[0])
                with STATE["lock"]:
                    data = {k: v for k, v in JOB.items() if k != "log"}
                    data["log"] = JOB["log"][since:]
                    data["log_len"] = len(JOB["log"])
                return self._send(200, data)
            path = u.path.lstrip("/") or "index.html"
            full = os.path.normpath(os.path.join(STATIC, path))
            if not _under(full, STATIC) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            ctype = {"html": "text/html", "js": "text/javascript", "css": "text/css",
                     "svg": "image/svg+xml", "ico": "image/x-icon"}.get(full.rsplit(".", 1)[-1], "text/plain")
            with open(full, "rb") as fh:
                return self._send(200, fh.read(), ctype + "; charset=utf-8")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._send(500, {"error": str(e)})

    def do_PUT(self):  # noqa: N802
        """Drag & Drop: Datei wird gestreamt, temporär gespeichert, eingelesen und wieder gelöscht."""
        LAST_SEEN["t"] = time.time()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path != "/api/upload":
            return self._send(404, {"error": tr("unbekannt", "unknown")})
        rel = q.get("rel", ["datei"])[0].strip("/\\")
        name = os.path.basename(rel)
        group = q.get("group", [""])[0]
        n = int(self.headers.get("Content-Length") or 0)
        fd, tmp = tempfile.mkstemp(prefix="bevtool_", suffix="_" + safe_name(name))
        try:
            with os.fdopen(fd, "wb") as fh:
                left = n
                while left > 0:
                    buf = self.rfile.read(min(left, 1 << 20))
                    if not buf:
                        break
                    fh.write(buf)
                    left -= len(buf)
            info = rinex.scan_file(tmp, group or "x").to_json()
            if not group:
                info["group"] = safe_name(info.get("marker") or "") if info.get("marker") \
                    else tr("Einzeldateien", "Single_files")
            info.update(name=name, path=f"(Drag & Drop) {rel}", dropped=True, size=n)
            with STATE["lock"]:
                STATE["scan"] = [f for f in STATE["scan"] if f["path"] != info["path"]] + [info]
            return self._send(200, {"file": info})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._send(500, {"error": str(e)})
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def do_POST(self):  # noqa: N802
        LAST_SEEN["t"] = time.time()
        u = urlparse(self.path)
        try:
            body = self._body()
            if u.path == "/api/pick":
                kind = body.get("kind")
                if kind == "files":
                    return self._send(200, {"paths": pick_files(body.get("initial", ""))})
                return self._send(200, {"paths": pick_folder(body.get("initial", ""), body.get("title", ""))})
            if u.path == "/api/scan":
                paths = [p.strip().strip('"') for p in (body.get("paths") or []) if p.strip()]
                cfg = load_config()
                cfg["inputs"] = paths
                save_config(cfg)
                norm = lambda x: os.path.normcase(os.path.abspath(x))  # noqa: E731
                # Tool-Ordner und Zielordner (enthält eigene Ergebnisse) ausblenden – aber nur, wenn
                # der Nutzer nicht ausdrücklich einen Pfad innerhalb dieser Ordner gewählt hat.
                exclude = [norm(x) for x in (TOOL_DIR, cfg.get("output_dir")) if x]
                exclude = [e for e in exclude if not any(_under(norm(p), e) for p in paths)]
                files = [f for f in rinex.collect_obs_files(paths)
                         if not any(_under(os.path.normcase(f), e) for e in exclude)
                         and os.sep + "_download" + os.sep not in f and os.sep + "_temp" + os.sep not in f]
                with ThreadPoolExecutor(max_workers=4) as ex:
                    infos = list(ex.map(lambda f: rinex.scan_file(f).to_json(), files))
                with STATE["lock"]:
                    STATE["scan"] = infos + [f for f in STATE["scan"] if f.get("dropped")]
                return self._send(200, {"scan": STATE["scan"]})
            if u.path == "/api/clear":
                with STATE["lock"]:
                    STATE["scan"] = []
                return self._send(200, {"scan": []})
            if u.path == "/api/remove":
                drop = set(body.get("paths") or [])
                with STATE["lock"]:
                    STATE["scan"] = [f for f in STATE["scan"] if f["path"] not in drop]
                return self._send(200, {"scan": STATE["scan"]})
            if u.path == "/api/config":
                cfg = load_config()
                cfg.update({k: v for k, v in body.items() if k in DEFAULTS})
                if "lang" in body:
                    cfg["lang"] = set_lang(body["lang"])
                save_config(cfg)
                return self._send(200, cfg)
            if u.path == "/api/plan":
                return self._send(200, build_plan(body))
            if u.path == "/api/run":
                if JOB["running"]:
                    return self._send(409, {"error": tr("Es läuft bereits ein Auftrag", "A job is already running")})
                JOB.update(running=True, cancel=False, phase="Start", done=0, total=0, log=[], results=[], orbits=[],
                           started=datetime.now().isoformat(sep=" ", timespec="seconds"), finished=None,
                           report=None, error=None)
                threading.Thread(target=run_job, args=(body,), daemon=True).start()
                return self._send(200, {"ok": True})
            if u.path == "/api/cancel":
                JOB["cancel"] = True
                return self._send(200, {"ok": True})
            if u.path == "/api/open":
                p = body.get("path")
                if p and os.path.exists(p):
                    open_in_explorer(p if os.path.isdir(p) else os.path.dirname(p))
                return self._send(200, {"ok": True})
            if u.path == "/api/quit":
                self._send(200, {"ok": True})
                threading.Timer(0.3, lambda: os._exit(0)).start()
                return None
            return self._send(404, {"error": tr("unbekannt", "unknown")})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._send(500, {"error": str(e)})


def free_port(start=8765):
    for p in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return 0


def main():
    set_lang(load_config().get("lang") or "de")
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"BEV-Basisdaten-Tool {VERSION}: {url}")
    print(tr("Dieses Fenster offen lassen. Beenden: Button 'Beenden' im Dashboard oder Fenster schließen.",
             "Keep this window open. To quit: 'Quit' button in the dashboard or close this window."))
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
