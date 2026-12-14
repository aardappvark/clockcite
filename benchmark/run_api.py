#!/usr/bin/env python3
"""TimeBench ClockCite oracle run: answer every case with the ClockCite time API alone, no model.

ClockCite is the "with tool" condition of TimeBench. Until it has its own domain it is served by
https://undersigned.provenby.dev/clockcite/api (REST /v1/time/*, /v1/holidays, /v1/workdays/*; MCP at /mcp).

Each case lists the tool calls that answer it (tool.steps: REST path + params, and the same call as an MCP tool) and
how to read the answer from the response (tool.extract). This runner makes those calls, turns the response into an
"ANSWER: ..." line, and grades it with score.py. A case the API gets wrong is an API bug (or a gap), not a model error.

Usage:
  python3 run_api.py                                   # REST, ClockCite at https://undersigned.provenby.dev/clockcite/api
  python3 run_api.py --mode mcp                        # the same calls as MCP tools/call on <base>/mcp
  python3 run_api.py --only tb-001,tb-002 -v
API key: --key or $CLOCKCITE_API_KEY ($YESTERMANAC_API_KEY also works) (anonymous use is limited to 100 calls/day per IP and 3 items per list).
Writes results/clockcite_<mode>.jsonl (responses) and results/clockcite_<mode>_report.json (grades).
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score  # noqa: E402

UA = "TimeBench/0.1 (benchmark runner)"


# ---------- HTTP ----------

def http(method, url, key=None, body=None, headers=None, retries=6):
    h = {"User-Agent": UA, "Accept": "application/json"}
    if key:
        h["Authorization"] = f"Bearer {key}"
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, dict(r.headers), r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            if e.code == 429 and attempt < retries - 1:
                ra = e.headers.get("Retry-After")
                wait = float(ra) if ra and ra.isdigit() and int(ra) <= 30 else None
                if wait is None:
                    try:
                        wait = float(json.loads(txt)["error"].get("retry_after_seconds", 2))
                    except Exception:
                        wait = 2.0
                if wait > 60:
                    return e.code, dict(e.headers), txt  # daily cap: do not sleep for hours
                time.sleep(wait + 0.2)
                continue
            return e.code, dict(e.headers), txt
    raise RuntimeError("unreachable")


class Rest:
    def __init__(self, base, key):
        self.base, self.key = base.rstrip("/"), key

    def call(self, step):
        r = step["rest"]
        url = f"{self.base}{r['path']}?{urllib.parse.urlencode(r['params'])}"
        code, _, txt = http("GET", url, self.key)
        try:
            body = json.loads(txt)
        except ValueError:
            body = {"raw": txt[:500]}
        return code, body, url


class Mcp:
    """Minimal MCP client over streamable HTTP (JSON-RPC POSTs to <base>/mcp; SSE or JSON replies)."""

    def __init__(self, base, key):
        self.url, self.key, self.session, self.n = base.rstrip("/") + "/mcp", key, None, 0
        self._rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                 "clientInfo": {"name": "timebench", "version": "0.1"}})
        self._rpc("notifications/initialized", None, notify=True)

    def _rpc(self, method, params, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.n += 1
            msg["id"] = self.n
        hdr = {"Accept": "application/json, text/event-stream"}
        if self.session:
            hdr["Mcp-Session-Id"] = self.session
        code, headers, txt = http("POST", self.url, self.key, msg, hdr)
        sid = {k.lower(): v for k, v in headers.items()}.get("mcp-session-id")
        if sid:
            self.session = sid
        if notify:
            return code, None
        payload = None
        if txt.lstrip().startswith("{"):
            payload = json.loads(txt)
        else:
            for line in txt.splitlines():
                if line.startswith("data:"):
                    payload = json.loads(line[5:].strip())
        return code, payload

    def call(self, step):
        m = step["mcp"]
        code, payload = self._rpc("tools/call", {"name": m["tool"], "arguments": m["arguments"]})
        body = {"error": {"code": "mcp", "message": json.dumps(payload)[:500]}}
        if payload and "result" in payload:
            res = payload["result"]
            texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            try:
                body = json.loads(texts[0]) if texts else res.get("structuredContent", {})
            except ValueError:
                body = {"error": {"code": "mcp_text", "message": texts[0][:500]}}
            # MCP tools wrap the REST body: {"tool", "input", "result": <REST body>, "receipt"}
            if isinstance(body, dict) and {"tool", "input", "result"} <= set(body):
                body = body["result"]
            if res.get("isError") and "error" not in body:
                body = {"error": {"code": "mcp_tool_error", "message": json.dumps(body)[:500]}}
        return code, body, f"mcp:{m['tool']}"


# ---------- reading answers out of responses ----------

def dig(obj, path):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)]
        else:
            obj = obj[part]
    return obj


def fill(template, ctx):
    """Replace {{step.path}} in strings (and nested values) with values from earlier responses."""
    if isinstance(template, str):
        return re.sub(r"\{\{([^}]+)\}\}", lambda m: str(dig(ctx[m.group(1).split('.', 1)[0]], m.group(1).split('.', 1)[1])), template)
    if isinstance(template, dict):
        return {k: fill(v, ctx) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, ctx) for v in template]
    return template


def fmt_value(v, as_):
    if v is None:
        return None
    if as_ == "boolean":
        return "yes" if v else "no"
    if as_ in ("integer", "number"):
        return str(int(v)) if float(v) == int(float(v)) else str(v)
    return str(v)


def wall_of(at_utc, offset):
    """Local wall datetime of a UTC instant at a '+HH:MM' offset (no tz database needed)."""
    t = dt.datetime.fromisoformat(at_utc.replace("Z", "+00:00"))
    sign = -1 if offset.startswith("-") else 1
    h, m = offset[1:].split(":")
    return (t + sign * dt.timedelta(hours=int(h), minutes=int(m))).replace(tzinfo=None)


def hol_names(h):
    return " | ".join([h.get("name", "")] + list((h.get("names") or {}).values()) + [h.get("local_name", "") or ""])


def extract(spec, body):
    """-> (answer string or None, note)"""
    k = spec["kind"]
    if k == "path":
        return fmt_value(dig(body, spec["path"]), spec["as"]), ""
    if k == "path_bool":
        return fmt_value(bool(dig(body, spec["path"])), "boolean"), ""
    if k == "convert_with_alternatives":
        vals = [body["to"][0]["iso"]]
        for w in body.get("warnings", []):
            for d, t, o in re.findall(r"the answer in \S+ is \w+ (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) \(UTC([+-]\d{2}:\d{2})\)", w):
                vals.append(f"{d}T{t}:00{o}")
        return ", ".join(sorted(set(vals))), f"{len(vals)} reading(s) from answer + warnings"
    if k == "convert_all_instants":
        vals = {body["to"][0]["iso"]}
        for key in ("alternatives", "later", "instants"):
            for item in body.get(key, []) or []:
                if isinstance(item, dict) and "iso" in item:
                    vals.add(item["iso"])
        return ", ".join(sorted(vals)), f"resolution={body.get('resolution')}"
    if k == "resolution_exists":
        return fmt_value(not str(body["resolution"]).startswith("nonexistent"), "boolean"), f"resolution={body['resolution']}"
    if k == "resolution_ambiguous":
        return fmt_value(str(body["resolution"]).startswith("ambiguous"), "boolean"), f"resolution={body['resolution']}"
    if k in ("next_transition_local_date", "next_transition_before"):
        nt = body.get("next_transition")
        if k == "next_transition_before":
            if not nt:
                return "no", "next_transition: none"
            w = wall_of(nt["at_utc"], nt["offset_before"])
            return fmt_value(w.date().isoformat() < spec["before"], "boolean"), f"next_transition={nt}"
        if not nt:
            return None, "next_transition: none"
        w = wall_of(nt["at_utc"], nt["offset_before"])
        return w.date().isoformat(), f"next_transition={nt}"
    if k == "duration_hours":
        return fmt_value(body["total_seconds"] / 3600, "number"), ""
    if k == "duration_days":
        return fmt_value(body["total_seconds"] / 86400, "number"), ""
    if k == "duration_seconds":
        return fmt_value(body["total_seconds"], "integer"), ""
    hols = body.get("holidays")
    if k in ("holiday_date", "holiday_dates", "holiday_day_off", "holiday_weekday_count", "part_day_start") and hols is None:
        return None, "no holidays in response"
    if k == "holiday_weekday_count":
        days = {h["date"] for h in hols if dt.date.fromisoformat(h["date"]).weekday() < 5}
        return str(len(days)), f"{len(hols)} entries"
    if k == "part_day_start":
        for h in hols:
            if h["date"] == spec["date"]:
                pd = h.get("part_day")
                if isinstance(pd, dict) and pd.get("from") and spec.get("timezone"):
                    # ClockCite gives part_day {from: "19:00", to: "24:00"} local; the case's zone turns it into an instant
                    from zoneinfo import ZoneInfo
                    t = dt.datetime.fromisoformat(f"{h['date']}T{pd['from']}").replace(tzinfo=ZoneInfo(spec["timezone"]))
                    return t.isoformat(), f"part_day.from {pd['from']} in {spec['timezone']}"
                for f in ("part_day", "starts_at", "from"):
                    if h.get(f):
                        return str(h[f]), f"field {f}"
                return None, f"listed as '{h.get('name')}' with no part-day start time"
        return None, f"{spec['date']} not listed"
    rx = re.compile(spec["name_regex"], re.I)
    m = [h for h in hols if rx.search(hol_names(h))]
    if not m:
        return None, f"no holiday matching /{spec['name_regex']}/ among {len(hols)}"
    if k == "holiday_date":
        return sorted(h["date"] for h in m)[0], m[0].get("name", "")
    if k == "holiday_dates":
        return ", ".join(sorted({h["date"] for h in m})), ""
    if k == "holiday_day_off":
        obs = [h for h in m if re.search(r"observed|substitute", hol_names(h), re.I)]
        pick = obs or [h for h in m if dt.date.fromisoformat(h["date"]).weekday() < 5]
        return ", ".join(sorted({h["date"] for h in pick})) or None, "; ".join(f"{h['date']} {h.get('name')}" for h in m)
    raise ValueError(k)


def run_case(client, case):
    ctx, calls = {}, []
    for st in case["tool"]["steps"]:
        st = fill(st, ctx)
        code, body, where = client.call(st)
        calls.append({"step": st["id"], "call": where, "status": code,
                      "response": {k: v for k, v in body.items() if k not in ("licence", "provenance", "billing", "upgrade", "attribution")}})
        if code != 200 or "error" in body:
            return None, f"HTTP {code}: {json.dumps(body.get('error', body))[:300]}", calls
        ctx[st["id"]] = body
    try:
        ans, note = extract(case["tool"]["extract"], ctx[case["tool"]["extract"]["step"]])
    except (KeyError, IndexError, TypeError, ValueError) as e:
        return None, f"could not read answer: {type(e).__name__} {e}", calls
    return ans, note, calls


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=os.environ.get("CLOCKCITE_BASE_URL") or os.environ.get("YESTERMANAC_BASE_URL", "https://undersigned.provenby.dev/clockcite/api"), help="ClockCite base URL")
    ap.add_argument("--key", default=os.environ.get("CLOCKCITE_API_KEY") or os.environ.get("YESTERMANAC_API_KEY"), help="ClockCite API key")
    ap.add_argument("--mode", choices=["rest", "mcp"], default="rest")
    ap.add_argument("--cases", default=str(HERE / "cases.jsonl"))
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--sleep", type=float, default=0.25, help="seconds between calls")
    ap.add_argument("--out", help="output prefix (default results/clockcite_<mode>)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    cases = list(score.load_cases(a.cases).values())
    if a.only:
        want = set(a.only.split(","))
        cases = [c for c in cases if c["id"] in want]
    client = Rest(a.base_url, a.key) if a.mode == "rest" else Mcp(a.base_url, a.key)
    out = Path(a.out) if a.out else HERE / "results" / f"clockcite_{a.mode}"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows, results = [], []
    for c in cases:
        ans, note, calls = run_case(client, c)
        response = f"ANSWER: {ans}" if ans is not None else f"(no answer: {note})"
        ok, parsed, why = score.grade(c, response)
        rows.append({"id": c["id"], "response": response, "note": note, "calls": calls})
        results.append({"id": c["id"], "category": c["category"], "correct": ok, "reason": why if ans is not None else note,
                        "parsed": parsed, "expected": c["answer"], "note": note})
        if a.verbose:
            print(f"{c['id']} {'PASS' if ok else 'FAIL'} {response[:90]} | {note[:120]}")
        time.sleep(a.sleep)
    with open(f"{out}.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    s = score.summarise(results)
    meta = {"condition": "ClockCite (tool alone, no model)", "base_url": a.base_url, "mode": a.mode, "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "keyed": bool(a.key)}
    Path(f"{out}_report.json").write_text(json.dumps({"meta": meta, "summary": s, "results": results}, indent=1, ensure_ascii=False) + "\n")
    print(f"ClockCite {a.mode.upper()} {a.base_url}")
    score.print_summary(s, results)


if __name__ == "__main__":
    main()
