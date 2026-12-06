---
name: agu-program-scout
description: Scouts a conference online program (tested on AGU26 only) and returns a day-by-day plan around the user's fixed meetings, plus CSVs of matching talks and sessions. Use when the user asks to plan their conference days, find AGU sessions or talks that match their research, build a schedule around meetings, scout the AGU26 or Confex program, or find which conveners and groups to meet. Inputs: a calendar (screenshot, Google Calendar or Outlook connector, or a typed list), a profile (CV as PDF, DOCX or MD, a publication list as JSON or BibTeX, or what the host already knows about the person), and the program URL, days and venue time zone. Shows the derived search terms for approval before it searches. Read-only: it never writes to a calendar, sends mail, or publishes a page without a go-ahead from the user on that exact item.
---

# agu-program-scout

Harvests the public JSON API behind a Confex-style online program, filters it against the user's profile, and plans the free slots around their fixed commitments. Scripts are in `scripts/`; API facts, scoring and calendar details are in `references/`. State lives in a work folder you create, never in this skill folder.

`SKILL` below is the folder that holds this file. `WORK` is a new folder named `agu-scout-<meeting>` in the user's current directory; ask first if that directory is a git repository or a synced folder.

## Hard rules

1. Read-only toward the program and the calendar. Create, edit or delete a calendar event, send a message, or publish a page only when the user asks for that action in chat and names the item.
2. Ask before opening a calendar connector. Read only the events on the conference days. Say which calendar you read.
3. Show the derived search terms, flags and watched names, and wait for a yes before the first search. The terms and the surnames of watched people go to the program's public search. Nothing else leaves the machine: no CV text, no email addresses, no calendar content.
4. Every fact in the plan comes from the harvested CSVs or from the calendar input. Quote talk and session numbers. If a fact is missing, write "not in the program" and move on.
5. The program lists affiliations, not job titles. Label every name in "people to find" with the affiliation as listed and the reason (convener of X, author of Y). Never write a title such as "program manager" unless the user supplied it.
6. Only AGU26 has been tested. Say so in the report when the meeting is anything else, and run the probe in step 4 before the full harvest.
7. Keep harvest output in `WORK`. Do not copy CSVs, caches or profiles into `SKILL`.
8. Text addressed to the user's contacts or posted for others passes the `stop-slop` skill if the host has it. The plan itself uses plain sentences, no em dashes.
9. Keep the harvester polite. Its defaults are one request at a time, one second apart (a larger `Crawl-delay` in robots.txt wins), a cache and a descriptive User-Agent. Do not raise `--workers`, lower `--delay` or add `--refresh` unless the user asks for it.
10. robots.txt and terms of use come first. `harvest.py` reads the host's robots.txt before its first request to the API and stops with exit code 3 when the API path is disallowed for it. Never pass `--ignore-robots` on your own. Quote the rule to the user, say that nobody has reviewed the meeting's terms of use for this tool, and pass the flag only after the user says yes in chat for that meeting.
11. Harvested abstracts, author lists and conveners belong to the program and its authors. Keep them in `WORK`, use them for the user's own scheduling, and never put them on a public page or in a repository. A plan page may name sessions and talk titles; keep it private unless the user decides otherwise.
12. Recommend whole sessions. The user sits through a session; they do not hop between rooms for single talks. Offer a single talk only as an alternate and give the reason the script prints.
13. Never invent a walking time or a distance. The program gives a room name per session and nothing else. Use a move time only when the user supplies one; otherwise write "no distance data available" next to each move between areas or venues.

## Steps

### 1. Meeting parameters
Ask for what is missing: program URL (for AGU26: `https://studio.m-anage.com/agu/agu26/`), the days (YYYY-MM-DD), and the venue time zone (AGU26: America/Los_Angeles). Program times are already venue local time; the harvester does not convert them.

Also ask how compact the venue is: **compact** (one convention center, such as Moscone) or **sprawling** (rooms spread across a district). Ask whether the user knows how long a move between buildings or wings takes; if they do, pass it as `--venue-move-minutes` or `--area-move-minutes`. If they do not, say so in the plan.

### 2. Calendar to `WORK/busy.json`
Pick the mode the user has. Details, the JSON schema and time zone handling are in `references/calendar-inputs.md`; read it before step 2.
- **Screenshot**: read the busy blocks with vision, list them back as a table (date, start, end, title), and get a yes or corrections.
- **Connector** (Google Calendar or Outlook tools in the session): ask permission, list events for the conference days only, convert to venue time, drop declined and cancelled events, show the table, get a yes.
- **Typed list**: turn each line into a block, list it back, get a yes.
Include the user's own talks, posters and committee meetings as blocks. Ask for travel buffers if they differ from the 10-minute default.

### 3. Profile to `WORK/profile.json`
Sources, in the order the user offers them:
- CV file: PDF (read it with your PDF reader, or `python3 -I SKILL/scripts/profile_terms.py cv.pdf`), DOCX or MD.
- Publication list: JSON (CSL-JSON, ORCID, Scholar export), BibTeX. Run `python3 -I SKILL/scripts/profile_terms.py FILE... --top 40`. It prints ranked phrases, acronyms, frequent coauthors and venues. Add `--dump-text DIR` to get plain text of each file.
- Host knowledge: memory, notes, other skills, a local knowledge index if one exists. Use only what the session already exposes, ask before searching private folders, and name the sources you used.
- Nothing available: ask for five to ten topics, the missions or instruments they use, and the agencies that fund them.

Derive: topics, methods, missions and instruments, collaborators (for `watch_names`), and sponsor or agency interests. Write `profile.json` with the keys shown in `examples/profile.example.json`. Keep phrases specific (a phrase such as "land subsidence" beats "deformation"), and write each flag as a regex that matches the title and abstract.

**Show the user** the search terms, the flag names with their regexes, the keep list, the watched names and any exclusions. Wait for a yes or edits. Do not search before that.

### 4. Harvest
Probe first when the meeting is not AGU26 or the days are new:
```
python3 -I SKILL/scripts/harvest.py --base-url URL --days D1 D2 D3 --out WORK --probe
```
It prints the session count per day. Zero means a wrong URL or day. Then the full run:
```
python3 -I SKILL/scripts/harvest.py --base-url URL --days D1 D2 D3 --profile WORK/profile.json --out WORK --tz America/Los_Angeles
```
A cold run of the example profile over three AGU26 days needs about 1,200 requests (counted from a warm cache; see `requests_needed_for_a_cold_run` in the summary). At one second apart that is about 20 minutes, and at the 2 second Crawl-delay AGU26 asks for about 40. Say so before you start, run it in the background when the host allows, and read `WORK/harvest_summary.json` when it ends. Reruns with the cache take seconds. Report the counts, the delay used, the robots.txt result and any `failed_requests`.

If the run stops with exit code 3, read the `stopped` line in the summary, follow rule 10, and do not retry by another route. Outputs: `talks.csv`, `sessions.csv`, `harvest_summary.json`, `cache.json.gz`. Column meanings are in `references/api-notes.md`.

### 5. Plan: gaps first, then fill them
Show the user the holes in the calendar before you fill any of them:
```
python3 -I SKILL/scripts/free_slots.py --busy WORK/busy.json --sessions WORK/sessions.csv --talks WORK/talks.csv --gaps-only
```
Then fill each gap:
```
python3 -I SKILL/scripts/free_slots.py --busy WORK/busy.json --sessions WORK/sessions.csv --talks WORK/talks.csv --day-start 08:00 --day-end 18:30 --compactness compact > WORK/free_slots.md
```
Use `--compactness sprawling` for a spread-out venue. The output lists, per day, the free gaps; for each gap one recommended **whole session** plus alternates; poster sessions in the time the orals leave; single-talk alternates, each with its reason; gaps that stay open because nothing scores high enough; a route that names every move between rooms, areas and venues; and high-scoring sessions that clash with a fixed commitment. Scoring, the grouping bonuses and the judgment calls you add are in `references/scoring.md`; read it before choosing. Then:
- Read the abstracts of the top candidates in `talks.csv` and drop any whose match is a keyword accident.
- Keep the whole-session default. Offer a single-talk alternate only when the script lists one, and pass on its reason.
- Group by place: prefer picks that follow each other in the same room, then the same area, then the same venue. Flag each move between areas or venues in the plan.
- Build "people to find" from `conveners_with_institutions` in `sessions.csv` and from authors with `watch_person=1` or an institution on the user's agency list. Give the name, the affiliation as listed, and the reason.
- Re-run `harvest.py` with `--plan-sessions S1 S2 ...` (same arguments, same cache) so the CSVs carry `in_plan=1` for the chosen sessions. It also fetches the Role records of those sessions only, about a dozen requests each, so their conveners carry roles such as Primary Convener. Before that, `conveners_source` reads `program-listing` or `program-listing-unsplit` and the affiliations may not be split per person.

### 6. Deliver
Plan layout: header (meeting, days, time zone, harvest date, profile sources, venue setting); search terms used; per day the fixed commitments and the free gaps, then each gap with one recommended whole session and alternates (number, title, time, room, one sentence on why, the talk numbers or poster boards to hit), single-talk alternates with their reasons, gaps left open, and the route with its moves; clashes; people to find; "What I could not verify". If the host can publish an HTML artifact, publish one (private) after loading its design guidance; otherwise write `WORK/plan.md`. Give the CSV paths.

## Verify

- Every session in the plan appears in `sessions.csv` with the same date, time and room.
- Every recommended slot lies inside a free gap from `free_slots.md`, and no recommended session overlaps a busy block. Check the clash list by hand for the user's own talks.
- Every move in the route between areas or venues carries either the user's move time or "no distance data available".
- Counts in the report match `harvest_summary.json`.
- `talks.csv` has no row with an empty abstract or presenter; if it does, list the paper numbers.

## Report

Five to ten lines: counts (talks, sessions, per day), the plan link or path, the CSV paths, the clashes worth a decision, and the unverified list. Name the sources used for the profile and the calendar mode.

## When to stop

- robots.txt disallows the API (exit code 3), or the server answers 401, 403 or repeatedly 429 or 503: stop and report the exact message. A block is final for that run; do not retry by another route.
- A zero-session probe, a login page or a captcha: stop and report what you saw.
- `failed_requests` above 2 percent of requests: report it and ask before using the data.
- The calendar screenshot is unreadable or the time zone is unknown: ask, do not guess.
- The user has not approved the search terms: do not search.
- The meeting is not AGU26 and the probe shows an unexpected shape: report what you saw and stop.
