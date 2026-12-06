# agu-program-scout

A Claude skill that scouts a conference online program for you. You give it your calendar and a profile of your work. It returns a day-by-day plan around your fixed meetings, plus two CSV files of matching talks and sessions.

**Tested on the AGU26 online program only** (`studio.m-anage.com/agu/agu26`). Other Confex-style programs may use the same API, but nobody has tried, so treat any other meeting as untested. `scripts/harvest.py --probe` tells you in a few seconds whether a program answers the same way.

## What it does

- **Harvests slowly.** One request at a time, at least one second apart, a cache so nothing is fetched twice, a descriptive User-Agent, and a check of the host's `robots.txt` before the first request to the API. See "Before you run it".
- **Harvests** the program's public JSON API for the days you name, filters talks and sessions against search terms and flags derived from your profile, and writes `talks.csv` and `sessions.csv` (title, abstract, authors with institutions, presenter, date, start and end, room, session, poster board, flags per theme, convener affiliations).
- **Shows the free gaps in your calendar first**, then fills each gap with a plan.
- **Recommends whole sessions.** The default is to sit through a full session, not to hop between rooms for single talks. A single talk appears only as an alternate, with the reason it was offered.
- **Groups picks by place.** It prefers back-to-back sessions in the same room, then the same area (a wing or zone read from the room name), then the same venue. A `--compactness` setting says how much staying put is worth: `compact` for one convention center, `sprawling` for a spread-out district. Every move between areas or venues is listed.
- **Never invents a distance.** The program has room names and nothing else. A move time appears only if you pass one (`--venue-move-minutes`, `--area-move-minutes`); otherwise the plan says "No distance data available."
- **Names people to find** from convener affiliations. The program lists affiliations, not job titles, and the plan says so.
- **Ends with "what I could not verify".**

`examples/` shows the formats with invented data: a synthetic CV and publication list, the derived profile, a calendar, sample CSVs, compact and sprawling planner output, and a sample plan.

## Before you run it: robots.txt and terms of use

Read these before the first run, and again for each meeting.

- **robots.txt.** On 5 December 2026 the file at `studio.m-anage.com/robots.txt` asked every client that is not named in it, search engines included, to stay out of `/*/meetingapi.cgi` and `/*/meetingapp.cgi/Search`, and to wait 2 seconds between requests. It blocks a long list of AI crawlers by name outright. The JSON API that this skill reads is the disallowed path. The harvester reads robots.txt before its first API request and **stops with exit code 3 when the API is disallowed**. `--ignore-robots` continues anyway. Use it only after you have read the meeting's terms and decided that your own use is fine. The skill never passes it by itself. robots.txt is the site operator's request, not a licence, and it does not say what the law allows either way.
- **Terms of use.** Nobody has reviewed AGU's or Confex's terms of use for this tool. Check them, and ask the meeting organisers if the answer is not clear.
- **Abstracts and author lists.** They belong to the program and its authors. Use `talks.csv` and `sessions.csv` for your own scheduling. Do not publish them, share them, or commit them to a repository. A plan that names sessions and talk titles is a different thing; keep it private unless you decide otherwise.
- **Other meetings.** Their robots.txt and terms differ. The harvester checks the robots.txt of whatever host you point it at.

## Politeness and run time

Defaults: `--workers 1`, `--delay 1.0` seconds between requests, a cache in the output folder, and a User-Agent that names the tool. A `Crawl-delay` in robots.txt raises the delay to match (AGU26 asks for 2 seconds). HTTP 401 or 403 stops the run at once, and repeated 429 or 503 answers stop it too. Failed requests are listed in `harvest_summary.json`.

The harvester also asks for less: one room record per distinct slot, person records only for matching talks and for the sessions in your plan, and nothing twice.

How long a cold run takes: the example profile over three AGU26 days needs **1,209 requests** (counted from a complete cache; `harvest_summary.json` reports the count for your run). That is about **20 minutes at 1 second apart and about 40 minutes at the 2 seconds AGU26 asks for**, plus server response time. No run has been timed end to end at that pace, so treat these as arithmetic, not measurements. Planning adds about a dozen requests per session whose conveners you ask for. For comparison, the first live runs used 8 parallel workers and no delay and made about 3,950 to 5,200 requests in about four minutes; the skill no longer works that way. A rerun from the cache makes no requests. Raise `--delay` to go slower; lower it only if the site's rules allow.

## What was tested, and what was not

Tested (5 December 2026):

- **Live harvest on AGU26, 7 to 9 December, before the polite defaults.** A synthetic InSAR profile with six search terms gave 836 talks and 286 sessions with no failed requests and no empty abstracts, presenters or rooms. The example profile in `examples/` gave 615 talks and 228 sessions. Those runs used 8 parallel workers and no delay, and did not check robots.txt, which is the pace and behaviour described above as replaced. The current defaults have not been run against the full program.
- **robots.txt check, live.** `harvest.py --probe` against AGU26 reads robots.txt, finds the API path disallowed, stops with exit code 3 and writes the reason to `harvest_summary.json`, without sending a request to the API.
- **Pacing and stop rules, local.** Tests against a local test server confirm the spacing between requests, the User-Agent, the crawl-delay, the robots.txt stop and override, an immediate stop on HTTP 403, and a stop after repeated HTTP 429.
- **Author search by name.** A search by surname returned the right talks; a quoted full name returned nothing, so `watch_names` search the surname and match the full name locally.
- **Planner on live data.** `free_slots.py` ran on the live harvest in compact and sprawling mode. Every AGU26 session in those runs sat in one venue (property `MC`) in a South or West area, so the venue level was never exercised live; the venue and room logic is covered by offline tests with invented data. The live output was read for sense; it was not compared with a plan made by hand.
- **Single-talk alternates.** Covered by an offline test. The live runs listed none, because the default threshold (a watched person or five matching flags) was not met.
- **`profile_terms.py`** on a synthetic Markdown CV, a synthetic BibTeX file, a hand-built DOCX, a CSL-JSON file, a JSON file shaped like an ORCID works export, and a PDF made from the synthetic CV. No real Word, ORCID or Google Scholar export was tried.
- **33 offline tests** (`tests/test_offline.py`) on invented data and a local server: text cleaning, author parsing, profile handling, robots.txt rules, pacing, free gaps, grouping by place, move times, single-talk alternates.

Not tested:

- The conversation itself: asking for missing inputs, showing the derived terms for approval and writing the plan page in a live session with a real user. The steps are in `SKILL.md`; nobody has run them end to end.
- Reading a calendar from a **screenshot**.
- A **calendar connector** (Google Calendar or Outlook). `references/calendar-inputs.md` describes the intended read-only use.
- **Any program other than AGU26**, and any program that needs a login.
- Whether using the API is allowed under the meeting's terms. That is for you to check.
- Hosts other than Claude Code, and Python versions other than 3.13.
- Real distances or walking times. There is no such data in the program.

## Install

```bash
git clone <this repository> ~/.claude/skills/agu-program-scout
```

or clone anywhere and link it:

```bash
./install.sh
```

The scripts need Python 3.8 or newer and nothing else (tested on 3.13, macOS). `pdftotext` (from poppler) is optional and only used to read PDF CVs.

## Use

Ask in plain words, for example: "Plan my AGU26 days around my calendar. My CV is attached and the meeting runs 7 to 9 December." The skill asks for the program URL, the days, the venue time zone and how compact the venue is. It then reads your calendar, derives search terms from your profile, shows them to you, and waits for your yes before searching.

Calendar input: a screenshot, a calendar connector (Google Calendar or Outlook, read-only, conference days only), or a typed list. Profile input: a CV (PDF, DOCX or Markdown), a publication list (CSL-JSON, ORCID or Scholar JSON, BibTeX), or what your host already knows about you. The skill names the sources it used.

## Run the scripts by hand

```bash
python3 -I scripts/profile_terms.py examples/synthetic_cv.md examples/synthetic_publications.bib --top 30
python3 -I scripts/harvest.py --base-url https://studio.m-anage.com/agu/agu26/ \
    --days 2026-12-07 2026-12-08 2026-12-09 --profile examples/profile.example.json \
    --out ./out --tz America/Los_Angeles        # stops on AGU26 unless robots.txt allows it; see above
python3 -I scripts/free_slots.py --busy examples/busy.example.json \
    --sessions ./out/sessions.csv --talks ./out/talks.csv --gaps-only
python3 -I scripts/free_slots.py --busy examples/busy.example.json \
    --sessions ./out/sessions.csv --talks ./out/talks.csv --day-end 18:30 --compactness compact
python3 -I tests/test_offline.py
```

`-I` runs Python in isolated mode, which ignores the current directory and environment variables. The harvest writes `talks.csv`, `sessions.csv`, `harvest_summary.json` (counts, delay used, robots.txt result, requests needed) and a cache. After you choose sessions, run the same command again with `--plan-sessions S1 S2 ...`: it uses the cache and fetches the person records of those sessions only, so their conveners carry roles such as Primary Convener. Keep `./out` outside any repository: `.gitignore` already excludes it.

### `profile.json`

| Key | Meaning |
|---|---|
| `search_terms` | Phrases and acronyms sent to the program search. Phrases are quoted for you. |
| `flags` | Name to regex, matched against title, abstract and keywords. One flag per theme. Without it, each search term becomes a flag. |
| `keep_flags` | Flags that keep a talk. Default: all of them. |
| `watch_names` | People whose talks you want to see. Surnames go to the search; the full name is matched locally. |
| `exclude_patterns` | Regexes that drop a title. |
| `full_sessions` | Session numbers whose every talk is kept. |
| `plan_sessions` | Session numbers in your plan; sets `in_plan=1` in both CSVs and fetches their conveners' roles. |
| `expand_sessions_matching` | Keep every talk of a small session whose title or description matches a keep flag. Default true. |

### Planner options

| Option | Meaning |
|---|---|
| `--gaps-only` | Print the free gaps and stop. |
| `--compactness compact\|sprawling` | How much staying in one room, area or venue is worth. Default compact. |
| `--room-bonus`, `--area-bonus`, `--venue-bonus` | Override the bonus points. |
| `--venue-move-minutes`, `--area-move-minutes` | A move time you supply. No default exists. |
| `--buffer`, `--min-minutes` | Padding around fixed blocks (10) and the shortest useful gap (45). |
| `--min-pick-score`, `--single-talk-min` | Lowest session score to recommend (3) and lowest talk score to offer alone (3). |

`references/scoring.md` has the formula, the bonus table and the judgment Claude adds, such as reading abstracts to drop keyword accidents.

## Privacy

The skill reads your profile and calendar at run time from what you supply. Only search terms and the surnames of watched people go to the program's search. CV text, email addresses and calendar content stay on your machine. The repository holds no personal data, no real harvest and no calendar content; everything in `examples/` is invented. Harvest output belongs in a work folder outside the repository, and `.gitignore` excludes the usual names.

## Files

```
SKILL.md                     the skill (front matter, hard rules, steps, verify, report, stop conditions)
scripts/harvest.py           program API to talks.csv and sessions.csv
scripts/profile_terms.py     CV or publication list to candidate terms
scripts/free_slots.py        free gaps, whole-session picks, route and clashes around a calendar
references/                  api-notes.md, scoring.md, calendar-inputs.md
examples/                    synthetic inputs and outputs only
tests/test_offline.py        offline tests on synthetic data
install.sh                   links the checkout into ~/.claude/skills
```

## License

MIT. See `LICENSE`.
