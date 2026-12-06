# Calendar inputs

All three modes end in the same file, `busy.json`, a list of blocks in venue local time:

```json
[
  {"date": "2026-12-08", "start": "12:00", "end": "13:00", "title": "Collaborator meeting"},
  {"date": "2026-12-09", "start": "14:15", "end": "17:45", "title": "My poster (board 1234)"}
]
```

`date` is YYYY-MM-DD, times are 24-hour HH:MM. `title` is free text and shows up in the plan, so use the user's own label or "Busy". Blocks that cross midnight are split by hand. All-day events go in only if the user says they block the day.

## Time zones

The program runs on venue local time (AGU26: America/Los_Angeles). A calendar app shows the time zone of the user's device, which may differ. Before reading any block, find out which zone the calendar or screenshot uses. If you cannot see it, ask. Convert to venue time and say that you did.

## Mode 1: screenshot

1. Ask for one screenshot per day, or a week view that shows all conference days with the hour labels visible. The user may crop out titles they want kept private.
2. Read the busy blocks with vision. For each block write the date, start, end and title as you read them.
3. Check the weak spots: events that overlap side by side, events shorter than 30 minutes, blocks whose edges fall between hour lines, all-day banners, and a week view that starts on Sunday. Zoom into a region before you guess.
4. Show the table. Ask the user to confirm or correct every row. Do not use a block the user has not confirmed.

## Mode 2: calendar connector

Works with a Google Calendar or Outlook connector when its tools are in the session (look for tools that list calendars and events). Untested in this repository; the steps below describe the intended use.

1. Ask first: "I can read your calendar for 7 to 9 December from the connected account. OK?" Name the account and calendars you will read. Wait for a yes.
2. List events for the conference days only. Never list a wider range, never search by keyword, and never call a create, update, delete or respond tool. The skill is read-only toward calendars.
3. Drop declined and cancelled events. Keep tentative events and mark them "(tentative)" in the title. Treat events marked free or transparent as not blocking, and list them separately so the user can decide.
4. Convert each event to venue time. Events without a time (all-day) go on the "ask" list.
5. Show the table, get a yes, then write `busy.json`.
6. Writing a calendar event, such as a held slot for a planned session, needs a separate request from the user that names the session and the time.

## Mode 3: typed list

Accept free text such as "Tuesday 12 to 1 lunch with a collaborator; Wednesday poster 2:15 to 5:45". Resolve weekday names against the days you were given, expand 12-hour times, list the blocks back, and get a yes. Ask when "afternoon" or "after lunch" has no clock time.

## Always add

- The user's own talks, posters, business meetings and committee slots, even if they are not in the calendar.
- A travel buffer if the user wants more or less than the 10-minute default (`--buffer`).
- Meals the user wants protected, as blocks titled "Lunch".

## Privacy

Calendar content stays in `busy.json` in the work folder. Do not send titles to any service. Do not put them in a repository. If the user wants a shareable plan, replace private titles with "Busy".
