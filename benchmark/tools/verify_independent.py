#!/usr/bin/env python3
"""Second, independent check of cases.jsonl (not the pass that produced the answers).

Time: re-derives every case that carries verification.check with the C library's tz code (time.mktime/localtime with
TZ=<zone>) reading the operating system's compiled zoneinfo, instead of Python zoneinfo on our own zic build. Reports
the system tz version so a mismatch is visible.
Holidays: re-parses the official feeds and compares them with official-time-registry's consensus files (a separate
pipeline that fetched the same feeds independently).

Exit code 1 on any disagreement.
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tb  # noqa: E402

SYS_TZ = Path("/usr/share/zoneinfo/+VERSION")


def set_tz(zone):
    os.environ["TZ"] = zone
    time.tzset()


def local(zone, ts):
    set_tz(zone)
    t = time.localtime(ts)
    return dt.datetime(*t[:6]), t.tm_gmtoff


def iso_of(wall, gmtoff):
    sign = "+" if gmtoff >= 0 else "-"
    m = abs(gmtoff) // 60
    return f"{wall.isoformat(timespec='seconds')}{sign}{m // 60:02d}:{m % 60:02d}"


def instants_for_wall(zone, wall_str):
    """All UTC seconds (minute grid) whose local wall time in `zone` equals wall_str, via libc. Groups runs."""
    w = dt.datetime.strptime(wall_str, "%Y-%m-%d %H:%M")
    guess = int((w - dt.datetime(1970, 1, 1)).total_seconds())
    hits = []
    for k in range(-16 * 60, 16 * 60 + 1):
        ts = guess + k * 60
        lw, _ = local(zone, ts)
        if lw == w:
            hits.append(ts)
    return hits


def unique_instant(zone, wall_str):
    h = instants_for_wall(zone, wall_str)
    assert len(h) == 1, (zone, wall_str, h)
    return h[0]


def check_case(c):
    ck = c["verification"].get("check")
    if not ck:
        return None
    if "conv" in ck:
        frm, wall, to = ck["conv"]
        ts = unique_instant(frm, wall)
        got = iso_of(*local(to, ts))
        if c["answer_format"] == "date":
            got = got[:10]
        return got == c["answer"], got
    if "conv_set" in ck:
        got = sorted({iso_of(*local(to, unique_instant(frm, wall))) for frm, wall, to in ck["conv_set"]})
        return got == sorted(c["answer"]), got
    if "offset" in ck:
        zone, wall = ck["offset"]
        _, off = local(zone, unique_instant(zone, wall))
        got = iso_of(dt.datetime(2000, 1, 1), off)[-6:]
        return got == c["answer"], got
    if "status" in ck:
        zone, wall = ck["status"]
        n = len(instants_for_wall(zone, wall))
        got = {0: "nonexistent", 1: "unique", 2: "ambiguous"}.get(n, f"{n} hits")
        expect = c["answer"]
        if "exist" in c["question"] and "happen twice" not in c["question"]:
            return (got != "nonexistent") == expect, got
        return (got == "ambiguous") == expect, got
    if "elapsed" in ck:
        frm, wall, minutes, to = ck["elapsed"]
        got = iso_of(*local(to, unique_instant(frm, wall) + minutes * 60))
        return got == c["answer"], got
    if "duration_h" in ck:
        zone, a, b = ck["duration_h"]
        h = (unique_instant(zone, b) - unique_instant(zone, a)) / 3600
        return h == c["answer"], h
    if "unix" in ck:
        zone, wall = ck["unix"]
        got = unique_instant(zone, wall)
        return got == c["answer"], got
    if "both_instants" in ck:
        zone, wall = ck["both_instants"]
        hits = instants_for_wall(zone, wall)
        got = sorted({iso_of(*local("UTC", ts)) for ts in hits})
        return got == sorted(c["answer"]), got
    if "next_change" in ck or "changes_before" in ck:
        zone, wall = (ck.get("next_change") or ck["changes_before"])[:2]
        ts = unique_instant(zone, wall)
        _, off0 = local(zone, ts)
        limit = ts + 3 * 366 * 86400
        if "changes_before" in ck:
            bd = dt.datetime.strptime(ck["changes_before"][2] + " 00:00", "%Y-%m-%d %H:%M")
            limit = min(instants_for_wall(zone, bd.strftime("%Y-%m-%d %H:%M")) or [limit])
        t = ts
        while t < limit:  # hourly scan, then minute refine
            if local(zone, t + 3600)[1] != off0:
                break
            t += 3600
        if "changes_before" in ck:
            got = t < limit and local(zone, min(t + 3600, limit))[1] != off0
            return got == c["answer"], got
        while local(zone, t + 60)[1] == off0:
            t += 60
        got = local(zone, t)[0].date().isoformat()  # wall date just before the change
        return got == c["answer"], got
    return None


def consensus_candidates(path, region):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    firm, loose = set(), set()
    for e in d["regions"][region]:
        v = e["verdict"]
        if v in ("agreed", "resolved_by_rank"):
            firm.add(e["date"])
        elif v == "date_differs":
            firm.add(e["official"]["date"])
        elif v == "observed_shift":
            loose.update([e["date"], e.get("pair", e["date"])])
    return firm, firm | loose


def main():
    cases = [json.loads(l) for l in open(tb.BENCH / "cases.jsonl", encoding="utf-8")]
    sys_ver = SYS_TZ.read_text().strip() if SYS_TZ.exists() else "unknown"
    print(f"libc check against system zoneinfo {sys_ver} (cases built with tzdb {tb.tzdb_version()})")
    bad, n = [], 0
    for c in cases:
        r = check_case(c)
        if r is None:
            continue
        n += 1
        ok, got = r
        if not ok:
            bad.append((c["id"], c["answer"], got))
    print(f"time: {n} cases re-derived with libc, {len(bad)} disagreements")
    for b in bad:
        print("  DISAGREE", *b)

    reg = tb.DAPP / "official-time-registry" / "registry" / "consensus"
    hol_bad = []
    checks = [
        ("GB ENG 2026", {d for d in tb.gb_days_off("england-and-wales") if d.startswith("2026")}, reg / "holidays_GB_2026.json", "ENG"),
        ("GB SCT 2026", {d for d in tb.gb_days_off("scotland") if d.startswith("2026")}, reg / "holidays_GB_2026.json", "SCT"),
        ("GB NIR 2026", {d for d in tb.gb_days_off("northern-ireland") if d.startswith("2026")}, reg / "holidays_GB_2026.json", "NIR"),
        ("JP 2026", {d for d in tb.jp_holidays() if d.startswith("2026")}, reg / "holidays_JP_2026.json", "national"),
        ("SG 2026", set(tb.sg_holidays(2026)), reg / "holidays_SG_2026.json", "national"),
        ("SG 2027", set(tb.sg_holidays(2027)), reg / "holidays_SG_2027.json", "national"),
        ("AU ACT 2025", set(tb.au_holidays_2025("act")), reg / "holidays_AU_2025.json", "ACT"),
        ("AU NSW 2025", set(tb.au_holidays_2025("nsw")), reg / "holidays_AU_2025.json", "NSW"),
    ]
    for name, feed, path, region in checks:
        firm, cand = consensus_candidates(path, region)
        missing = sorted(feed - cand)
        extra = sorted(firm - feed)
        status = "ok" if not missing and not extra else "MISMATCH"
        print(f"holidays {name}: feed {len(feed)} dates vs registry consensus -> {status}"
              + (f" (feed-only {missing}, registry-only {extra})" if status != "ok" else ""))
        if status != "ok":
            hol_bad.append(name)
    sys.exit(1 if bad or hol_bad else 0)


if __name__ == "__main__":
    main()
