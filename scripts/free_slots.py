#!/usr/bin/env python3
"""Find the free gaps around fixed commitments and fill each with whole sessions. Standard library only.

    python3 -I scripts/free_slots.py --busy busy.json --sessions out/sessions.csv --talks out/talks.csv \
        --day-start 08:00 --day-end 18:30 --compactness compact > plan_input.md
    python3 -I scripts/free_slots.py --busy busy.json --sessions out/sessions.csv --talks out/talks.csv --gaps-only

busy.json is a list: [{"date": "2026-12-08", "start": "12:00", "end": "13:00", "title": "Lunch meeting"}].
All times are venue local time. Add --json for machine-readable output.

What it does, in order:
  1. Finds the free gaps in each day (the calendar holes) and prints them first.
  2. Fills each gap with whole sessions, best total score first, preferring back-to-back sessions in the same
     room, area or venue. --compactness sets how strongly it prefers staying put.
  3. Fits poster sessions into the gaps the orals leave.
  4. Lists single talks only as alternates, each with the reason it is offered instead of a whole session.
  5. Lists the moves between rooms, areas and venues. It never invents a walking time: a number appears only when
     you pass --venue-move-minutes or --area-move-minutes.

Scoring (see references/scoring.md):
  talk score    = 0 when the talk has no flag and is not by a watched person; otherwise
                  1 + 0.5 * (number of flags - 1) + 3 * watch_person
  session score = sum of its talk scores + 2 * min(flags in the session title or description, 3)
"""
import argparse
import csv
import json
import sys
from datetime import datetime

PRESETS = {  # room_bonus, area_bonus, venue_bonus: points added when two consecutive picks share that level
    "compact": (0.5, 0.0, 0.0),
    "sprawling": (1.5, 2.0, 3.0),
}


def mins(hhmm):
    h, m = hhmm.strip()[:5].split(":")
    return int(h) * 60 + int(m)


def hhmm(m):
    return "%02d:%02d" % (m // 60, m % 60)


def dur(m):
    return "%d h %02d min" % (m // 60, m % 60) if m >= 60 else "%d min" % m


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ scores

def talk_flags(r):
    return [x for x in (r.get("flags") or "").split("; ") if x]


def talk_score(r):
    flags = talk_flags(r)
    watch = r.get("watch_person") in ("1", 1, True)
    if not flags and not watch:
        return 0.0
    return 1.0 + 0.5 * max(len(flags) - 1, 0) + (3.0 if watch else 0.0)


def session_scores(sessions, talks):
    by = {}
    for t in talks:
        by.setdefault(t["session_number"], []).append(t)
    out = {}
    for s in sessions:
        ts = by.get(s["session_number"], [])
        sflags = [x for x in (s.get("flags_in_title_or_description") or "").split("; ") if x]
        score = sum(talk_score(t) for t in ts) + 2 * min(len(sflags), 3)
        out[s["session_number"]] = {
            "score": round(score, 1), "matching_talks": sum(1 for t in ts if talk_score(t) > 0),
            "talks_in_csv": len(ts), "talks": ts}
    return out


# ------------------------------------------------------------------ places

def place(row):
    return {"venue": (row.get("venue") or "").strip(), "area": (row.get("area") or "").strip(),
            "room": (row.get("room") or "").strip()}


def relation(a, b):
    """How two places relate: same room, same area, same venue, different area, different venue, or unknown."""
    if a["room"] and b["room"] and a["room"] == b["room"]:
        return "same room"
    if a["venue"] and b["venue"] and a["venue"] != b["venue"]:
        return "different venue"
    if a["area"] and b["area"]:
        return "same area" if a["area"] == b["area"] else "different area"
    if a["venue"] and b["venue"]:
        return "same venue"
    return "unknown"


def bonus(a, b, w):
    rel = relation(a, b)
    room_b, area_b, venue_b = w
    if rel == "same room":
        return room_b + area_b + venue_b
    if rel == "same area":
        return area_b + venue_b
    if rel in ("same venue", "different area"):
        return venue_b
    return 0.0


def needed_gap(a, b, args):
    rel = relation(a, b)
    if rel == "different venue" and args.venue_move_minutes is not None:
        return args.venue_move_minutes
    if rel == "different area" and args.area_move_minutes is not None:
        return args.area_move_minutes
    return 0


def weights(args):
    base = PRESETS[args.compactness]
    return (base[0] if args.room_bonus is None else args.room_bonus,
            base[1] if args.area_bonus is None else args.area_bonus,
            base[2] if args.venue_bonus is None else args.venue_bonus)


# ------------------------------------------------------------------ gaps and picks

def free_windows(day_busy, day_start, day_end, buffer, min_len):
    blocks = sorted((max(day_start, mins(b["start"]) - buffer), min(day_end, mins(b["end"]) + buffer)) for b in day_busy)
    wins, cur = [], day_start
    for s, e in blocks:
        if s > cur:
            wins.append((cur, s))
        cur = max(cur, e)
    if cur < day_end:
        wins.append((cur, day_end))
    return [w for w in wins if w[1] - w[0] >= min_len]


def overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def is_poster(s):
    return "poster" in (s.get("type") or "").lower()


def candidate(s, sc, w0, w1, min_minutes):
    s0, s1 = mins(s["start"]), mins(s["end"])
    ov = overlap(w0, w1, s0, s1)
    inside = []
    for t in sc["talks"]:
        if talk_score(t) <= 0 or not (t.get("start") and t.get("end")):
            continue
        t0, t1 = mins(t["start"]), mins(t["end"])
        if overlap(w0, w1, t0, t1) >= min(min_minutes, t1 - t0):
            inside.append({"paper": t["paper_number"], "start": t["start"], "board": t.get("poster_board", ""),
                           "title": t["title"][:90]})
    c = {"kind": "whole_session", "session": s["session_number"], "title": s["title"], "type": s.get("type", ""),
         "start": s["start"], "end": s["end"], "score": sc["score"], "matching_talks": sc["matching_talks"],
         "talks_in_csv": sc["talks_in_csv"], "fully_free": s0 >= w0 and s1 <= w1, "free_minutes": ov,
         "visit": [hhmm(max(w0, s0)), hhmm(min(w1, s1))], "matching_talks_inside_window": inside[:8],
         "conveners": s.get("conveners_with_institutions", ""),
         "eff": round(sc["score"] * min(1.0, ov / max(s1 - s0, 1)), 2)}
    c.update(place(s))
    return c


def choose_orals(pool, w, args):
    """Best non-overlapping set of oral-type sessions: total effective score plus the locality bonus between
    consecutive picks. Weighted interval scheduling with a pairwise bonus."""
    pool = sorted(pool, key=lambda c: (mins(c["start"]), mins(c["end"])))
    n = len(pool)
    if not n:
        return []
    best, prev = [0.0] * n, [None] * n
    for i, c in enumerate(pool):
        best[i] = c["eff"]
        for j in range(i):
            p = pool[j]
            if mins(p["end"]) + needed_gap(p, c, args) <= mins(c["start"]):
                tot = best[j] + c["eff"] + bonus(p, c, w)
                if tot > best[i]:
                    best[i], prev[i] = tot, j
    i = max(range(n), key=lambda k: best[k])
    path = []
    while i is not None:
        path.append(pool[i])
        i = prev[i]
    return path[::-1]


def single_talk_alternates(day_talks, rec, slot, scores, args, skip=()):
    """Single talks inside the slot, from other sessions, offered as alternates to the whole-session pick."""
    s0, s1 = slot
    out = []
    for t in day_talks:
        if t["session_number"] == rec["session"] or t["session_number"] in skip or (t.get("format") or "").lower() == "poster":
            continue
        sc = talk_score(t)
        if sc < args.single_talk_min or not (t.get("start") and t.get("end")):
            continue
        if mins(t["start"]) < s0 or mins(t["end"]) > s1:
            continue
        why = []
        if t.get("watch_person") in ("1", 1):
            why.append("a watched person is on the author list")
        if talk_flags(t):
            why.append("it matches %d flags (%s)" % (len(talk_flags(t)), "; ".join(talk_flags(t))))
        out.append({
            "kind": "single_talk", "paper": t["paper_number"], "title": t["title"][:100], "session": t["session_number"],
            "start": t["start"], "end": t["end"], "venue": t.get("venue", ""), "area": t.get("area", ""),
            "room": t.get("room", ""), "talk_score": sc,
            "reason": "Single talk, not a whole session: %s. Its session scores %s against %s for the "
                      "recommended one, so a whole-session visit stays the default." % (
                          " and ".join(why) or "its own score is high",
                          scores.get(t["session_number"], {}).get("score", "n/a"), rec["score"])})
    out.sort(key=lambda x: -x["talk_score"])
    return out[:args.single_talks]


def pick_slots(day_sessions, day_talks, scores, w0, w1, args):
    w = weights(args)
    slots, picks = [], []

    def ok(s, poster):
        sc = scores[s["session_number"]]
        return sc["score"] >= args.min_pick_score and is_poster(s) == poster

    # stage 1: whole oral-type sessions
    pool = []
    for s in day_sessions:
        if not ok(s, False):
            continue
        s0, s1 = mins(s["start"]), mins(s["end"])
        if overlap(w0, w1, s0, s1) >= min(args.min_minutes, s1 - s0):
            pool.append(candidate(s, scores[s["session_number"]], w0, w1, args.min_minutes))
    path = choose_orals(pool, w, args)
    chosen = {c["session"] for c in path}
    for k, best in enumerate(path):
        b0, b1 = mins(best["start"]), mins(best["end"])
        near = path[k - 1] if k > 0 else (path[k + 1] if k + 1 < len(path) else None)
        rest = [c for c in pool if c["session"] not in chosen and overlap(b0, b1, mins(c["start"]), mins(c["end"])) > 0]
        rest.sort(key=lambda c: -(c["eff"] + (bonus(near, c, w) if near else 0)))
        alts = rest[:args.top - 1]
        singles = single_talk_alternates(day_talks, best, (b0, b1), scores, args, {c["session"] for c in alts})
        slots.append({"slot": [best["start"], best["end"]], "recommended": best, "alternates": alts,
                      "single_talk_alternates": singles})
        picks.append((b0, b1, best))
    # stage 2: poster sessions in the gaps the orals leave
    gaps, cur = [], w0
    for b0, b1, _ in sorted(picks, key=lambda x: x[0]):
        if b0 - args.buffer > cur:
            gaps.append((cur, b0 - args.buffer))
        cur = max(cur, b1 + args.buffer)
    if cur < w1:
        gaps.append((cur, w1))
    open_gaps = []
    for g0, g1 in gaps:
        if g1 - g0 < args.min_minutes:
            continue
        before = [c for b0, b1, c in picks if b1 <= g0 + args.buffer]
        after = [c for b0, b1, c in picks if b0 >= g1 - args.buffer]
        near = [x for x in (before[-1] if before else None, after[0] if after else None) if x]
        pool2 = []
        for s in day_sessions:
            if not ok(s, True):
                continue
            s0, s1 = mins(s["start"]), mins(s["end"])
            if overlap(g0, g1, s0, s1) >= min(args.min_minutes, s1 - s0):
                c = candidate(s, scores[s["session_number"]], g0, g1, args.min_minutes)
                c["kind"] = "poster_session"
                c["rank"] = c["eff"] + max([bonus(n, c, w) for n in near] or [0.0])
                pool2.append(c)
        pool2.sort(key=lambda c: -c["rank"])
        if pool2:
            slots.append({"slot": [hhmm(g0), hhmm(g1)], "recommended": pool2[0], "alternates": pool2[1:args.top],
                          "single_talk_alternates": []})
        else:
            open_gaps.append([hhmm(g0), hhmm(g1)])
    slots.sort(key=lambda x: x["slot"][0])
    return slots, open_gaps


def span(c):
    return (mins(c["visit"][0]), mins(c["visit"][1])) if c["kind"] == "poster_session" else (mins(c["start"]), mins(c["end"]))


def route(rec_picks, args):
    """Moves between consecutive recommended picks of one day."""
    items = sorted(rec_picks, key=lambda c: span(c)[0])
    out = []
    for a, b in zip(items, items[1:]):
        gap = span(b)[0] - span(a)[1]
        rel = relation(place(a), place(b))
        need = needed_gap(place(a), place(b), args)
        if rel in ("different venue", "different area"):
            if need:
                note = "Gap %d min against the %d min you gave: %s." % (gap, need, "tight" if gap < need else "ok")
            else:
                note = "No distance data available."
        elif rel == "unknown":
            note = "No room data to compare."
        else:
            note = ""
        out.append({"from": a["session"], "to": b["session"], "relation": rel, "gap_minutes": gap, "note": note})
    return out


def build(args):
    with open(args.busy, encoding="utf-8") as f:
        busy = json.load(f)
    sessions = read_csv(args.sessions)
    talks = read_csv(args.talks)
    scores = session_scores(sessions, talks)
    days = sorted({b["date"] for b in busy} | {s["date"] for s in sessions})
    if args.days:
        days = [d for d in days if d in args.days]
    ds, de = mins(args.day_start), mins(args.day_end)
    result = []
    for d in days:
        day_busy = [b for b in busy if b["date"] == d]
        wins = free_windows(day_busy, ds, de, args.buffer, args.min_minutes)
        day_sessions = [s for s in sessions if s["date"] == d and s.get("start") and s.get("end")]
        day_talks = [t for t in talks if t["date"] == d]
        wrecs, recs = [], []
        for w0, w1 in wins:
            rec = {"window": [hhmm(w0), hhmm(w1)], "minutes": w1 - w0, "slots": [], "open_gaps": []}
            if not args.gaps_only:
                rec["slots"], rec["open_gaps"] = pick_slots(day_sessions, day_talks, scores, w0, w1, args)
                recs += [s["recommended"] for s in rec["slots"]]
            wrecs.append(rec)
        conflicts = []
        for s in day_sessions:
            sc = scores[s["session_number"]]
            if sc["score"] < args.conflict_min_score or args.gaps_only:
                continue
            s0, s1 = mins(s["start"]), mins(s["end"])
            hit = [b for b in day_busy if overlap(s0, s1, mins(b["start"]), mins(b["end"])) > 0]
            if hit:
                conflicts.append({"session": s["session_number"], "title": s["title"], "start": s["start"],
                                  "end": s["end"], "score": sc["score"],
                                  "clashes_with": [{"title": b.get("title", "busy"), "start": b["start"],
                                                    "end": b["end"]} for b in hit]})
        conflicts.sort(key=lambda c: -c["score"])
        result.append({"date": d, "weekday": datetime.strptime(d, "%Y-%m-%d").strftime("%a"),
                       "busy": sorted(day_busy, key=lambda b: b["start"]), "windows": wrecs,
                       "route": route(recs, args), "conflicts": conflicts[:args.top * 3]})
    return result


# ------------------------------------------------------------------ text output

def line(tag, c):
    if c["kind"] == "poster_session":
        what = "poster session, visit %s-%s" % tuple(c["visit"])
    else:
        what = "whole session" + ("" if c["fully_free"] else ", visit %s-%s" % tuple(c["visit"]))
    return "- **%s** (%s) %s %s, %s-%s, %s. Score %s, %d of %d talks match." % (
        tag, what, c["session"], c["title"], c["start"], c["end"], c.get("room") or "room n/a", c["score"],
        c["matching_talks"], c["talks_in_csv"])


def markdown(result, args):
    L = []
    for day in result:
        L.append("## %s %s" % (day["weekday"], day["date"]))
        L.append("**Fixed:** " + ("; ".join("%s-%s %s" % (b["start"], b["end"], b.get("title", "busy"))
                                            for b in day["busy"]) or "none"))
        gaps = ["%s-%s (%s)" % (w["window"][0], w["window"][1], dur(w["minutes"])) for w in day["windows"]]
        L.append("**Free gaps:** " + ("; ".join(gaps) or "none of at least %d min" % args.min_minutes))
        if args.gaps_only:
            L.append("")
            continue
        for w in day["windows"]:
            L.append("")
            L.append("### Gap %s-%s" % tuple(w["window"]))
            for sl in w["slots"]:
                L.append(line("Recommended", sl["recommended"]))
                for t in sl["recommended"]["matching_talks_inside_window"][:4]:
                    L.append("  - %s %s%s %s" % (t["paper"], t["start"], " board " + t["board"] if t["board"] else "",
                                                 t["title"]))
                for c in sl["alternates"]:
                    L.append(line("Alternate", c))
                for t in sl["single_talk_alternates"]:
                    L.append("- **Single-talk alternate** %s %s, %s-%s, %s. %s" % (
                        t["paper"], t["title"], t["start"], t["end"], t["room"] or "room n/a", t["reason"]))
            for g in w["open_gaps"]:
                L.append("- **Still open** %s-%s: no session scores at least %s." % (g[0], g[1], args.min_pick_score))
            if not w["slots"] and not w["open_gaps"]:
                L.append("- **Still open** %s-%s: no session scores at least %s." % (
                    w["window"][0], w["window"][1], args.min_pick_score))
        if day["route"]:
            L.append("")
            L.append("### Route")
            for m in day["route"]:
                L.append("- %s to %s: %s, %d min between.%s" % (m["from"], m["to"], m["relation"], m["gap_minutes"],
                                                               " " + m["note"] if m["note"] else ""))
        if day["conflicts"]:
            L.append("")
            L.append("### High-scoring sessions that clash with a fixed commitment")
            for c in day["conflicts"]:
                L.append("- %s %s %s-%s (score %s) overlaps %s" % (c["session"], c["title"], c["start"], c["end"],
                         c["score"], ", ".join("%s %s-%s" % (x["title"], x["start"], x["end"]) for x in c["clashes_with"])))
        L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--busy", required=True)
    ap.add_argument("--sessions", required=True)
    ap.add_argument("--talks", required=True)
    ap.add_argument("--days", nargs="*")
    ap.add_argument("--day-start", default="08:00")
    ap.add_argument("--day-end", default="18:30")
    ap.add_argument("--buffer", type=int, default=10, help="minutes kept clear before and after a fixed commitment")
    ap.add_argument("--min-minutes", type=int, default=45, help="shortest useful free gap")
    ap.add_argument("--top", type=int, default=3, help="sessions per gap: the recommendation plus alternates")
    ap.add_argument("--conflict-min-score", type=float, default=3.0)
    ap.add_argument("--min-pick-score", type=float, default=3.0, help="lowest session score worth recommending")
    ap.add_argument("--compactness", choices=sorted(PRESETS), default="compact",
                    help="compact: one convention center, small bonus for staying in one room. "
                         "sprawling: strong bonus for staying in one area and venue")
    ap.add_argument("--room-bonus", type=float, help="points for two consecutive picks in the same room")
    ap.add_argument("--area-bonus", type=float, help="points for the same area (wing or zone)")
    ap.add_argument("--venue-bonus", type=float, help="points for the same venue (building)")
    ap.add_argument("--venue-move-minutes", type=int,
                    help="minutes a move between venues takes, as given by the user; no default exists")
    ap.add_argument("--area-move-minutes", type=int,
                    help="minutes a move between areas of one venue takes, as given by the user; no default exists")
    ap.add_argument("--single-talk-min", type=float, default=3.0, help="lowest talk score offered as a single-talk alternate")
    ap.add_argument("--single-talks", type=int, default=2, help="single-talk alternates per slot")
    ap.add_argument("--gaps-only", action="store_true", help="print the free gaps and stop")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = build(a)
    if a.json:
        json.dump(res, sys.stdout, indent=1, ensure_ascii=False)
        print()
    else:
        print(markdown(res, a))


if __name__ == "__main__":
    main()
