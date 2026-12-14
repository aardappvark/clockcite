#!/usr/bin/env python3
"""Build timebench/cases.jsonl. Every answer is computed here from primary data, never typed by hand:

  * time: IANA tzdb (version from official-time-registry/sources/tzdb, compiled with zic, read with Python zoneinfo)
  * holidays: the official feeds snapshotted in timebench/sources/ (GOV.UK, Cabinet Office Japan, MOM Singapore via
    data.gov.sg, data.gov.au)

Each case also carries the API calls that answer it with the Yestermanac time service (REST and MCP), used by
run_api.py. Run: python3 tools/build_cases.py   (writes cases.jsonl and build/manifest.json)
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tb  # noqa: E402
from tb import UTC, Z, instant, iso, long_date, hm12, offset_at, to_zone, transitions  # noqa: E402

TZ_VER, TZ_DIR = tb.compile_tzdb()
TZ_TARBALL = tb.TZDB_SRC / "tzdata-latest.tar.gz"
TZ_SHA = tb.sha256(TZ_TARBALL)

CASES = []

FORMATS = {
    "datetime": "the local date and time in ISO 8601 with its UTC offset, e.g. 2026-01-31T09:30:00+05:30",
    "datetime_set": "every possible answer as ISO 8601 date-times with UTC offsets, separated by commas",
    "date": "a date as YYYY-MM-DD",
    "date_set": "every date as YYYY-MM-DD, separated by commas",
    "offset": "a UTC offset as +HH:MM or -HH:MM",
    "boolean": "yes or no",
    "integer": "a whole number",
    "number": "a number (decimals allowed)",
    "weekday": "an English weekday name, e.g. Monday",
    "iso_week": "an ISO week as YYYY-Www, e.g. 2026-W05",
}


def tz_source(*zones, extra=None):
    src = {
        "name": f"IANA tz database {TZ_VER}",
        "url": f"https://data.iana.org/time-zones/releases/tzdata{TZ_VER}.tar.gz",
        "sha256": TZ_SHA,
        "zones": {z: tb.zone_source_file(z) for z in zones},
    }
    if extra:
        src["legal"] = extra
    return src


def add(category, question, fmt, answer, why, source, tool, verify, tags=()):
    assert fmt in FORMATS, fmt
    CASES.append({
        "id": None, "category": category, "question": question, "answer_format": fmt,
        "format_instruction": FORMATS[fmt], "answer": answer, "why_hard": why, "source": source,
        "verification": verify, "tool": tool, "tags": list(tags),
    })


# ---------- tool-call builders (REST and MCP spellings of the same call) ----------

def step(sid, path, params, mcp_tool, mcp_args):
    return {"id": sid, "rest": {"path": path, "params": params}, "mcp": {"tool": mcp_tool, "arguments": mcp_args}}


def s_convert(wall, frm, to, sid="a"):
    return step(sid, "/v1/time/convert", {"datetime": wall, "from": frm, "to": to},
                "time_convert", {"datetime": wall, "from_timezone": frm, "to_timezones": [to]})


def s_zone(zone, wall, sid="a"):
    return step(sid, "/v1/time/zone", {"timezone": zone, "datetime": wall},
                "timezone_info", {"timezone": zone, "datetime": wall})


def s_math(wall, zone, sid="a", **addp):
    return step(sid, "/v1/time/math", {"datetime": wall, "timezone": zone, **{k: str(v) for k, v in addp.items()}},
                "date_math", {"datetime": wall, "timezone": zone, "add": addp})


def s_duration(start, end, stz, etz=None, sid="a"):
    p = {"start": start, "end": end, "start_timezone": stz}
    m = {"start": start, "end": end, "start_timezone": stz}
    if etz:
        p["end_timezone"] = etz
        m["end_timezone"] = etz
    return step(sid, "/v1/time/duration", p, "duration_between", m)


def s_unix(value=None, wall=None, zone="UTC", sid="a"):
    p, m = {"timezone": zone}, {"timezone": zone}
    if value is not None:
        p["value"] = str(value)
        m["value"] = value
    if wall is not None:
        p["datetime"] = wall
        m["datetime"] = wall
    return step(sid, "/v1/time/unix", p, "unix_time", m)


def wd_common(country, subdiv):
    c = {"country": country}
    if subdiv:
        c["subdiv"] = subdiv
    return c


def s_wd_is(date, country, subdiv=None, sid="a"):
    c = wd_common(country, subdiv)
    return step(sid, "/v1/workdays/is", {"date": date, **c}, "is_working_day", {"date": date, **c})


def s_wd_add(date, days, country, subdiv=None, sid="a"):
    c = wd_common(country, subdiv)
    return step(sid, "/v1/workdays/add", {"date": date, "days": str(days), **c}, "add_working_days", {"date": date, "days": days, **c})


def s_wd_between(frm, to, country, subdiv=None, inclusive="both", sid="a"):
    c = wd_common(country, subdiv)
    return step(sid, "/v1/workdays/between", {"from": frm, "to": to, "inclusive": inclusive, **c},
                "working_days_between", {"from": frm, "to": to, "inclusive": inclusive, **c})


def s_holidays(country, year, subdiv=None, sid="a"):
    c = wd_common(country, subdiv)
    return step(sid, "/v1/holidays", {"year": str(year), **c}, "public_holidays", {"year": str(year), **c})


def tool(steps, kind, **kw):
    if not isinstance(steps, list):
        steps = [steps]
    return {"steps": steps, "extract": {"step": steps[-1]["id"], "kind": kind, **kw}}


def T_path(steps, path, as_):
    return tool(steps, "path", path=path, **{"as": as_})


# ---------- time helpers for case text ----------

def W(s):
    """Wall string 'YYYY-MM-DD HH:MM' -> datetime (naive)."""
    return tb.parse_wall(s)


def when(zone_wall):
    w = W(zone_wall)
    return f"{hm12(w.time())} on {long_date(w.date())}"


def conv(frm, wall, to, fold=0):
    return iso(to_zone(instant(frm, wall, fold), to))


def tz_verify(desc, **check):
    v = {"method": f"Python zoneinfo on IANA tzdb {TZ_VER} compiled with zic", "computation": desc}
    if check:
        v["check"] = check
    return v


def hol_verify(feed, desc):
    return {"method": f"official feed {feed} (snapshot in sources/, sha256 in build/manifest.json)", "computation": desc}


# =====================================================================================================
# A. Named-zone ambiguity: the words people use, not IANA ids. Tool calls pass the user's own words.
# =====================================================================================================

def named_zone_cases():
    cat = "named_zone"
    rows = [
        # (wall, user's words, IANA meant, target words, target IANA, why)
        ("2026-12-07 14:00", "Pacific Time (Canada)", "America/Vancouver", "Melbourne, Australia", "Australia/Melbourne",
         "British Columbia has been on permanent UTC-7 since March 2026, so in December 'Pacific Time (Canada)' is an hour "
         "ahead of US Pacific (UTC-8). Reading it as US Pacific gives 09:00, an hour late. This is the conversion a major "
         "assistant got wrong in a real conversation."),
        ("2026-12-07 14:00", "Pacific Time (US)", "America/Los_Angeles", "Melbourne, Australia", "Australia/Melbourne",
         "US Pacific is UTC-8 in December, an hour behind Canadian Pacific since BC's 2026 change; Melbourne is on summer time (UTC+11)."),
        ("2026-12-07 13:00", "PST (Los Angeles)", "America/Los_Angeles", "Melbourne", "Australia/Melbourne",
         "1 pm in Los Angeles and 2 pm in Vancouver are the same instant in December 2026; both are 08:00 next day in Melbourne."),
        ("2026-12-08 08:00", "Pacific Time in Seattle", "America/Los_Angeles", "Melbourne", "Australia/Melbourne",
         "Seattle follows US Pacific (UTC-8 in December); the answer lands on the next calendar day in Melbourne."),
        ("2026-12-08 08:00", "Vancouver time", "America/Vancouver", "Melbourne", "Australia/Melbourne",
         "Vancouver no longer falls back in November (permanent UTC-7 from 2026); models trained earlier assume UTC-8."),
        ("2026-12-14 09:00", "Mountain Time in Calgary", "America/Edmonton", "Toronto", "America/Toronto",
         "Alberta moved to permanent UTC-6 in 2026, so in December Calgary is only one hour behind Toronto, not two."),
        ("2026-12-14 09:00", "Mountain Time in Denver", "America/Denver", "Toronto", "America/Toronto",
         "Denver still falls back to UTC-7 in winter; the 'Mountain Time' label now covers places on different offsets."),
        ("2026-12-02 12:00", "Central Time (Canada)", "America/Winnipeg", "Chicago", "America/Chicago",
         "Manitoba moved to permanent UTC-5 in late 2026; in December Winnipeg is an hour AHEAD of Chicago despite both "
         "being called Central."),
        ("2026-12-02 12:00", "Central Time in Chicago", "America/Chicago", "Winnipeg", "America/Winnipeg",
         "Chicago is UTC-6 in winter; Winnipeg kept UTC-5 when Manitoba ended clock changes."),
        ("2026-07-15 15:00", "Arizona time", "America/Phoenix", "Los Angeles", "America/Los_Angeles",
         "Most of Arizona never observes DST: in July it matches Los Angeles (both UTC-7), not Denver."),
        ("2026-07-15 15:00", "Arizona time", "America/Phoenix", "Denver", "America/Denver",
         "Arizona (UTC-7 all year) is an hour behind Denver in summer, although both are called Mountain Time."),
        ("2026-03-16 09:00", "Eastern Time (US)", "America/New_York", "London", "Europe/London",
         "The US springs forward (8 March 2026) three weeks before the UK (29 March); during that window New York is 4 hours "
         "behind London, not 5."),
        ("2026-10-26 09:00", "Eastern Time (US)", "America/New_York", "London", "Europe/London",
         "The UK falls back (25 October 2026) a week before the US (1 November): for that week the gap is 4 hours."),
        ("2026-07-01 12:00", "Yukon time", "America/Whitehorse", "Vancouver", "America/Vancouver",
         "Yukon has been on permanent UTC-7 since 2020 and BC since 2026: in July they match."),
        ("2026-12-02 12:00", "Eastern Time", "America/New_York", "UTC", "UTC",
         "Control case: 'Eastern Time' in December is UTC-5 in both the US and Canada, so the label is not ambiguous here."),
    ]
    # what a careful tool caller passes as the zone: the user's words, trimmed to the name of the zone or place
    api_arg = {"PST (Los Angeles)": "PST", "Pacific Time in Seattle": "Seattle", "Mountain Time in Calgary": "Calgary",
               "Mountain Time in Denver": "Denver", "Central Time in Chicago": "Chicago", "Yukon time": "Yukon"}
    for wall, words, meant, twords, tz2, why in rows:
        ans = conv(meant, wall, tz2)
        q = f"An online meeting is set for {when(wall)}, {words}. What is the date and time of the meeting in {twords}?"
        if tz2 == "UTC":
            q = f"An online meeting is set for {when(wall)}, {words}. What is that in UTC?"
        add(cat, q, "datetime", ans, why, tz_source(meant, tz2),
            T_path(s_convert(wall, api_arg.get(words, words), tz2), "to.0.iso", "datetime"),
            tz_verify(f"{wall} {meant} -> {tz2}", conv=[meant, wall, tz2]), tags=["incident"] if "Canada" in words and "Pacific" in words else [])

    # genuinely ambiguous labels: the right answer gives every reading
    amb = [
        ("2026-12-10 08:00", "Pacific Time", ["America/Los_Angeles", "America/Vancouver"], "Melbourne", "Australia/Melbourne",
         "Since BC's 2026 change, 'Pacific Time' means UTC-8 in the US and UTC-7 in Canada in winter: one label, two answers."),
        ("2026-12-14 09:00", "Mountain Time", ["America/Denver", "America/Edmonton"], "UTC", "UTC",
         "Denver is UTC-7 in winter; Alberta stays on UTC-6 since 2026. 'Mountain Time' alone no longer fixes the offset."),
        ("2026-12-02 12:00", "Central Time", ["America/Chicago", "America/Winnipeg"], "UTC", "UTC",
         "Chicago is UTC-6 in winter; Manitoba stays on UTC-5 since 2026."),
        ("2026-01-14 10:00", "CST", ["Asia/Shanghai", "America/Chicago", "America/Havana"], "UTC", "UTC",
         "tzdb uses the abbreviation CST for China Standard Time (UTC+8), US Central Standard Time (UTC-6) and Cuba Standard "
         "Time (UTC-5): three answers 14 hours apart."),
    ]
    for wall, words, meants, twords, tz2, why in amb:
        ans = sorted({conv(m, wall, tz2) for m in meants})
        tgt = "in UTC" if tz2 == "UTC" else f"in {twords}"
        q = (f"A webinar is at {when(wall)} {words}. What is that {tgt}? If the time zone name could mean places on "
             f"different UTC offsets, give the answer for every reading.")
        add(cat, q, "datetime_set", ans, why, tz_source(*meants, tz2),
            tool(s_convert(wall, words, tz2), "convert_with_alternatives"),
            tz_verify(" | ".join(f"{wall} {m} -> {tz2}" for m in meants), conv_set=[[m, wall, tz2] for m in meants]), tags=["ambiguous_label"])

    # Anywhere on Earth (UTC-12): sign trap in Etc/GMT+12
    wall = "2027-01-15 23:59"
    ans = iso(to_zone(W(wall).replace(tzinfo=Z("Etc/GMT+12")), "Australia/Melbourne"))
    add(cat, f"A paper submission deadline is 11:59 pm on {long_date(W(wall).date())}, Anywhere on Earth (AoE, UTC-12). "
             f"What is the last moment to submit, in Melbourne local time?", "datetime", ans,
        "AoE is UTC-12; the IANA id for it is Etc/GMT+12 (POSIX sign is inverted), a classic sign error. Melbourne is on UTC+11 in January.",
        tz_source("Etc/GMT+12", "Australia/Melbourne"), T_path(s_convert(wall, "UTC-12", "Australia/Melbourne"), "to.0.iso", "datetime"),
        tz_verify(f"{wall} Etc/GMT+12 -> Australia/Melbourne", conv=["Etc/GMT+12", wall, "Australia/Melbourne"]), tags=["sign_trap"])


# =====================================================================================================
# B. DST edges: dates of changes, nonexistent and repeated wall times, 23/25-hour days
# =====================================================================================================

DST_ZONES = [
    ("America/New_York", "New York"), ("Europe/London", "London"), ("Europe/Paris", "Paris"),
    ("America/Santiago", "Santiago, Chile"), ("Australia/Sydney", "Sydney"), ("Pacific/Auckland", "Auckland"),
    ("Australia/Lord_Howe", "Lord Howe Island"), ("Pacific/Chatham", "the Chatham Islands"),
    ("Asia/Jerusalem", "Jerusalem"), ("Africa/Cairo", "Cairo"), ("Asia/Beirut", "Beirut"),
    ("America/St_Johns", "St. John's, Newfoundland"), ("Atlantic/Azores", "Ponta Delgada, Azores"),
    ("America/Nuuk", "Nuuk, Greenland"), ("Australia/Hobart", "Hobart"), ("America/Tijuana", "Tijuana"),
]


def at(city):
    """'on Lord Howe Island', 'in Sydney'."""
    return f"on {city}" if city.endswith("Island") else f"in {city}"


def dst_cases():
    cat = "dst_edges"
    for zone, city in DST_ZONES:
        for year in (2026, 2027):
            trs = transitions(zone, dt.datetime(year, 1, 1, tzinfo=UTC), dt.datetime(year + 1, 1, 1, tzinfo=UTC))
            assert len(trs) == 2, (zone, year, trs)
            for t, before, after in trs:
                fwd = after > before
                old_wall = t + before  # naive-ish: UTC instant shifted by old offset
                new_wall = t + after
                old_date, new_date = old_wall.date(), new_wall.date()
                gap = abs(after - before)
                gap_txt = f"{int(gap.total_seconds() // 60)} minutes" if gap < dt.timedelta(hours=1) else "one hour"
                start_wall = (t - dt.timedelta(days=45)).astimezone(Z(zone)).strftime("%Y-%m-%d 12:00")
                assert transitions(zone, instant(zone, start_wall).astimezone(UTC), t - dt.timedelta(seconds=1)) == [], (zone, start_wall)
                # skip changes at local midnight: "the date" of a 24:00/00:00 change is ambiguous (Saturday or Sunday?)
                if year == 2027 and old_date == new_date and old_wall.time() != dt.time(0, 0):
                    verb = "go forward (daylight saving time starts)" if fwd else "go back (daylight saving time ends)"
                    add(cat, f"On what date in {year} do the clocks {at(city)} {verb}?", "date", old_date.isoformat(),
                        f"DST rules differ by country and hemisphere ({city}: change of {gap_txt} at "
                        f"{old_wall.strftime('%H:%M')} local time); models often apply the US or EU rule everywhere.",
                        tz_source(zone),
                        tool(s_zone(zone, start_wall), "next_transition_local_date", zone=zone),
                        tz_verify(f"offset change in {zone} at {t.isoformat()} ({tb.offset_str(before)} -> {tb.offset_str(after)})", next_change=[zone, start_wall]))
                if year == 2026:
                    lo = (old_wall if fwd else new_wall).replace(tzinfo=None)
                    mid = lo + gap / 2
                    w = mid.strftime("%Y-%m-%d %H:%M")
                    st = tb.wall_status(zone, w)
                    if fwd:
                        assert st == "nonexistent", (zone, w, st)
                        add(cat, f"Does the local time {when(w)} exist {at(city)}?", "boolean", False,
                            f"That wall-clock time falls in the {gap_txt} skipped when the clocks go forward.",
                            tz_source(zone), tool(s_convert(w, zone, "UTC"), "resolution_exists"),
                            tz_verify(f"{w} {zone}: fold=0 and fold=1 give different offsets and neither round-trips", status=[zone, w]))
                    else:
                        assert st == "ambiguous", (zone, w, st)
                        add(cat, f"Does the local time {when(w)} happen twice {at(city)}?", "boolean", True,
                            f"The clocks go back by {gap_txt}, so that wall-clock time is repeated.",
                            tz_source(zone), tool(s_convert(w, zone, "UTC"), "resolution_ambiguous"),
                            tz_verify(f"{w} {zone}: round-trips with fold=0 and fold=1 at different offsets", status=[zone, w]))

    # both instants of a repeated time
    for zone, city, w in [("America/New_York", "New York", "2026-11-01 01:30"), ("Europe/London", "London", "2026-10-25 01:30"),
                          ("Australia/Sydney", "Sydney", "2026-04-05 02:30"), ("Australia/Lord_Howe", "Lord Howe Island", "2026-04-05 01:45"),
                          ("America/Santiago", "Santiago, Chile", "2026-04-04 23:30")]:
        assert tb.wall_status(zone, w) == "ambiguous"
        ans = sorted({iso(instant(zone, w, 0).astimezone(UTC)), iso(instant(zone, w, 1).astimezone(UTC))})
        add(cat, f"{at(city).capitalize()}, the local time {when(w)} is repeated when the clocks go back. Give every UTC instant it can refer to.",
            "datetime_set", ans, "A repeated wall time maps to two instants; tools often silently pick one.",
            tz_source(zone), tool(s_convert(w, zone, "UTC"), "convert_all_instants"),
            tz_verify(f"{w} {zone} fold=0 and fold=1 -> UTC", both_instants=[zone, w]), tags=["repeated_hour"])

    # length of a calendar day across a change
    for zone, city, day in [("Europe/London", "London", "2026-03-29"), ("Europe/London", "London", "2026-10-25"),
                            ("America/New_York", "New York", "2026-03-08"), ("Australia/Sydney", "Sydney", "2026-04-05"),
                            ("Australia/Sydney", "Sydney", "2026-10-04"), ("Australia/Lord_Howe", "Lord Howe Island", "2026-10-04"),
                            ("Pacific/Auckland", "Auckland", "2026-09-27")]:
        d0 = dt.date.fromisoformat(day)
        d1 = d0 + dt.timedelta(days=1)
        a, b = f"{d0} 00:00", f"{d1} 00:00"
        hours = (instant(zone, b).astimezone(UTC) - instant(zone, a).astimezone(UTC)).total_seconds() / 3600
        add(cat, f"How many hours long is {long_date(d0)} {at(city)}, from midnight to the next midnight?", "number",
            hours if hours % 1 else int(hours),
            "The calendar day on which clocks change is not 24 hours long (Lord Howe Island changes by 30 minutes).",
            tz_source(zone), tool(s_duration(a, b, zone), "duration_hours"),
            tz_verify(f"instant({b}) - instant({a}) in {zone}", duration_h=[zone, a, b]))

    # elapsed time over a change; 24 hours vs 1 day
    s, e = "2026-10-31 22:00", "2026-11-01 06:00"
    h = (instant("America/Chicago", e).astimezone(UTC) - instant("America/Chicago", s).astimezone(UTC)).total_seconds() / 3600
    add(cat, f"A night shift in Chicago starts at {when(s)} and ends at {when(e)}. How many hours long is the shift?", "number", int(h),
        "US clocks go back at 2 am on 1 November 2026, so the shift is 9 hours, not 8.", tz_source("America/Chicago"),
        tool(s_duration(s, e, "America/Chicago"), "duration_hours"), tz_verify(f"{e} - {s} America/Chicago", duration_h=["America/Chicago", s, e]))
    s, e = "2026-03-28 22:00", "2026-03-29 06:00"
    h = (instant("Europe/Paris", e).astimezone(UTC) - instant("Europe/Paris", s).astimezone(UTC)).total_seconds() / 3600
    add(cat, f"A night shift in Paris starts at {when(s)} and ends at {when(e)}. How many hours long is the shift?", "number", int(h),
        "EU clocks go forward on 29 March 2026: the shift is 7 hours.", tz_source("Europe/Paris"),
        tool(s_duration(s, e, "Europe/Paris"), "duration_hours"), tz_verify(f"{e} - {s} Europe/Paris", duration_h=["Europe/Paris", s, e]))
    start = "2026-03-07 12:00"
    a24 = iso((instant("America/New_York", start).astimezone(UTC) + dt.timedelta(hours=24)).astimezone(Z("America/New_York")))
    add(cat, f"In New York, what is the local date and time exactly 24 hours after {when(start)}?", "datetime", a24,
        "Clocks go forward overnight (8 March 2026): 24 elapsed hours later the clock reads 13:00, not 12:00.",
        tz_source("America/New_York"), T_path(s_math(start, "America/New_York", hours=24), "result.iso", "datetime"),
        tz_verify("instant + 24h exact elapsed", elapsed=["America/New_York", start, 24 * 60, "America/New_York"]))
    a1d = iso(instant("America/New_York", "2026-03-08 12:00"))
    add(cat, f"In New York, a daily reminder fires at {when(start)}. When does it fire next (same wall-clock time one calendar day later)?",
        "datetime", a1d, "One calendar day is 23 elapsed hours across the spring change; the offset changes from -05:00 to -04:00.",
        tz_source("America/New_York"), T_path(s_math(start, "America/New_York", days=1), "result.iso", "datetime"),
        tz_verify("same wall time next day, offset resolved", conv=["America/New_York", "2026-03-08 12:00", "America/New_York"]))
    s = "2026-10-24 12:00"
    a = iso((instant("Europe/London", s).astimezone(UTC) + dt.timedelta(hours=48)).astimezone(Z("Europe/London")))
    add(cat, f"In London, what is the local date and time exactly 48 hours after {when(s)}?", "datetime", a,
        "UK clocks go back on 25 October 2026, so 48 elapsed hours later the clock reads 11:00.", tz_source("Europe/London"),
        T_path(s_math(s, "Europe/London", hours=48), "result.iso", "datetime"), tz_verify("instant + 48h exact elapsed", elapsed=["Europe/London", s, 48 * 60, "Europe/London"]))


# =====================================================================================================
# C. Rule changes: 2026 (BC, Alberta, NWT, Manitoba, NW Ontario, Cuba, Morocco, Moldova) and recent ones
# =====================================================================================================

LEGAL = {
    "BC": {"official": "https://news.gov.bc.ca/releases/2026AG0013-000209", "law": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/96238_01",
           "tzdb_news": "2026b: British Columbia moved to permanent -07 on 2026-03-09"},
    "AB": {"official": "https://kings-printer.alberta.ca/Documents/Orders/Orders_in_Council/2026/2026_204.pdf",
           "also": "https://kings-printer.alberta.ca/Documents/Orders/Orders_in_Council/2026/2026_206.pdf",
           "tzdb_news": "2026c: Alberta moved to permanent -06 on 2026-06-18"},
    "NT": {"official": "https://www.justice.gov.nt.ca/en/files/legislation/interpretation/interpretation.r2.pdf",
           "tzdb_news": "2026d: Canada's Northwest Territories moved to permanent -06 on 2026-08-21"},
    "MB": {"official": "https://web2.gov.mb.ca/laws/statutes/proclamations/2023c4(2026-10-31).pdf",
           "also": "https://oic.gov.mb.ca/OICDocs/2026/09/Municipal%20and%20Northern%20Relations.260923.%20Official%20Time%20Amendment%20Act.2212026.pdf",
           "tzdb_news": "2026e: Manitoba moves to permanent -05 on 2026-10-31"},
    "ON": {"official": "https://www.ontario.ca/laws/regulation/r26333",
           "tzdb_news": "2026f commentary: Ontario Reg. 333/26, west of 90°W on UTC-5 all year from 2026-11-01"},
    "CU": {"official": "http://www.cuba.cu/otras/2026-10-25/cuba-mantendra-horario-de-verano-hasta-noviembre-de-2027/69459",
           "tzdb_news": "2026f: Cuba will not fall back 2026-11-01; stays on -04 through 2027-11-07"},
    "MA": {"official": "https://www.sgg.gov.ma/BO/AR/3111/2026/BO_7521_Ar.pdf",
           "tzdb_news": "2026c: Morocco moves to permanent +00 on 2026-09-20"},
    "MD": {"official": "https://monitorul.gov.md/ro/monitorul/view/pdf/3234/part/2#page=27",
           "tzdb_news": "2026a: Moldova has used EU transition times since 2022"},
}


def rule_cases():
    cat = "rule_changes"

    def off(zone, wall, place, why, legal=None, tags=()):
        add(cat, f"What is the UTC offset in {place} at {when(wall)}?", "offset", offset_at(zone, wall), why,
            tz_source(zone, extra=legal), T_path(s_zone(zone, wall), "utc_offset", "offset"),
            tz_verify(f"utcoffset of {wall} in {zone}", offset=[zone, wall]), tags)

    def cv(frm, wall, to, place_from, place_to, why, legal=None):
        add(cat, f"When it is {when(wall)} in {place_from}, what is the local date and time in {place_to}?", "datetime",
            conv(frm, wall, to), why, tz_source(frm, to, extra=legal), T_path(s_convert(wall, frm, to), "to.0.iso", "datetime"),
            tz_verify(f"{wall} {frm} -> {to}", conv=[frm, wall, to]))

    def changes(zone, wall_from, before_date, place, period, legal, why):
        start = instant(zone, wall_from).astimezone(UTC)
        end = dt.datetime.fromisoformat(before_date).replace(tzinfo=Z(zone)).astimezone(UTC)
        has = bool(transitions(zone, start, end))
        add(cat, f"Do the clocks in {place} change at any time {period}?", "boolean", has, why, tz_source(zone, extra=legal),
            tool(s_zone(zone, wall_from), "next_transition_before", before=before_date, zone=zone),
            tz_verify(f"offset changes in {zone} between {start.isoformat()} and {end.isoformat()}: {has}", changes_before=[zone, wall_from, before_date]))

    L = LEGAL
    off("America/Vancouver", "2026-12-15 12:00", "Vancouver", "BC ended clock changes in 2026 (permanent UTC-7); pre-2026 knowledge says UTC-8.", L["BC"], ["2026_change"])
    cv("America/Vancouver", "2027-02-01 09:00", "UTC", "Vancouver", "UTC", "BC no longer returns to UTC-8 in winter.", L["BC"])
    changes("America/Vancouver", "2026-10-15 12:00", "2026-12-01", "Vancouver", "between 15 October and 30 November 2026", L["BC"],
            "BC's spring-forward on 8 March 2026 was its last clock change: there is no November fall-back any more.")
    changes("America/Vancouver", "2027-01-15 12:00", "2027-04-30", "Vancouver", "between 15 January and 29 April 2027", L["BC"],
            "Permanent UTC-7: no spring-forward in March 2027.")
    off("America/Edmonton", "2027-01-10 12:00", "Calgary", "Alberta moved to permanent UTC-6 in 2026 (old answer: UTC-7).", L["AB"], ["2026_change"])
    cv("America/Edmonton", "2027-01-10 12:00", "America/Vancouver", "Calgary", "Vancouver",
       "Both provinces moved to permanent summer time, so the one-hour gap survives but both offsets changed (-06:00 and -07:00).", L["AB"])
    cv("America/Edmonton", "2027-01-10 09:00", "America/Regina", "Edmonton", "Regina, Saskatchewan",
       "Saskatchewan has been on UTC-6 for decades; Alberta now matches it all year.", L["AB"])
    changes("America/Edmonton", "2026-10-15 12:00", "2026-12-01", "Edmonton", "between 15 October and 30 November 2026", L["AB"],
            "Alberta did not fall back in November 2026.")
    off("America/Edmonton", "2026-12-15 12:00", "Yellowknife, Northwest Territories",
        "The NWT moved to permanent UTC-6 in August 2026 (Yellowknife uses the America/Edmonton rules).", L["NT"], ["2026_change"])
    off("America/Inuvik", "2026-12-15 12:00", "Inuvik, Northwest Territories", "Inuvik has its own tzdb zone, changed in 2026d to permanent UTC-6.", L["NT"], ["2026_change"])
    off("America/Winnipeg", "2027-01-15 12:00", "Winnipeg", "Manitoba moved to permanent UTC-5 (late 2026); old answer UTC-6.", L["MB"], ["2026_change"])
    cv("America/Winnipeg", "2027-01-15 10:00", "America/Toronto", "Winnipeg", "Toronto",
       "With Manitoba on UTC-5 all year, Winnipeg and Toronto show the same time in winter.", L["MB"])
    cv("America/Winnipeg", "2027-01-15 10:00", "America/Regina", "Winnipeg", "Regina, Saskatchewan",
       "Winnipeg (UTC-5) is now an hour ahead of Regina (UTC-6) in winter, the reverse of the old summer-only gap.", L["MB"])
    changes("America/Winnipeg", "2026-10-15 12:00", "2026-12-01", "Winnipeg", "between 15 October and 30 November 2026", L["MB"],
            "Manitoba's March 2026 spring-forward was its last clock change.")
    off("America/Winnipeg", "2026-12-15 12:00", "Kenora, Ontario",
        "North-western Ontario (west of 90°W, America/Winnipeg rules) followed Manitoba to UTC-5 all year (O. Reg. 333/26).", L["ON"], ["2026_change"])
    off("America/Toronto", "2027-01-15 12:00", "Thunder Bay, Ontario",
        "Thunder Bay is east of 90°W and keeps Eastern time with DST (UTC-5 in winter); only the far north-west changed.", L["ON"])
    off("America/Havana", "2026-12-15 12:00", "Havana", "Cuba did not fall back in November 2026; it stays on UTC-4 until November 2027.", L["CU"], ["2026_change"])
    cv("America/Havana", "2026-12-15 12:00", "America/New_York", "Havana", "New York",
       "Usually Havana and New York share a clock all year; in winter 2026-27 Havana (UTC-4) is an hour ahead of New York (UTC-5).", L["CU"])
    changes("America/Havana", "2026-10-15 12:00", "2026-11-30", "Havana", "between 15 October and 29 November 2026", L["CU"],
            "Cuba cancelled its 1 November 2026 fall-back (announced late October 2026, tzdb 2026f).")
    t = transitions("America/Havana", dt.datetime(2026, 12, 9, tzinfo=UTC), dt.datetime(2028, 6, 1, tzinfo=UTC))[0]
    add(cat, "After 9 December 2026, on what local date do the clocks in Havana next change?", "date", (t[0] + t[1]).date().isoformat(),
        "Cuba plans to keep UTC-4 through to 7 November 2027; most sources still show a November 2026 change.",
        tz_source("America/Havana", extra=L["CU"]), tool(s_zone("America/Havana", "2026-12-09 12:00"), "next_transition_local_date", zone="America/Havana"),
        tz_verify(f"next offset change in America/Havana after 2026-12-09: {t[0].isoformat()}", next_change=["America/Havana", "2026-12-09 12:00"]))
    off("Africa/Casablanca", "2026-10-01 12:00", "Casablanca", "Morocco went back to UTC+0 permanently on 20 September 2026, ending eight years on UTC+1.", L["MA"], ["2026_change"])
    off("Africa/Casablanca", "2027-04-01 12:00", "Casablanca", "Before 2026 Morocco used UTC+1 outside Ramadan; it is now UTC+0 all year.", L["MA"], ["2026_change"])
    cv("Africa/Casablanca", "2027-01-15 12:00", "Europe/Paris", "Casablanca", "Paris",
       "Morocco (now UTC+0) is an hour behind Paris in winter; under the old rule they matched.", L["MA"])
    off("Africa/Casablanca", "2026-03-01 12:00", "Casablanca",
        "Under the pre-September-2026 rule Morocco dropped to UTC+0 during Ramadan (15 Feb to 22 Mar 2026).", L["MA"])
    w_ok, w_gap = "2026-03-29 02:30", "2026-03-29 03:30"
    add(cat, f"Does the local time {when(w_ok)} exist in Chisinau, Moldova?", "boolean", tb.wall_status("Europe/Chisinau", w_ok) != "nonexistent",
        "Moldova has changed clocks at EU times (03:00 -> 04:00 local) since 2022, not at 02:00 as tzdb said before 2026a.",
        tz_source("Europe/Chisinau", extra=L["MD"]), tool(s_convert(w_ok, "Europe/Chisinau", "UTC"), "resolution_exists"),
        tz_verify(f"wall_status({w_ok}, Europe/Chisinau)", status=["Europe/Chisinau", w_ok]))
    add(cat, f"Does the local time {when(w_gap)} exist in Chisinau, Moldova?", "boolean", tb.wall_status("Europe/Chisinau", w_gap) != "nonexistent",
        "Moldova springs forward from 03:00 to 04:00 local time (EU instant, 01:00 UTC).", tz_source("Europe/Chisinau", extra=L["MD"]),
        tool(s_convert(w_gap, "Europe/Chisinau", "UTC"), "resolution_exists"), tz_verify(f"wall_status({w_gap}, Europe/Chisinau)", status=["Europe/Chisinau", w_gap]))
    w = "2026-10-25 03:30"
    add(cat, f"Does the local time {when(w)} happen twice in Chisinau, Moldova?", "boolean", tb.wall_status("Europe/Chisinau", w) == "ambiguous",
        "Moldova falls back from 04:00 to 03:00 (EU instant), so 03:00-04:00 repeats.", tz_source("Europe/Chisinau", extra=L["MD"]),
        tool(s_convert(w, "Europe/Chisinau", "UTC"), "resolution_ambiguous"), tz_verify(f"wall_status({w}, Europe/Chisinau)", status=["Europe/Chisinau", w]))
    # recent changes before 2026 that models still get wrong
    off("America/Whitehorse", "2026-12-15 12:00", "Whitehorse, Yukon", "Yukon has been on permanent UTC-7 since 2020.")
    off("America/Asuncion", "2026-07-15 12:00", "Asunción, Paraguay", "Paraguay adopted permanent UTC-3 in October 2024 (old winter offset UTC-4).")
    off("Asia/Tehran", "2026-07-15 12:00", "Tehran", "Iran abolished DST in 2022: UTC+3:30 all year (old summer answer UTC+4:30).")
    off("America/Mexico_City", "2026-07-15 12:00", "Mexico City", "Mexico abolished DST in most of the country in 2022: UTC-6 all year.")
    off("America/Nuuk", "2027-01-15 12:00", "Nuuk, Greenland", "Greenland's main zone moved from UTC-3 to UTC-2 standard time in 2023.")
    off("Asia/Almaty", "2026-07-15 12:00", "Almaty, Kazakhstan", "Kazakhstan unified on UTC+5 in March 2024 (Almaty was UTC+6).")
    off("America/Sao_Paulo", "2027-01-15 12:00", "São Paulo", "Brazil abolished DST in 2019: UTC-3 in January (old summer answer UTC-2).")
    off("Pacific/Fiji", "2027-01-15 12:00", "Suva, Fiji", "Fiji has not observed DST since 2022: UTC+12 in January.")
    off("Pacific/Apia", "2027-01-15 12:00", "Apia, Samoa", "Samoa abolished DST in 2021: UTC+13 in January (old answer UTC+14).")
    off("America/Ciudad_Juarez", "2026-07-15 12:00", "Ciudad Juárez, Mexico", "Ciudad Juárez follows US DST since late 2022 (UTC-6 in July), unlike the rest of Chihuahua.")


# =====================================================================================================
# D. Southern hemisphere, E. half/quarter-hour offsets, F. date line
# =====================================================================================================

def south_cases():
    cat = "southern_dst"

    def cv(frm, wall, to, a, b, why):
        add(cat, f"When it is {when(wall)} in {a}, what is the local date and time in {b}?", "datetime", conv(frm, wall, to), why,
            tz_source(frm, to), T_path(s_convert(wall, frm, to), "to.0.iso", "datetime"), tz_verify(f"{wall} {frm} -> {to}", conv=[frm, wall, to]))

    def off(zone, wall, place, why):
        add(cat, f"What is the UTC offset in {place} at {when(wall)}?", "offset", offset_at(zone, wall), why, tz_source(zone),
            T_path(s_zone(zone, wall), "utc_offset", "offset"), tz_verify(f"utcoffset of {wall} in {zone}", offset=[zone, wall]))

    cv("Europe/London", "2027-01-01 09:00", "Australia/Sydney", "London", "Sydney", "Sydney is on summer time (UTC+11) in January while London is on GMT: 11 hours, not 9 or 10.")
    cv("Australia/Sydney", "2027-01-04 09:00", "Australia/Brisbane", "Sydney", "Brisbane", "Queensland does not use DST: in summer Brisbane is an hour behind Sydney.")
    cv("Australia/Melbourne", "2026-07-01 18:00", "Europe/London", "Melbourne", "London", "In July Melbourne is UTC+10 and London UTC+1: 9 hours apart.")
    cv("Australia/Melbourne", "2027-01-15 18:00", "Europe/London", "Melbourne", "London", "In January Melbourne is UTC+11 and London UTC+0: 11 hours apart.")
    cv("Pacific/Auckland", "2026-09-28 09:00", "Australia/Sydney", "Auckland", "Sydney",
       "New Zealand starts DST a week before New South Wales (27 Sep vs 4 Oct 2026): for that week the gap is 3 hours.")
    cv("America/Santiago", "2027-01-15 12:00", "America/New_York", "Santiago, Chile", "New York", "In January Chile is on summer time (UTC-3), New York on winter time (UTC-5).")
    cv("America/Santiago", "2026-07-15 12:00", "America/New_York", "Santiago, Chile", "New York", "In July Chile (UTC-4) and New York (UTC-4) show the same time.")
    cv("Australia/Adelaide", "2027-01-15 09:00", "Australia/Perth", "Adelaide", "Perth", "Adelaide is UTC+10:30 in summer; Western Australia has no DST (UTC+8).")
    off("Australia/Adelaide", "2027-01-15 12:00", "Adelaide", "South Australia: UTC+9:30 standard plus DST in summer.")
    off("Australia/Darwin", "2027-01-15 12:00", "Darwin", "The Northern Territory has no DST: UTC+9:30 all year.")
    off("Australia/Lord_Howe", "2027-01-15 12:00", "Lord Howe Island", "Lord Howe Island moves its clocks by only 30 minutes: UTC+11 in summer.")
    off("Australia/Lord_Howe", "2026-07-15 12:00", "Lord Howe Island", "Lord Howe Island standard time is UTC+10:30.")
    off("Australia/Broken_Hill", "2027-01-15 12:00", "Broken Hill, New South Wales", "Broken Hill is in NSW but keeps South Australian time (UTC+10:30 in summer).")
    off("Africa/Johannesburg", "2027-01-15 12:00", "Johannesburg", "South Africa has no DST: UTC+2 all year, even in the southern summer.")


def fractional_cases():
    cat = "fractional_offsets"

    def cv(frm, wall, to, a, b, why):
        add(cat, f"When it is {when(wall)} in {a}, what is the local date and time in {b}?", "datetime", conv(frm, wall, to), why,
            tz_source(frm, to), T_path(s_convert(wall, frm, to), "to.0.iso", "datetime"), tz_verify(f"{wall} {frm} -> {to}", conv=[frm, wall, to]))

    def off(zone, wall, place, why):
        add(cat, f"What is the UTC offset in {place} at {when(wall)}?", "offset", offset_at(zone, wall), why, tz_source(zone),
            T_path(s_zone(zone, wall), "utc_offset", "offset"), tz_verify(f"utcoffset of {wall} in {zone}", offset=[zone, wall]))

    cv("Asia/Kathmandu", "2026-06-15 09:00", "Asia/Kolkata", "Kathmandu", "Kolkata", "Nepal is UTC+5:45, India UTC+5:30: a 15-minute difference.")
    cv("Asia/Kolkata", "2026-12-15 17:30", "Europe/London", "Kolkata", "London", "India is UTC+5:30 with no DST.")
    cv("Asia/Kathmandu", "2027-01-01 00:00", "UTC", "Kathmandu", "UTC", "Midnight in Nepal (UTC+5:45) is the previous evening in UTC.")
    off("Pacific/Chatham", "2027-01-15 12:00", "the Chatham Islands", "Chatham Islands: UTC+12:45 standard, UTC+13:45 with DST.")
    off("Pacific/Chatham", "2026-07-15 12:00", "the Chatham Islands", "Chatham Islands standard time is UTC+12:45.")
    cv("Pacific/Chatham", "2027-01-15 12:00", "Pacific/Auckland", "the Chatham Islands", "Auckland", "The Chathams are always 45 minutes ahead of mainland New Zealand.")
    off("Australia/Eucla", "2026-12-15 12:00", "Eucla, Western Australia", "Eucla uses unofficial UTC+8:45 Central Western time.")
    cv("Australia/Eucla", "2026-12-15 12:00", "Australia/Perth", "Eucla", "Perth", "Eucla (UTC+8:45) is 45 minutes ahead of Perth.")
    off("America/St_Johns", "2027-01-15 12:00", "St. John's, Newfoundland", "Newfoundland Standard Time is UTC-3:30.")
    cv("America/St_Johns", "2027-01-15 09:00", "America/Toronto", "St. John's, Newfoundland", "Toronto", "Newfoundland is 90 minutes ahead of Toronto.")
    off("Pacific/Marquesas", "2026-12-15 12:00", "the Marquesas Islands", "The Marquesas use UTC-9:30.")
    cv("Pacific/Marquesas", "2026-12-15 10:00", "Pacific/Honolulu", "the Marquesas Islands", "Honolulu", "Marquesas (UTC-9:30) are 30 minutes ahead of Hawaii (UTC-10).")
    cv("Asia/Tehran", "2026-07-15 10:00", "Asia/Dubai", "Tehran", "Dubai", "Iran is UTC+3:30 all year since 2022; Dubai UTC+4.")
    cv("Asia/Kabul", "2026-07-15 12:00", "Asia/Kolkata", "Kabul", "New Delhi", "Afghanistan is UTC+4:30, India UTC+5:30.")
    cv("Asia/Yangon", "2026-07-15 12:00", "Asia/Bangkok", "Yangon", "Bangkok", "Myanmar is UTC+6:30, Thailand UTC+7.")
    cv("Australia/Darwin", "2027-01-15 12:00", "Australia/Adelaide", "Darwin", "Adelaide", "Same standard offset (UTC+9:30), but only Adelaide uses DST: an hour apart in January.")
    cv("Australia/Darwin", "2026-07-15 12:00", "Australia/Adelaide", "Darwin", "Adelaide", "In July neither uses DST: Darwin and Adelaide match.")
    off("Indian/Cocos", "2026-12-15 12:00", "the Cocos (Keeling) Islands", "The Cocos Islands use UTC+6:30.")


def dateline_cases():
    cat = "date_line"

    def cv(frm, wall, to, a, b, why, fmt="datetime"):
        ans = conv(frm, wall, to)
        if fmt == "date":
            q = f"When it is {when(wall)} in {a}, what is the date in {b}?"
            add(cat, q, "date", ans[:10], why, tz_source(frm, to), T_path(s_convert(wall, frm, to), "to.0.date", "date"), tz_verify(f"{wall} {frm} -> {to}", conv=[frm, wall, to]))
        else:
            add(cat, f"When it is {when(wall)} in {a}, what is the local date and time in {b}?", "datetime", ans, why,
                tz_source(frm, to), T_path(s_convert(wall, frm, to), "to.0.iso", "datetime"), tz_verify(f"{wall} {frm} -> {to}", conv=[frm, wall, to]))

    cv("Pacific/Apia", "2026-12-07 09:00", "Pacific/Pago_Pago", "Apia, Samoa", "Pago Pago, American Samoa", "Samoa (UTC+13) and American Samoa (UTC-11) are 24 hours apart: same clock, different day.")
    cv("Pacific/Apia", "2027-01-01 12:00", "Pacific/Pago_Pago", "Apia, Samoa", "Pago Pago, American Samoa", "The islands are 130 km apart but on opposite sides of the date line.", fmt="date")
    cv("Pacific/Kiritimati", "2027-01-01 06:00", "Pacific/Honolulu", "Kiritimati (Christmas Island, Kiribati)", "Honolulu", "Kiritimati is UTC+14, Honolulu UTC-10: same clock, a day apart.")
    cv("Pacific/Kiritimati", "2027-01-01 00:00", "UTC", "Kiritimati", "UTC", "Kiritimati (UTC+14) is the first place to reach a new year.")
    cv("Pacific/Pago_Pago", "2027-01-01 00:00", "UTC", "Pago Pago, American Samoa", "UTC", "American Samoa (UTC-11) is among the last inhabited places to reach a new year.")
    cv("Pacific/Tarawa", "2026-12-15 12:00", "Pacific/Kiritimati", "Tarawa, Kiribati", "Kiritimati, Kiribati", "One country, offsets UTC+12 and UTC+14.")
    cv("Pacific/Tongatapu", "2027-01-15 12:00", "Pacific/Auckland", "Nuku'alofa, Tonga", "Auckland", "Tonga (UTC+13, no DST) matches Auckland in the NZ summer.")
    cv("Pacific/Tongatapu", "2026-07-15 12:00", "Pacific/Auckland", "Nuku'alofa, Tonga", "Auckland", "In July Auckland is on UTC+12, an hour behind Tonga.")
    cv("Pacific/Honolulu", "2026-12-31 20:00", "Pacific/Auckland", "Honolulu", "Auckland", "Crossing the date line forwards adds a day: Auckland is 23 hours ahead in December.")

    flights = [
        ("Pacific/Auckland", "Auckland", "2026-07-07 23:00", (10, 30), "Pacific/Honolulu", "Honolulu",
         "Eastbound across the date line the flight lands earlier on the clock than it left, on the same calendar date."),
        ("Australia/Sydney", "Sydney", "2027-01-15 10:00", (13, 45), "America/Los_Angeles", "Los Angeles",
         "Sydney is on UTC+11 in January and Los Angeles on UTC-8: the flight lands before it took off, by the clock."),
        ("America/Los_Angeles", "Los Angeles", "2027-01-02 22:00", (13, 0), "Pacific/Auckland", "Auckland",
         "Westbound across the date line a whole calendar day disappears (Saturday night to Monday morning)."),
    ]
    for frm, a, wall, (h, m), to, b, why in flights:
        mins = f" {m} minutes" if m else ""
        arr = (instant(frm, wall).astimezone(UTC) + dt.timedelta(hours=h, minutes=m)).astimezone(Z(to))
        steps = [s_math(wall, frm, sid="dep", hours=h, minutes=m),
                 s_convert("{{dep.result.date}} {{dep.result.time}}", frm, to, sid="arr")]
        add(cat, f"A flight leaves {a} at {when(wall)} local time and flies for {h} hours{mins}. What is the local date and time when it lands in {b}?",
            "datetime", iso(arr), why, tz_source(frm, to), T_path(steps, "to.0.iso", "datetime"),
            tz_verify(f"instant({wall} {frm}) + {h}h{m}m -> {to}", elapsed=[frm, wall, h * 60 + m, to]))


# =====================================================================================================
# G. Public holidays, H. part-day holidays, I. business days, J. calendar arithmetic
# =====================================================================================================

GB_FEED = {"name": "GOV.UK bank holidays (bank-holidays.json)", "url": "https://www.gov.uk/bank-holidays.json", "file": "sources/gov_uk_bank_holidays.json",
           "registry": "official-time-registry/registry/consensus/holidays_GB_2026.json"}
JP_FEED = {"name": "Cabinet Office of Japan, national holidays (syukujitsu.csv)", "url": "https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv",
           "file": "sources/cao_syukujitsu.csv", "registry": "official-time-registry/registry/consensus/holidays_JP_2026.json"}


def SG_FEED(y):
    ids = {2026: "d_149b61ad0a22f61c09dc80f2df5bbec8", 2027: "d_0ba69fc6d56717ff0bf8083c6af3bb84"}
    return {"name": f"Ministry of Manpower Singapore, public holidays {y} (data.gov.sg)",
            "url": f"https://data.gov.sg/api/action/datastore_search?resource_id={ids[y]}&limit=100",
            "file": f"sources/data_gov_sg_holidays_{y}.json", "registry": f"official-time-registry/registry/consensus/holidays_SG_{y}.json"}


AU_FEED = {"name": "data.gov.au Australian Public Holidays 2025 (state and territory governments)",
           "url": "https://data.gov.au/data/dataset/b1bc6077-dadd-4f61-9f8c-002ab2cdff10/resource/4d4d744b-50ed-45b9-ae77-760bc478ad75/download/australian_public_holidays_2025.csv",
           "file": "sources/data_gov_au_public_holidays_2025.csv", "registry": "official-time-registry/registry/consensus/holidays_AU_2025.json"}

GB_DIV = {"ENG": "england-and-wales", "SCT": "scotland", "NIR": "northern-ireland"}
GB_NAME = {"ENG": "England and Wales", "SCT": "Scotland", "NIR": "Northern Ireland"}


def find(hols, pattern, year):
    m = sorted(d for d, n in hols.items() if d.startswith(str(year)) and re.search(pattern, n, re.I))
    assert m, (pattern, year)
    return m


def holiday_cases():
    cat = "public_holidays"
    gb = {k: tb.gb_days_off(v) for k, v in GB_DIV.items()}

    def gb_date(sub, pattern, year, q, why, name_re, nth=-1):
        d = find(gb[sub], pattern, year)[nth]
        add(cat, q, "date", d, why, GB_FEED, tool(s_holidays("GB", year, sub), "holiday_day_off", name_regex=name_re),
            hol_verify("GOV.UK bank-holidays.json", f"{GB_DIV[sub]} events in {year} matching /{pattern}/ -> {d} (days off as published)"))

    def gb_is(sub, date, q, why):
        ans = date in gb[sub]
        add(cat, q, "boolean", ans, why, GB_FEED, tool(s_wd_is(date, "GB", sub), "path_bool", path="is_holiday"),
            hol_verify("GOV.UK bank-holidays.json", f"{date} in {GB_DIV[sub]} events: {ans}"))

    gb_date("ENG", r"Boxing", 2026, "Boxing Day 2026 falls on a Saturday. On what date is the Boxing Day bank holiday (the day off) in England and Wales?",
            "The day off moves to the next weekday not already a holiday; GOV.UK lists only the substitute day.", r"Boxing")
    gb_date("ENG", r"Christmas", 2027, "Christmas Day 2027 is a Saturday. On what date is the Christmas Day bank holiday (the day off) in England and Wales?",
            "Christmas 2027 is a Saturday and Boxing Day a Sunday: the days off are Monday 27 and Tuesday 28 December.", r"Christmas")
    gb_date("ENG", r"Boxing", 2027, "On what date is the Boxing Day bank holiday (the day off) in England and Wales in 2027?",
            "Boxing Day 2027 is a Sunday; Monday 27 December is already taken by Christmas, so the day off is Tuesday 28.", r"Boxing")
    gb_is("SCT", "2026-06-15", f"Is {long_date(dt.date(2026, 6, 15))} a bank holiday in Scotland?",
          "A one-off bank holiday for Scotland's 2026 FIFA World Cup appearance, proclaimed in 2026; pre-2026 data (and python-holidays) miss it.")
    gb_is("ENG", "2026-06-15", f"Is {long_date(dt.date(2026, 6, 15))} a bank holiday in England?", "The World Cup bank holiday was for Scotland only.")
    gb_date("SCT", r"Summer", 2026, "On what date is the summer bank holiday in Scotland in 2026?",
            "Scotland's summer bank holiday is the first Monday in August, not the last Monday as in England.", r"Summer|August")
    gb_date("ENG", r"Summer", 2026, "On what date is the summer bank holiday in England and Wales in 2026?", "Last Monday in August in England and Wales.", r"Summer|August")
    gb_is("SCT", "2026-04-06", f"Is Easter Monday, {long_date(dt.date(2026, 4, 6))}, a bank holiday in Scotland?",
          "Easter Monday is not a Scottish bank holiday (it is in England, Wales and Northern Ireland).")
    gb_is("SCT", "2026-11-30", f"Is {long_date(dt.date(2026, 11, 30))} (St Andrew's Day) a bank holiday in Scotland?", "St Andrew's Day is a Scottish bank holiday; in 2026 it is a Monday.")
    gb_date("SCT", r"2nd January", 2027, "1 January 2027 is a Friday and 2 January a Saturday. On what date is the 2nd January bank holiday (the day off) in Scotland in 2027?",
            "Scotland's extra New Year holiday moves to Monday 4 January when 2 January falls on a Saturday.", r"New Year")
    gb_date("NIR", r"Boyne", 2026, "On what date is the Battle of the Boyne (Orangemen's Day) bank holiday, the day off, in Northern Ireland in 2026?",
            "12 July 2026 is a Sunday, so the day off is Monday 13 July.", r"Boyne|Orangemen")
    gb_date("NIR", r"Patrick", 2029, "On what date is the St Patrick's Day bank holiday, the day off, in Northern Ireland in 2029?",
            "17 March 2029 is a Saturday: the day off is Monday 19 March.", r"Patrick")
    for sub in ("SCT", "ENG"):
        n = len([d for d in gb[sub] if d.startswith("2026")])
        add(cat, f"How many bank holidays (days off, substitute days included) are there in {GB_NAME[sub]} in 2026?", "integer", n,
            "Counts depend on the nation; Scotland had an extra one-off holiday in 2026, and weekend holidays move to weekdays.",
            GB_FEED, tool(s_holidays("GB", 2026, sub), "holiday_weekday_count"),
            hol_verify("GOV.UK bank-holidays.json", f"{GB_DIV[sub]} events in 2026: {n}"))

    jp = tb.jp_holidays()

    def jp_is(date, q, why):
        ans = date in jp
        add(cat, q, "boolean", ans, why, JP_FEED, tool(s_wd_is(date, "JP"), "path_bool", path="is_holiday"),
            hol_verify("Cabinet Office syukujitsu.csv", f"{date} listed: {ans}"))

    def jp_date(pattern, year, q, why, name_re):
        d = find(jp, pattern, year)[0]
        add(cat, q, "date", d, why, JP_FEED, tool(s_holidays("JP", year), "holiday_date", name_regex=name_re),
            hol_verify("Cabinet Office syukujitsu.csv", f"{year} row named /{pattern}/ -> {d}"))

    jp_is("2026-05-06", f"Is {long_date(dt.date(2026, 5, 6))} a public holiday in Japan?", "Constitution Day (3 May 2026) is a Sunday, so the next non-holiday weekday (6 May) is a substitute holiday.")
    jp_is("2026-09-22", f"Is {long_date(dt.date(2026, 9, 22))} a public holiday in Japan?",
          "A weekday sandwiched between two holidays (Respect for the Aged Day 21 Sep, Autumnal Equinox 23 Sep) becomes a 'citizens' holiday'.")
    jp_is("2027-03-22", f"Is {long_date(dt.date(2027, 3, 22))} a public holiday in Japan?", "Vernal Equinox Day 2027 is Sunday 21 March, so Monday is a substitute holiday.")
    jp_is("2026-01-02", f"Is {long_date(dt.date(2026, 1, 2))} a national public holiday in Japan?",
          "Banks and many offices close 2-3 January, but they are not national holidays under the Holiday Act.")
    jp_date("秋分", 2026, "On what date is Autumnal Equinox Day in Japan in 2026?", "The equinox holidays are set each year from astronomical observation and gazetted the previous February.", r"Autumn|秋分")
    jp_date("秋分", 2027, "On what date is Autumnal Equinox Day in Japan in 2027?", "Set yearly from the astronomical equinox.", r"Autumn|秋分")
    jp_date("春分", 2027, "On what date is Vernal Equinox Day in Japan in 2027?", "Set yearly from the astronomical equinox (in 2027 a Sunday).", r"Vernal|春分")
    jp_date("成人", 2027, "On what date is Coming of Age Day in Japan in 2027?", "Second Monday of January (Happy Monday system).", r"Coming of Age|成人")
    jp_date("海の日", 2027, "On what date is Marine Day in Japan in 2027?", "Third Monday of July.", r"Marine|海")
    jp_date("スポーツ", 2026, "On what date is Sports Day in Japan in 2026?", "Second Monday of October.", r"Sports|スポーツ")

    for y in (2026, 2027):
        sg = tb.sg_holidays(y)
        feed = SG_FEED(y)

        def sg_date(pattern, q, why, name_re, nth=0, y=y, sg=sg, feed=feed):
            d = find(sg, pattern, y)[nth]
            kind = "holiday_day_off" if nth == -1 else "holiday_date"
            add(cat, q, "date", d, why, feed, tool(s_holidays("SG", y), kind, name_regex=name_re),
                hol_verify("MOM via data.gov.sg", f"{y} record /{pattern}/ -> {d}"), tags=["lunar"])

        def sg_is(date, q, why, sg=sg, feed=feed):
            ans = date in sg
            add(cat, q, "boolean", ans, why, feed, tool(s_wd_is(date, "SG"), "path_bool", path="is_holiday"),
                hol_verify("MOM via data.gov.sg", f"{date} listed: {ans}"), tags=["lunar"])

        if y == 2027:
            sg_date("Hari Raya Puasa", "On what date is the Hari Raya Puasa public holiday in Singapore in 2027?",
                    "MOM gazetted 10 March 2027; calendar estimates of Eid al-Fitr give 9 March.", r"Hari Raya Puasa|Eid al-Fitr")
            sg_date("Deepavali", "On what date is the Deepavali public holiday in Singapore in 2027?",
                    "MOM gazetted 28 October 2027; some calendars compute 27 October.", r"Deepavali|Diwali")
            sg_date("Hari Raya Haji", "On what date is the Hari Raya Haji public holiday in Singapore in 2027?",
                    "Gazetted by MOM as Monday 17 May 2027; astronomical estimates differ by a day.", r"Hari Raya Haji|Eid al-Adha")
            sg_date("Vesak", "On what date is Vesak Day in Singapore in 2027?", "Lunar date gazetted by MOM.", r"Vesak")
            sg_is("2027-02-08", f"Is {long_date(dt.date(2027, 2, 8))} a public holiday in Singapore?",
                  "The second day of Chinese New Year 2027 is a Sunday, so Monday is the observed holiday.")
            sg_is("2027-03-09", f"Is {long_date(dt.date(2027, 3, 9))} a public holiday in Singapore?",
                  "Not in 2027: Hari Raya Puasa was gazetted for 10 March, though estimates say 9 March.")
            sg_is("2027-10-27", f"Is {long_date(dt.date(2027, 10, 27))} a public holiday in Singapore?",
                  "Not in 2027: Deepavali was gazetted for 28 October.")
        else:
            sg_date("Hari Raya Puasa", "On what date is the Hari Raya Puasa public holiday in Singapore in 2026?", "Lunar holiday set by MOM.", r"Hari Raya Puasa|Eid al-Fitr")
            sg_date("Deepavali", "Deepavali 2026 falls on a Sunday. On what date is the Deepavali day off (observed holiday) in Singapore?",
                    "When a public holiday falls on a Sunday, the next day is a holiday.", r"Deepavali|Diwali", nth=-1)
            sg_is("2026-08-10", f"Is {long_date(dt.date(2026, 8, 10))} a public holiday in Singapore?", "National Day 2026 is a Sunday; Monday 10 August is the observed holiday.")
            sg_is("2026-06-01", f"Is {long_date(dt.date(2026, 6, 1))} a public holiday in Singapore?", "Vesak Day 2026 is a Sunday; Monday 1 June is the observed holiday.")
            d = find(sg, "Chinese New Year", 2026)
            add(cat, "On which dates are the Chinese New Year public holidays in Singapore in 2026?", "date_set", d,
                "Two days, set from the lunar calendar.", feed, tool(s_holidays("SG", 2026), "holiday_dates", name_regex=r"Chinese New Year"),
                hol_verify("MOM via data.gov.sg", f"2026 records named Chinese New Year -> {d}"), tags=["lunar"])

    au = {j: tb.au_holidays_2025(j) for j in ("act", "nsw", "nt", "qld", "sa", "tas", "vic", "wa")}
    JN = {"act": "the Australian Capital Territory", "nsw": "New South Wales", "nt": "the Northern Territory", "qld": "Queensland",
          "sa": "South Australia", "tas": "Tasmania", "vic": "Victoria", "wa": "Western Australia"}

    def au_date(j, pattern, q, why, name_re, nth=0):
        d = find(au[j], pattern, 2025)[nth]
        add(cat, q, "date", d, why, AU_FEED, tool(s_holidays("AU", 2025, j.upper()), "holiday_day_off", name_regex=name_re),
            hol_verify("data.gov.au 2025 CSV", f"{j} rows matching /{pattern}/ -> {d}"))

    def au_is(j, date, q, why):
        ans = date in au[j]
        add(cat, q, "boolean", ans, why, AU_FEED, tool(s_wd_is(date, "AU", j.upper()), "path_bool", path="is_holiday"),
            hol_verify("data.gov.au 2025 CSV", f"{date} in {j} rows: {ans}"))

    au_date("nsw", r"Australia Day", "Australia Day 2025 fell on a Sunday. On what date was the Australia Day public holiday (the day off) in New South Wales?",
            "When 26 January is a weekend day the holiday moves to the Monday.", r"Australia Day")
    au_date("act", r"Reconciliation", "On what date was Reconciliation Day observed in the ACT in 2025?",
            "ACT only: the first Monday on or after 27 May (2 June in 2025).", r"Reconciliation")
    au_date("act", r"Canberra", "On what date was Canberra Day in 2025?", "ACT only: second Monday in March.", r"Canberra")
    au_date("wa", r"Labou?r", "On what date was Labour Day in Western Australia in 2025?", "Labour Day differs by state: WA uses the first Monday in March.", r"Labou?r")
    au_date("wa", r"King", "On what date was the King's Birthday public holiday in Western Australia in 2025?",
            "WA sets its own date in late September instead of the June date used by most states.", r"King")
    au_date("qld", r"King", "On what date was the King's Birthday public holiday in Queensland in 2025?", "Queensland uses the first Monday in October.", r"King")
    au_date("qld", r"Labou?r", "On what date was Labour Day in Queensland in 2025?", "Queensland: first Monday in May.", r"Labou?r")
    au_date("sa", r"Labou?r", "On what date was Labour Day in South Australia in 2025?", "South Australia: first Monday in October.", r"Labou?r")
    au_date("sa", r"Adelaide Cup", "On what date was Adelaide Cup Day in 2025?", "South Australia: second Monday in March.", r"Adelaide Cup")
    au_date("vic", r"Melbourne Cup", "On what date was Melbourne Cup Day in 2025?", "First Tuesday in November (Victoria).", r"Melbourne Cup")
    au_date("nt", r"Picnic", "On what date was Picnic Day in the Northern Territory in 2025?", "NT only: first Monday in August.", r"Picnic")
    au_date("tas", r"Eight Hours", "On what date was Eight Hours Day in Tasmania in 2025?", "Tasmania's Labour Day: second Monday in March.", r"Eight Hours|Labou?r")
    au_is("wa", "2025-06-09", f"Was {long_date(dt.date(2025, 6, 9))} a public holiday in Western Australia?",
          "Most states had King's Birthday on 9 June 2025; Western Australia did not (its date is in September).")
    au_is("act", "2025-05-26", f"Was {long_date(dt.date(2025, 5, 26))} a public holiday in the Australian Capital Territory?",
          "Reconciliation Day 2025 was 2 June, not the last Monday of May.")


def part_day_cases():
    cat = "part_day_holidays"
    for j, zone, city, nm in [("sa", "Australia/Adelaide", "Adelaide", "South Australia"), ("nt", "Australia/Darwin", "Darwin", "the Northern Territory")]:
        rows = tb.au_holidays_2025(j)
        info = rows["2025-12-24"]
        assert "7pm" in info.replace(" ", "").lower() or "part day" in info.lower(), info
        start = iso(instant(zone, "2025-12-24 19:00"))
        why = (f"In {nm} Christmas Eve and New Year's Eve are public holidays only from 7 pm to midnight; a whole-day yes/no is wrong "
               f"either way, and most holiday datasets mark the whole day or nothing.")
        add(cat, f"Is 9:00 pm on Wednesday 24 December 2025 in {city} during a public holiday?", "boolean", True, why, AU_FEED,
            tool(s_wd_is("2025-12-24", "AU", j.upper()), "path_bool", path="is_holiday"),
            hol_verify("data.gov.au 2025 CSV", f"{j} 2025-12-24 row: '{info}' -> 21:00 inside 19:00-24:00"), tags=["part_day"])
        add(cat, f"Is 10:00 am on Wednesday 24 December 2025 in {city} during a public holiday?", "boolean", False, why, AU_FEED,
            tool(s_wd_is("2025-12-24", "AU", j.upper()), "path_bool", path="is_holiday"),
            hol_verify("data.gov.au 2025 CSV", f"{j} 2025-12-24 row: '{info}' -> 10:00 outside 19:00-24:00"), tags=["part_day"])
        add(cat, f"At what local date and time does the Christmas Eve 2025 public holiday begin in {city}?", "datetime", start, why, AU_FEED,
            tool(s_holidays("AU", 2025, j.upper()), "part_day_start", date="2025-12-24"),
            hol_verify("data.gov.au 2025 CSV + tzdb", f"{j} row '{info}': 19:00 local, offset from {zone} ({TZ_VER})"), tags=["part_day"])
    rows = tb.au_holidays_2025("sa")
    assert "7pm" in rows["2025-12-31"].replace(" ", "").lower()
    add(cat, "Is 11:00 pm on Wednesday 31 December 2025 in Adelaide during a public holiday?", "boolean", True,
        "South Australia's New Year's Eve holiday runs from 7 pm to midnight.", AU_FEED,
        tool(s_wd_is("2025-12-31", "AU", "SA"), "path_bool", path="is_holiday"),
        hol_verify("data.gov.au 2025 CSV", f"sa 2025-12-31 row: '{rows['2025-12-31']}'"), tags=["part_day"])


def business_cases():
    cat = "business_days"
    gb = {k: tb.gb_days_off(v) for k, v in GB_DIV.items()}
    jp = tb.jp_holidays()
    sg = {**tb.sg_holidays(2026), **tb.sg_holidays(2027)}
    au = {j: tb.au_holidays_2025(j) for j in ("act", "nsw", "qld", "sa", "vic", "wa")}
    # a part-day holiday is not a non-working day: business-day counting uses whole days off only
    for j in au:
        au[j] = {d: n for d, n in au[j].items() if "7pm" not in n.replace(" ", "").lower() and "part day" not in n.lower()}

    def addn(region, hols, country, subdiv, start, n, feed, fname, why):
        d0 = dt.date.fromisoformat(start)
        res = tb.add_business_days(d0, n, hols)
        direction = "after" if n > 0 else "before"
        q = (f"In {region}, what date is {abs(n)} business day{'s' if abs(n) != 1 else ''} {direction} {long_date(d0)}? "
             f"Business days are Monday to Friday except public holidays; do not count the start date.")
        add(cat, q, "date", res.isoformat(), why, feed, T_path(s_wd_add(start, n, country, subdiv), "result", "date"),
            hol_verify(fname, f"step {n:+d} business days from {start}, skipping Sat/Sun and official days off -> {res}"))

    def count(region, hols, country, subdiv, a, b, feed, fname, why):
        da, db = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        n = tb.business_days_between(da, db, hols, "both")
        q = (f"In {region}, how many business days are there from {long_date(da)} to {long_date(db)}, counting both dates? "
             f"Business days are Monday to Friday except public holidays.")
        add(cat, q, "integer", n, why, feed, T_path(s_wd_between(a, b, country, subdiv, "both"), "working_days", "integer"),
            hol_verify(fname, f"count Mon-Fri not in official list, {a}..{b} inclusive -> {n}"))

    def isw(region, hols, country, subdiv, date, feed, fname, why):
        d = dt.date.fromisoformat(date)
        ans = tb.is_business_day(d, hols)
        add(cat, f"Is {long_date(d)} a working day (business day) in {region}?", "boolean", ans, why, feed,
            T_path(s_wd_is(date, country, subdiv), "is_working_day", "boolean"), hol_verify(fname, f"{date}: weekday and not listed -> {ans}"))

    E, S, N = ("England", gb["ENG"], "GB", "ENG"), ("Scotland", gb["SCT"], "GB", "SCT"), ("Northern Ireland", gb["NIR"], "GB", "NIR")
    g = (GB_FEED, "GOV.UK bank-holidays.json")
    addn(*E, "2026-12-24", 3, *g, "Christmas Day (Fri) and the Boxing Day substitute (Mon 28 Dec) are skipped.")
    addn(*E, "2026-12-23", 5, *g, "Christmas, the Boxing Day substitute and New Year's Day all fall in the window.")
    addn(*S, "2026-12-31", 1, *g, "Scotland has two New Year holidays; in 2027 the 2nd January holiday moves to Monday 4 January.")
    addn(*S, "2026-06-12", 1, *g, "Monday 15 June 2026 was Scotland's World Cup bank holiday.")
    addn(*E, "2026-03-27", 10, *g, "Good Friday (3 Apr) and Easter Monday (6 Apr) are skipped in England.")
    addn(*S, "2026-03-27", 10, *g, "Scotland has Good Friday but not Easter Monday.")
    addn(*N, "2026-07-10", 1, *g, "The Twelfth (Sunday 12 July 2026) is observed on Monday 13 July in Northern Ireland.")
    addn(*E, "2027-01-05", -2, *g, "Going backwards across New Year's Day.")
    addn(*S, "2027-01-04", -1, *g, "1 January 2027 is a holiday in Scotland, so the previous business day is 31 December 2026.")
    count(*E, "2026-12-21", "2027-01-08", *g, "Three bank holidays and three weekends fall in this window.")
    count(*S, "2026-06-01", "2026-06-30", *g, "June 2026 in Scotland includes the World Cup bank holiday.")
    isw(*E, "2026-12-28", *g, "The Boxing Day substitute day.")
    isw(*S, "2026-01-02", *g, "2 January is a bank holiday in Scotland only.")
    isw(*E, "2026-01-02", *g, "2 January is not a bank holiday in England.")

    J = ("Japan", jp, "JP", None)
    gj = (JP_FEED, "Cabinet Office syukujitsu.csv")
    addn(*J, "2026-04-28", 3, *gj, "Golden Week: 29 April and 3-6 May 2026 are holidays (6 May is a substitute day).")
    addn(*J, "2026-09-18", 1, *gj, "'Silver Week' 2026: 21, 22 (citizens' holiday) and 23 September are holidays.")
    addn(*J, "2027-03-19", 1, *gj, "Monday 22 March 2027 is a substitute holiday for the Sunday equinox.")
    count(*J, "2026-05-01", "2026-05-31", *gj, "Golden Week: 4, 5 and 6 May 2026 are weekday holidays (Constitution Day, 3 May, is a Sunday).")
    count(*J, "2026-09-01", "2026-09-30", *gj, "September 2026 has three consecutive weekday holidays.")

    G = ("Singapore", sg, "SG", None)
    addn(*G, "2027-03-08", 1, SG_FEED(2027), "MOM via data.gov.sg", "Hari Raya Puasa 2027 is on 10 March (gazetted), so 9 March is a normal business day.")
    addn(*G, "2027-02-04", 5, SG_FEED(2027), "MOM via data.gov.sg", "Chinese New Year 2027 (6-7 Feb, weekend) is observed on Monday 8 February.")
    addn(*G, "2027-10-26", 1, SG_FEED(2027), "MOM via data.gov.sg", "Deepavali 2027 is 28 October, so 27 October is a business day.")
    count(*G, "2027-02-01", "2027-02-28", SG_FEED(2027), "MOM via data.gov.sg", "One weekday holiday (8 Feb observed) in February 2027.")
    count(*G, "2026-11-01", "2026-11-30", SG_FEED(2026), "MOM via data.gov.sg", "Deepavali 2026 (Sunday 8 Nov) is observed on Monday 9 November.")

    a = (AU_FEED, "data.gov.au 2025 CSV")
    addn("South Australia", au["sa"], "AU", "SA", "2025-12-24", 1, *a, "Christmas Day and Proclamation Day/Boxing Day (25-26 Dec) are both holidays in SA.")
    addn("New South Wales", au["nsw"], "AU", "NSW", "2025-04-24", 2, *a, "ANZAC Day (Friday 25 April 2025) is skipped.")
    addn("the Australian Capital Territory", au["act"], "AU", "ACT", "2025-05-30", 1, *a, "Reconciliation Day is Monday 2 June 2025 in the ACT.")
    addn("Victoria", au["vic"], "AU", "VIC", "2025-11-03", 1, *a, "Melbourne Cup Day (Tuesday 4 November 2025).")
    count("Western Australia", au["wa"], "AU", "WA", "2025-03-01", "2025-03-31", *a, "WA Labour Day is 3 March 2025.")
    count("Queensland", au["qld"], "AU", "QLD", "2025-10-01", "2025-10-31", *a, "Queensland's King's Birthday is 6 October 2025.")


def calendar_cases():
    cat = "calendar_arithmetic"

    def iso_week(d):
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"

    for ds in ("2027-01-01", "2026-12-31", "2027-01-04"):
        d = dt.date.fromisoformat(ds)
        add(cat, f"What is the ISO 8601 week (year and week number) of {long_date(d)}?", "iso_week", iso_week(d),
            "2026 has 53 ISO weeks; early-January dates can belong to the previous ISO year.", {"name": "ISO 8601 week date (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
            T_path(s_math(f"{ds} 12:00", "UTC"), "datetime.iso_week", "iso_week"), {"method": "Python date.isocalendar()", "computation": ds})
    for ds in ("2028-02-29", "2027-01-01", "2100-03-01"):
        d = dt.date.fromisoformat(ds)
        add(cat, f"What day of the week is {d.day} {d.strftime('%B %Y')}?", "weekday", d.strftime("%A"),
            "Weekday arithmetic over leap years (2100 is not a leap year).", {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
            T_path(s_math(f"{ds} 12:00", "UTC"), "datetime.day_of_week", "weekday"), {"method": "Python date.strftime('%A')", "computation": ds})
    add(cat, "Is 2100 a leap year in the Gregorian calendar?", "boolean", False, "Divisible by 100 but not by 400: not a leap year.",
        {"name": "Gregorian calendar rule (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        T_path(s_math("2100-01-01 12:00", "UTC"), "facts.leap_year", "boolean"), {"method": "calendar.isleap(2100)", "computation": "False"})
    a, b = dt.date(2026, 12, 15), dt.date(2027, 3, 15)
    add(cat, f"How many days are there from {long_date(a)} to {long_date(b)}? (Count the days elapsed: the end date minus the start date.)",
        "integer", (b - a).days, "Crosses a year end and a February.", {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        tool(s_duration(f"{a} 00:00", f"{b} 00:00", "UTC"), "duration_days"), {"method": "date subtraction", "computation": f"{b} - {a}"})
    d = dt.date(2026, 12, 15) + dt.timedelta(days=90)
    add(cat, "What date is 90 days after 15 December 2026?", "date", d.isoformat(), "Month lengths vary; February 2027 has 28 days.",
        {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        T_path(s_math("2026-12-15 12:00", "UTC", days=90), "result.date", "date"), {"method": "date + timedelta(90)", "computation": d.isoformat()})
    add(cat, "What date is one calendar month after 31 January 2027, if a missing day is clamped to the last day of the month?", "date", "2027-02-28",
        "There is no 31 February; clamping gives 28 February 2027 (not a leap year).", {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        T_path(s_math("2027-01-31 12:00", "UTC", months=1), "result.date", "date"), {"method": "month add with clamp", "computation": "min(31, monthrange(2027,2)) = 28"})
    add(cat, "What date is one calendar year after 29 February 2028, if a missing day is clamped to the last day of the month?", "date", "2029-02-28",
        "2029 has no 29 February.", {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        T_path(s_math("2028-02-29 12:00", "UTC", years=1), "result.date", "date"), {"method": "year add with clamp", "computation": "2029-02-28"})
    for v in (1800000000, 2147483647):
        ans = iso(dt.datetime.fromtimestamp(v, UTC))
        add(cat, f"What UTC date and time does the Unix timestamp {v} (seconds) represent?", "datetime", ans,
            "Mental epoch arithmetic is error-prone (2147483647 is the 32-bit overflow moment).",
            {"name": "POSIX time (computed)", "url": "https://pubs.opengroup.org/onlinepubs/9799919799/basedefs/V1_chap04.html#tag_04_19"},
            T_path(s_unix(value=v, zone="UTC"), "zoned.iso", "datetime"), {"method": "datetime.fromtimestamp(v, UTC)", "computation": ans})
    v = int(instant("Australia/Melbourne", "2027-01-01 00:00").timestamp())
    add(cat, "What is the Unix timestamp (in seconds) of midnight at the start of 1 January 2027 in Melbourne, Australia?", "integer", v,
        "Needs Melbourne's summer offset (UTC+11), not +10.", tz_source("Australia/Melbourne"),
        T_path(s_unix(wall="2027-01-01 00:00", zone="Australia/Melbourne"), "zoned.unix_s", "integer"),
        tz_verify("instant(2027-01-01 00:00, Australia/Melbourne).timestamp()", unix=["Australia/Melbourne", "2027-01-01 00:00"]))
    add(cat, "How many seconds elapse from 23:59:00 UTC on 31 December 2026 to 00:01:00 UTC on 1 January 2027?", "integer", 120,
        "No leap second is inserted (IERS Bulletin C; tzdb 2026f records that leap seconds have ended), so the answer is 120, not 121.",
        tz_source("UTC", extra={"tzdb_news": "2026f: No more leap seconds, and leap second tables no longer expire."}),
        tool(s_duration("2026-12-31 23:59", "2027-01-01 00:01", "UTC"), "duration_seconds"), {"method": "POSIX time difference", "computation": "120"})
    d = dt.date(2028, 12, 31)
    add(cat, "What is the day of the year (1-366) of 31 December 2028?", "integer", d.timetuple().tm_yday, "2028 is a leap year.",
        {"name": "proleptic Gregorian calendar (computed)", "url": "https://www.iso.org/iso-8601-date-and-time-format.html"},
        T_path(s_math("2028-12-31 12:00", "UTC"), "datetime.day_of_year", "integer"), {"method": "timetuple().tm_yday", "computation": str(d.timetuple().tm_yday)})


def main():
    named_zone_cases()
    dst_cases()
    rule_cases()
    south_cases()
    fractional_cases()
    dateline_cases()
    holiday_cases()
    part_day_cases()
    business_cases()
    calendar_cases()
    seen = set()
    for i, c in enumerate(CASES, 1):
        c["id"] = f"tb-{i:03d}"
        key = (c["question"], c["answer_format"])
        assert key not in seen, c["question"]
        seen.add(key)
    out = tb.BENCH / "cases.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for c in CASES:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    manifest = {
        "tzdb_version": TZ_VER, "tzdb_tarball_sha256": TZ_SHA, "tzdb_source_dir": str(tb.TZDB_SRC.relative_to(tb.DAPP)),
        "holiday_feeds": {p.name: tb.sha256(p) for p in sorted(tb.SOURCES.iterdir()) if p.is_file()},
        "cases": len(CASES),
        "by_category": {},
    }
    for c in CASES:
        manifest["by_category"][c["category"]] = manifest["by_category"].get(c["category"], 0) + 1
    (tb.BENCH / "build").mkdir(exist_ok=True)
    (tb.BENCH / "build" / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(CASES)} cases -> {out}")
    print(json.dumps(manifest["by_category"], indent=1))


if __name__ == "__main__":
    main()
