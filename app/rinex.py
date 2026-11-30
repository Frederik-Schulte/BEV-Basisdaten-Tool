"""RINEX-Hilfsfunktionen: Header lesen, Beobachtungszeitraum bestimmen.

Unterstützt RINEX 2.x und 3.x/4.x Beobachtungsdateien (unkomprimiert).
Alle Zeiten werden als naive datetime im Zeitsystem der Datei (i. d. R. GPS-Zeit) geführt.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta

from i18n import tr

OBS_EXT_RE = re.compile(r"\.(\d\d[oO]|rnx|RNX|obs|OBS)$")
_R2_EPOCH = re.compile(
    rb"^ ([ \d]\d) ([ \d]\d) ([ \d]\d) ([ \d]\d) ([ \d]\d) ([ \d]\d\.\d{7})  ([0-6])([ \d]{3})"
)


def is_obs_file(name: str) -> bool:
    """Beobachtungsdatei nach Dateiendung (xxO, .rnx mit _MO/_GO..., .obs)."""
    low = name.lower()
    if low.endswith((".crx", ".crx.gz", ".gz", ".zip")):
        return False
    if re.search(r"\.\d\d[o]$", low):
        return True
    if low.endswith(".rnx"):
        return bool(re.search(r"_[a-z]o\.rnx$", low)) or "_" not in low
    return low.endswith(".obs")


@dataclass
class RinexInfo:
    path: str
    name: str
    group: str
    size: int
    version: float = 0.0
    marker: str = ""
    receiver: str = ""
    antenna: str = ""
    approx_xyz: list = field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    interval: float | None = None
    time_system: str = "GPS"
    first: datetime | None = None
    last: datetime | None = None
    n_epochs: int = 0
    gaps: list = field(default_factory=list)  # [(von, bis, sekunden)]
    sats: list = field(default_factory=list)  # beobachtete Satelliten (RINEX 3)
    systems: list = field(default_factory=list)
    error: str = ""

    def to_json(self):
        d = asdict(self)
        for k in ("first", "last"):
            d[k] = d[k].isoformat(sep=" ") if d[k] else None
        d["gaps"] = [(a.isoformat(sep=" "), b.isoformat(sep=" "), s) for a, b, s in self.gaps]
        d["duration_s"] = (self.last - self.first).total_seconds() if self.first and self.last else None
        return d


def _dt(y, mo, d, h, mi, sec) -> datetime:
    sec = float(sec)
    whole = int(math.floor(sec))
    micro = int(round((sec - whole) * 1e6))
    if micro >= 1_000_000:
        whole += 1
        micro -= 1_000_000
    return datetime(int(y), int(mo), int(d), int(h), int(mi)) + timedelta(seconds=whole, microseconds=micro)


def parse_epoch_v3(line: bytes | str):
    """'> 2026  8 28  6 24 58.0000000  0  3 ...' -> (datetime, flag, n)"""
    if isinstance(line, bytes):
        line = line.decode("ascii", "replace")
    if not line.startswith(">") or len(line) < 35:
        return None
    try:
        t = _dt(line[2:6], line[7:9], line[10:12], line[13:15], line[16:18], line[18:29])
        flag = int(line[31])
        n = int(line[32:35])
        return t, flag, n
    except (ValueError, IndexError):
        return None


def parse_epoch_v2(line: bytes):
    if isinstance(line, str):
        line = line.encode("ascii", "replace")
    m = _R2_EPOCH.match(line)
    if not m:
        return None
    yy, mo, d, h, mi, s, flag, n = (x.decode() for x in m.groups())
    y = int(yy)
    y += 2000 if y < 80 else 1900
    try:
        return _dt(y, mo, d, h, mi, s), int(flag), int(n)
    except ValueError:
        return None


def xyz_to_latlon(x, y, z):
    """ECEF (GRS80) -> geogr. Breite/Länge in Grad."""
    a = 6378137.0
    f = 1 / 298.257222101
    e2 = f * (2 - f)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    if p < 1:
        return None, None
    lat = math.atan2(z, p * (1 - e2))
    for _ in range(6):
        n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n
        lat = math.atan2(z, p * (1 - e2 * n / (n + h)))
    return math.degrees(lat), math.degrees(lon)


def read_header(path: str):
    """Liefert (Headerzeilen als Liste, Anzahl Bytes bis inkl. END OF HEADER)."""
    lines = []
    nbytes = 0
    with open(path, "rb") as fh:
        for raw in fh:
            nbytes += len(raw)
            line = raw.decode("ascii", "replace").rstrip("\r\n")
            lines.append(line)
            if line[60:].strip().startswith("END OF HEADER"):
                return lines, nbytes
            if len(lines) > 5000:
                break
    raise ValueError(tr("Kein 'END OF HEADER' gefunden – keine gültige RINEX-Datei?",
                        "No 'END OF HEADER' found – not a valid RINEX file?"))


def header_label(line: str) -> str:
    return line[60:].strip()


def scan_file(path: str, group: str | None = None, full_scan: bool = True) -> RinexInfo:
    info = RinexInfo(path=path, name=os.path.basename(path),
                     group=group or os.path.basename(os.path.dirname(path)),
                     size=os.path.getsize(path))
    try:
        hdr, hdr_bytes = read_header(path)
    except Exception as exc:  # noqa: BLE001
        info.error = str(exc)
        return info

    for line in hdr:
        lab = header_label(line)
        if lab == "RINEX VERSION / TYPE":
            try:
                info.version = float(line[:9])
            except ValueError:
                pass
            if "OBSERVATION" not in line[20:40].upper():
                info.error = tr("Keine Beobachtungsdatei (RINEX-Typ: %s)",
                                "Not an observation file (RINEX type: %s)") % line[20:40].strip()
        elif lab == "MARKER NAME":
            info.marker = line[:60].strip()
        elif lab == "REC # / TYPE / VERS":
            info.receiver = line[20:40].strip()
        elif lab == "ANT # / TYPE":
            info.antenna = line[20:40].strip()
        elif lab == "APPROX POSITION XYZ":
            try:
                info.approx_xyz = [float(line[0:14]), float(line[14:28]), float(line[28:42])]
            except ValueError:
                pass
        elif lab == "INTERVAL":
            try:
                info.interval = float(line[:10])
            except ValueError:
                pass
        elif lab == "TIME OF FIRST OBS":
            ts = line[48:51].strip()
            if ts:
                info.time_system = ts
    if info.error:
        return info
    info.systems = sorted({ln[0] for ln in hdr if header_label(ln) == "SYS / # / OBS TYPES" and ln[0] != " "})
    if info.approx_xyz and any(abs(v) > 1 for v in info.approx_xyz):
        info.lat, info.lon = xyz_to_latlon(*info.approx_xyz)

    parse = parse_epoch_v3 if info.version >= 3 else parse_epoch_v2
    times = []
    if full_scan:
        with open(path, "rb") as fh:
            fh.seek(hdr_bytes)
            if info.version >= 3:
                sats = set()
                for raw in fh:
                    if raw[:1] == b">":
                        ep = parse(raw)
                        if ep and ep[1] <= 1:
                            times.append(ep[0])
                    else:
                        sats.add(raw[:3])
                info.sats = sorted(x.decode("ascii", "replace").replace(" ", "0") for x in sats
                                   if len(x) == 3 and x[:1].isalpha() and x[1:].strip().isdigit())
            else:
                for raw in fh:
                    if raw[:1] == b" " and raw[3:4] == b" " and len(raw) > 30:
                        ep = parse(raw)
                        if ep and ep[1] <= 1:
                            times.append(ep[0])
    else:
        times = _first_last_quick(path, hdr_bytes, parse, info.version)

    if not times:
        info.error = tr("Keine Beobachtungsepochen gefunden", "No observation epochs found")
        return info
    times.sort()
    info.first, info.last = times[0], times[-1]
    info.n_epochs = len(times) if full_scan else 0
    if full_scan and len(times) > 2:
        dts = [(times[i + 1] - times[i]).total_seconds() for i in range(len(times) - 1)]
        if not info.interval:
            info.interval = sorted(dts)[len(dts) // 2]
        lim = max(2.5 * (info.interval or 1), 5)
        for i, d in enumerate(dts):
            if d > lim:
                info.gaps.append((times[i], times[i + 1], d))
    return info


def _first_last_quick(path, hdr_bytes, parse, version):
    out = []
    with open(path, "rb") as fh:
        fh.seek(hdr_bytes)
        for raw in fh:
            ep = parse(raw) if (raw[:1] == b">" or version < 3) else None
            if ep and ep[1] <= 1:
                out.append(ep[0])
                break
        size = os.path.getsize(path)
        block = 1 << 20
        pos = size
        while pos > hdr_bytes:
            start = max(hdr_bytes, pos - block)
            fh.seek(start)
            chunk = fh.read(pos - start + 400)
            for raw in reversed(chunk.split(b"\n")[1:]):
                ep = parse(raw) if (raw[:1] == b">" or version < 3) else None
                if ep and ep[1] <= 1:
                    out.append(ep[0])
                    return out
            pos = start
    return out


def collect_obs_files(paths):
    """Expandiert Dateien/Ordner (rekursiv) zu einer sortierten Liste von Beobachtungsdateien."""
    found = []
    for p in paths:
        p = p.strip().strip('"')
        if not p:
            continue
        if os.path.isdir(p):
            for root, _dirs, files in os.walk(p):
                for f in files:
                    if is_obs_file(f):
                        found.append(os.path.join(root, f))
        elif os.path.isfile(p):
            found.append(p)
    seen = set()
    uniq = []
    for f in found:
        k = os.path.normcase(os.path.abspath(f))
        if k not in seen:
            seen.add(k)
            uniq.append(os.path.abspath(f))
    return sorted(uniq)
