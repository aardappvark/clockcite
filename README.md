# ClockCite

Time zones, clock changes, public holidays, working days and unit conversions for AI assistants and apps, with the source of each answer shown.

Live now at a test address: https://undersigned.provenby.dev/clockcite/

## Why it exists

On 7 December 2026 an AI assistant converted a meeting invite, "2:00 pm Pacific Time (Canada)", to 9:00 am in Melbourne. The right answer was 8:00 am. British Columbia made its last clock change on 8 March 2026 and now stays on UTC-7 all year, while Los Angeles still changes its clocks. The assistant treated the two as one and gave no warning. The call was missed. ClockCite is the fix, built as a service any assistant or app can call.

```
GET https://undersigned.provenby.dev/clockcite/api/v1/time/convert?datetime=2026-12-07T14:00&from=Pacific%20Time%20(Canada)&to=Melbourne

"answer": "2026-12-07T14:00 America/Vancouver = Tuesday 2026-12-08 08:00 (UTC+11:00) Australia/Melbourne"
```

Ask for "Pacific Time" alone and the answer warns that the name means two clocks and gives both times.

## Try it

| | |
|---|---|
| Website | https://undersigned.provenby.dev/clockcite/ |
| Web API | https://undersigned.provenby.dev/clockcite/api |
| Assistant connection (Model Context Protocol) | https://undersigned.provenby.dev/clockcite/api/mcp |
| The British Columbia case explained | https://undersigned.provenby.dev/clockcite/pacific-time/ |

Calls work without a key up to 100 a day for each network. A free key (5,000 a month) takes one command:

```bash
curl -X POST "https://undersigned.provenby.dev/clockcite/api/v1/keys" -H "content-type: application/json" -d '{"use_case":"ai_agent"}'
```

## Connect an assistant

Claude (Settings, Connectors, Add custom connector), with the address above. From a terminal:

```bash
claude mcp add --transport http clockcite https://undersigned.provenby.dev/clockcite/api/mcp
```

```bash
code --add-mcp '{"name":"clockcite","type":"http","url":"https://undersigned.provenby.dev/clockcite/api/mcp"}'
```

Then ask: "What time is 2 pm Pacific Time (Canada) on 7 December 2026 in Melbourne?"

The 14 tools: `time_convert`, `time_from_text`, `time_now`, `timezone_info`, `resolve_timezone`, `date_math`, `duration_between`, `public_holidays`, `upcoming_public_holidays`, `is_working_day`, `working_days_between`, `add_working_days`, `check_meetings`, `convert_units`.

## What is in this repository

| File | What it is |
|---|---|
| [TECHNICAL_BRIEF.md](TECHNICAL_BRIEF.md) | What was built, how it works, how it was checked, and twelve checks anyone can run. Written so a person or an AI assistant can read it. |
| [benchmark/](benchmark/) | TimeBench: 276 time and date questions that assistants get wrong, each with one exact answer and its official source, a strict scorer, and runners for ClockCite and for models. ClockCite scores 276 of 276 on the live service (14 December 2026). |
| [openapi/clockcite.openapi.yaml](openapi/clockcite.openapi.yaml) | The web API, described in OpenAPI 3.1. |
| [llms.txt](llms.txt), [llms-full.txt](llms-full.txt) | The guide for AI assistants: when to call ClockCite and how, with examples. |
| [mcp/server.json](mcp/server.json) | The assistant connection, in the Model Context Protocol registry format. |

Run the benchmark against the live service (Python 3.9 or later, standard library only):

```bash
cd benchmark && python3 run_api.py --key YOUR_KEY
```

## Sources

Clock rules: IANA time zone database, release 2026f. Place names: GeoNames (CC BY 4.0). Public holidays: government lists and feeds held in the ClockCite registry, each row linked to its page; python-holidays (MIT licence) where the registry has yet to reach. Unit definitions: BIPM SI Brochure, NIST Handbook 44, UK Weights and Measures Act 1985, US Code of Federal Regulations.

The service code is in a private repository. Ask for a walk-through or read access.
