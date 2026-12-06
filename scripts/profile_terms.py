#!/usr/bin/env python3
"""Turn a CV or publication list into candidate search material. Standard library only.

    python3 -I scripts/profile_terms.py cv.docx pubs.bib --top 40 > candidates.json
    python3 -I scripts/profile_terms.py cv.pdf --dump-text ./text

Reads: .pdf (needs pdftotext), .docx, .md/.txt/.tex, .bib, .json (CSL-JSON, ORCID works, or any JSON with
title/abstract/keywords fields), .csv/.ris as plain text. Prints JSON with ranked phrases, acronyms (missions,
instruments, agencies, methods), frequent co-author names and venues. It does not decide anything: the person
or the assistant turns these candidates into profile.json and shows them for approval before any search.
"""
import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

STOP = set("""a an and are as at be been being by can could do does for from had has have how if in into is it its may
might more most no not of on or our over per so some such than that the their then there these they this those to under
up use used using via was we were what when where which while who will with within without would you your also both each
other than very new based study studies analysis approach approaches method methods results result data case paper
present presents presented show shows shown towards toward during between among across about after before through
using use used one two three first second high low large small different various several however thus et al pp vol
volume issue journal proceedings conference international annual meeting abstract keywords introduction research
university department institute school college professor associate assistant phd msc bsc curriculum vitae cv
january february march april may june july august september october november december""".split())

FIELD_KEYS = {"title", "abstract", "keywords", "keyword", "journal", "journal-title", "container-title", "booktitle",
              "venue", "note"}
AUTHOR_KEYS = {"author", "authors", "contributors", "contributor"}
VENUE_KEYS = {"journal", "journal-title", "container-title", "booktitle", "venue"}


# ------------------------------------------------------------------ readers

def read_docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", " ", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return re.sub(r"&amp;", "&", re.sub(r"&lt;", "<", re.sub(r"&gt;", ">", text)))


def read_pdf(path):
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext not found; read the PDF with the host's own PDF reader instead")
    return subprocess.run([exe, "-layout", path, "-"], capture_output=True, text=True, check=True).stdout


def parse_bibtex(text):
    """Return a list of dicts (field -> value) from BibTeX text. Handles brace and quote delimiters."""
    out, i = [], 0
    while True:
        m = re.compile(r"@(\w+)\s*[{(]").search(text, i)
        if not m:
            break
        if m.group(1).lower() in ("comment", "string", "preamble"):
            i = m.end()
            continue
        j, depth = m.end(), 1
        while j < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            j += 1
        body = text[m.end():j - 1]
        i = j
        rec = {}
        for fm in re.finditer(r"(\w[\w\-]*)\s*=\s*", body):
            k, p = fm.group(1).lower(), fm.end()
            if p >= len(body):
                continue
            if body[p] == "{":
                d, q = 1, p + 1
                while q < len(body) and d:
                    d += {"{": 1, "}": -1}.get(body[q], 0)
                    q += 1
                rec[k] = body[p + 1:q - 1]
            elif body[p] == '"':
                q = body.find('"', p + 1)
                rec[k] = body[p + 1:q if q > 0 else len(body)]
            else:
                rec[k] = re.split(r"[,\s]", body[p:], 1)[0]
        out.append(rec)
    return out


def walk_json(o, records, authors, venues):
    if isinstance(o, dict):
        rec, hit = {}, False
        for k, v in o.items():
            kl = k.lower()
            if kl in FIELD_KEYS:
                val = v.get("value") if isinstance(v, dict) and "value" in v else v
                if isinstance(val, dict) and "title" in val:
                    val = val["title"].get("value") if isinstance(val["title"], dict) else val["title"]
                if isinstance(val, list):
                    val = "; ".join(str(x) for x in val)
                if isinstance(val, str) and val.strip():
                    rec[kl] = val
                    hit = True
                    if kl in VENUE_KEYS:
                        venues.append(val.strip())
            elif kl in AUTHOR_KEYS and isinstance(v, list):
                for a in v:
                    if isinstance(a, str):
                        authors.append(a)
                    elif isinstance(a, dict):
                        nm = a.get("name") or " ".join(x for x in (a.get("given"), a.get("family")) if x)
                        if isinstance(nm, dict):
                            nm = nm.get("value", "")
                        if nm:
                            authors.append(str(nm))
        if hit:
            records.append(rec)
        for v in o.values():
            if isinstance(v, (dict, list)):
                walk_json(v, records, authors, venues)
    elif isinstance(o, list):
        for x in o:
            walk_json(x, records, authors, venues)


def load(path):
    """-> (records: list[str], authors: list[str], venues: list[str], plain_text: str)"""
    ext = os.path.splitext(path)[1].lower()
    authors, venues = [], []
    if ext == ".bib":
        with open(path, encoding="utf-8", errors="ignore") as f:
            text = f.read()
        recs = parse_bibtex(text)
        for r in recs:
            for a in re.split(r"\s+and\s+", r.get("author", "")):
                a = a.strip()
                if "," in a:
                    fam, giv = [x.strip() for x in a.split(",", 1)]
                    a = (giv + " " + fam).strip()
                if a:
                    authors.append(a)
            for k in VENUE_KEYS:
                if r.get(k):
                    venues.append(r[k])
        records = [" . ".join(r.get(k, "") for k in ("title", "abstract", "keywords", "keyword")) for r in recs]
        return [x for x in records if x.strip(". ")], authors, venues, text
    if ext == ".json":
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        recs = []
        walk_json(data, recs, authors, venues)
        records = [" . ".join(r.get(k, "") for k in ("title", "abstract", "keywords", "keyword")) for r in recs]
        return [x for x in records if x.strip(". ")], authors, venues, json.dumps(data)[:200000]
    if ext == ".docx":
        text = read_docx(path)
    elif ext == ".pdf":
        text = read_pdf(path)
    else:
        with open(path, encoding="utf-8", errors="ignore") as f:
            text = f.read()
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[-*•\d]+[.)]?\s)", text) if p.strip()]
    return paras, authors, venues, text


# ------------------------------------------------------------------ analysis

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9\-]*")


def chunks(text):
    """Split text into runs of non-stopword tokens (candidate phrases)."""
    run = []
    for m in TOKEN.finditer(text.replace("\\&", "&")):
        w = m.group(0)
        if w.lower() in STOP or len(w) < 3 and not w.isupper():
            if run:
                yield run
            run = []
        else:
            run.append(w)
    if run:
        yield run


def is_acronym(w):
    caps = sum(1 for c in w if c.isupper())
    return caps >= 2 and len(w) >= 3 and not w.isupper() or (w.isupper() and 3 <= len(w) <= 10)


def analyse(records, top):
    phrase_df, acr_df, case = collections.Counter(), collections.Counter(), {}
    for rec in records:
        seen_p, seen_a = set(), set()
        for run in chunks(rec):
            for n in (1, 2, 3):
                for i in range(len(run) - n + 1):
                    g = run[i:i + n]
                    if n == 1 and (len(g[0]) < 4 and not is_acronym(g[0])):
                        continue
                    key = " ".join(w.lower() for w in g)
                    seen_p.add(key)
                    case.setdefault(key, " ".join(g))
            for w in run:
                if is_acronym(w):
                    seen_a.add(w)
        phrase_df.update(seen_p)
        acr_df.update(seen_a)
    # drop an n-gram when a longer phrase has the same count (keeps the more specific one)
    items = [(k, c) for k, c in phrase_df.items() if c >= 2]
    longer = {k: c for k, c in items}
    keep = []
    for k, c in items:
        if any(k != o and k in o and co >= c for o, co in longer.items()):
            continue
        keep.append((k, c))
    keep.sort(key=lambda t: (-t[1], -len(t[0])))
    phrases = [[case[k] if k.islower() else k, c] for k, c in keep[:top]]
    acronyms = [[w, c] for w, c in acr_df.most_common(top) if c >= 2]
    return phrases, acronyms


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--dump-text", metavar="DIR", help="also write the plain text of each file here")
    a = ap.parse_args(argv)
    records, authors, venues, sources = [], [], [], []
    for f in a.files:
        try:
            recs, au, ve, text = load(f)
        except Exception as e:  # noqa: BLE001
            sources.append({"file": os.path.basename(f), "error": str(e)})
            continue
        records += recs
        authors += au
        venues += ve
        sources.append({"file": os.path.basename(f), "records": len(recs), "chars": len(text)})
        if a.dump_text:
            os.makedirs(a.dump_text, exist_ok=True)
            with open(os.path.join(a.dump_text, os.path.basename(f) + ".txt"), "w", encoding="utf-8") as out:
                out.write(text)
    phrases, acronyms = analyse(records, a.top)
    out = {
        "sources": sources,
        "phrases": phrases,
        "acronyms": acronyms,
        "coauthors": collections.Counter(authors).most_common(a.top) if authors else [],
        "venues": collections.Counter(v.strip() for v in venues).most_common(15) if venues else [],
        "note": "Candidates only. In publication lists the most frequent author is usually the person; "
                "coauthors are context for watch_names, not search terms.",
    }
    print("{")
    keys = list(out)
    for i, k in enumerate(keys):
        print(" %s: %s%s" % (json.dumps(k), json.dumps(out[k], ensure_ascii=False), "," if i < len(keys) - 1 else ""))
    print("}")


if __name__ == "__main__":
    main()
