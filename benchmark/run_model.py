#!/usr/bin/env python3
"""Run a language model on TimeBench, without tools ("bare") or with ClockCite ("clockcite"), then grade with score.py.

ClockCite is the time and holiday API under test (served at https://undersigned.provenby.dev/clockcite/api until it has its own domain).

Providers (standard library only, no SDKs):
  prompts     write the exact prompts to a JSONL file and stop (use with any other harness)
  anthropic   Anthropic Messages API (ANTHROPIC_API_KEY)
  openai      any OpenAI-compatible /chat/completions endpoint: OpenAI, xAI, OpenRouter, Together, a local
              Ollama (--base-url http://localhost:11434/v1) ... (key from --api-key-env, default OPENAI_API_KEY)

In "clockcite" mode the model gets ClockCite as function tools (same names and arguments as its MCP server) and the
runner executes each call against ClockCite's REST API (--api-base, $CLOCKCITE_API_KEY). "--mode tool" is an alias.

Paid endpoints cost money: the runner refuses to call any provider other than a localhost one unless --confirm-spend
is given. Estimate first with --limit.

Examples:
  python3 run_model.py --provider prompts --mode bare
  python3 run_model.py --provider anthropic --model claude-sonnet-5-5 --mode bare --confirm-spend
  python3 run_model.py --provider anthropic --model claude-sonnet-5-5 --mode clockcite --confirm-spend
  python3 run_model.py --provider openai --base-url https://api.x.ai/v1 --api-key-env XAI_API_KEY --model grok-4 --mode bare --confirm-spend
  python3 run_model.py --provider openai --base-url http://localhost:11434/v1 --model qwen2.5:7b --mode clockcite --limit 20
Writes results/<label>.jsonl (responses, tool calls) and results/<label>_report.json (grades).
"""
import re
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score  # noqa: E402

SYSTEM_BARE = ("You answer questions about dates, times, time zones and public holidays. Be exact. "
               "You may show brief working, then end your reply with exactly one line of the form 'ANSWER: <value>'.")
SYSTEM_TOOL = SYSTEM_BARE + (" You have tools for time zone conversion, time zone rules, date arithmetic and public holidays: "
                             "use them rather than working out offsets or holiday dates yourself.")

Z = {"type": "string", "description": 'A place as written ("Reykjavik", "Douglas, Isle of Man", "Bermuda"), an IANA zone ("Atlantic/Cape_Verde") or a name ("Central European Time", "BST", "UTC+11"); place names need no conversion to IANA first. Ambiguous names return the alternatives.'}
DT = {"type": "string", "description": 'Local wall-clock time "YYYY-MM-DD HH:MM" (or "YYYY-MM-DD" where a date is enough), in the zone given with it; no offset needed'}
D = {"type": "string", "description": "YYYY-MM-DD"}
C = {"type": "string", "description": "ISO 3166-1 alpha-2 country, e.g. GB"}
SUB = {"type": "string", "description": "Region code or name, e.g. SCT or Scotland, NSW, US-CA"}

_UNITS = ("years", "months", "weeks", "days", "hours", "minutes", "seconds")


def _duration(a):
    """`add` plus the same units at the top level, summed (as the MCP server reads them)."""
    out = {k: int(v) for k, v in (a.get("add") or {}).items() if k in _UNITS and v is not None}
    for k in _UNITS:
        if isinstance(a.get(k), (int, float)):
            out[k] = out.get(k, 0) + int(a[k])
    return {k: str(v) for k, v in out.items()}


# ClockCite: same tool names and arguments as its MCP server ; executed via REST.
TOOLS = [
    ("resolve_timezone", "Maps a place or loose zone name (\"Pacific Time\", \"AEST\", \"Seattle\", \"Yukon\", \"UTC+11\") to an IANA zone and lists the other zones the name could mean.",
     {"query": {"type": "string"}}, ["query"], "/v1/time/resolve", lambda a: {"q": a["query"]}),
    ("time_convert", "Converts a local date-time from one time zone to others with current IANA rules. Zones can be IANA names, cities, regions or abbreviations. Returns each local time with weekday and UTC offset, its offset from the source zone, and the UTC window in which that offset holds (holds_from/holds_until; inside it other times convert by adding the offset). A repeated hour (clocks going back) returns both readings, a skipped hour is flagged.",
     {"datetime": DT, "from_timezone": Z, "to_timezones": {"type": "array", "items": Z}}, ["datetime", "from_timezone", "to_timezones"],
     "/v1/time/convert", lambda a: {"datetime": a["datetime"], "from": a["from_timezone"], "to": ",".join(a["to_timezones"])}),
    ("timezone_info", "A time zone's UTC offset, abbreviation and DST status, now or at a given local time (and whether that local time happens once, twice or never), its next clock change, and every clock change in that year with its local date.",
     {"timezone": Z, "datetime": DT}, ["timezone"], "/v1/time/zone", lambda a: {k: v for k, v in a.items() if k in ("timezone", "datetime")}),
    ("date_math", "Adds or subtracts a duration from a local date-time (calendar units on the wall clock, hours as elapsed time), or with no duration returns date facts: weekday, day of year, ISO week, leap year, days in month, hours in that day.",
     {"datetime": DT, "timezone": Z, "add": {"type": "object", "properties": {k: {"type": "integer"} for k in
                                                                              ("years", "months", "weeks", "days", "hours", "minutes", "seconds")}},
     **{k: {"type": "integer"} for k in ("years", "months", "weeks", "days", "hours", "minutes", "seconds")}},
     ["datetime"], "/v1/time/math", lambda a: {"datetime": a["datetime"], "timezone": a.get("timezone", "UTC"), **_duration(a)}),
    ("duration_between", "Exact elapsed time between two local date-times, possibly in different zones; computed on instants, so clock changes are handled.",
     {"start": DT, "end": DT, "start_timezone": Z, "end_timezone": Z}, ["start", "end"], "/v1/time/duration",
     lambda a: {k: v for k, v in a.items() if k in ("start", "end", "start_timezone", "end_timezone")}),
    ("unix_time", "Converts a unix timestamp (seconds or milliseconds) to local time, a local time to a timestamp, or returns the current timestamp.",
     {"value": {"type": "number"}, "datetime": DT, "timezone": Z}, [], "/v1/time/unix", lambda a: {k: str(v) for k, v in a.items()}),
    ("public_holidays", "Public holidays for a country (and region) and year, or the countries with a holiday on a date. Dates come from official sources where the registry has them, else python-holidays; each row says which. Lunar dates that may shift are marked estimated; part-day holidays give their hours.",
     {"country": C, "year": {"type": "string"}, "subdiv": SUB}, ["country", "year"], "/v1/holidays", lambda a: a),
    ("is_working_day", "Whether a date is a working day in a country or region: the country's weekend, public holidays and, given a local time, part-day holidays. Covers 1920-2035; a year without data returns not_modelled.", {"date": D, "country": C, "subdiv": SUB,
     "time": {"type": "string", "description": "Local HH:MM, to check a moment against part-day holidays"}}, ["date", "country"],
     "/v1/workdays/is", lambda a: a),
    ("add_working_days", "Adds or subtracts N working days from a date in a country or region (the start date is not counted) and lists the days skipped.",
     {"date": D, "days": {"type": "integer"}, "country": C, "subdiv": SUB}, ["date", "days", "country"], "/v1/workdays/add",
     lambda a: {**a, "days": str(a["days"])}),
    ("working_days_between", "Working days between two dates (up to 10 years apart) in a country or region, with the weekends and holidays skipped. inclusive: start (default), end, both or none.",
     {"from": D, "to": D, "inclusive": {"type": "string"}, "country": C, "subdiv": SUB}, ["from", "to", "country"],
     "/v1/workdays/between", lambda a: a),
]
TOOL_BY_NAME = {t[0]: t for t in TOOLS}


def post(url, headers, body, retries=4):
    for i in range(retries):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 529) and i < retries - 1:
                time.sleep(5 * (i + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")


def run_tool(name, args, api_base, api_key):
    t = TOOL_BY_NAME.get(name)
    if not t:
        return {"error": f"unknown tool {name}"}
    args = {k: v for k, v in (args or {}).items() if v is not None}  # null = not given, as the MCP server reads it
    missing = [k for k in t[3] if k not in args]
    if missing:  # the MCP server's schema check returns this to the model rather than failing the run
        return {"error": {"code": "bad_param", "message": f"missing required argument(s): {', '.join(missing)}"}}
    params = {k: v for k, v in t[5](args).items() if v is not None and v != ""}
    url = f"{api_base.rstrip('/')}{t[4]}?{urllib.parse.urlencode(params)}"
    h = {"User-Agent": "TimeBench/0.1", "Accept": "application/json"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = json.loads(e.read() or b"{}")
    for k in ("licence", "provenance", "billing", "upgrade"):
        body.pop(k, None)
    return compact(body, name)


STANDARD_ADD_NOTE = "The start date itself is not counted: +1 is the first working day after it, -1 the last one before it."


def _holiday_row(x):
    return isinstance(x, dict) and isinstance(x.get("date"), str) and isinstance(x.get("name"), str) and isinstance(x.get("names"), dict)


def _zoned(x):
    return isinstance(x, dict) and isinstance(x.get("iso"), str) and isinstance(x.get("utc_offset"), str)


def _slim(z):
    return {k: v for k, v in z.items() if k not in ("time", "unix_ms", "day_of_year", "iso_week")
            and not (k == "abbreviation" and isinstance(v, str) and re.match(r"^(GMT|UTC)[+-]", v))}


def compact(r, tool=""):
    """Mirror of compactTimeResult : what an MCP client gets by default, so a model
    run here pays the same tokens as through the MCP server. Keep the two in step."""
    if not isinstance(r, dict):
        return r
    out = {}
    slim = tool in ("time_convert", "time_now")
    for k, v in r.items():
        if slim and k in ("from", "alternative_from") and _zoned(v):
            out[k] = _slim(v)
            continue
        if slim and k in ("to", "alternatives", "zones", "times") and isinstance(v, list) and all(_zoned(x) for x in v):
            out[k] = [_slim(x) for x in v]
            continue
        if k in ("meta", "query", "profile") or v is None or v == []:
            continue
        if k == "categories" and v == ["public"]:
            continue
        if k == "note" and v == STANDARD_ADD_NOTE:
            continue
        if k == "weekend" and isinstance(v, dict) and isinstance(v.get("day_names"), list):
            out[k] = v["day_names"] + (["(assumed)"] if v.get("source") == "assumed" else [])
            continue
        if isinstance(v, list) and v and all(_holiday_row(x) for x in v):
            rows = []
            for h in v:
                o = {"date": h["date"], "name": h["name"]}
                if h.get("country") and h["country"] != r.get("country"):
                    o["country"] = h["country"]
                if h.get("category") and h["category"] != "public":
                    o["category"] = h["category"]
                for f in ("estimated", "regional", "renamed", "disputed", "all_regions"):
                    if h.get(f) is True:
                        o[f] = True
                for f in ("days_until", "part_day", "observed_on", "observed_for", "subdivs", "verdict", "source", "source_url"):
                    if h.get(f) is not None:
                        o[f] = h[f]
                rows.append(o)
            for f in ("source", "source_url"):
                vals = {json.dumps(x.get(f)) for x in rows}
                if len(vals) == 1 and rows[0].get(f) is not None:
                    out[f if k == "holidays" else f"{k}_{f}"] = rows[0][f]
                    for x in rows:
                        x.pop(f, None)
            out[k] = rows
            continue
        out[k] = v
    return out


# Per-question usage, filled by ask_*: model tokens and calls, and wall time in the model vs in ClockCite.
USAGE = {}


def _usage_reset():
    USAGE.clear()
    USAGE.update({"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "model_calls": 0, "model_s": 0.0, "tool_calls": 0, "tool_s": 0.0})


def _timed(fn, key, *args):
    t0 = time.perf_counter()
    try:
        return fn(*args)
    finally:
        USAGE[key] = round(USAGE.get(key, 0.0) + time.perf_counter() - t0, 4)


def _count(u):
    u = u or {}
    USAGE["model_calls"] += 1
    USAGE["input_tokens"] += int(u.get("input_tokens", u.get("prompt_tokens", 0)) or 0)
    USAGE["output_tokens"] += int(u.get("output_tokens", u.get("completion_tokens", 0)) or 0)
    USAGE["cache_read_tokens"] += int(u.get("cache_read_input_tokens", 0) or 0)


def prompt_for(case):
    return f"{case['question']}\n\nEnd with one line: ANSWER: <{case['format_instruction']}>"


def ask_anthropic(a, case, tools_on):
    key = os.environ.get(a.api_key_env or "ANTHROPIC_API_KEY")
    h = {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    msgs = [{"role": "user", "content": prompt_for(case)}]
    spec = [{"name": n, "description": d, "input_schema": {"type": "object", "properties": p, "required": r}} for n, d, p, r, _, _ in TOOLS]
    calls = []
    for _ in range(a.max_turns):
        body = {"model": a.model, "max_tokens": a.max_tokens, "system": SYSTEM_TOOL if tools_on else SYSTEM_BARE, "messages": msgs}
        if tools_on:
            body["tools"] = spec
        out = _timed(post, "model_s", (a.base_url or "https://api.anthropic.com") + "/v1/messages", h, body)
        _count(out.get("usage"))
        msgs.append({"role": "assistant", "content": out["content"]})
        uses = [b for b in out["content"] if b.get("type") == "tool_use"]
        if not uses:
            return "".join(b.get("text", "") for b in out["content"] if b.get("type") == "text"), calls
        results = []
        for u in uses:
            res = _timed(run_tool, "tool_s", u["name"], u["input"], a.api_base, a.api_key)
            USAGE["tool_calls"] += 1
            calls.append({"tool": u["name"], "args": u["input"], "result": res})
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": json.dumps(res)[:20000]})
        msgs.append({"role": "user", "content": results})
    return "(max tool turns reached)", calls


def ask_openai(a, case, tools_on):
    key = os.environ.get(a.api_key_env or "OPENAI_API_KEY", "")
    h = {"Authorization": f"Bearer {key}"} if key else {}
    msgs = [{"role": "system", "content": SYSTEM_TOOL if tools_on else SYSTEM_BARE}, {"role": "user", "content": prompt_for(case)}]
    spec = [{"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "properties": p, "required": r}}}
            for n, d, p, r, _, _ in TOOLS]
    calls = []
    for _ in range(a.max_turns):
        body = {"model": a.model, "messages": msgs, "max_tokens": a.max_tokens}
        if tools_on:
            body["tools"] = spec
        out = _timed(post, "model_s", (a.base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions", h, body)
        _count(out.get("usage"))
        m = out["choices"][0]["message"]
        msgs.append({k: v for k, v in m.items() if k in ("role", "content", "tool_calls")})
        tcs = m.get("tool_calls") or []
        if not tcs:
            return m.get("content") or "", calls
        for tc in tcs:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            res = _timed(run_tool, "tool_s", tc["function"]["name"], args, a.api_base, a.api_key)
            USAGE["tool_calls"] += 1
            calls.append({"tool": tc["function"]["name"], "args": args, "result": res})
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res)[:20000]})
    return "(max tool turns reached)", calls


def is_local(url):
    host = urllib.parse.urlparse(url or "").hostname or ""
    return host in ("localhost", "127.0.0.1", "::1")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=["prompts", "anthropic", "openai"], required=True)
    ap.add_argument("--mode", choices=["bare", "clockcite", "tool"], default="bare", help="bare = no tools; clockcite (alias: tool) = with ClockCite")
    ap.add_argument("--model", default="")
    ap.add_argument("--base-url", help="provider base URL (openai-compatible: up to /v1)")
    ap.add_argument("--api-key-env", help="env var holding the provider key")
    ap.add_argument("--api-base", default=os.environ.get("CLOCKCITE_BASE_URL") or os.environ.get("YESTERMANAC_BASE_URL", "https://undersigned.provenby.dev/clockcite/api"), help="ClockCite base URL")
    ap.add_argument("--api-key", default=os.environ.get("CLOCKCITE_API_KEY") or os.environ.get("YESTERMANAC_API_KEY"), help="ClockCite API key")
    ap.add_argument("--cases", default=str(HERE / "cases.jsonl"))
    ap.add_argument("--only")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--max-turns", type=int, default=8)
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--label")
    ap.add_argument("--confirm-spend", action="store_true", help="required for any non-localhost provider")
    a = ap.parse_args()

    if a.mode == "tool":
        a.mode = "clockcite"
    cases = list(score.load_cases(a.cases).values())
    if a.only:
        cases = [c for c in cases if c["id"] in set(a.only.split(","))]
    if a.limit:
        cases = cases[: a.limit]
    label = a.label or f"{a.provider}_{(a.model or 'none').replace('/', '_').replace(':', '_')}_{a.mode}"
    out = HERE / "results" / label
    out.parent.mkdir(exist_ok=True)

    if a.provider == "prompts":
        with open(f"{out}.prompts.jsonl", "w", encoding="utf-8") as f:
            for c in cases:
                f.write(json.dumps({"id": c["id"], "system": SYSTEM_TOOL if a.mode == "clockcite" else SYSTEM_BARE,
                                    "user": prompt_for(c)}, ensure_ascii=False) + "\n")
        print(f"wrote {len(cases)} prompts to {out}.prompts.jsonl (answers file for score.py: lines of {{id, response}})")
        return
    if not a.model:
        ap.error("--model is required")
    if not a.confirm_spend and not (a.provider == "openai" and is_local(a.base_url)):
        ap.error(f"{a.provider} is a paid API: re-run with --confirm-spend once the spend is approved ({len(cases)} cases, "
                 f"{'several calls each' if a.mode == 'clockcite' else 'one call each'})")
    ask = ask_anthropic if a.provider == "anthropic" else ask_openai
    rows, results = [], []
    for i, c in enumerate(cases, 1):
        _usage_reset()
        t0 = time.perf_counter()
        try:
            text, calls = ask(a, c, a.mode == "clockcite")
        except Exception as e:  # keep going; an API failure is a missing answer, recorded as such
            text, calls = f"(error: {e})", []
        ok, parsed, why = score.grade(c, text)
        rows.append({"id": c["id"], "response": text, "tool_calls": calls, "usage": {**USAGE, "total_s": round(time.perf_counter() - t0, 4)}})
        results.append({"id": c["id"], "category": c["category"], "correct": ok, "reason": why, "parsed": parsed, "expected": c["answer"]})
        print(f"[{i}/{len(cases)}] {c['id']} {'PASS' if ok else 'FAIL'} ({why})", flush=True)
    with open(f"{out}.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    s = score.summarise(results)
    meta = {"provider": a.provider, "model": a.model, "mode": a.mode, "condition": "ClockCite" if a.mode == "clockcite" else "bare (no tools)",
            "base_url": a.base_url, "api_base": a.api_base if a.mode == "clockcite" else None,
            "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "cases": len(cases)}
    Path(f"{out}_report.json").write_text(json.dumps({"meta": meta, "summary": s, "results": results}, indent=1, ensure_ascii=False) + "\n")
    score.print_summary(s, results, show_fail=False)


if __name__ == "__main__":
    main()
