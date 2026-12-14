"""Shared helpers for TimeBench: tz data loading (IANA tzdb compiled with zic), official holiday feeds, formatting.

Every answer in cases.jsonl is computed by these helpers, never typed by hand.
Python 3.9+ (zoneinfo). No third-party packages.
"""
import csv
import datetime as dt
import hashlib
import json
import os
import subprocess
import zoneinfo
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
DAPP = BENCH.parent
TZDB_SRC = Path(os.environ.get("TIMEBENCH_TZDB_SRC", DAPP / "official-time-registry" / "sources" / "tzdb"))
TZ_FILES = ["africa", "antarctica", "asia", "australasia", "europe", "northamerica", "southamerica", "etcetera", "backward"]
SOURCES = BENCH / "sources"
UTC = dt.timezone.utc


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tzdb_version():
    return (TZDB_SRC / "version").read_text().strip()


def compile_tzdb():
    """Compile the IANA source files with zic into build/zoneinfo-<version> and point zoneinfo at it (only)."""
    ver = tzdb_version()
    out = BENCH / "build" / f"zoneinfo-{ver}"
    marker = out / ".compiled"
    if not marker.exists():
        out.mkdir(parents=True, exist_ok=True)
        subprocess.run(["zic", "-d", str(out)] + [str(TZDB_SRC / f) for f in TZ_FILES], check=True)
        marker.write_text(ver)
    zoneinfo.reset_tzpath([str(out)])
    zoneinfo.ZoneInfo.clear_cache()
    return ver, out


_ZONE_FILE = None


def zone_source_file(name):
    """Which tzdb source file defines a Zone (following one Link)."""
    global _ZONE_FILE
    if _ZONE_FILE is None:
        _ZONE_FILE, links = {}, {}
        for f in TZ_FILES:
            for line in (TZDB_SRC / f).read_text(encoding="utf-8").splitlines():
                p = line.split()
                if len(p) >= 2 and p[0] == "Zone":
                    _ZONE_FILE[p[1]] = f
                elif len(p) >= 3 and p[0] == "Link":
                    links[p[2]] = (p[1], f)
        for alias, (target, f) in links.items():
            _ZONE_FILE.setdefault(alias, f"{f} (Link {alias} -> {target}, defined in {_ZONE_FILE.get(target, '?')})")
    return _ZONE_FILE.get(name, "?")


# ---------- time ----------

def Z(name):
    return zoneinfo.ZoneInfo(name)


def parse_wall(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M")


def wall_status(zone, wall_str):
    """unique | ambiguous | nonexistent for a wall-clock time in a zone."""
    w = parse_wall(wall_str)
    a, b = w.replace(tzinfo=Z(zone), fold=0), w.replace(tzinfo=Z(zone), fold=1)
    if a.utcoffset() == b.utcoffset():
        return "unique"
    # nonexistent if neither reading round-trips to the same wall time
    back = a.astimezone(UTC).astimezone(Z(zone)).replace(tzinfo=None)
    return "ambiguous" if back == w else "nonexistent"


def instant(zone, wall_str, fold=0):
    st = wall_status(zone, wall_str)
    if st == "nonexistent":
        raise ValueError(f"{wall_str} does not exist in {zone}")
    return parse_wall(wall_str).replace(tzinfo=Z(zone), fold=fold)


def iso(d):
    s = d.isoformat(timespec="seconds")
    return s


def to_zone(d, zone):
    return d.astimezone(Z(zone))


def offset_str(td):
    m = int(td.total_seconds() // 60)
    sign = "+" if m >= 0 else "-"
    m = abs(m)
    return f"{sign}{m // 60:02d}:{m % 60:02d}"


def offset_at(zone, wall_str):
    return offset_str(instant(zone, wall_str).utcoffset())


def transitions(zone, start_utc, end_utc, step_minutes=15):
    """Offset changes between two UTC datetimes: [(utc_instant, before, after)], exact to the second."""
    tz = Z(zone)
    out = []
    t = start_utc
    prev = t.astimezone(tz).utcoffset()
    step = dt.timedelta(minutes=step_minutes)
    while t < end_utc:
        n = min(t + step, end_utc)
        o = n.astimezone(tz).utcoffset()
        if o != prev:
            lo, hi = t, n  # binary search to the second
            while (hi - lo) > dt.timedelta(seconds=1):
                mid = lo + (hi - lo) / 2
                if mid.astimezone(tz).utcoffset() == prev:
                    lo = mid
                else:
                    hi = mid
            hi = hi.replace(microsecond=0)
            out.append((hi, prev, o))
            prev = o
        t = n
    return out


def weekday_name(d):
    return d.strftime("%A")


def long_date(date):
    """'Monday 7 December 2026' (no leading zero, portable)."""
    return f"{date.strftime('%A')} {date.day} {date.strftime('%B %Y')}"


def hm12(t):
    h, m = t.hour, t.minute
    suffix = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    if h == 0 and m == 0:
        return "midnight"
    if h == 12 and m == 0:
        return "noon"
    return f"{h12}:{m:02d} {suffix}" if m else f"{h12} {suffix}"


# ---------- official holiday feeds (raw files in sources/) ----------

def gb_days_off(division):
    """GOV.UK bank-holidays.json: the days off (substitute days included) for england-and-wales | scotland | northern-ireland."""
    d = json.loads((SOURCES / "gov_uk_bank_holidays.json").read_text(encoding="utf-8"))
    return {e["date"]: e["title"] for e in d[division]["events"]}


def jp_holidays():
    rows = (SOURCES / "cao_syukujitsu.csv").read_bytes().decode("shift_jis").splitlines()
    out = {}
    for r in csv.reader(rows):
        try:
            out[dt.datetime.strptime(r[0], "%Y/%m/%d").date().isoformat()] = r[1]
        except (ValueError, IndexError):
            continue
    return out


def sg_holidays(year):
    d = json.loads((SOURCES / f"data_gov_sg_holidays_{year}.json").read_text(encoding="utf-8"))
    return {r["date"]: r["holiday"] for r in d["result"]["records"]}


def au_holidays_2025(jur):
    out = {}
    with open(SOURCES / "data_gov_au_public_holidays_2025.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["Jurisdiction"].lower() == jur.lower() and r["Date"].strip():
                out[dt.datetime.strptime(r["Date"], "%Y%m%d").date().isoformat()] = r["Holiday Name"]
    return out


def is_business_day(date, holidays, weekend=(5, 6)):
    return date.weekday() not in weekend and date.isoformat() not in holidays


def add_business_days(date, n, holidays):
    step = 1 if n > 0 else -1
    left = abs(n)
    d = date
    while left:
        d += dt.timedelta(days=step)
        if is_business_day(d, holidays):
            left -= 1
    return d


def business_days_between(a, b, holidays, inclusive="both"):
    """Count business days from a to b; inclusive = both | start (a counted, b not)."""
    end = b if inclusive == "both" else b - dt.timedelta(days=1)
    n, d = 0, a
    while d <= end:
        n += is_business_day(d, holidays)
        d += dt.timedelta(days=1)
    return n
