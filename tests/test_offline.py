"""Offline tests with synthetic data only. Run: python3 -I tests/test_offline.py (from the repo root)."""
import importlib.util
import json
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


harvest, free_slots, profile_terms = load("harvest"), load("free_slots"), load("profile_terms")


class CleanTests(unittest.TestCase):
    def test_strips_tags_and_keeps_inline_text_joined(self):
        self.assertEqual(harvest.clean("<p>CO<sub>2</sub> rises</p><p>Next</p>"), "CO2 rises Next")

    def test_mojibake_stray_a(self):
        self.assertEqual(harvest.clean("NISARÂ’s cadence"), "NISAR’s cadence")

    def test_double_encoded_apostrophe(self):
        self.assertEqual(harvest.clean("itâ€™s"), "it’s")

    def test_plain_unicode_is_untouched(self):
        self.assertEqual(harvest.clean("Café Ångström"), "Café Ångström")


class PeopleTests(unittest.TestCase):
    def test_numbered_affiliations(self):
        td = ("<b>Ari Example</b><sup>1</sup>, Bo Sample<sup>2</sup> and Cy Test<sup>1,2</sup>, "
              "(1)Example State University, Exampleville, TX, United States(2)Sample Lab, Samplebrook, CO, United States")
        pres, authors, _raw, method = harvest.parse_people(td)
        self.assertEqual(method, "numbered")
        self.assertEqual(pres, "Ari Example")
        self.assertEqual([n for n, _ in authors], ["Ari Example", "Bo Sample", "Cy Test"])
        self.assertEqual(len(authors[2][1]), 2)

    def test_shared_institution_without_numbers(self):
        td = "<b>Ari Example</b>, Bo Sample and Cy Test, Example State University, Exampleville, TX"
        _p, authors, _raw, method = harvest.parse_people(td)
        self.assertEqual(method, "heuristic")
        self.assertEqual([n for n, _ in authors], ["Ari Example", "Bo Sample", "Cy Test"])
        self.assertTrue(authors[0][1][0].startswith("Example State University"))

    def test_when(self):
        self.assertEqual(harvest.when("2026-12-08_13:40:00_15:10:00"), ("2026-12-08", "Tue", "13:40", "15:10"))
        self.assertEqual(harvest.when("garbage"), ("", "", "", ""))


class ProfileTests(unittest.TestCase):
    def write(self, obj):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(obj, f)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_phrases_are_quoted_and_names_search_by_surname(self):
        prof = harvest.load_profile(self.write({"search_terms": ["InSAR", "land subsidence"],
                                                "watch_names": ["Ana Maria Example"]}), ["Sentinel-1"])
        self.assertEqual(prof["terms"], ["InSAR", '"land subsidence"', "Sentinel-1", "Example"])

    def test_name_regex_allows_middle_initial_only(self):
        r = harvest.name_regex("Ana Example")
        self.assertTrue(r.search("Ana Example 1"))
        self.assertTrue(r.search("Ana B. Example"))
        self.assertFalse(r.search("Anabel Example"))
        self.assertFalse(r.search("Example Ana"))

    def test_default_flags_one_per_term(self):
        prof = harvest.load_profile(self.write({"search_terms": ["InSAR", "land subsidence"]}), [])
        self.assertEqual(sorted(prof["flags"]), ["InSAR", "land subsidence"])
        self.assertTrue(prof["flags"]["InSAR"].search("an insar study"))
        self.assertFalse(prof["flags"]["InSAR"].search("PInSARx"))

    def test_area_from_room_name(self):
        self.assertEqual(harvest.area_of("2000 - West"), "West")
        self.assertEqual(harvest.area_of("307-308 - South"), "South")
        self.assertEqual(harvest.area_of("South - Poster Hall (Hall ABC)"), "South")
        self.assertEqual(harvest.area_of("Hall F - Innovation Stage"), "")

    def test_base_url_normalisation(self):
        api = harvest.Api("https://example.org/prog/meetingapp.cgi/Search/0?x=1", None)
        self.assertEqual(api.api, "https://example.org/prog/meetingapi.cgi/")
        self.assertEqual(api.app, "https://example.org/prog/meetingapp.cgi/")

    def test_prune_drops_empties(self):
        self.assertEqual(harvest.prune({"a": "", "b": [], "c": {"d": None, "e": 1}, "f": 0}), {"c": {"e": 1}, "f": 0})


class Args:
    """Defaults that mirror the command line of free_slots.py."""
    day_start, day_end = "08:00", "18:00"
    buffer, min_minutes, top = 10, 45, 3
    conflict_min_score, min_pick_score = 3.0, 3.0
    compactness = "compact"
    room_bonus = area_bonus = venue_bonus = None
    venue_move_minutes = area_move_minutes = None
    single_talk_min, single_talks = 3.0, 2
    gaps_only = False
    days = None

    def __init__(self, **kw):
        self.__dict__.update(kw)


def srow(num, start, end, venue, area, room, typ="Oral", flags="InSAR"):
    return {"session_number": num, "title": "Session " + num, "type": typ, "date": "2026-12-08", "start": start,
            "end": end, "venue": venue, "area": area, "room": room, "conveners_with_institutions": "",
            "flags_in_title_or_description": flags}


def trow(num, session, start, end, flags="InSAR", watch="0", fmt="Oral", board=""):
    return {"paper_number": num, "title": "Talk " + num, "session_number": session, "date": "2026-12-08",
            "start": start, "end": end, "flags": flags, "watch_person": watch, "format": fmt, "poster_board": board,
            "venue": "", "area": "", "room": ""}


class SlotTests(unittest.TestCase):
    def files(self, sessions, talks, busy=()):
        import csv
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        paths = {}
        for name, rows in (("sessions", sessions), ("talks", talks)):
            path = os.path.join(d, name + ".csv")
            cols = sorted({k for r in rows for k in r})
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=cols)
                w.writeheader()
                w.writerows(rows)
            paths[name] = path
        bp = os.path.join(d, "busy.json")
        with open(bp, "w", encoding="utf-8") as f:
            json.dump(list(busy), f)
        return Args(busy=bp, sessions=paths["sessions"], talks=paths["talks"])

    def test_free_windows_apply_buffer_and_minimum(self):
        busy = [{"start": "12:00", "end": "13:00"}]
        w = free_slots.free_windows(busy, 8 * 60, 18 * 60, 10, 45)
        self.assertEqual(w, [(480, 710), (790, 1080)])
        w = free_slots.free_windows([{"start": "08:30", "end": "17:50"}], 8 * 60, 18 * 60, 10, 45)
        self.assertEqual(w, [])

    def test_sample_plan_has_conflict_and_whole_sessions(self):
        a = Args(busy=os.path.join(ROOT, "examples", "busy.example.json"),
                 sessions=os.path.join(ROOT, "examples", "sample_out", "sessions.csv"),
                 talks=os.path.join(ROOT, "examples", "sample_out", "talks.csv"))
        res = {d["date"]: d for d in free_slots.build(a)}
        self.assertEqual([c["session"] for c in res["2026-12-09"]["conflicts"]], ["H99H"])
        tue_pm = res["2026-12-08"]["windows"][1]["slots"]
        self.assertEqual(tue_pm[0]["recommended"]["session"], "G99D")
        self.assertEqual(tue_pm[0]["recommended"]["kind"], "whole_session")
        self.assertEqual(tue_pm[0]["alternates"][0]["session"], "H99J")
        starts = [x["slot"][0] for x in tue_pm]
        self.assertEqual(starts, sorted(starts))

    def test_compactness_changes_the_pick(self):
        # G1 is a strong morning session. Two afternoon candidates overlap: G2 scores higher but sits in another
        # venue, G3 scores lower but is next door to G1's area. Compact takes G2, sprawling takes G3.
        sessions = [srow("G1", "13:00", "14:30", "Center", "Hall A", "Center 1 - Hall A"),
                    srow("G2", "15:00", "16:30", "Hotel", "Ballroom", "Hotel Ballroom"),
                    srow("G3", "15:00", "16:30", "Center", "Hall A", "Center 2 - Hall A")]
        talks = [trow("G1-1", "G1", "13:00", "13:15", "InSAR; NISAR"), trow("G1-2", "G1", "13:15", "13:30", "InSAR; NISAR"),
                 trow("G2-1", "G2", "15:00", "15:15", "InSAR; NISAR"), trow("G2-2", "G2", "15:15", "15:30", "InSAR; NISAR"),
                 trow("G3-1", "G3", "15:00", "15:15", "InSAR"), trow("G3-2", "G3", "15:15", "15:30", "InSAR")]
        a = self.files(sessions, talks)
        day = free_slots.build(a)[0]
        picks = [s["recommended"]["session"] for s in day["windows"][0]["slots"]]
        self.assertEqual(picks, ["G1", "G2"])
        a.compactness = "sprawling"
        day = free_slots.build(a)[0]
        picks = [s["recommended"]["session"] for s in day["windows"][0]["slots"]]
        self.assertEqual(picks, ["G1", "G3"])
        self.assertEqual(day["route"][0]["relation"], "same area")

    def test_route_never_invents_a_distance(self):
        sessions = [srow("G1", "09:00", "10:00", "Center", "Hall A", "Center 1 - Hall A"),
                    srow("G2", "10:15", "11:15", "Hotel", "Ballroom", "Hotel Ballroom")]
        talks = [trow("G1-1", "G1", "09:00", "09:15", "InSAR; NISAR"), trow("G2-1", "G2", "10:15", "10:30", "InSAR; NISAR")]
        a = self.files(sessions, talks)
        route = free_slots.build(a)[0]["route"]
        self.assertEqual(route[0]["relation"], "different venue")
        self.assertIn("No distance data available", route[0]["note"])
        a.venue_move_minutes = 30
        # with a 30 minute move the two sessions are 15 minutes apart, so the second pick is dropped
        picks = [s["recommended"]["session"] for s in free_slots.build(a)[0]["windows"][0]["slots"]]
        self.assertEqual(picks, ["G1"])

    def test_single_talk_is_offered_only_as_alternate_with_reason(self):
        sessions = [srow("G1", "09:00", "10:30", "Center", "Hall A", "R1"),
                    srow("G2", "09:00", "10:30", "Center", "Hall A", "R2"),
                    srow("G3", "09:00", "10:30", "Center", "Hall A", "R3"),
                    srow("G4", "09:00", "10:30", "Center", "Hall A", "R4", flags="")]
        talks = [trow("G1-1", "G1", "09:00", "09:15", "InSAR; NISAR"), trow("G1-2", "G1", "09:15", "09:30", "InSAR; NISAR"),
                 trow("G2-1", "G2", "09:00", "09:15", "InSAR; NISAR"), trow("G2-2", "G2", "09:15", "09:30", "InSAR; NISAR"),
                 trow("G3-1", "G3", "09:00", "09:15", "InSAR; NISAR"), trow("G3-2", "G3", "09:15", "09:30", "InSAR; NISAR"),
                 trow("G4-1", "G4", "09:30", "09:45", "", watch="1"), trow("G4-2", "G4", "09:45", "10:00", "")]
        day = free_slots.build(self.files(sessions, talks))[0]
        slot = day["windows"][0]["slots"][0]
        self.assertEqual(slot["recommended"]["kind"], "whole_session")
        self.assertEqual(slot["recommended"]["session"], "G1")
        self.assertEqual(len(slot["alternates"]), 2)
        single = slot["single_talk_alternates"]
        self.assertEqual([t["paper"] for t in single], ["G4-1"])
        self.assertIn("watched person", single[0]["reason"])
        self.assertIn("Single talk, not a whole session", single[0]["reason"])

    def test_gaps_only_and_open_gaps(self):
        sessions = [srow("G1", "09:00", "10:00", "Center", "Hall A", "R1")]
        talks = [trow("G1-1", "G1", "09:00", "09:15", "InSAR; NISAR")]
        a = self.files(sessions, talks, busy=[{"date": "2026-12-08", "start": "12:00", "end": "13:00", "title": "Lunch"}])
        a.gaps_only = True
        day = free_slots.build(a)[0]
        self.assertEqual([w["window"] for w in day["windows"]], [["08:00", "11:50"], ["13:10", "18:00"]])
        self.assertTrue(all(w["slots"] == [] for w in day["windows"]))
        a.gaps_only = False
        day = free_slots.build(a)[0]
        self.assertEqual(day["windows"][1]["open_gaps"], [["13:10", "18:00"]])


class TermTests(unittest.TestCase):
    def test_bibtex_and_phrases(self):
        with open(os.path.join(ROOT, "examples", "synthetic_publications.bib"), encoding="utf-8") as f:
            recs = profile_terms.parse_bibtex(f.read())
        self.assertEqual(len(recs), 5)
        self.assertEqual(recs[0]["year"], "2025")
        records = [" . ".join(r.get(k, "") for k in ("title", "abstract", "keywords")) for r in recs]
        phrases, acronyms = profile_terms.analyse(records, 30)
        self.assertIn("InSAR", [p for p, _ in phrases])
        self.assertIn("InSAR", [a for a, _ in acronyms])


if __name__ == "__main__":
    unittest.main(verbosity=1)
