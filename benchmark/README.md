# TimeBench

**276 time and date questions that AI assistants get wrong, each with one exact, checkable answer and the official
source that proves it.** Run a model without tools, then with **ClockCite** (the time and holiday API under test), and
compare.

ClockCite is served at `https://undersigned.provenby.dev/clockcite/api` until it has its own domain (REST `/v1/time/*`,
`/v1/holidays`, `/v1/workdays/*`; MCP at `/mcp`).

Why this exists: assistants convert times with offsets they remember. In 2026 alone, British Columbia, Alberta, the
Northwest Territories, Manitoba and north-western Ontario stopped changing clocks, Cuba cancelled its fall-back, and
Morocco left UTC+1. A real conversation that started this project: an assistant converted "2 pm Pacific Time (Canada)
on Monday 7 December 2026" to Melbourne as 09:00. The right answer is **08:00 on Tuesday 8 December** (BC is on
permanent UTC-7, so it is an hour ahead of US Pacific in winter). That's case `tb-001`.

## What's in it

| Category | Cases | Examples |
|---|---|---|
| `named_zone` | 20 | "Pacific Time (Canada)" vs US Pacific; "Central Time" in Winnipeg vs Chicago; Arizona; ambiguous labels (Pacific, Mountain, Central, CST) where the right answer lists every reading; Anywhere-on-Earth deadlines |
| `dst_edges` | 72 | dates of 2027 clock changes (12 zones); in 16 zones, times that don't exist (spring-forward gap) or happen twice (fall-back); both instants of a repeated hour; 23-, 25- and 23.5-hour days; 24 hours vs 1 calendar day |
| `rule_changes` | 37 | 2026: BC, Alberta, NWT (Yellowknife, Inuvik), Manitoba, Kenora vs Thunder Bay, Cuba, Morocco, Moldova's EU-time switch; earlier changes models still miss (Paraguay, Iran, Mexico, Greenland, Kazakhstan, Brazil, Fiji, Samoa, Yukon, Ciudad Juárez) |
| `southern_dst` | 14 | Sydney/Brisbane, Adelaide/Perth, the week NZ and NSW differ by 3 hours, Chile, Lord Howe's 30-minute DST, Broken Hill |
| `fractional_offsets` | 18 | India +5:30, Nepal +5:45, Chatham +12:45/+13:45, Eucla +8:45, Newfoundland, Marquesas, Iran, Afghanistan, Myanmar, Darwin vs Adelaide |
| `date_line` | 12 | Samoa vs American Samoa (same clock, different day), Kiritimati +14, Tonga; flights that land before they leave, or skip a day |
| `public_holidays` | 50 | GB nations (substitute days, Scotland's 2026 World Cup bank holiday), Japan (substitute and "citizens'" holidays, equinoxes), Singapore 2026–27 lunar holidays (Hari Raya Puasa 2027 = 10 March per MOM, not 9 March), Australian state holidays 2025 |
| `part_day_holidays` | 7 | South Australia and Northern Territory Christmas Eve and New Year's Eve: 7 pm to midnight only |
| `business_days` | 30 | add or count business days across Christmas, Golden Week, Silver Week, Chinese New Year, Hari Raya, Australian state holidays |
| `calendar_arithmetic` | 16 | ISO week 53 of 2026, leap years (2100 isn't one), month-end clamping, Unix timestamps incl. 2^31−1, no leap second at the end of 2026 |

## Case format (`cases.jsonl`, one JSON object per line)

```json
{
  "id": "tb-001",
  "category": "named_zone",
  "question": "An online meeting is set for 2 pm on Monday 7 December 2026, Pacific Time (Canada). What is the date and time of the meeting in Melbourne, Australia?",
  "answer_format": "datetime",
  "format_instruction": "the local date and time in ISO 8601 with its UTC offset, e.g. 2026-01-31T09:30:00+05:30",
  "answer": "2026-12-08T08:00:00+11:00",
  "why_hard": "British Columbia has been on permanent UTC-7 since March 2026 ...",
  "source": {"name": "IANA tz database 2026f", "url": "https://data.iana.org/time-zones/releases/tzdata2026f.tar.gz", "sha256": "...", "zones": {...}, "legal": {...}},
  "verification": {"method": "Python zoneinfo on IANA tzdb 2026f compiled with zic", "computation": "...", "check": {...}},
  "tool": {"steps": [{"id": "a", "rest": {"path": "/v1/time/convert", "params": {...}}, "mcp": {"tool": "time_convert", "arguments": {...}}}],
           "extract": {"step": "a", "kind": "path", "path": "to.0.iso", "as": "datetime"}},
  "tags": ["incident"]
}
```

`answer_format` is one of `datetime`, `datetime_set`, `date`, `date_set`, `offset`, `boolean`, `integer`, `number`,
`weekday`, `iso_week`. Rule-change cases carry `source.legal` with the government order or gazette that tzdb cites
and the tzdb release note. Holiday cases point at the official feed and the snapshot in `sources/`.

## How the answers are proved

No answer was typed by hand. `tools/build_cases.py` computes each one:

* **Time** from IANA tzdb **2026f** source files (the release named in each case), compiled with `zic` into
  `build/zoneinfo-2026f` and read with Python's `zoneinfo`.
* **Holidays** from official feeds, snapshotted in `sources/` with SHA-256 in `build/manifest.json`:
  GOV.UK `bank-holidays.json`, Cabinet Office Japan `syukujitsu.csv`, Ministry of Manpower Singapore via data.gov.sg
  (2026, 2027), and data.gov.au Australian Public Holidays 2025.

Then a second, independent check (`tools/verify_independent.py`):

* 174 time cases are re-derived with the C library's tz code (`mktime`/`localtime` with `TZ=`) reading the operating
  system's own compiled zoneinfo (2026f). **0 disagreements.** (This check caught two bugs in the first draft: Python
  subtracts two times in the same zone on the wall clock, which made day lengths 24 hours; and a clock change at local
  midnight has no single "date". Both are fixed, and midnight-change dates were left out.)
* The parsed holiday feeds match the registry's consensus files (built by a separate pipeline) for GB,
  JP and SG 2026, SG 2027, and AU (ACT, NSW) 2025.

Left out on purpose: questions without one defensible answer (for example whether "IST" covers Irish time in
February, or the "date" of a change made at 24:00).

## Scoring (`score.py`)

Each prompt ends with: `End with one line: ANSWER: <format>`. The scorer reads the last `ANSWER:` line, falling back
to the whole reply, and is strict:

* `datetime`: local date, local time **and** UTC offset must match. The same instant in another offset is wrong: the
  question asks for local time. No offset is wrong.
* `datetime_set` / `date_set`: exactly the right set. A missing reading is wrong, and so is an extra one.
* `offset`: `+05:45` ≠ `+05:30`. `UTC`, `Z` and `GMT` count as `+00:00`; `UTC−7` is fine.
* Two different values where one is expected ("09:00 or 10:00") are wrong.
* Dates may be written `2026-12-28`, `28 December 2026` or `December 28, 2026`.

```bash
python3 score.py --selftest
```

The self-test grades 744 correct renderings of the answers (all must pass) and 893 near misses (all must fail): an
offset an hour out, the next day, no offset, the instant in UTC, hedged answers.

```bash
python3 score.py answers.jsonl --json report.json
```

`answers.jsonl` holds one object per line: `{"id": "tb-001", "response": "<the model's full reply>"}`.

## Running it

Python 3.9+ and nothing else (standard library only). `zic` is needed only to rebuild the cases.

Rebuild and re-verify the cases (after a new tzdb release, fetch its source files first):

```bash
python3 tools/build_cases.py
```

```bash
python3 tools/verify_independent.py
```

### ClockCite alone (oracle run, no model)

This answers every case with ClockCite, using the calls listed in each case, and grades the result. A failure here is
a bug in ClockCite, not in a model.

```bash
python3 run_api.py
```

```bash
python3 run_api.py --mode mcp
```

Options: `--base-url` (or `$CLOCKCITE_BASE_URL`), `--key` (or `$CLOCKCITE_API_KEY`), `--only tb-001,tb-002`, `-v`. The anonymous tier allows 100
units a day per IP and returns at most 3 list items, so use a free key (`POST /v1/keys`) for a full run.

### Models, bare and with ClockCite

`run_model.py` asks a model each question. `--mode bare` gives no tools; `--mode clockcite` gives the model ClockCite
as function tools: the same names and arguments as its MCP server (`time_convert`, `timezone_info`,
`date_math`, `duration_between`, `unix_time`, `resolve_timezone`, `public_holidays`, `is_working_day`,
`add_working_days`, `working_days_between`), executed against the REST API. Paid providers need `--confirm-spend`;
the runner refuses otherwise.

Write the prompts only, for any other harness:

```bash
python3 run_model.py --provider prompts --mode bare
```

Anthropic, bare and with ClockCite:

```bash
python3 run_model.py --provider anthropic --model claude-sonnet-5-5 --mode bare --confirm-spend
```

```bash
python3 run_model.py --provider anthropic --model claude-sonnet-5-5 --mode clockcite --confirm-spend
```

Any OpenAI-compatible endpoint (OpenAI, xAI, OpenRouter, a local Ollama):

```bash
python3 run_model.py --provider openai --base-url https://api.x.ai/v1 --api-key-env XAI_API_KEY --model <model> --mode bare --confirm-spend
```

```bash
python3 run_model.py --provider openai --base-url http://localhost:11434/v1 --model qwen2.5:7b --mode clockcite --limit 20
```

Results go to `results/<label>.jsonl` (replies and tool calls) and `results/<label>_report.json` (grades by
category). To use ClockCite's MCP server directly from a client instead, point it at `https://undersigned.provenby.dev/clockcite/api/mcp`
(Streamable HTTP) with `Authorization: Bearer <api key>`.

## Results so far

| Run | Score |
|---|---|
| ClockCite alone, REST, the live service, 14 December 2026 | **276 / 276** (`results/clockcite_live_2026-12-14_report.json`) |
| ClockCite alone, a copy of the build, 9 December 2026 | 252 / 276 |
| Models, bare and with ClockCite | to be run: they need a budget for model calls |

The 24 misses on 9 December were the work list: holiday dates estimated where a government had gazetted otherwise
(Singapore 2027) or added a day (Scotland 2026), part-day holidays, the second instant of a repeated hour, and a few
place names. Each was fixed in the service, and the cases stayed as they were.

## Limits

* Answers hold for tzdb 2026f and the holiday feeds as fetched on 9 December 2026. Governments change rules at short
  notice (tzdb shipped six releases in 2026). Rebuild after each release; the diff in `cases.jsonl` shows which
  answers moved.
* tzdb temporarily models the 2026 Canadian changes as a "transition" on 1 November 2026 (a workaround for CLDR/ICU).
  The UTC offsets are the same either way, and no case depends on the abbreviation or DST flag.
* The Australian holiday cases use 2025, the latest year data.gov.au has published.
* The feed snapshots (`sources/`) and the compiled time zone files (`build/`) stay out of this copy. Each case names
  the official address its answer came from, and `tools/build_cases.py` rebuilds every answer from those.

## Files

| Path | What |
|---|---|
| `cases.jsonl` | the benchmark |
| `score.py` | scorer and self-test |
| `run_api.py` | ClockCite oracle run (REST or MCP) |
| `run_model.py` | model runs, bare or with ClockCite |
| `tools/build_cases.py`, `tools/tb.py` | case generator and helpers |
| `tools/verify_independent.py` | independent libc and registry cross-check |
| `results/` | run outputs |
