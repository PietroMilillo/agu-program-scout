# Scoring and choosing

`scripts/free_slots.py` ranks sessions with a fixed formula so a plan can be reproduced. You add judgment on top; this page says where.

## Profile design

- `search_terms` decide what the server returns. Use specific phrases ("land subsidence"), one acronym per mission or method ("NISAR", "InSAR"), and a few instrument or dataset names. A generic word such as "radar" pulls in weather radar and planetary science.
- `flags` decide what counts as a match locally. Each flag is a regex on title, abstract and keywords, case-insensitive. Use one flag per theme the user cares about, so the `flags` column tells them why a talk surfaced.
- `keep_flags` lists the flags that keep a talk. Leave out a flag that is only context. A broad flag in `keep_flags` is the main cause of noise; narrow it before you widen the search.
- `watch_names` are people whose talks must appear (collaborators, competitors, the user's students). Each name adds its surname to the search and keeps any talk whose author list matches the full name. Middle initials are allowed.
- `exclude_patterns` drop titles by regex.
- `full_sessions` pull every talk of a named session. `expand_sessions_matching` does the same for sessions whose title or description matches a keep flag and that have at most `--expand-max-talks` talks.
- Sponsor and agency interests are not search terms. Look for them in `conveners_with_institutions` and `institutions` after the harvest.

## Formula

```
talk score    = 0                               if the talk has no flag and watch_person = 0
              = 1 + 0.5 * (flags - 1) + 3 * watch_person   otherwise
session score = sum of talk scores + 2 * min(flags in session title or description, 3)
```

A session below `--min-pick-score` (default 3) is never recommended. A session at or above `--conflict-min-score` (default 3) that overlaps a fixed commitment is listed under clashes.

## Slot rules

1. **Gaps first.** Free gaps are the day (default 08:00 to 18:30) minus each fixed block, widened by `--buffer` minutes (default 10) on both sides. Gaps shorter than `--min-minutes` (default 45) are dropped. `--gaps-only` prints them without filling anything.
2. **Whole sessions.** Oral-type sessions go first. For each gap the script picks the set of non-overlapping sessions with the best total of effective score plus the grouping bonus (below). Effective score is the session score times the fraction of the session that falls inside the gap, so a session that fits entirely counts in full. Overlapping sessions with the next best scores become alternates.
3. **Posters** fill what the orals leave. A poster session spans hours, so the output shows the visit window, the gap it fits in, and the boards to find. Poster candidates get the same grouping bonus relative to the orals next to them.
4. **Single talks** appear only as alternates. A talk qualifies when its own score reaches `--single-talk-min` (default 3.0: a watched person, or five flags) and it lies inside the slot in a session that is neither the pick nor one of its listed alternates. Each carries the reason printed by the script. Poster talks never appear this way; their boards are listed under the poster session.
5. **Open gaps.** A gap that no session of score `--min-pick-score` (default 3) can fill is listed as "Still open". Do not fill it with a weak session; tell the user.

## Grouping by place

The program gives each session a room (`Property_Name` plus `Room_Name` from its `SlotData` record). `harvest.py` writes three columns: `venue` (the property), `area` (a wing or zone word read from the room name, such as South or West; empty when the name has none) and `room` (the full label). Two consecutive picks relate as **same room**, **same area**, **same venue**, **different area**, **different venue** or **unknown** (when a column is empty).

`--compactness` sets the bonus points added to the total when two consecutive picks share a level:

| Setting | Same room | Same area | Same venue | Meant for |
|---|---|---|---|---|
| `compact` (default) | 0.5 | 0 | 0 | one convention center, such as Moscone |
| `sprawling` | 1.5 | 2.0 | 3.0 | rooms spread across a district, so staying put matters |

Levels add: a same-room pair in sprawling mode earns 1.5 + 2.0 + 3.0. Override with `--room-bonus`, `--area-bonus` and `--venue-bonus`. These weights are defaults chosen for this skill, not measurements.

**No distance data.** The program has no coordinates and no walking times, and the skill invents none. A move time enters the plan only when the user gives one: `--venue-move-minutes N` for a move between venues and `--area-move-minutes N` for a move between areas of one venue. With a number, two oral sessions closer than N minutes cannot both be chosen, and the route marks every move "ok" or "tight". Without a number, the route writes "No distance data available." next to every move between areas or venues. Whether two wings are close together is something only the user or a map can say.

The **route** lists every pair of consecutive recommended picks in a day with the place relation, the minutes between them and that note.

## Judgment you add

- Read the abstracts of the top candidates. A score counts keyword hits; it does not know that "SAR" meant search and rescue.
- Prefer a session where several watched people or several flagged talks sit together, even at a slightly lower score, because the user can meet people there.
- If a free gap stays open, say so and offer the nearest session that overlaps a busy block, so the user can decide to skip a meeting.
- Keep to one area per half day when the venue setting is sprawling, even if it costs a few points. Say what it cost.
- Keep the user's own talk or poster as a fixed block. The plan should say when posters of interest overlap it.
- Do not claim a person's role. The program lists affiliations. A convener entry says "Primary Convener" for that session and nothing more.

## Noise checks

- `source = session-match` rows with an empty `flags` column are context. Keep them in the CSV, and keep them out of the "why this session" sentence.
- If more than a third of the talks come from one flag, the flag is too broad. Tighten its regex and rerun; the cache makes that cheap.
- If a day returns far fewer talks than the others, compare `sessions_per_day_reported` in the summary with the days you asked for.
