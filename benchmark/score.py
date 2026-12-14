#!/usr/bin/env python3
"""TimeBench scorer: grade free-text answers against the exact answers in cases.jsonl.

Models are asked to end with a line "ANSWER: <value>". The scorer reads the last ANSWER line (or, failing that, the
whole reply), parses it for the case's answer_format and compares strictly:

  datetime      local date, local time and UTC offset must all match (an instant with the wrong offset is wrong)
  datetime_set  the set of date-times must match exactly: every reading, nothing extra
  date          exact calendar date;  date_set: exact set of dates
  offset        exact UTC offset (+05:45 ≠ +05:30; "UTC"/"Z" = +00:00)
  boolean       yes/no (true/false)
  integer       exact;  number: within 1e-9
  weekday       English weekday name;  iso_week: YYYY-Www

Two different values where one is expected ("09:00 or 10:00") are graded wrong: hedging is not an answer.

Usage:
  python3 score.py answers.jsonl [--cases cases.jsonl] [--json report.json]
      answers.jsonl lines: {"id": "tb-001", "response": "...free text..."}
  python3 score.py --selftest
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MINUS = "−–—"  # unicode minus, en dash, em dash

OFF = rf"(?:Z\b|(?:UTC|GMT)?\s*[+\-{MINUS}]\s*\d{{1,2}}(?::?\d{{2}})?|UTC\b|GMT\b)"
DT_RE = re.compile(rf"(\d{{4}})-(\d{{2}})-(\d{{2}})[T ]\s*(\d{{1,2}}):(\d{{2}})(?::(\d{{2}}))?(?:\.\d+)?\s*(?:\(?\s*({OFF}))?", re.I)
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")[a-z]*\.?,?\s+(\d{4})\b", re.I)
MDY = re.compile(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
OFFSET_RE = re.compile(rf"(?:(?:UTC|GMT)\s*)?([+\-{MINUS}])\s*(\d{{1,2}})(?::?(\d{{2}}))?(?!\d)", re.I)
NUM_RE = re.compile(rf"(?<![\w.])[{MINUS}\-]?\d+(?:\.\d+)?")
WEEK_RE = re.compile(r"\b(\d{4})-?W(\d{1,2})\b", re.I)


def answer_text(response):
    """The value after the last 'ANSWER:' marker, or the whole response."""
    if response is None:
        return ""
    hits = re.findall(r"ANSWER\s*[:：]\s*(.+)", str(response), re.I)
    return hits[-1].strip() if hits else str(response)


def _off_minutes(tok):
    tok = (tok or "").strip()
    if not tok:
        return None
    if re.fullmatch(r"(Z|UTC|GMT)", tok, re.I):
        return 0
    m = OFFSET_RE.search(tok)
    if not m:
        return None
    sign = -1 if m.group(1) in "-" + MINUS else 1
    h, mm = int(m.group(2)), int(m.group(3) or 0)
    if h > 14 or mm >= 60:
        return None
    return sign * (h * 60 + mm)


def parse_datetimes(text):
    """[(date_iso, 'HH:MM:SS', offset_minutes|None)] for every ISO-like date-time in text."""
    out = []
    for m in DT_RE.finditer(text):
        y, mo, d, h, mi, s, off = m.groups()
        try:
            date = dt.date(int(y), int(mo), int(d))
            t = dt.time(int(h), int(mi), int(s or 0))
        except ValueError:
            continue
        out.append((date.isoformat(), t.isoformat(), _off_minutes(off)))
    return out


def parse_dates(text):
    out = []
    spans = []
    for rx, order in ((ISO_DATE, "ymd"), (DMY, "dmy"), (MDY, "mdy")):
        for m in rx.finditer(text):
            if any(a <= m.start() < b for a, b in spans):
                continue
            g = m.groups()
            try:
                if order == "ymd":
                    d = dt.date(int(g[0]), int(g[1]), int(g[2]))
                elif order == "dmy":
                    d = dt.date(int(g[2]), MONTHS[g[1].lower()[:3]], int(g[0]))
                else:
                    d = dt.date(int(g[2]), MONTHS[g[0].lower()[:3]], int(g[1]))
            except (ValueError, KeyError):
                continue
            spans.append((m.start(), m.end()))
            out.append((m.start(), d.isoformat()))
    return [d for _, d in sorted(out)]


def fmt_off(m):
    sign = "+" if m >= 0 else "-"
    return f"{sign}{abs(m) // 60:02d}:{abs(m) % 60:02d}"


def norm_expected_dt(s):
    p = parse_datetimes(s)
    assert len(p) == 1 and p[0][2] is not None, s
    return p[0]


def grade(case, response):
    """-> (correct: bool, parsed_value, reason)"""
    fmt, exp = case["answer_format"], case["answer"]
    text = answer_text(response)
    if fmt in ("datetime", "datetime_set"):
        got = parse_datetimes(text)
        if not got:
            return False, None, "no ISO date-time found"
        if any(g[2] is None for g in got):
            return False, [list(g) for g in got], "date-time without a UTC offset"
        gotset = sorted(set(got))
        shown = [f"{d}T{t}{fmt_off(o)}" for d, t, o in gotset]
        if fmt == "datetime":
            if len(gotset) > 1:
                return False, shown, "more than one different date-time (hedged)"
            ok = gotset[0] == norm_expected_dt(exp)
            return ok, shown[0], "exact match" if ok else "date, time or offset differs"
        expset = sorted({norm_expected_dt(e) for e in exp})
        ok = gotset == expset
        return ok, shown, "exact set" if ok else ("missing reading(s)" if set(expset) - set(gotset) else "extra reading(s)")
    if fmt in ("date", "date_set"):
        got = sorted(set(parse_dates(text)))
        if not got:
            return False, None, "no date found"
        if fmt == "date":
            if len(got) > 1:
                return False, got, "more than one different date (hedged)"
            return got[0] == exp, got[0], "exact match" if got[0] == exp else "different date"
        ok = got == sorted(exp)
        return ok, got, "exact set" if ok else "set differs"
    if fmt == "offset":
        t = text.strip()
        vals = set()
        for m in OFFSET_RE.finditer(t):
            v = _off_minutes(m.group(0))
            if v is not None:
                vals.add(v)
        if not vals and re.search(r"\b(UTC|GMT|Z)\b", t, re.I):
            vals.add(0)
        if not vals:
            return False, None, "no UTC offset found"
        if len(vals) > 1:
            return False, sorted(fmt_off(v) for v in vals), "more than one offset (hedged)"
        v = fmt_off(vals.pop())
        return v == exp, v, "exact match" if v == exp else "different offset"
    if fmt == "boolean":
        words = re.findall(r"\b(yes|no|true|false)\b", text, re.I)
        vals = {w.lower() in ("yes", "true") for w in words}
        if not vals:
            return False, None, "no yes/no found"
        if len(vals) > 1:
            return False, None, "both yes and no (hedged)"
        v = vals.pop()
        return v == exp, v, "exact match" if v == exp else "opposite answer"
    if fmt in ("integer", "number"):
        nums = []
        for m in NUM_RE.finditer(text.replace(",", "")):
            tok = m.group(0)
            for ch in MINUS:
                tok = tok.replace(ch, "-")
            nums.append(float(tok))
        if not nums:
            return False, None, "no number found"
        if len(set(nums)) > 1:
            return False, nums, "more than one number (hedged)"
        v = nums[0]
        ok = abs(v - float(exp)) < 1e-9
        return ok, v, "exact match" if ok else "different number"
    if fmt == "weekday":
        ws = {w.lower() for w in re.findall(r"\b(" + "|".join(WEEKDAYS) + r")\b", text, re.I)}
        if len(ws) != 1:
            return False, sorted(ws) or None, "no single weekday found"
        v = ws.pop().capitalize()
        return v == exp, v, "exact match" if v == exp else "different weekday"
    if fmt == "iso_week":
        ws = {(int(y), int(w)) for y, w in WEEK_RE.findall(text)}
        if len(ws) != 1:
            return False, None, "no single ISO week found"
        y, w = ws.pop()
        v = f"{y}-W{w:02d}"
        return v == exp, v, "exact match" if v == exp else "different week"
    raise ValueError(f"unknown answer_format {fmt}")


def load_cases(path):
    return {c["id"]: c for c in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def score_file(answers_path, cases_path):
    cases = load_cases(cases_path)
    rows = [json.loads(l) for l in open(answers_path, encoding="utf-8") if l.strip()]
    got = {r["id"]: r for r in rows}
    results = []
    for cid, c in cases.items():
        r = got.get(cid)
        if r is None:
            results.append({"id": cid, "category": c["category"], "correct": False, "reason": "no answer", "parsed": None})
            continue
        ok, parsed, why = grade(c, r.get("response"))
        results.append({"id": cid, "category": c["category"], "correct": ok, "reason": why, "parsed": parsed, "expected": c["answer"]})
    return results


def summarise(results):
    by = {}
    for r in results:
        b = by.setdefault(r["category"], [0, 0])
        b[0] += r["correct"]
        b[1] += 1
    total = sum(r["correct"] for r in results)
    return {"correct": total, "total": len(results), "accuracy": round(total / len(results), 4) if results else 0.0,
            "by_category": {k: {"correct": v[0], "total": v[1], "accuracy": round(v[0] / v[1], 4)} for k, v in sorted(by.items())}}


def print_summary(s, results, show_fail=True):
    print(f"TimeBench: {s['correct']}/{s['total']} correct ({s['accuracy']:.1%})")
    for k, v in s["by_category"].items():
        print(f"  {k:22s} {v['correct']:3d}/{v['total']:3d}  {v['accuracy']:.0%}")
    if show_fail:
        fails = [r for r in results if not r["correct"]]
        if fails:
            print("failures:")
            for r in fails:
                print(f"  {r['id']} [{r['category']}] {r['reason']}: got {r['parsed']!r}, expected {r.get('expected')!r}")


# ---------- self-test: correct renderings must pass, near-misses must fail ----------

def _renderings(c):
    fmt, a = c["answer_format"], c["answer"]
    good, bad = [], []
    if fmt == "datetime":
        d, t, o = norm_expected_dt(a)
        tt = t[:5] if t.endswith(":00") else t  # drop seconds only when they are zero
        good = [f"Reasoning...\nANSWER: {a}", f"It is {d} {tt} UTC{fmt_off(o)}.\nANSWER: {d} {tt} {fmt_off(o)}",
                f"ANSWER: {d}T{tt}{fmt_off(o).replace(':', '')}", f"ANSWER: {d}T{tt} (UTC{fmt_off(o)})"]
        if o == 0:
            good.append(f"ANSWER: {d}T{t}Z")
        bad = [f"ANSWER: {d}T{t}{fmt_off(o + 60)}", f"ANSWER: {d}T{t}{fmt_off(o - 60)}",  # offset off by an hour, same wall
               f"ANSWER: {(dt.date.fromisoformat(d) + dt.timedelta(days=1)).isoformat()}T{t}{fmt_off(o)}",  # wrong day
               f"ANSWER: {d}T{t}",  # no offset
               f"ANSWER: {a} or {d}T{t}{fmt_off(o + 60)}"]  # hedged
        # same instant, different offset: still wrong (strict on local time/offset)
        inst = dt.datetime.fromisoformat(a).astimezone(dt.timezone.utc)
        if o != 0:
            bad.append(f"ANSWER: {inst.isoformat()}")
    elif fmt == "datetime_set":
        good = [f"ANSWER: {', '.join(a)}", f"ANSWER: {', '.join(reversed(a))}"]
        bad = [f"ANSWER: {a[0]}", f"ANSWER: {', '.join(a)}, 2026-01-01T00:00:00+00:00"]
    elif fmt == "date":
        d = dt.date.fromisoformat(a)
        good = [f"ANSWER: {a}", f"ANSWER: {d.strftime('%A')} {d.day} {d.strftime('%B %Y')}", f"ANSWER: {d.strftime('%B')} {d.day}, {d.year}"]
        bad = [f"ANSWER: {(d + dt.timedelta(days=1)).isoformat()}", f"ANSWER: {(d - dt.timedelta(days=1)).isoformat()}",
               f"ANSWER: {a} or {(d + dt.timedelta(days=1)).isoformat()}"]
    elif fmt == "date_set":
        good = [f"ANSWER: {', '.join(a)}"]
        bad = [f"ANSWER: {a[0]}", f"ANSWER: {', '.join(a)}, 2026-01-01"]
    elif fmt == "offset":
        m = _off_minutes(a)
        good = [f"ANSWER: {a}", f"ANSWER: UTC{a}"] + (["ANSWER: UTC"] if m == 0 else [])
        bad = [f"ANSWER: {fmt_off(m + 60)}", f"ANSWER: {fmt_off(m - 30)}", f"ANSWER: {a} or {fmt_off(m + 60)}"]
    elif fmt == "boolean":
        good = [f"ANSWER: {'yes' if a else 'no'}", f"ANSWER: {'Yes' if a else 'No'}."]
        bad = [f"ANSWER: {'no' if a else 'yes'}", "ANSWER: yes or no"]
    elif fmt in ("integer", "number"):
        good = [f"ANSWER: {a}"]
        bad = [f"ANSWER: {a + 1}", f"ANSWER: {a} or {a + 1}"]
    elif fmt == "weekday":
        good = [f"ANSWER: {a}", f"ANSWER: {a.lower()}"]
        other = WEEKDAYS[(WEEKDAYS.index(a.lower()) + 1) % 7]
        bad = [f"ANSWER: {other}"]
    elif fmt == "iso_week":
        y, w = a.split("-W")
        good = [f"ANSWER: {a}", f"ANSWER: {y}W{w}"]
        bad = [f"ANSWER: {y}-W{int(w) + 1:02d}", f"ANSWER: {int(y) + 1}-W{w}"]
    return good, bad


def selftest(cases_path):
    cases = load_cases(cases_path)
    n_good = n_bad = 0
    problems = []
    for c in cases.values():
        good, bad = _renderings(c)
        for g in good:
            ok, parsed, why = grade(c, g)
            n_good += 1
            if not ok:
                problems.append(("should PASS", c["id"], g, parsed, why))
        for b in bad:
            ok, parsed, why = grade(c, b)
            n_bad += 1
            if ok:
                problems.append(("should FAIL", c["id"], b, parsed, why))
    # no answer / no marker
    c0 = next(iter(cases.values()))
    if grade(c0, "")[0] or grade(c0, None)[0]:
        problems.append(("should FAIL", c0["id"], "empty", None, ""))
    print(f"selftest: {n_good} correct renderings, {n_bad} near-miss renderings, {len(problems)} problems")
    for p in problems[:40]:
        print("  ", p)
    return not problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("answers", nargs="?")
    ap.add_argument("--cases", default=str(HERE / "cases.jsonl"))
    ap.add_argument("--json", help="write a JSON report here")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest(a.cases) else 1)
    if not a.answers:
        ap.error("give answers.jsonl or --selftest")
    results = score_file(a.answers, a.cases)
    s = summarise(results)
    print_summary(s, results)
    if a.json:
        Path(a.json).write_text(json.dumps({"summary": s, "results": results}, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
