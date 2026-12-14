# ClockCite: technical brief

What was built in the six days after a missed call, how it works, and how to check it yourself.
14 December 2026 (Melbourne).

## How to read this file

**If you are a person:** sections 1 to 3 are the story and the product. Section 4 is the part to hand to an AI assistant.

**If you are an AI assistant asked to assess this:** every claim in section 3 has a live address or tool beside it. Section 4 lists twelve checks with the answer each one should give. Run them and report which hold. The service is public:

| What | Address |
|---|---|
| Website | https://undersigned.provenby.dev/clockcite/ |
| Web API (JSON) | https://undersigned.provenby.dev/clockcite/api |
| API description (OpenAPI 3.1) | https://undersigned.provenby.dev/clockcite/api/openapi.yaml |
| Guide written for AI assistants | https://undersigned.provenby.dev/clockcite/api/llms.txt |
| Assistant connection (Model Context Protocol) | https://undersigned.provenby.dev/clockcite/api/mcp |
| Public files on GitHub | https://github.com/aardappvark/clockcite |

The address is a test one, borrowed from another product of mine, until ClockCite has its own. Calls work without a key up to 100 a day for each network. A free key (5,000 a month) takes one command:

```
curl -X POST "https://undersigned.provenby.dev/clockcite/api/v1/keys" -H "content-type: application/json" -d '{"use_case":"ai_agent"}'
```

## 1. Summary

An AI assistant converted a meeting invite, 2:00 pm Pacific Time (Canada) on Monday 7 December, to 9:00 am in Melbourne. The right answer was 8:00 am. British Columbia made its last clock change on 8 March 2026 and now stays on UTC-7 all year. Los Angeles still changes its clocks. The assistant treated the two as one and gave no warning.

ClockCite is the fix, built as a product: one service that AI assistants and apps call for time zones, clock changes, public holidays, working days and unit conversions, with the source of each answer shown. It sits on a history API I began in October 2026.

| Measure | Figure | How it was obtained |
|---|---|---|
| The invite, as written | 8:00 am Tuesday, Melbourne | Asked the live service, 14 December |
| "Pacific Time" alone | Warns the name means two places; gives 9:00 and 8:00 | Asked the live service, 14 December |
| Open benchmark of hard time and date questions | 276 of 276 right (252 on 9 December) | Run against the live service, 14 December |
| Automated tests | 1,703 passing, in 82 files | Full run on the released code, 14 December |
| Website converter checks | 12,161 passing, 4,045 of them time conversions compared with Python's own time zone library | Run on 14 December |
| Code | 145 source files, 42,781 lines; 18,430 lines of tests | Counted in the repository, 14 December |
| Work since the call | 53 commits over six days (9 to 14 December), in two repositories | Repository history |
| Government holiday lists | 5,649 dated holidays for 189 countries and territories | Counted in the data file the service loads |
| Units | 133 units, each defined from its official document | Counted in the unit list the website shows |
| Tools offered to an assistant | 14 | Listed by the live service, 14 December |

How I work: I build with AI coding agents and hold them to checks. Every figure here came from running something or reading a file, and section 10 says which were measured today and which were recorded earlier.

## 2. The failure, reproduced

The same question put to the live service on 14 December 2026, three ways. Each answer is the service's own first line; the warning is word for word.

```
from: Pacific Time (Canada)   2026-12-07 14:00
answer: 2026-12-07T14:00 America/Vancouver = Tuesday 2026-12-08 08:00 (UTC+11:00) Australia/Melbourne

from: Victoria, British Columbia
answer: 2026-12-07T14:00 America/Vancouver = Tuesday 2026-12-08 08:00 (UTC+11:00) Australia/Melbourne

from: Pacific Time
answer: 2026-12-07T14:00 America/Los_Angeles = Tuesday 2026-12-08 09:00 (UTC+11:00) Australia/Melbourne
warning: "Pacific Time" is ambiguous: used America/Los_Angeles (UTC-08:00), but America/Vancouver is UTC-07:00 — if America/Vancouver was meant, the answer in Australia/Melbourne is Tuesday 2026-12-08 08:00 (UTC+11:00). Confirm which place is meant before relying on this.
```

Given the invite as a line of text, the assistant tool `time_from_text` answers:

```
Monday 2026-12-07 14:00 (UTC-07:00) America/Vancouver, until 14:30 = Tuesday 2026-12-08 08:00 (UTC+11:00) Australia/Melbourne, until 08:30.
worth knowing: Vancouver changed its clock rules in the past year: on this date a year ago it was UTC−8, now it's UTC−7.
```

The design rule behind it: when a name could mean two clocks, say so and give both. A confident single answer is the failure. The page https://undersigned.provenby.dev/clockcite/pacific-time/ explains the British Columbia case for a general reader, with the two government news releases it rests on.

## 3. What is live today

Everything in this table answered on the live service on 14 December 2026.

| Capability | What it does | Where to try it |
|---|---|---|
| Convert a time | Any date from 1970, between cities, regions, countries or zone names. Says the place it used. | Website `/convert/`; API `/v1/time/convert`; tool `time_convert` |
| Unclear names | "Pacific Time", "CST", "Victoria" return the reading used, the other readings, and the answer under each. | Any time route; tool `resolve_timezone` |
| Skipped and repeated hours | A local time that does not exist, or happens twice, is said in the first sentence. | `/v1/time/convert` |
| Two independent calculations | Each clock answer is worked out twice, by my engine and by separate code over tables from the time zone database's own compiler. It is sent only when both agree, and the answer says `double_checked`. | Every time answer |
| Times in words and pasted invites | "Tue 3pm Pacific Time", Google Calendar, Outlook, Zoom and Calendly invite text, calendar files. | Home page box; tool `time_from_text` |
| Meeting checker | One meeting, several people: each person's local time, working day and public holidays. A link shows every reader their own time. | Home page; `/v1/meetings/check`; tool `check_meetings` |
| Date arithmetic | Add days, weeks or months; time between two moments; Unix timestamps. | `/v1/time/math`, `/v1/time/duration`, `/v1/time/unix` |
| Public holidays | A country and year, the next ones, or every country with a holiday on a date. Each row names its source and links the government page where the registry holds it. | `/v1/holidays`, `/v1/holidays/upcoming`, `/v1/holidays/date/{date}`, `/v1/holidays/regions` |
| Working days | Is this a working day, add working days, count them between two dates, a month's calendar. Weekends follow the country. | `/v1/workdays/is`, `/add`, `/between`, `/calendar` |
| Weights and measures | 133 units in exact fractions, each with the law or standard behind it. Reads a typed question ("5 lb in kg", "how many grams in 2 oz"). | Website `/units/`; `/v1/units/convert`; tool `convert_units` |
| Numbers as the reader writes them | "1,000" is one thousand to an Australian reader and one to a German reader. The answer follows the reader's region and offers the other reading. | `/v1/units/convert` with `country` or `lang` |
| US and UK English | "meters" and "metres", "liters" and "litres" are both read. Unit names come back in the reader's spelling. | `/v1/units/convert` |
| Mistyped requests | A parameter the service does not know is refused, and the reply names the one to use. | Any route or tool |
| Disputed places | Where a territory or its clock is disputed, every claimant is shown. | Website `/disputed/` |
| Short answers for assistants | A simple conversion is 708 bytes through the assistant connection. The whole tool list is 18,951 bytes. | Assistant connection |
| Website | Your own time first, a converter, a units page, a map, a page for each of 250 countries and territories, sources and method. Menus, place names and dates in 33 languages. Light and dark. | https://undersigned.provenby.dev/clockcite/ |
| Free keys | One request returns a key for 5,000 calls a month. | `/v1/keys` |

Built and tested, waiting on a business step:

| Item | State |
|---|---|
| Member accounts and card payments through Stripe | Written and tested; they open when the mail and Stripe keys are entered |
| Automatic updates when the time zone database changes | The pipeline passes a full practice run end to end |
| Packages for developers (JavaScript, Python, a Vercel starter) | Built and tested on my machine (36, 13 and 7 tests); published when the name has its own address |

## 4. Twelve checks an assistant can run

Each line is a request and the answer it should give. I ran all twelve on 14 December 2026. Add `-H "Authorization: Bearer YOUR_KEY"` if the free allowance for your network is used up. `BASE` is `https://undersigned.provenby.dev/clockcite/api`.

| # | Request | Expected |
|---|---|---|
| 1 | `GET BASE/v1/time/convert?datetime=2026-12-07T14:00&from=Pacific%20Time%20(Canada)&to=Melbourne` | `answer` ends "Tuesday 2026-12-08 08:00 (UTC+11:00) Australia/Melbourne" |
| 2 | Same, with `from=Pacific%20Time` | 09:00, and a warning that names America/Vancouver and gives 08:00 |
| 3 | `GET BASE/v1/time/convert?datetime=2027-03-14T02:30&from=Los%20Angeles&to=London` | `answer` begins "2027-03-14T02:30 is skipped in America/Los_Angeles" |
| 4 | `GET BASE/v1/time/now?timezones=Victoria` | A warning listing the Victorias: Australia/Melbourne, America/Vancouver, Indian/Mahe, Europe/Malta and more |
| 5 | `GET BASE/v1/holidays?country=GB&year=2026` | "6 public holidays kept in every region, and 8 more kept in some regions only"; `days_off` is 6 and each of the six has `source_url` on gov.uk; Saturday 26 December is shown tied to its Monday in lieu |
| 6 | `GET BASE/v1/holidays?country=US&year=2027` | 15 rows, 15 different dates, "12 public holidays kept in every region" |
| 7 | `POST BASE/v1/meetings/check` with the JSON body shown under this table | London is flagged `public_holiday` (Boxing Day, 28 December). Victoria's local start is 03:00 at UTC-07:00, flagged `outside_working_hours` |
| 8 | `GET BASE/v1/workdays/add?country=GB&date=2026-12-23&days=3` | `result` is 2026-12-30; Christmas Day and the Boxing Day Monday are listed as skipped |
| 9 | `GET BASE/v1/workdays/between?country=CA&subdiv=BC&from=2026-12-21&to=2027-01-04` | `working_days` is 8; both holidays link to gov.bc.ca |
| 10 | `GET BASE/v1/units/convert?value=5%20lb%20in%20kg` | "5 lb = 2.26796185 kg" |
| 11 | `GET BASE/v1/units/convert?value=1,000%20m&to=km&country=DE` | "1 m = 0.001 km", with `did_you_mean` offering "1000 m = 1 km" |
| 12 | Connect an assistant to `BASE/mcp` and list its tools | 14 tools, `time_from_text` and `convert_units` among them |

Body for check 7, a 10:00 am London meeting on Monday 28 December 2026 with one person in London and one in Victoria, British Columbia:

```
{"events":[{"title":"Review","start":"2026-12-28T10:00","end":"2026-12-28T10:30","timezone":"Europe/London"}],"attendees":[{"name":"London","timezone":"Europe/London","country":"GB"},{"name":"Victoria","timezone":"America/Vancouver","country":"CA","region":"BC"}]}
```

To connect an assistant, add `https://undersigned.provenby.dev/clockcite/api/mcp` as a custom connector (Claude, Cursor and VS Code accept an address like this). Then ask it: "What time is 2 pm Pacific Time (Canada) on 7 December 2026 in Melbourne?"

## 5. How it works

### Data, and where each part comes from

| Layer | Source | Why this one |
|---|---|---|
| Clock rules | IANA time zone database, release 2026f | The database every operating system uses. Its release is named in each answer. |
| Place names | GeoNames (CC BY 4.0) | Lets a caller write "Victoria, British Columbia" instead of a zone code. |
| Public holidays, first choice | Government lists and feeds, held in a registry | Each row links to the page it came from; a second copy is archived. |
| Public holidays, fallback | python-holidays (MIT licence) | Covers countries the registry has yet to reach. Each row says which source answered. |
| Population figures | UN World Population Prospects 2024; GeoNames | The UN figures measure how much of the world the registry covers. GeoNames figures decide which same-named place a bare name most likely means. |
| Unit definitions | BIPM SI Brochure, NIST Handbook 44, UK Weights and Measures Act 1985, US Code of Federal Regulations | Exact arithmetic from the official definition, with the citation. |

### How it is reached

- **Assistants:** a Model Context Protocol server with 14 tools and short answers. It works without a key for 100 calls a day, then with a free key.
- **Apps:** a plain web API returning JSON, with an OpenAPI 3.1 description.
- **People:** the website.
- **Operations:** one server in Germany behind a content network. Each release is checked on a scratch copy before it replaces the live one, and rolls back by itself if the live check fails.
- **Reliability so far:** one crash, on 12 December, from a memory limit; it was traced and fixed that day. A copy of the account data is taken before every release. The alert and off-server backups in section 9 are the next step.
- **Privacy:** meetings sent to the checker are worked on in memory for that one request, then discarded. The caller passes the event text itself. Each meeting answer states this.

## 6. How it was checked

**A benchmark written before the fixes.** On 9 December I wrote 276 questions that assistants get wrong: named zones, clock-change edges, 2026 rule changes, half-hour offsets, the date line, public holidays, working days, calendar arithmetic. Each has one exact answer from the time zone database or a government feed, and 174 of the time answers were re-derived with a second library. A copy of the service scored 252 that day, and the 24 misses became the work list. Against the live service on 14 December it scores 276 of 276. The scorer is strict (the right instant in the wrong offset is marked wrong) and tests itself on 744 right renderings and 893 near misses.

**A critical review of my own product.** On 13 December every claim was tested against the live service. The faults were real, and 1,567 passing tests had missed them, because the tests ran with the government lists switched off. The tests now run the way production does.

| Fault found in the live service | Before | After the fix |
|---|---|---|
| United States 2027 holidays | 36 rows: federal holidays twice, Halloween included | 15 rows, 12 days off |
| United Kingdom 2026, whole country | 7 rows with no source link; Easter Monday missing | 6 days kept in every nation, each from gov.uk; 8 more shown with the nations that keep them |
| Sweden 2026 | All 52 Sundays listed as public holidays | 11 public holidays |
| "5 lb in kg" typed as a question | A confident wrong number: "in" was read as inches | 5 lb = 2.26796185 kg |
| "5 meters", "2 liters" | Refused as unknown units | Both spellings read everywhere |
| Answer size for an assistant | 2,618 bytes for a simple conversion | 708 bytes |

The two unit rows were found on 14 December and were fixed and live the same day. One of those releases had its own fault: the web address refused three new settings that the assistant connection accepted. It was found by checking the live service straight after the release, and fixed and live again within about four minutes.

**Known answers on every release.** 86 unit questions with answers fixed by law are asked of the live service after each release: 86 of 86 today.

## 7. Six days, day by day

| Day (Melbourne) | Commits | What happened |
|---|---|---|
| Tue 8 Dec | | Call missed at 8:00 am. Cause traced to the British Columbia rule change. |
| Wed 9 Dec | 6 | Product named. Time service running on the current time zone data. Plain place names accepted; unclear names warned. The 276-question benchmark written. |
| Thu 10 Dec | 10 | Registry of official sources built out: which government page or law states each country's time and holidays. |
| Fri 11 Dec | 7 | Unit conversions added. Member accounts. Automatic update pipeline passes a practice run. |
| Sat 12 Dec | 10 | Live crash traced to a memory limit and fixed. Meeting checker and share pages released. |
| Sun 13 Dec | 11 | Critical review of the whole project, then its first fixes built, tested and put live. |
| Mon 14 Dec | 9 | Times in words and pasted invites for assistants. Unit questions in words, numbers by region, US and UK spellings. Benchmark at 276 of 276. |

Commit counts are from the two repositories' history. The descriptions are from the project log kept during the work.

## 8. The market, and why this is the moment

| Source | Use | Price |
|---|---|---|
| Code libraries (dayjs, luxon, moment-timezone, date-fns-tz) | 122M, 66M, 27M and 16M downloads a week | Free |
| Python packages (tzdata, pytz, holidays) | 721M, 457M and 31M downloads a month | Free |
| timeanddate.com | Time API; Holidays API | US$49 to $399 a year; US$99 to $999 a year |
| Calendarific | Holidays | Free to 500 calls a month; US$100 to $4,000 a year |
| HolidayAPI | Holidays | US$249 to $399 a year |
| Abstract | Time and zone lookups | Free to 5,000 requests; then US$99 a month |
| Google Time Zone API | Zone for a coordinate | 10,000 free a month; then US$5 per 1,000 |
| Reference time tool for assistants (mcp-server-time) | About 0.5M downloads a month | Free |

Download counts and prices were read from the public registries and pricing pages on 13 December 2026.

- The clock rules are a public database kept by volunteers and shipped inside every operating system. Converting a time costs nothing, so nobody can charge for it.
- People pay for what sits outside that database: curated holiday data, and having someone else maintain it.
- An assistant answers a time question from what it learned in training. Rules changed in six places during 2026. It can only know by calling something at the moment of the question.
- Assistants now act on dates: booking meetings, promising deliveries, counting notice periods. A wrong hour becomes a missed call or a missed deadline.

Where ClockCite places itself: the time and date source that AI-built apps and assistants plug into. Free for ordinary use, paid by volume, by card. What is sold is being right when the rules change, and being able to show why.

## 9. Open work, in order

| # | Item | State |
|---|---|---|
| 1 | Give ClockCite its own address | It runs at a test address today. The code is ready for its own; the name is to be chosen. |
| 2 | List it where assistants and developers look | Packages and listing files prepared and tested; publishing follows the address. |
| 3 | Open card payments | Written and tested; the Stripe keys are the remaining step. |
| 4 | Region-level government lists beyond the United Kingdom | UK complete by nation for 2021 to 2029; Australian states for 2023 to 2025. |
| 5 | Website text in every language | Menus, place names and dates are in 33 languages; headings and body text are being translated now. |
| 6 | An outage alert and off-server backups | Being built this week. |
| 7 | A second location, for speed | A typical answer takes about 0.35 seconds from Melbourne, from one server in Germany. |

## 10. What was measured, and when

- **Measured on 14 December 2026:** the live answers in sections 2 and 4; the benchmark run; the test runs; code and commit counts; the holiday and unit counts; the tool count and answer sizes; answer speed (35 calls from Melbourne: typically 0.35 seconds; the unit engine alone answers a typed question in about 24 millionths of a second).
- **Measured on 13 December 2026:** the "before" figures in section 6 for holidays and answer size; download counts and prices in section 8.
- **From the registry's own summary, computed on 10 December:** an official source for time has been located for 174 countries and territories holding 93% of the world's people, and its content checked for 155 countries holding 93%. For holidays: 215 countries (98%) located, 183 (92%) checked.
- **From the project log:** the day-by-day descriptions in section 7.
- **Customers and revenue:** none yet. The service has been public for days.
- **Who wrote the benchmark:** I did, with answers taken from the time zone database and government feeds. It is in the public files so anyone can run it against any service or model.

The application code is in a private repository. The public files (this brief, the API description, the assistant guide, the connection settings and the benchmark) are at https://github.com/aardappvark/clockcite. I am happy to walk through any part of the code on a call, or to give read access.
