# agu-program-scout

A Claude skill that scouts a conference online program for you. You give it your calendar and a profile of your work. It returns a day-by-day plan around your fixed meetings, plus two CSV files of matching talks and sessions.

**Tested on the AGU26 online program only** (`studio.m-anage.com/agu/agu26`). Other Confex-style programs may use the same API, but nobody has tried, so treat any other meeting as untested. `scripts/harvest.py --probe` tells you in a few seconds whether a program answers the same way.

## What it does

- **Harvests** the program's public JSON API for the days you name, filters talks and sessions against search terms and flags derived from your profile, and writes `talks.csv` and `sessions.csv` (title, abstract, authors with institutions, presenter, date, start and end, room, session, poster board, flags per theme, convener affiliations).
- **Shows the free gaps in your calendar first**, then fills each gap with a plan.
- **Recommends whole sessions.** The default is to sit through a full session, not to hop between rooms for single talks. A single talk appears only as an alternate, with the reason it was offered.
- **Groups picks by place.** It prefers back-to-back sessions in the same room, then the same area (a wing or zone read from the room name), then the same venue. A `--compactness` setting says how much staying put is worth: `compact` for one convention center, `sprawling` for a spread-out district. Every move between areas or venues is listed.
- **Never invents a distance.** The program has room names and nothing else. A move time appears only if you pass one (`--venue-move-minutes`, `--area-move-minutes`); otherwise the plan says "No distance data available."
- **Names people to find** from convener affiliations. The program lists affiliations, not job titles, and the plan says so.
- **Ends with "what I could not verify".**

`examples/` shows the formats with invented data: a synthetic CV and publication list, the derived profile, a calendar, sample CSVs, compact and sprawling planner output, and a sample plan.

## What was tested, and what was not

Tested (5 December 2026):

- **Live harvest on AGU26, 7 to 9 December.** A synthetic InSAR profile with six search terms gave 836 talks and 286 sessions from 5,195 requests in 4 min 04 s with 8 workers, with no failed requests and no empty abstracts, presenters or rooms. The example profile in `examples/` gave 615 talks and 228 sessions in 3 min 47 s. A rerun from the cache takes seconds.
- **Author search by name.** A search by surname returned the right talks; a quoted full name returned nothing, so `watch_names` search the surname and match the full name locally.
- **Planner on live data.** `free_slots.py` ran on the live harvest in compact and sprawling mode. Every AGU26 session in those runs sat in one venue (property `MC`) in a South or West area, so the venue level was never exercised live; the venue and room logic is covered by offline tests with invented data. I read the live output for sense and did not compare it with a plan made by hand.
- **Single-talk alternates.** Covered by an offline test. The live runs listed none, because the default threshold (a watched person or five matching flags) was not met.
- **`profile_terms.py`** on a synthetic Markdown CV, a synthetic BibTeX file, a hand-built DOCX, a CSL-JSON file, a JSON file shaped like an ORCID works export, and a PDF made from the synthetic CV. No real Word, ORCID or Google Scholar export was tried.
- **20 offline tests** (`tests/test_offline.py`) on invented data: text cleaning, author parsing, profile handling, free gaps, grouping by place, move times, single-talk alternates.

Not tested:

- The conversation itself: asking for missing inputs, showing the derived terms for approval and writing the plan page in a live session with a real user. The steps are in `SKILL.md`; nobody has run them end to end.
- Reading a calendar from a **screenshot**.
- A **calendar connector** (Google Calendar or Outlook). `references/calendar-inputs.md` describes the intended read-only use.
- **Any program other than AGU26**, and any program that needs a login.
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
    --out ./out --tz America/Los_Angeles
python3 -I scripts/free_slots.py --busy examples/busy.example.json \
    --sessions ./out/sessions.csv --talks ./out/talks.csv --gaps-only
python3 -I scripts/free_slots.py --busy examples/busy.example.json \
    --sessions ./out/sessions.csv --talks ./out/talks.csv --day-end 18:30 --compactness compact
python3 -I tests/test_offline.py
```

`-I` runs Python in isolated mode, which ignores the current directory and environment variables. The harvest writes `talks.csv`, `sessions.csv`, `harvest_summary.json` and a cache. Keep `./out` outside any repository: `.gitignore` already excludes it.

### `profile.json`

| Key | Meaning |
|---|---|
| `search_terms` | Phrases and acronyms sent to the program search. Phrases are quoted for you. |
| `flags` | Name to regex, matched against title, abstract and keywords. One flag per theme. Without it, each search term becomes a flag. |
| `keep_flags` | Flags that keep a talk. Default: all of them. |
| `watch_names` | People whose talks you want to see. Surnames go to the search; the full name is matched locally. |
| `exclude_patterns` | Regexes that drop a title. |
| `full_sessions` | Session numbers whose every talk is kept. |
| `plan_sessions` | Session numbers in your plan; sets `in_plan=1` in both CSVs. |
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

The skill reads your profile and calendar at run time from what you supply. Only search terms and the surnames of watched people go to the program's public search. CV text, email addresses and calendar content stay on your machine. The repository holds no personal data, no real harvest and no calendar content; everything in `examples/` is invented. Harvest output belongs in a work folder outside the repository.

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
