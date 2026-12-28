#!/usr/bin/env python3
"""Build the news-outlet catalog from Wikipedia's "List of news television channels".

Reads every channel table on the page (category from the section, e.g. General,
Business, Weather; continent from the subsection), then enriches each linked
channel from Wikidata: official YouTube channel ID (P2397), website (P856) and
country (P17). Country coordinates place each outlet in the tracker's regions.

Output (committed to the repository): backend/outlets_catalog.json
  {"generated", "source", "count", "outlets": [{id, name, wiki, qid, category,
   continent, country, regions[], languages[], owner, youtube[], website}]}

Usage: python backend/build_outlet_catalog.py OUT_PATH
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "MAXIMUS-GEOINT-Tracker/1.0 (github.com/Macrovola/MAXIMUS)"}
PAGE = "List_of_news_television_channels"
WP_API = "https://en.wikipedia.org/w/api.php"
WD_API = "https://www.wikidata.org/w/api.php"
REGION_BOXES = {
    "eeurope": [20, 40, 60, 62], "mideast": [25, 12, 63, 42], "indopac": [95, -15, 160, 46],
    "africa": [-20, -36, 52, 38], "namerica": [-170, 14, -50, 72], "samerica": [-118, -56, -30, 33], "arctic": [-180, 60, 180, 90],
}
CONTINENT_REGIONS = {"Africa": ["africa"], "Asia–Pacific": ["indopac"], "Asia-Pacific": ["indopac"],
                     "Americas": ["namerica", "samerica"], "Europe": []}


def get_json(url, tries=6):
    """GET JSON politely: honour Retry-After on 429/503 and back off on other transient errors."""
    import urllib.error
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                data = json.loads(r.read())
            err = data.get("error") if isinstance(data, dict) else None
            if err and err.get("code") in ("maxlag", "ratelimited") and i < tries - 1:
                time.sleep(10 * (i + 1))   # Wikidata asks clients to back off with HTTP 200 + error body
                continue
            if err:
                raise RuntimeError(f"API error: {err.get('code')}: {err.get('info', '')[:120]}")
            return data
        except urllib.error.HTTPError as exc:
            if i == tries - 1 or exc.code not in (429, 500, 502, 503, 504):
                raise
            ra = exc.headers.get("Retry-After") if exc.headers else None
            time.sleep(min(120, int(ra)) if ra and ra.isdigit() else 15 * (i + 1))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))


def strip_wiki(s):
    s = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", s, flags=re.S)
    s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"'''?|<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip(" |")


def parse_tables(wikitext):
    """Yield rows as dicts from the page's wikitables, tracking section headings."""
    rows, cat, cont = [], "", ""
    in_table, cells = False, []

    def flush():
        if len(cells) >= 2:
            first = cells[0]
            m = re.search(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]", first)
            name = strip_wiki(first)
            wiki = m.group(1).strip() if m and not first.strip().startswith("{{") else None
            if name and not name.lower().startswith(("network", "channel")):
                langs = [strip_wiki(x) for x in re.split(r",| and ", strip_wiki(cells[3]) if len(cells) > 3 else "") if strip_wiki(x)]
                rows.append({"name": name, "wiki": wiki, "category": cat, "continent": cont,
                             "country_cell": cells[1].strip(), "owner": strip_wiki(cells[2]) if len(cells) > 2 else "",
                             "languages": langs})

    for line in wikitext.splitlines():
        h2 = re.match(r"^==\s*([^=].*?)\s*==\s*$", line)
        h3 = re.match(r"^===\s*([^=].*?)\s*===\s*$", line)
        if h2:
            cat = re.sub(r"\s*news channels\s*$", "", h2.group(1), flags=re.I).strip()
            continue
        if h3:
            cont = h3.group(1).strip()
            continue
        if line.startswith("{|"):
            in_table, cells = True, []
            continue
        if not in_table:
            continue
        if line.startswith("|}"):
            flush()
            in_table, cells = False, []
        elif line.startswith("|-"):
            flush()
            cells = []
        elif line.startswith("!"):
            continue
        elif line.startswith("|"):
            cells.extend(c for c in line[1:].split("||"))
        elif cells:
            cells[-1] += " " + line
    return [r for r in rows if r["category"] and r["category"].lower() not in ("see also", "references")]


def claims_value(entity, prop):
    out = []
    for c in entity.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if v is not None:
            out.append(v)
    return out


def wikidata_by_titles(titles):
    found = {}
    for i in range(0, len(titles), 20):
        chunk = titles[i:i + 20]
        q = urllib.parse.quote("|".join(chunk))
        d = get_json(f"{WD_API}?action=wbgetentities&sites=enwiki&titles={q}&props=claims|sitelinks&sitefilter=enwiki&redirects=yes&format=json")
        for qid, ent in d.get("entities", {}).items():
            if qid.startswith("-"):
                continue
            t = ent.get("sitelinks", {}).get("enwiki", {}).get("title")
            if t:
                found[t] = (qid, ent)
        time.sleep(2)
    return found


def wikidata_ids(ids):
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 20):
        q = "|".join(ids[i:i + 20])
        d = get_json(f"{WD_API}?action=wbgetentities&ids={q}&props=claims|labels&languages=en&format=json")
        out.update(d.get("entities", {}))
        time.sleep(2)
    return out


SPARQL = "https://query.wikidata.org/sparql?format=json&query="
CODE_QUERY = """SELECT ?code ?name ?coord WHERE {
  ?c wdt:P31/wdt:P279* wd:Q6256 . ?c wdt:P625 ?coord . ?c rdfs:label ?name . FILTER(lang(?name)="en")
  { ?c wdt:P984 ?code } UNION { ?c wdt:P3441 ?code } UNION { ?c wdt:P298 ?code }
}"""


def country_codes():
    """Map 3-letter flag-template codes (IOC, FIFA, ISO alpha-3) to (name, lat, lon) in one SPARQL query."""
    try:
        d = get_json(SPARQL + urllib.parse.quote(CODE_QUERY))
    except Exception:
        return {}
    out = {}
    for b in d.get("results", {}).get("bindings", []):
        m = re.match(r"Point\(([-0-9.]+) ([-0-9.]+)\)", b["coord"]["value"])
        if m:
            out.setdefault(b["code"]["value"].upper(), (b["name"]["value"], float(m.group(2)), float(m.group(1))))
    return out


# Countries whose single Wikidata point misplaces them for this tracker's regions
COUNTRY_REGION_EXTRA = {"Russia": ["eeurope", "arctic"], "Turkey": ["eeurope"], "Kazakhstan": ["eeurope"],
                        "Egypt": ["mideast"], "Pakistan": ["mideast"], "Afghanistan": ["mideast"]}


def regions_for(lat, lon, continent, country=""):
    regs = [r for r, b in REGION_BOXES.items() if lat is not None and b[0] <= lon <= b[2] and b[1] <= lat <= b[3]]
    for r in COUNTRY_REGION_EXTRA.get(country, []):
        if r not in regs:
            regs.append(r)
    return regs or list(CONTINENT_REGIONS.get(continent, []))


def build():
    wt = get_json(f"{WP_API}?action=parse&page={PAGE}&prop=wikitext|revid&format=json&formatversion=2")
    rows = parse_tables(wt["parse"]["wikitext"])
    titles = sorted({r["wiki"] for r in rows if r["wiki"]})
    # wikitext links can point to redirects; map normalized titles back via the parse API's own resolution
    wd = wikidata_by_titles(titles)
    norm = {t.replace("_", " ").lower(): v for t, v in wd.items()}
    redir = {}
    for i in range(0, len(titles), 50):
        q = urllib.parse.quote("|".join(titles[i:i + 50]))
        d = get_json(f"{WP_API}?action=query&titles={q}&redirects=1&format=json&formatversion=2")
        for r in d.get("query", {}).get("redirects", []) + d.get("query", {}).get("normalized", []):
            redir[r["from"]] = r["to"]
        time.sleep(0.3)
    countries = set()
    for r in rows:
        t = r["wiki"]
        hit = None
        if t:
            t2 = redir.get(t, t)
            t2 = redir.get(t2, t2)
            hit = norm.get(t2.lower()) or norm.get(t.lower())
        r["_wd"] = hit
        if hit:
            for c in claims_value(hit[1], "P17"):
                countries.add(c["id"])
    cents = wikidata_ids(sorted(countries))
    codes = country_codes()
    outlets, seen = [], set()
    for r in rows:
        qid, ent = r.pop("_wd") or (None, {})
        country, lat, lon = "", None, None
        cvals = claims_value(ent, "P17") if ent else []
        if cvals:
            ce = cents.get(cvals[0]["id"], {})
            country = ce.get("labels", {}).get("en", {}).get("value", "")
            co = claims_value(ce, "P625")
            if co:
                lat, lon = co[0].get("latitude"), co[0].get("longitude")
        if not country:
            cell = re.search(r"\{\{\s*(?:flag(?:country|icon)?\s*\|\s*)?([^}|]+)", r["country_cell"])
            raw = cell.group(1).strip() if cell else strip_wiki(r["country_cell"])
            hit = codes.get(raw.upper()) if len(raw) == 3 else None
            if hit:
                country, lat, lon = hit
            else:
                country = raw
        key = (r["name"].lower(), r["category"])
        if key in seen:
            continue
        seen.add(key)
        yt = [y for y in claims_value(ent, "P2397") if isinstance(y, str)] if ent else []
        web = [w for w in claims_value(ent, "P856") if isinstance(w, str)] if ent else []
        oid = re.sub(r"[^a-z0-9]+", "-", r["name"].lower()).strip("-")
        outlets.append({"id": f"{oid}-{r['category'].lower()}" if r["category"] != "General" else oid, "name": r["name"],
                        "wiki": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(r['wiki'].replace(' ', '_'))}" if r["wiki"] else None,
                        "qid": qid, "category": r["category"], "continent": r["continent"], "country": country,
                        "regions": regions_for(lat, lon, r["continent"], country), "languages": r["languages"], "owner": r["owner"],
                        "youtube": yt[:3], "website": web[0] if web else None})
    return {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": f"https://en.wikipedia.org/wiki/{PAGE} (revision {wt['parse'].get('revid')}) enriched with Wikidata",
            "count": len(outlets), "with_youtube": sum(1 for o in outlets if o["youtube"]), "outlets": outlets}


if __name__ == "__main__":
    cat = build()
    with open(sys.argv[1], "w", encoding="utf-8") as fh:
        json.dump(cat, fh, indent=1, ensure_ascii=False)
    by = {}
    for o in cat["outlets"]:
        by[o["category"]] = by.get(o["category"], 0) + 1
    print(f"catalog: {cat['count']} outlets, {cat['with_youtube']} with YouTube, by category {by}")
