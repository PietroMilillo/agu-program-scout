# API notes

What `scripts/harvest.py` relies on. Observed on the AGU26 program on 5 December 2026. Other Confex-style programs may differ; run `--probe` first.

## Addresses

- App: `https://studio.m-anage.com/agu/agu26/meetingapp.cgi/`
- API: `https://studio.m-anage.com/agu/agu26/meetingapi.cgi/`

The API is public, needs no login, and answers plain GET requests with JSON. Send a `User-Agent` and `Accept: application/json`. The harvester sends a descriptive agent string and accepts either address as `--base-url`.

## Calls

| Call | Returns |
|---|---|
| `Search/0?sort=Relevance&size=100&page=N&ModelType=Session&Day=Day/2026-12-08` | `ChildList_Hits`, `total`, `page_max`. `size` above 100 was not tried. |
| same with `ModelType=Paper` and `searchterm=...` | talks matching the term |
| `sort=FinalNumber` | stable order for paging through everything |
| `Session/{id}` | one session, with `ChildList_Paper` and `ChildList_Role` |
| `Paper/{id}` | one talk, with `Abstract` and `ChildList_Role` |
| `Role/{id}` | one person on one record: name, affiliation, department, city, country, `Priority`, `Presenter`, `Role_FormattedName` |
| `SlotData/...` (from `ParentList_SlotData[0]`) | `Property_Name` and `Room_Name` |

An empty search term with `ModelType=Session` and a `Day` returns every session that day. AGU26 had 564, 564 and 563 sessions on 7, 8 and 9 December (six pages of 100 each).

## Search behaviour

- Matching is OR across words. A bare multi-word term returns almost everything. The harvester wraps phrases in double quotes.
- Quoted full person names return nothing for `ModelType=Paper`. A bare surname works (a surname search for one author returned the right talks), so the harvester searches the surname and checks the full name locally against the author list.
- A `Day` filter limits hits to that day. Without it the search spans the whole meeting.
- Relevance sort puts the best matches first; the harvester reads up to `--max-pages` pages (default 4) per term and day.

## Records

- `SortableTimeString` is `YYYY-MM-DD_HH:MM:SS_HH:MM:SS` in venue local time. A poster inherits its session's span (for example 08:30 to 12:00).
- Session numbers look like `G99A`. Talk numbers look like `G99A-03` (oral) or `G99C-1234` (poster, board 1234). The examples here are invented.
- Session `GoodType` takes values such as Oral, Poster, GeoBurst, Town Hall, Workshop, Networking events, Pods and Section Events. A talk's own `GoodType` is a generic submission label; the harvester uses the session's type, then the `Index/GoodType~` entry, then the number pattern.
- Session hits carry `ChildList_Paper` and `ChildList_Role`, so one paging pass gives every session with its talk list and conveners.
- Role names for sessions: Primary Convener, Convener, Chair, Student/Early Career Convener.
- `TopDisplay` holds authors as `<b>Presenter</b><sup>1</sup>, Name<sup>2</sup> ... , (1)Institution(2)Institution`. A talk whose authors share one institution has no numbered affiliations; the harvester then builds the list from the Role records.

## Pitfalls

- **Abstracts in hits.** An earlier run found search hits without abstracts. On 5 December 2026 every Paper hit checked (with and without a term) carried one. The harvester fetches `Paper/{id}` only when an abstract is missing, so it works either way.
- **Mojibake.** Some text has a stray `Â` before a curly quote or a non-breaking space, and some has `â€™` for an apostrophe. `clean()` repairs both and strips HTML.
- **Inline tags.** `CO<sub>2</sub>` must become `CO2`, so inline tags are removed without a space and block tags with one.
- **Two-pass bug.** A loop variable reused between a keyword pass and a session pass dropped titles and abstracts. The harvester keeps one record per talk and reads title and abstract from it.
- **Volume.** Early runs used 8 parallel workers with no delay: about 5,200 requests in four minutes for a six-term, three-day run. That is not the pace the skill uses now. The harvester now fetches one slot record per distinct slot (about 230 instead of 840), Role records only for matching talks without numbered affiliations and for the sessions in the plan, and spaces requests at least one second apart. A cold run of the example profile needs about 1,200 requests: 54 search pages, 189 talk records, 228 slot records and 738 person records. The cache (`cache.json.gz`) makes a rerun take seconds. It is keyed by the program URL.
- **Withdrawn and break rows.** Titles that start with "Abstract Withdrawn" and rows with `GoodType` Break are dropped.

## robots.txt (AGU26 host, read on 5 December 2026)

`https://studio.m-anage.com/robots.txt` has three parts. A long list of named AI and SEO crawlers gets `Disallow: /`. Every other client, search engines included, gets `Crawl-delay: 2` and a list of disallowed paths that includes `/*/meetingapi.cgi` (the JSON API this skill reads) and `/*/meetingapp.cgi/Search`. The meeting pages themselves, such as `meetingapp.cgi/Session/{id}`, are not disallowed. This skill's client name (`agu-program-scout`) is in none of the named groups, so the `*` group applies, and it disallows the API. `harvest.py` therefore stops on AGU26 unless it is run with `--ignore-robots`. robots.txt is a request from the site operator, not a license or a contract; the meeting's terms of use are a separate document that nobody has reviewed for this tool. Check both before you run it, and read them again before each meeting, because the file changes.

## Output columns

`talks.csv`: `paper_number, title, abstract, format, date, weekday, start, end, timezone, venue, area, room, poster_board, session_number, session_title, program, presenting_author, authors_with_institutions, author_names, institutions, n_authors, author_parse, keywords, flags, flag_<name>..., watch_person, source, in_plan, url`.

- `source` is `search` (a term matched), `full-session` (the session is in `full_sessions`) or `session-match` (the session title or description matched a keep flag and the session has at most `--expand-max-talks` talks). Rows from `session-match` often match nothing themselves; their `flags` column is empty.
- `author_parse` is `numbered`, `roles`, `heuristic` or `raw`. `roles` rows come from Role records; they are fetched only for talks that match a flag or a watched name, or sit in a full or plan session. A `heuristic` row can list only some of the authors, because the program's listing for a single-institution talk may show a subset. Treat `raw` as unparsed.
- `conveners_source` is `roles` (Role records, with labels such as Primary Convener), `program-listing` (the program's numbered listing, split per person) or `program-listing-unsplit` (the listing text as published, not split). Sessions in `--plan-sessions` get `roles`.
- `timezone` is a label you passed with `--tz`. No time is converted.
- `venue` is the slot's `Property_Name`, `room` is `Property_Name` plus `Room_Name`, and `area` is a wing or zone word read from the room name (the trailing word of "2000 - West", the leading word of "South - Poster Hall (Hall ABC)"). `area` is a naming heuristic checked against the 44 AGU26 room names seen in one run; it is empty for names such as "Hall F - Innovation Stage". The program holds no coordinates or distances.

`sessions.csv`: `session_number, title, type, date, weekday, start, end, timezone, venue, area, room, conveners_with_institutions, conveners_source, description, program, n_talks_in_csv, n_talks_total, flags_in_title_or_description, in_plan, url`.

`harvest_summary.json` records the terms, counts per stage, parse methods, failed requests and the run time.
