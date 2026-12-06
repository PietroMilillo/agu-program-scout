#!/usr/bin/env python3
"""Harvest talks and sessions from a Confex-style online program through its public JSON API.

Read-only. Standard library only. Run it isolated:

    python3 -I scripts/harvest.py --base-url https://studio.m-anage.com/agu/agu26/ \
        --days 2026-12-07 2026-12-08 --profile profile.json --out ./out --tz America/Los_Angeles

Outputs in --out: talks.csv, sessions.csv, harvest_summary.json, cache.json.gz (re-runs are fast).
Tested against AGU26 only. See references/api-notes.md for the API facts this relies on.

Politeness, on by default: one request at a time, at least --delay seconds (default 1.0) between requests, a
descriptive User-Agent, a cache so nothing is fetched twice, and a check of the host's robots.txt before the first
request to the API. A Crawl-delay in robots.txt raises the delay. If robots.txt disallows the API path for this
client, the run stops unless --ignore-robots is given. Only the user makes that call, after reading the meeting's
terms of use. HTTP 401, 403 or repeated 429/503 answers stop the run; a block is final for that run.
"""
import argparse
import collections
import csv
import gzip
import html
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

VERSION = "1.0"
UA = "agu-program-scout/%s (read-only client for public program data)" % VERSION

# ----------------------------------------------------------------------------------------------
# HTTP with a memoizing cache
# ----------------------------------------------------------------------------------------------


class Blocked(Exception):
    """robots.txt or the server says stop. The run ends; nothing retries by another route."""


UA_TOKEN = "agu-program-scout"


def parse_robots(text):
    """Group the lines of a robots.txt into [{'agents': [...], 'rules': [(allow|disallow, pattern)], 'delay': float}]."""
    groups, cur, collecting = [], None, False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = [x.strip() for x in line.split(":", 1)]
        k = k.lower()
        if k == "user-agent":
            if cur is None or not collecting:
                cur = {"agents": [], "rules": [], "delay": None}
                groups.append(cur)
            cur["agents"].append(v.lower())
            collecting = True
        elif cur is not None:
            collecting = False
            if k in ("allow", "disallow"):
                cur["rules"].append((k, v))
            elif k == "crawl-delay":
                try:
                    cur["delay"] = float(v)
                except ValueError:
                    pass
    return groups


def robots_decision(text, token, path):
    """-> (allowed, crawl_delay, matching_rule). Longest matching pattern wins; * and a trailing $ are honoured.

    The group that names this client wins; otherwise the * group applies; with neither, everything is allowed."""
    groups = parse_robots(text)
    token = token.lower()
    group = next((g for g in groups if any(a != "*" and a in token for a in g["agents"])), None)
    if group is None:
        group = next((g for g in groups if "*" in g["agents"]), None)
    if group is None:
        return True, None, ""
    best, verdict = -1, True
    for kind, pat in group["rules"]:
        if not pat:
            continue
        rx = re.escape(pat.rstrip("$")).replace(r"\*", ".*") + ("$" if pat.endswith("$") else "")
        if re.match(rx, path) and len(pat) > best:
            best, verdict = len(pat), kind == "allow"
        elif re.match(rx, path) and len(pat) == best and kind == "allow":
            verdict = True
    rule = "" if best < 0 else next(k + ": " + p for k, p in group["rules"] if len(p) == best)
    return verdict, group["delay"], rule


def kind_of(path):
    return path.split("?")[0].split("/")[0]


class Api:
    def __init__(self, base_url, cache_path, refresh=False, workers=1, delay=1.0, ignore_robots=False, pause=1.0):
        base = base_url.strip()
        base = re.sub(r"meeting(app|api)\.cgi.*$", "", base).rstrip("/") + "/"
        self.root = base
        self.api = base + "meetingapi.cgi/"
        self.app = base + "meetingapp.cgi/"
        self.cache_path = cache_path
        self.workers = workers
        self.delay = delay
        self.eff_delay = delay
        self.ignore_robots = ignore_robots
        self.pause = pause  # scales retry waits; tests set it small
        self.data = {}
        self.failed = []
        self.requests = 0
        self.touched = set()  # every path this run needed, cached or not: the cost of a cold run
        self.net_by_kind = collections.Counter()
        self.robots = {"checked": False}
        self._lock = threading.Lock()
        self._next = 0.0
        self._robots_lock = threading.Lock()
        if cache_path and os.path.exists(cache_path) and not refresh:
            try:
                with gzip.open(cache_path, "rt", encoding="utf-8") as f:
                    c = json.load(f)
                if c.get("base") == self.root:
                    self.data = c.get("data", {})
            except Exception as e:  # a bad cache is not fatal
                print("cache ignored:", e, file=sys.stderr)

    # -- pacing -------------------------------------------------------------------------------
    def _pace(self):
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.eff_delay
        if start > now:
            time.sleep(start - now)

    def _fetch(self, url, tries=4, accept="application/json"):
        """GET with pacing, retries and stop rules. Returns the body bytes; raises Blocked or the last error."""
        last = None
        for i in range(tries):
            self._pace()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise Blocked("HTTP %d from %s. The server refuses this client; stopping." % (e.code, urllib.parse.urlsplit(url).netloc))
                if e.code in (429, 503):
                    ra = e.headers.get("Retry-After", "") if e.headers else ""
                    wait = min(int(ra), 300) if ra.isdigit() else 30 * (i + 1) * self.pause
                    if i == tries - 1:
                        raise Blocked("The server answered HTTP %d %d times and asked us to slow down; stopping." % (e.code, tries))
                    time.sleep(wait)
                    last = e
                    continue
                if e.code in (404, 410):
                    raise
                last = e
            except Exception as e:  # noqa: BLE001
                last = e
            if i < tries - 1:
                time.sleep(1.5 * (i + 1) * self.pause)
        raise last

    def ensure_robots(self):
        """Read robots.txt once, before the first network request to the API."""
        if self.robots["checked"]:
            return
        with self._robots_lock:
            if self.robots["checked"]:
                return
            parts = urllib.parse.urlsplit(self.root)
            info = {"checked": True, "url": "%s://%s/robots.txt" % (parts.scheme, parts.netloc)}
            text = None
            try:
                text = self._fetch(info["url"], tries=2, accept="text/plain").decode("utf-8", "replace")
            except Blocked:
                raise
            except urllib.error.HTTPError as e:
                info["status"] = "HTTP %d" % e.code  # 404 means no rules
            except Exception as e:  # noqa: BLE001
                info["status"] = "unreadable: %s" % str(e)[:80]
            api_path = urllib.parse.urlsplit(self.api).path + "Search/0"
            allowed, crawl, rule = robots_decision(text, UA_TOKEN, api_path)
            info.update({"api_path_checked": api_path, "api_allowed": allowed, "crawl_delay": crawl,
                         "matching_rule": rule, "overridden": False})
            if crawl and crawl > self.eff_delay:
                self.eff_delay = crawl
            self.robots.update(info)
            if not allowed:
                if not self.ignore_robots:
                    raise Blocked(
                        "robots.txt at %s disallows the API path %s for this client (rule '%s'). Stopping. Read the "
                        "meeting's terms of use; if the user decides to go ahead, rerun with --ignore-robots."
                        % (info["url"], api_path, rule))
                self.robots["overridden"] = True
                print("NOTE: robots.txt disallows %s (rule '%s'); continuing because --ignore-robots was given."
                      % (api_path, rule), file=sys.stderr)

    # -- requests -----------------------------------------------------------------------------
    def get(self, path, tries=4):
        self.touched.add(path)
        if path in self.data:
            return self.data[path]
        self.ensure_robots()
        try:
            body = self._fetch(self.api + path, tries)
            j = prune(json.loads(body.decode("utf-8")))
        except Blocked:
            raise
        except Exception as e:  # noqa: BLE001
            self.failed.append({"path": path[:120], "error": str(e)[:120]})
            print("FAILED", path[:90], e, file=sys.stderr)
            return None
        self.requests += 1
        self.net_by_kind[kind_of(path)] += 1
        self.data[path] = j
        return j

    def todo(self, paths):
        return sum(1 for p in set(paths) if p not in self.data)

    def announce(self, what, paths):
        n = self.todo(paths)
        if n:
            print("fetching %d %s, about %.0f min at %.1f s apart" % (n, what, n * self.eff_delay / 60, self.eff_delay),
                  file=sys.stderr)

    def search(self, term, day, kind, page, size=100, sort="Relevance"):
        q = {"sort": sort, "size": size, "page": page, "ModelType": kind, "Day": "Day/" + day}
        if term:
            q["searchterm"] = term
        return self.get("Search/0?" + urllib.parse.urlencode(q))

    def map(self, fn, items):
        if self.workers <= 1:
            return [fn(x) for x in items]
        with ThreadPoolExecutor(self.workers) as ex:
            return list(ex.map(fn, items))

    def save(self):
        if not self.cache_path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.cache_path)), exist_ok=True)
        with gzip.open(self.cache_path, "wt", encoding="utf-8") as f:
            json.dump({"base": self.root, "data": self.data}, f)


def prune(o):
    """Drop empty values so the cache stays small. Readers must use .get() with defaults."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            v = prune(v)
            if v not in ("", None, [], {}):
                out[k] = v
        return out
    if isinstance(o, list):
        return [prune(x) for x in o]
    return o


# ----------------------------------------------------------------------------------------------
# Text cleaning
# ----------------------------------------------------------------------------------------------

TAG = re.compile(r"<[^>]+>")
BLOCK = re.compile(r"</?(?:p|br|div|li|ul|ol|h\d|tr|td)\b[^>]*>", re.I)
# The program stores some characters as UTF-8 that was decoded as cp1252: U+0092 shows up as "Â" + right quote.
STRAY_A = re.compile(r"\u00c2(?=[\u00a0-\u00bf\u2018\u2019\u201a\u201c\u201d\u201e\u2020\u2021\u2022\u2013\u2014\u02dc\u2122\u2026\u2039\u203a])")
DOUBLE_ENC = re.compile(r"\u00e2\u20ac|\u00c3[\u0080-\u00bf]")


def clean(s):
    if s is None:
        return ""
    s = str(s)
    if DOUBLE_ENC.search(s):
        try:
            s = s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    s = html.unescape(TAG.sub("", BLOCK.sub(" ", s)))
    s = STRAY_A.sub("", s).replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip()


INST = re.compile(
    r"Universit|Univ\.|Institut|Laborator|\bLab\b|Cent(er|re)\b|College|Department|Dept|School|Agency|Survey|"
    r"\bNASA\b|NOAA|USGS|Observator|Academy|Research|Foundation|Compan|Corporation|\bInc\b|LLC|Ltd|Service|"
    r"Administration|Societ|Associat|Division|Facult|Council|Ministry|CNRS|GFZ|Organization Not Listed|"
    r"Consult|Group|Office|Program|Network|Museum|Hospital|Fraunhofer|Politecnico|Politechnic|Technolog|"
    r"Geoscience|Sciences\b|Engineering", re.I)
SUFFIX = re.compile(r"^(Ph\.? ?D\.?|Dr\.?|Prof\.?|M\.?D\.?|Jr\.?|Sr\.?|III|II|M\.?S\.?|MSc|MBA)$", re.I)


def parse_people(td):
    """TopDisplay -> (presenter, [(name, [affiliations])], raw_text, method).

    method is "numbered" (affiliations carry (1)(2) markers), "heuristic" (one shared institution), or "raw".
    """
    td = td or ""
    pres = re.search(r"<b>(.*?)</b>", td)
    presenter = clean(pres.group(1)) if pres else ""
    m = re.search(r"\(1\)", td)
    top, aff_text = (td[:m.start()], td[m.start():]) if m else (td, "")
    affs = {}
    parts = re.split(r"\((\d+)\)", aff_text)
    for i in range(1, len(parts) - 1, 2):
        affs[parts[i]] = clean(parts[i + 1]).strip(" ,")
    authors, pos = [], 0
    for sm in re.finditer(r"<sup>([\d,]+)</sup>", top):
        name = clean(top[pos:sm.start()])
        name = re.sub(r"^(,|and)\s+", "", name).strip(" ,")
        pos = sm.end()
        if name:
            authors.append((name, [affs.get(n, "") for n in sm.group(1).split(",") if affs.get(n, "")]))
    if authors:
        return presenter, authors, clean(td), "numbered"
    raw = clean(td)
    segs = [s.strip() for s in raw.split(", ")]
    names, i = [], 0
    while i < len(segs) and not INST.search(segs[i]):
        for part in re.split(r"\s+and\s+", segs[i]):
            part = part.strip()
            if SUFFIX.match(part) and names:
                names[-1] += ", " + part
            elif part:
                names.append(part)
        i += 1
    if names and i < len(segs) and len(names) <= 40:
        aff = ", ".join(segs[i:])
        return presenter, [(n, [aff]) for n in names], raw, "heuristic"
    return presenter, [], raw, "raw"


def when(sortable):
    """'YYYY-MM-DD_HH:MM:SS_HH:MM:SS' (venue local time) -> (date, weekday, start, end)."""
    try:
        d, a, b = sortable.split("_")
        return d, datetime.strptime(d, "%Y-%m-%d").strftime("%a"), a[:5], b[:5]
    except Exception:  # noqa: BLE001
        return "", "", "", ""


# ----------------------------------------------------------------------------------------------
# Profile
# ----------------------------------------------------------------------------------------------


def quote_term(t):
    t = t.strip()
    if " " in t and not (t.startswith('"') and t.endswith('"')):
        return '"%s"' % t
    return t


def name_regex(full_name):
    """'Ana Maria Example' matches 'Ana Example', 'Ana M. Example' and 'Ana Maria Example'."""
    toks = full_name.split()
    if len(toks) == 1:
        return re.compile(r"\b" + re.escape(toks[0]) + r"\b", re.I)
    mid = r"(?:\s+[\w.\-']+){0,2}?\s+"
    return re.compile(r"\b" + re.escape(toks[0]) + r"\b" + mid + re.escape(toks[-1]) + r"\b", re.I)


def load_profile(path, extra_terms):
    p = {}
    if path:
        with open(path, encoding="utf-8") as f:
            p = json.load(f)
    terms = []
    for t in list(p.get("search_terms", [])) + list(extra_terms or []):
        t = quote_term(t)
        if t and t.lower() not in [x.lower() for x in terms]:
            terms.append(t)
    watch = [w.strip() for w in p.get("watch_names", []) if w.strip()]
    name_terms = []
    for w in watch:  # the API does not match quoted full names: search the surname, filter on the full name locally
        sur = re.sub(r"[^\w\-']", "", w.split()[-1])
        if sur and sur.lower() not in [x.lower() for x in name_terms + terms]:
            name_terms.append(sur)
    flags = {}
    for name, pat in (p.get("flags") or {}).items():
        flags[name] = re.compile(pat, re.I)
    if not flags:  # fall back to one flag per search term
        for t in terms:
            raw = t.strip('"')
            pat = re.escape(raw)
            if re.match(r"^\w", raw) and re.search(r"\w$", raw):
                pat = r"\b" + pat + r"\b"
            flags[raw] = re.compile(pat, re.I)
    keep_flags = p.get("keep_flags") or list(flags)
    unknown = [k for k in keep_flags if k not in flags]
    if unknown:
        sys.exit("profile error: keep_flags names not in flags: %s" % unknown)
    return {
        "terms": terms + name_terms,
        "watch": watch,
        "watch_re": [name_regex(w) for w in watch],
        "flags": flags,
        "keep_flags": keep_flags,
        "exclude": [re.compile(x, re.I) for x in p.get("exclude_patterns", [])],
        "full_sessions": set(p.get("full_sessions", [])),
        "plan_sessions": set(p.get("plan_sessions", [])),
        "expand": p.get("expand_sessions_matching", True),
    }


# ----------------------------------------------------------------------------------------------
# Helpers over API records
# ----------------------------------------------------------------------------------------------


def area_of(room_name):
    """Wing or zone word taken from a room name such as '2000 - West' or 'South - Poster Hall (Hall ABC)'.

    A naming heuristic seen in AGU26 room names. It is not a map; leave it empty when no pattern fits."""
    m = re.search(r" - ([A-Za-z]+)$", room_name) or re.match(r"^([A-Za-z]+) - ", room_name)
    return m.group(1) if m else ""


def ids(lst):
    return [x.split("/")[-1] for x in (lst or [])]


def session_id_of(paper):
    for x in paper.get("ParentList_ParentEntries", []):
        if x.startswith("Session/"):
            return x.split("/")[1]
    return ""


def index_value(rec, field):
    for x in rec.get("ChildList_FieldIndice", []):
        if x.startswith("Index/%s~" % field):
            return x.split("~", 1)[1]
    return ""


def is_withdrawn(p):
    t = clean(p.get("Title")).upper()
    return t.startswith("ABSTRACT WITHDRAWN") or t.startswith("WITHDRAWN")


def role_record(j):
    return {k: j.get(k, "") for k in (
        "Person_FirstName", "Person_LastName", "Person_Affiliation", "Person_Department", "Person_City",
        "Person_StateProvince", "Person_Country", "Priority", "Presenter", "Role_FormattedName", "Personid")}


def role_affiliation(x):
    return ", ".join(clean(v) for v in (x.get("Person_Affiliation"), x.get("Person_Department"), x.get("Person_City"),
                                        x.get("Person_StateProvince"), x.get("Person_Country")) if clean(v))


def role_priority(x):
    try:
        return float(x.get("Priority") or 999)
    except ValueError:
        return 999.0


# ----------------------------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", required=True, help="Program root, e.g. https://studio.m-anage.com/agu/agu26/ "
                    "(the meetingapp.cgi or meetingapi.cgi address works too)")
    ap.add_argument("--days", nargs="+", required=True, metavar="YYYY-MM-DD", help="Conference days to harvest")
    ap.add_argument("--profile", help="Profile JSON (search_terms, flags, watch_names, full_sessions, ...)")
    ap.add_argument("--terms", nargs="*", default=[], help="Extra search terms; phrases are quoted for you")
    ap.add_argument("--out", required=True, help="Output folder (created)")
    ap.add_argument("--tz", default="venue local time", help="Venue time zone label written to the CSVs "
                    "(the program times are already venue local; nothing is converted)")
    ap.add_argument("--cache", help="Cache file (default: OUT/cache.json.gz)")
    ap.add_argument("--refresh", action="store_true", help="Ignore the cache and fetch again")
    ap.add_argument("--max-pages", type=int, default=4, help="Result pages (100 hits each) per term and day (default 4)")
    ap.add_argument("--expand-max-talks", type=int, default=12, help="Pull every talk of a session whose title or "
                    "description matches a keep flag when it has at most this many talks (0 turns it off)")
    ap.add_argument("--plan-sessions", nargs="*", default=[], help="Session numbers in your plan; sets in_plan=1")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to the server (default 1.0; "
                    "a larger Crawl-delay in robots.txt wins)")
    ap.add_argument("--workers", type=int, default=1, help="parallel connections (default 1; the delay still applies "
                    "to the combined stream)")
    ap.add_argument("--ignore-robots", action="store_true", help="continue although robots.txt disallows the API path. "
                    "Use only after the user has read the meeting's terms of use and said yes")
    ap.add_argument("--convener-roles", choices=("plan", "all", "none"), default="plan", help="fetch Role records "
                    "(Primary Convener, Chair) for the sessions in --plan-sessions (default), all shown sessions, or none")
    ap.add_argument("--probe", action="store_true", help="Count sessions per day and stop (checks URL and days)")
    a = ap.parse_args(argv)

    for d in a.days:
        try:
            datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            sys.exit("bad day %r, use YYYY-MM-DD" % d)
    prof = load_profile(a.profile, a.terms)
    prof["plan_sessions"] |= set(a.plan_sessions)
    os.makedirs(a.out, exist_ok=True)
    api = Api(a.base_url, a.cache or os.path.join(a.out, "cache.json.gz"), a.refresh, a.workers, a.delay,
              a.ignore_robots)
    days = list(a.days)
    summary = {"tool": "agu-program-scout harvest.py " + VERSION, "base_url": api.root, "days": days,
               "timezone_label": a.tz, "search_terms": prof["terms"], "watch_names_count": len(prof["watch"]),
               "keep_flags": prof["keep_flags"], "max_pages": a.max_pages,
               "run_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    t0, rc = time.monotonic(), 0
    try:
        run(a, api, prof, days, summary)
    except Blocked as e:
        summary["stopped"] = str(e)
        print("STOPPED:", e, file=sys.stderr)
        rc = 3
    finally:
        summary["failed_requests"] = api.failed
        summary["network_requests_this_run"] = api.requests
        summary["network_requests_by_kind"] = dict(api.net_by_kind)
        summary["requests_needed_for_a_cold_run"] = len(api.touched)
        summary["requests_needed_by_kind"] = dict(collections.Counter(kind_of(p) for p in api.touched))
        summary["delay_seconds"] = {"asked": api.delay, "effective": api.eff_delay, "workers": api.workers}
        summary["cold_run_minutes_at_effective_delay"] = round(len(api.touched) * api.eff_delay / 60, 1)
        summary["robots_txt"] = api.robots
        summary["elapsed_seconds"] = round(time.monotonic() - t0, 1)
        with open(os.path.join(a.out, "harvest_summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1, ensure_ascii=False)
        api.save()
    if api.failed:
        print("WARNING: %d requests failed; see harvest_summary.json" % len(api.failed), file=sys.stderr)
    if rc:
        sys.exit(rc)


def run(a, api, prof, days, summary):
    # 1. every session on the requested days (metadata, conveners, talk lists)
    sessions = {}

    def sess_page(args):
        day, p = args
        return day, api.search("", day, "Session", p, sort="FinalNumber")

    firsts = api.map(sess_page, [(d, 1) for d in days])
    jobs, per_day = [], {}
    for day, j in firsts:
        if not j:
            continue
        per_day[day] = j.get("total", 0)
        for h in j.get("ChildList_Hits", []):
            sessions[h["id"]] = h
        jobs += [(day, p) for p in range(2, j.get("page_max", 1) + 1)]
    for _day, j in api.map(sess_page, jobs):
        if j:
            for h in j.get("ChildList_Hits", []):
                sessions[h["id"]] = h
    summary["sessions_per_day_reported"] = per_day
    summary["sessions_loaded"] = len(sessions)
    print("sessions", len(sessions), per_day, file=sys.stderr)
    if a.probe:
        return
    if not sessions:
        sys.exit("No sessions came back. Check --base-url and --days (a day outside the meeting returns nothing).")
    by_num = {h.get("FinalNumber"): h for h in sessions.values() if h.get("FinalNumber")}
    for n in sorted(prof["full_sessions"] | prof["plan_sessions"]):
        if n not in by_num:
            summary.setdefault("unknown_session_numbers", []).append(n)

    # 2. keyword search for talks (matching is OR across words, so phrases are quoted)
    papers, source = {}, {}

    def paper_page(args):
        term, day, p = args
        return api.search(term, day, "Paper", p)

    combos = [(t, d, 1) for t in prof["terms"] for d in days]
    more = []
    for (t, d, _), j in zip(combos, api.map(paper_page, combos)):
        if not j:
            continue
        for h in j.get("ChildList_Hits", []):
            if h.get("_name") == "Paper":
                papers[h["id"]] = h
                source.setdefault(h["id"], "search")
        more += [(t, d, p) for p in range(2, min(j.get("page_max", 1), a.max_pages) + 1)]
    for j in api.map(paper_page, more):
        if j:
            for h in j.get("ChildList_Hits", []):
                if h.get("_name") == "Paper":
                    papers[h["id"]] = h
                    source.setdefault(h["id"], "search")
    summary["papers_from_search"] = len(papers)
    print("papers from search", len(papers), file=sys.stderr)

    # 3. sessions whose talks are pulled in full
    def match_text(h):
        return clean(h.get("Title")) + " " + clean(h.get("Description") or h.get("SubTitle"))

    keep_res = [prof["flags"][k] for k in prof["keep_flags"]]
    expand_ids, full_ids = [], []
    for sid, h in sessions.items():
        n = h.get("FinalNumber", "")
        if n in prof["full_sessions"]:
            full_ids.append(sid)
        elif a.expand_max_talks and prof["expand"] and any(r.search(match_text(h)) for r in keep_res):
            if len(h.get("ChildList_Paper", [])) <= a.expand_max_talks:
                expand_ids.append(sid)
    need = []
    for sid in full_ids + expand_ids:
        why = "full-session" if sid in full_ids else "session-match"
        for pid in ids(sessions[sid].get("ChildList_Paper")):
            source.setdefault(pid, why)
            if pid not in papers:
                need.append(pid)
    need = sorted(set(need))
    api.announce("talk records", ["Paper/" + x for x in need])
    for pid, j in zip(need, api.map(lambda x: api.get("Paper/" + x), need)):
        if j:
            papers[pid] = j
    summary["sessions_expanded_full"] = len(full_ids)
    summary["sessions_expanded_by_match"] = len(expand_ids)
    print("papers after session expansion", len(papers), file=sys.stderr)

    # 4. full records where a hit came without an abstract
    thin = [pid for pid, p in papers.items() if not (p.get("Abstract") or "").strip() and not is_withdrawn(p)]
    api.announce("talk records with a missing abstract", ["Paper/" + x for x in thin])
    for pid, j in zip(thin, api.map(lambda x: api.get("Paper/" + x), thin)):
        if j:
            papers[pid] = j
    summary["full_records_fetched_for_missing_abstract"] = len(thin)

    # 5. select
    selected = []
    for pid, p in papers.items():
        day, wd, st, en = when(p.get("SortableTimeString", ""))
        if day not in days or is_withdrawn(p) or p.get("GoodType") == "Break":
            continue
        title, abstract = clean(p.get("Title")), clean(p.get("Abstract"))
        kws = [x.split("/", 1)[-1] for x in p.get("ChildList_Keyword", [])]
        txt = title + " " + abstract + " " + " ".join(kws)
        fl = {k: bool(r.search(txt)) for k, r in prof["flags"].items()}
        sid = session_id_of(p)
        sh = sessions.get(sid) or {}
        snum = sh.get("FinalNumber", "")
        presenter, authors, raw, method = parse_people(p.get("TopDisplay"))
        spaced = re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", p.get("TopDisplay") or "")))  # keeps "Name 1" apart
        watch = any(r.search(spaced) for r in prof["watch_re"])
        via_session = source.get(pid) in ("full-session", "session-match")
        keep = watch or via_session or any(fl[k] for k in prof["keep_flags"])
        if not keep or any(r.search(title) for r in prof["exclude"]):
            continue
        selected.append({"pid": pid, "p": p, "fl": fl, "snum": snum, "sh": sh, "day": day, "wd": wd, "st": st, "en": en,
                         "title": title, "abstract": abstract, "presenter": presenter, "authors": authors,
                         "raw": raw, "method": method, "watch": watch, "kws": kws, "src": source.get(pid, "")})
    summary["talks_selected"] = len(selected)

    # 6. structured roles: authors where TopDisplay has no numbered affiliations, conveners for sessions
    shown_sessions = set()
    for s in selected:
        if s["sh"]:
            shown_sessions.add(s["sh"]["id"])
    for sid, h in sessions.items():
        n = h.get("FinalNumber", "")
        if n in prof["full_sessions"] or n in prof["plan_sessions"] or any(r.search(match_text(h)) for r in keep_res):
            shown_sessions.add(sid)
    # Role records cost one request each. Fetch them only where they change the answer: authors of talks that
    # matched (or are in a full or plan session) when the program's own listing carries no numbered affiliations,
    # and conveners of the sessions in the plan. Other rows keep the program's own listing, which can show only
    # some of the authors (author_parse says which).
    role_ids = set()
    for s in selected:
        wanted = any(s["fl"].values()) or s["watch"] or s["snum"] in prof["full_sessions"] | prof["plan_sessions"]
        if s["method"] != "numbered" and wanted:
            role_ids |= set(ids(s["p"].get("ChildList_Role")))
    for sid in shown_sessions:
        n = sessions[sid].get("FinalNumber", "")
        if a.convener_roles == "all" or (a.convener_roles == "plan" and n in prof["plan_sessions"]):
            role_ids |= set(ids(sessions[sid].get("ChildList_Role")))
    role_ids = sorted(role_ids)
    api.announce("person records", ["Role/" + x for x in role_ids])
    roles = {}
    for rid, j in zip(role_ids, api.map(lambda x: api.get("Role/" + x), role_ids)):
        if j:
            roles[rid] = role_record(j)
    summary["role_records"] = len(roles)

    def authors_from_roles(p):
        got, seen = [], set()
        for r in ids(p.get("ChildList_Role")):
            x = roles.get(r)
            if not x or x["Personid"] in seen:
                continue
            seen.add(x["Personid"])
            aff = role_affiliation(x)
            got.append((role_priority(x), clean(x["Person_FirstName"] + " " + x["Person_LastName"]),
                        [aff] if aff else [], x["Presenter"] == "Y"))
        got.sort(key=lambda t: t[0])
        return got

    # 7. rooms
    room_cache = {}

    def load_slot(slot):
        """Fill room_cache for a slot id. Many records share one slot id, so one request serves all of them."""
        key = slot.split("_Slot")[-1]
        if key not in room_cache:
            sd = api.get(slot) or {}
            venue, rn = clean(sd.get("Property_Name", "")), clean(sd.get("Room_Name", ""))
            room_cache[key] = (venue, area_of(rn), (venue + " " + rn).strip())
        return room_cache[key]

    def place_for(rec):
        """-> (venue, area, room) from the SlotData record. venue is Property_Name, room is the combined label."""
        slot = (rec.get("ParentList_SlotData") or [""])[0]
        return load_slot(slot) if slot else ("", "", "")

    def room_for(rec):
        return place_for(rec)[2]

    slots = sorted(({(s["p"].get("ParentList_SlotData") or [""])[0] for s in selected} |
                    {(sessions[sid].get("ParentList_SlotData") or [""])[0] for sid in shown_sessions}) - {""})
    one_per_slot = {x.split("_Slot")[-1]: x for x in slots}
    api.announce("room records", list(one_per_slot.values()))
    api.map(load_slot, list(one_per_slot.values()))

    # 8. talk rows
    flag_names = list(prof["flags"])
    rows = []
    for s in selected:
        p, sh = s["p"], s["sh"]
        authors, presenter, method = s["authors"], s["presenter"], s["method"]
        if method != "numbered":
            rr = authors_from_roles(p)
            if rr:
                authors = [(n, af) for _pri, n, af, _pr in rr]
                pr = [n for _pri, n, _af, flag in rr if flag]
                presenter = pr[0] if pr else presenter
                method = "roles"
        ptype = sh.get("GoodType") or index_value(p, "GoodType") or \
            ("Poster" if re.search(r"-(\d{4}|VR\d+)$", p.get("FinalNumber", "")) else "Oral")
        insts = []
        for _n, af in authors:
            for x in af:
                if x not in insts:
                    insts.append(x)
        row = {
            "paper_number": p.get("FinalNumber", ""), "title": s["title"], "abstract": s["abstract"], "format": ptype,
            "date": s["day"], "weekday": s["wd"], "start": s["st"], "end": s["en"], "timezone": a.tz,
            "venue": place_for(p)[0], "area": place_for(p)[1], "room": room_for(p), "poster_board": p.get("PosterNumber", "") or "",
            "session_number": s["snum"], "session_title": clean(sh.get("Title", p.get("SessionTitle", ""))),
            "program": clean(p.get("ProgramTitle", "")),
            "presenting_author": presenter,
            "authors_with_institutions": "; ".join(
                n + (" [" + " | ".join(af) + "]" if af else "") for n, af in authors) or s["raw"],
            "author_names": "; ".join(n for n, _ in authors), "institutions": "; ".join(insts),
            "n_authors": len(authors), "author_parse": method,
            "keywords": "; ".join(s["kws"]),
            "flags": "; ".join(k for k in flag_names if s["fl"][k]),
        }
        for k in flag_names:
            row["flag_" + k] = int(s["fl"][k])
        row.update({"watch_person": int(s["watch"]), "source": s["src"],
                    "in_plan": int(s["snum"] in prof["plan_sessions"]),
                    "url": api.app + "Paper/" + s["pid"]})
        rows.append(row)
    rows.sort(key=lambda r: (r["date"], r["start"], r["room"], r["paper_number"]))
    talks_by_session = {}
    for r in rows:
        talks_by_session[r["session_number"]] = talks_by_session.get(r["session_number"], 0) + 1

    # 9. session rows
    srows = []
    for sid in shown_sessions:
        h = sessions[sid]
        day, wd, st, en = when(h.get("SortableTimeString", ""))
        if day not in days:
            continue
        snum = h.get("FinalNumber", "")
        desc = clean(h.get("Description") or h.get("SubTitle"))
        text = clean(h.get("Title")) + " " + desc
        sflags = [k for k in flag_names if prof["flags"][k].search(text)]
        conv = []
        for r in ids(h.get("ChildList_Role")):
            x = roles.get(r)
            if x:
                conv.append((role_priority(x), clean(x["Person_FirstName"] + " " + x["Person_LastName"]),
                             clean(x["Role_FormattedName"]), role_affiliation(x)))
        conv.sort(key=lambda t: t[0])
        csource = "roles" if conv else "program-listing"
        if conv:
            conveners = "; ".join("%s (%s)%s" % (n, rf, " [%s]" % af if af else "") for _p, n, rf, af in conv)
        else:
            _pres, auth, raw, m = parse_people(h.get("TopDisplay"))
            if m == "numbered":
                conveners = "; ".join(n + (" [" + " | ".join(af) + "]" if af else "") for n, af in auth)
            else:  # the listing has no numbered affiliations: keep the text as the program gives it, unsplit
                conveners, csource = raw, "program-listing-unsplit"
        srows.append({
            "session_number": snum, "title": clean(h.get("Title")), "type": h.get("GoodType", ""),
            "date": day, "weekday": wd, "start": st, "end": en, "timezone": a.tz,
            "venue": place_for(h)[0], "area": place_for(h)[1], "room": room_for(h),
            "conveners_with_institutions": conveners, "conveners_source": csource, "description": desc,
            "program": clean(h.get("ProgramTitle", "")),
            "n_talks_in_csv": talks_by_session.get(snum, 0), "n_talks_total": len(h.get("ChildList_Paper", [])),
            "flags_in_title_or_description": "; ".join(sflags),
            "in_plan": int(snum in prof["plan_sessions"]), "url": api.app + "Session/" + sid})
    srows.sort(key=lambda r: (r["date"], r["start"], r["room"], r["session_number"]))

    for name, data in (("talks.csv", rows), ("sessions.csv", srows)):
        if not data:
            print("no rows for", name, file=sys.stderr)
            continue
        with open(os.path.join(a.out, name), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
            w.writeheader()
            w.writerows(data)
    summary["talks_rows"] = len(rows)
    summary["sessions_rows"] = len(srows)
    summary["talks_per_day"] = {d: sum(1 for r in rows if r["date"] == d) for d in days}
    summary["author_parse_methods"] = {m: sum(1 for r in rows if r["author_parse"] == m)
                                       for m in sorted({r["author_parse"] for r in rows})}
    summary["rows_without_room"] = sum(1 for r in rows if not r["room"])
    print("talks", len(rows), "sessions", len(srows), file=sys.stderr)


if __name__ == "__main__":
    main()
