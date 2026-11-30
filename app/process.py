"""Entpacken (gzip + Hatanaka), Zusammenführen und Zuschneiden von RINEX-3-Beobachtungsdateien."""
from __future__ import annotations

import gzip
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from i18n import tr
from rinex import header_label, parse_epoch_v3, read_header

TOOL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN_DIR = os.path.join(TOOL_DIR, "bin")
PROG = "BEV-Basisdaten-Tool"


def find_exe(name: str) -> str | None:
    cand = os.path.join(BIN_DIR, name + (".exe" if os.name == "nt" else ""))
    if os.path.isfile(cand):
        return cand
    return shutil.which(name)


def _no_window():
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def decompress(gz_path: str, out_rnx: str) -> str:
    """*.crx.gz / *.rnx.gz / *.crx -> unkomprimierte RINEX-Datei."""
    if os.path.exists(out_rnx) and os.path.getsize(out_rnx) > 0:
        return out_rnx
    os.makedirs(os.path.dirname(out_rnx), exist_ok=True)
    tmp_in = out_rnx + ".in.tmp"
    tmp_out = out_rnx + ".tmp"
    try:
        if gz_path.lower().endswith(".gz"):
            with gzip.open(gz_path, "rb") as src, open(tmp_in, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            inner = gz_path[:-3]
        else:
            shutil.copyfile(gz_path, tmp_in)
            inner = gz_path
        with open(tmp_in, "rb") as fh:
            is_crx = b"COMPACT RINEX" in fh.read(200).upper() or inner.lower().endswith((".crx", "d"))
        if is_crx:
            exe = find_exe("crx2rnx")
            if not exe:
                raise RuntimeError(tr("crx2rnx nicht gefunden (bin\\crx2rnx.exe fehlt)",
                                      "crx2rnx not found (bin\\crx2rnx.exe missing)"))
            with open(tmp_in, "rb") as src, open(tmp_out, "wb") as dst:
                res = subprocess.run([exe], stdin=src, stdout=dst, stderr=subprocess.PIPE, **_no_window())
            if res.returncode not in (0, 2):
                raise RuntimeError(tr("crx2rnx-Fehler: ", "crx2rnx error: ") + res.stderr.decode("latin-1", "replace").strip()[:500])
            os.replace(tmp_out, out_rnx)
        else:
            os.replace(tmp_in, out_rnx)
    finally:
        for p in (tmp_in, tmp_out):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    return out_rnx


# --------------------------------------------------------------------------------------
# Header-Hilfen
# --------------------------------------------------------------------------------------

def hline(content: str, label: str) -> str:
    return f"{content[:60]:<60}{label}"


def fmt_time_line(t: datetime, tsys: str, label: str) -> str:
    sec = t.second + t.microsecond / 1e6
    return hline(f"{t.year:6d}{t.month:6d}{t.day:6d}{t.hour:6d}{t.minute:6d}{sec:13.7f}{tsys:>8s}", label)


def obs_types_v3(hdr):
    """{sys: [codes]} und Reihenfolge der Systeme."""
    types = {}
    order = []
    cur = None
    for line in hdr:
        if header_label(line) != "SYS / # / OBS TYPES":
            continue
        if line[0] != " ":
            cur = line[0]
            order.append(cur)
            types[cur] = []
        if cur is None:
            continue
        types[cur].extend(line[7:58].split())
    return types, order


def obs_type_lines(types, order):
    out = []
    for s in order:
        codes = types[s]
        chunks = [codes[i:i + 13] for i in range(0, len(codes), 13)] or [[]]
        for i, ch in enumerate(chunks):
            head = f"{s}  {len(codes):3d}" if i == 0 else "      "
            out.append(hline(head + "".join(f" {c:3s}" for c in ch), "SYS / # / OBS TYPES"))
    return out


def glonass_slots(hdr):
    slots = {}
    for line in hdr:
        if header_label(line) == "GLONASS SLOT / FRQ #":
            body = line[4:60]
            for i in range(0, len(body) - 6, 7):
                sat = body[i:i + 3].strip()
                frq = body[i + 4:i + 6].strip()
                if sat and frq:
                    try:
                        slots[sat] = int(frq)
                    except ValueError:
                        pass
    return slots


def glonass_slot_lines(slots):
    items = sorted(slots.items())
    out = []
    chunks = [items[i:i + 8] for i in range(0, len(items), 8)] or [[]]
    for i, ch in enumerate(chunks):
        head = f"{len(items):3d} " if i == 0 else "    "
        out.append(hline(head + "".join(f"{s:3s} {f:2d} " for s, f in ch), "GLONASS SLOT / FRQ #"))
    return out


def header_value(hdr, label, a=0, b=60):
    for line in hdr:
        if header_label(line) == label:
            return line[a:b].strip()
    return ""


# --------------------------------------------------------------------------------------
# Merge
# --------------------------------------------------------------------------------------

def merge_rinex3(inputs, output, t_start: datetime | None = None, t_end: datetime | None = None,
                 log=print, extra_comments=()):
    """Fügt RINEX-3-Beobachtungsdateien (zeitlich sortiert) zu einer Datei zusammen.

    - Header der ersten Datei, Beobachtungstypen als Vereinigung aller Dateien
    - Epochen außerhalb [t_start, t_end] werden verworfen, doppelte Epochen übersprungen
    - Ereignis-Records (Flag 2-6) werden nicht übernommen
    Rückgabe: dict mit Statistik
    """
    headers = []
    for p in inputs:
        hdr, nb = read_header(p)
        ver = float(hdr[0][:9])
        if ver < 3:
            raise ValueError(f"{os.path.basename(p)}: RINEX {ver} – " + tr("Merge erwartet RINEX 3", "merge requires RINEX 3"))
        headers.append((p, hdr, nb))

    # Vereinigte Beobachtungstypen
    union, order = obs_types_v3(headers[0][1])
    union = {k: list(v) for k, v in union.items()}
    slots = {}
    warnings = []
    ref = headers[0][1]
    for p, hdr, _nb in headers:
        t, o = obs_types_v3(hdr)
        for s in o:
            if s not in union:
                union[s] = []
                order.append(s)
            for c in t[s]:
                if c not in union[s]:
                    union[s].append(c)
        slots.update(glonass_slots(hdr))
        for lab, a, b in (("MARKER NAME", 0, 60), ("ANT # / TYPE", 20, 40), ("ANTENNA: DELTA H/E/N", 0, 42),
                          ("APPROX POSITION XYZ", 0, 42)):
            if header_value(hdr, lab, a, b) != header_value(ref, lab, a, b):
                warnings.append(f"{os.path.basename(p)}: '{lab}' " + tr("weicht von der ersten Datei ab", "differs from the first file")
                                + f" ({header_value(hdr, lab, a, b)!r} " + tr("statt", "instead of")
                                + f" {header_value(ref, lab, a, b)!r})")

    tsys = header_value(ref, "TIME OF FIRST OBS", 48, 51) or "GPS"
    tmp = output + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    n_ep = 0
    first_t = last_t = None
    per_file = []
    with open(tmp, "w", encoding="ascii", errors="replace", newline="\n") as out:
        header_pos = None
        body_lines = []
        for p, hdr, nb in headers:
            ftypes, _ = obs_types_v3(hdr)
            remap = {}
            for s, codes in ftypes.items():
                if codes != union[s]:
                    remap[s] = [codes.index(c) if c in codes else None for c in union[s]]
            kept = 0
            with open(p, "r", encoding="ascii", errors="replace") as fh:
                fh.seek(nb)
                lines = iter(fh)
                for line in lines:
                    if not line.startswith(">"):
                        continue
                    ep = parse_epoch_v3(line)
                    if ep is None:
                        try:
                            n = int(line[32:35])
                        except ValueError:
                            n = 0
                        for _ in range(n):
                            next(lines, None)
                        continue
                    t, flag, n = ep
                    sats = [next(lines, "") for _ in range(n)]
                    if flag > 1:
                        continue
                    if (t_start and t < t_start) or (t_end and t > t_end):
                        continue
                    if last_t is not None and t <= last_t:
                        continue
                    if header_pos is None:
                        header_pos = True
                        first_t = t
                    body_lines.append(line.rstrip("\r\n") + "\n")
                    for sl in sats:
                        sl = sl.rstrip("\r\n")
                        if remap and sl[:1] in remap:
                            idx = remap[sl[:1]]
                            fields = [sl[3 + 16 * i: 3 + 16 * (i + 1)] for i in range(len(ftypes[sl[0]]))]
                            sl = sl[:3] + "".join(
                                (fields[i] if i is not None and i < len(fields) else "").ljust(16)
                                for i in idx).rstrip()
                        body_lines.append(sl + "\n")
                    last_t = t
                    n_ep += 1
                    kept += 1
                    if len(body_lines) > 200000:
                        _flush(out, body_lines)
            per_file.append((os.path.basename(p), kept))
        # Header wird erst danach geschrieben (TIME OF FIRST/LAST OBS bekannt)
        _flush(out, body_lines)

    if n_ep == 0:
        os.remove(tmp)
        raise ValueError(tr("Keine Epochen im gewünschten Zeitfenster gefunden", "No epochs found in the requested time window"))

    # Header bauen
    new_hdr = []
    obs_done = glo_done = False
    for line in ref:
        lab = header_label(line)
        if lab in ("SYS / # / OBS TYPES",):
            if not obs_done:
                new_hdr.extend(obs_type_lines(union, order))
                obs_done = True
            continue
        if lab == "GLONASS SLOT / FRQ #":
            if not glo_done and slots:
                new_hdr.extend(glonass_slot_lines(slots))
                glo_done = True
            continue
        if lab in ("TIME OF LAST OBS", "# OF SATELLITES", "PRN / # OF OBS", "END OF HEADER"):
            continue
        if lab == "TIME OF FIRST OBS":
            new_hdr.append(fmt_time_line(first_t, tsys, "TIME OF FIRST OBS"))
            new_hdr.append(fmt_time_line(last_t, tsys, "TIME OF LAST OBS"))
            continue
        if lab == "PGM / RUN BY / DATE" and not any(PROG in x for x in new_hdr):
            new_hdr.append(line)
            now = datetime.now(timezone.utc)
            new_hdr.append(hline(f"{PROG:<20s}{'':<20s}{now:%Y%m%d %H%M%S} UTC", "COMMENT"))
            new_hdr.append(hline(f"Merged from {len(inputs)} BEV/APOS files", "COMMENT"))
            for c in extra_comments:
                new_hdr.append(hline(str(c), "COMMENT"))
            continue
        new_hdr.append(line.rstrip("\r\n"))
    new_hdr.append(hline("", "END OF HEADER"))

    with open(output + ".part", "w", encoding="ascii", errors="replace", newline="\n") as out, \
            open(tmp, "r", encoding="ascii", errors="replace") as body:
        out.write("\n".join(new_hdr) + "\n")
        shutil.copyfileobj(body, out, 1 << 20)
    os.remove(tmp)
    os.replace(output + ".part", output)
    return {"epochs": n_ep, "first": first_t, "last": last_t, "files": per_file, "warnings": warnings,
            "obs_types_changed": any(obs_types_v3(h)[0] != union for _p, h, _n in headers)}


def _flush(out, body_lines):
    out.writelines(body_lines)
    body_lines.clear()


def long_name(station_9: str, t0: datetime, t1: datetime, product: str) -> str:
    """RINEX-3-Langname für die zusammengeführte Datei."""
    dur = (t1 - t0).total_seconds()
    minutes = int(-(-dur // 60)) or 1
    if minutes < 60:
        per = f"{minutes:02d}M"
    elif minutes < 24 * 60:
        per = f"{-(-minutes // 60):02d}H"
    else:
        per = f"{-(-minutes // 1440):02d}D"
    return f"{station_9}_R_{t0.year}{t0.timetuple().tm_yday:03d}{t0.hour:02d}{t0.minute:02d}_{per}_{product}_MO.rnx"


def verify_rinex3(path: str, interval: float | None = None):
    """Prüft Sortierung, Duplikate und Lücken der Ausgabedatei."""
    from rinex import scan_file
    info = scan_file(path, full_scan=True)
    issues = []
    if info.error:
        issues.append(info.error)
    times = []
    with open(path, "rb") as fh:
        for raw in fh:
            if raw[:1] == b">":
                ep = parse_epoch_v3(raw)
                if ep and ep[1] <= 1:
                    times.append(ep[0])
    unsorted = sum(1 for a, b in zip(times, times[1:]) if b <= a)
    if unsorted:
        issues.append(f"{unsorted} " + tr("Epochen nicht aufsteigend/doppelt", "epochs not ascending/duplicate"))
    return info, issues
