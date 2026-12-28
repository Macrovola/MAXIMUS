#!/usr/bin/env python3
"""Live tracks and correlated hotspots for the Geospatial Intelligence Tracker.

Writes under an output root (default "."):
  data/flights.json   aircraft positions: military (adsb.lol + adsb.fi), all ADS-B
                      traffic (OpenSky), emergency squawks
  data/vessels.json   AIS vessel positions (Fintraffic Digitraffic, Baltic Sea)
  data/airspace.json  FAA temporary flight restrictions (U.S.), with centroids
  data/hotspots.json  areas where open-source news reporting concentrates, with
                      co-located sensor data (aircraft, vessels, hazards, TFRs) and
                      an ICD 203-style confidence label; plus high-profile alerts

Positions are snapshots at fetch time. Aircraft whose owners asked for privacy
through the FAA LADD program are not fetched. Correlation is automated
co-location only: it does not establish that the items are related.
Standard library only; every section keeps its previous output if a fetch fails.
"""
from __future__ import annotations

import gzip
import json
import math
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

USER_AGENT = "MAXIMUS-GEOINT-Tracker/1.0 (github.com/Macrovola/MAXIMUS)"
TIMEOUT = 60
OPENSKY = "https://opensky-network.org/api/states/all"
MIL_SOURCES = [("adsb.lol", "https://api.adsb.lol/v2/mil"), ("adsb.fi", "https://opendata.adsb.fi/api/v2/mil")]
DT_LOCATIONS = "https://meri.digitraffic.fi/api/ais/v1/locations"
DT_VESSELS = "https://meri.digitraffic.fi/api/ais/v1/vessels"
TFR_LIST = "https://tfr.faa.gov/tfrapi/exportTfrList"
TFR_DETAIL = "https://tfr.faa.gov/download/detail_{a}_{b}.xml"
CIVIL_MAX = 9000
VESSEL_MAX = 6000
EMERGENCY = {"7500": "Unlawful interference", "7600": "Radio failure", "7700": "General emergency"}
HOTSPOT_CELL_DEG = 2.0
HOTSPOT_RADIUS_KM = 300
HOTSPOT_MAX = 15


def now_utc():
    return datetime.now(timezone.utc)


def iso(d=None):
    return (d or now_utc()).isoformat(timespec="seconds")


def http_get(url, accept="application/json, */*", gz=False):
    from fetch_feeds import _retry

    def once():
        h = {"User-Agent": USER_AGENT, "Accept": accept}
        if gz:
            h["Accept-Encoding"] = "gzip"
        req = urllib.request.Request(url, headers=h)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            b = r.read()
            if r.headers.get("Content-Encoding", "").lower() == "gzip" or b[:2] == b"\x1f\x8b":
                b = gzip.decompress(b)
            return b
    return _retry(once)


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"), ensure_ascii=False)


def km(lat1, lon1, lat2, lon2):
    r = math.pi / 180
    a = math.sin((lat2 - lat1) * r / 2) ** 2 + math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin((lon2 - lon1) * r / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(a)))


def r4(x):
    return None if x is None else round(float(x), 4)


# ---------------- aircraft ----------------
def parse_mil(raw: bytes, src: str):
    out = []
    for a in json.loads(raw).get("ac", []):
        lat, lon = a.get("lat"), a.get("lon")
        if lat is None or lon is None:
            continue
        alt = a.get("alt_baro")
        out.append({
            "hex": a.get("hex"), "call": (a.get("flight") or "").strip(), "reg": a.get("r") or "",
            "type": a.get("t") or "", "desc": a.get("desc") or "", "lat": r4(lat), "lon": r4(lon),
            "alt_ft": alt if isinstance(alt, (int, float)) else (0 if alt == "ground" else None),
            "gs_kt": a.get("gs"), "trk": a.get("track"), "squawk": a.get("squawk") or "",
            "seen": a.get("seen_pos"), "src": src,
        })
    return out


def merge_mil(lists):
    best = {}
    for lst in lists:
        for a in lst:
            k = a["hex"]
            if k not in best or (a.get("seen") or 99) < (best[k].get("seen") or 99):
                prev = best.get(k)
                a = dict(a)
                if prev:
                    a["desc"] = a["desc"] or prev["desc"]
                    a["src"] = ", ".join(sorted({a["src"], *prev["src"].split(", ")}))
                best[k] = a
            else:
                best[k]["src"] = ", ".join(sorted({a["src"], *best[k]["src"].split(", ")}))
                best[k]["desc"] = best[k]["desc"] or a["desc"]
    return sorted(best.values(), key=lambda a: a["hex"] or "")


def parse_opensky(raw: bytes, exclude_hex=()):
    """OpenSky state vectors -> compact rows [icao, call, country, lon, lat, alt_m, vel_ms, trk, squawk, on_ground]."""
    j = json.loads(raw)
    rows, emerg = [], []
    ex = set(exclude_hex)
    for s in j.get("states") or []:
        if len(s) < 15 or s[5] is None or s[6] is None:
            continue
        icao, call, country = s[0], (s[1] or "").strip(), s[2]
        alt = s[13] if s[13] is not None else s[7]
        row = [icao, call, country, r4(s[5]), r4(s[6]), None if alt is None else round(alt), None if s[9] is None else round(s[9]),
               None if s[10] is None else round(s[10]), s[14] or "", bool(s[8])]
        sq = s[14] or ""
        if sq in EMERGENCY:
            emerg.append({"icao": icao, "call": call, "country": country, "lon": row[3], "lat": row[4], "alt_m": row[5],
                          "squawk": sq, "meaning": EMERGENCY[sq]})
        if icao in ex:
            continue
        rows.append(row)
    airborne = [r for r in rows if not r[9]]
    return airborne[:CIVIL_MAX], emerg, j.get("time")


def fetch_flights(previous, fetch=http_get):
    sources, mil_lists = [], []
    for name, url in MIL_SOURCES:
        st = {"id": name, "ok": False, "count": 0, "error": None}
        try:
            got = parse_mil(fetch(url), name)
            mil_lists.append(got)
            st.update(ok=True, count=len(got))
        except Exception as exc:
            st["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        sources.append(st)
    military = merge_mil(mil_lists) if mil_lists else (previous or {}).get("military", [])
    st = {"id": "opensky", "ok": False, "count": 0, "error": None}
    civil, emerg, t = (previous or {}).get("traffic", []), [], None
    try:
        civil, emerg, t = parse_opensky(fetch(OPENSKY), exclude_hex=[a["hex"] for a in military])
        st.update(ok=True, count=len(civil))
    except Exception as exc:
        st.update(error=f"{type(exc).__name__}: {str(exc)[:120]}", count=len(civil), stale=bool(civil))
    sources.append(st)
    for a in military:  # military emergencies too
        if a["squawk"] in EMERGENCY:
            emerg.append({"icao": a["hex"], "call": a["call"], "country": "", "lon": a["lon"], "lat": a["lat"],
                          "alt_m": None if a["alt_ft"] is None else round(a["alt_ft"] * 0.3048), "squawk": a["squawk"],
                          "meaning": EMERGENCY[a["squawk"]]})
    if not any(s["ok"] for s in sources) and not previous:
        raise RuntimeError("no aircraft source reachable")
    return {"generated": iso(), "opensky_time": t,
            "traffic_fields": ["icao", "call", "country", "lon", "lat", "alt_m", "vel_ms", "trk", "squawk", "on_ground"],
            "sources": sources, "military": military, "traffic": civil, "emergencies": emerg}


# ---------------- vessels ----------------
def ship_category(code):
    c = int(code or 0)
    if c == 35:
        return "Military"
    if c == 55:
        return "Law enforcement"
    if c in (51, 53, 54, 58):
        return "SAR / service"
    if 80 <= c <= 89:
        return "Tanker"
    if 70 <= c <= 79:
        return "Cargo"
    if 60 <= c <= 69:
        return "Passenger"
    if c == 30:
        return "Fishing"
    if c in (31, 32, 52):
        return "Tug / towing"
    if c in (36, 37):
        return "Pleasure / sailing"
    return "Other"


CAT_PRIORITY = {"Military": 0, "Law enforcement": 1, "SAR / service": 2, "Tanker": 3, "Cargo": 4, "Passenger": 5,
                "Tug / towing": 6, "Fishing": 7, "Other": 8, "Pleasure / sailing": 9}


def parse_digitraffic(loc_raw: bytes, meta_raw: bytes | None, now_ms: int):
    meta = {}
    if meta_raw:
        for v in json.loads(meta_raw):
            meta[v.get("mmsi")] = v
    out = []
    for f in json.loads(loc_raw).get("features", []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates")
        if not g:
            continue
        ts = p.get("timestampExternal") or 0
        if ts and now_ms - ts > 2 * 3600 * 1000:
            continue
        m = meta.get(p.get("mmsi"), {})
        cat = ship_category(m.get("shipType"))
        out.append({"mmsi": p.get("mmsi"), "name": (m.get("name") or "").strip(), "cat": cat, "call": m.get("callSign") or "",
                    "dest": (m.get("destination") or "").strip(), "lon": r4(g[0]), "lat": r4(g[1]),
                    "sog": p.get("sog"), "cog": p.get("cog"), "hdg": p.get("heading"), "t": ts, "src": "Digitraffic"})
    out.sort(key=lambda v: (CAT_PRIORITY.get(v["cat"], 9), -(v["sog"] or 0)))
    return out[:VESSEL_MAX]


def fetch_vessels(previous, fetch=http_get):
    st = {"id": "digitraffic", "name": "Fintraffic Digitraffic AIS (Baltic Sea)", "ok": False, "count": 0, "error": None}
    try:
        loc = fetch(DT_LOCATIONS, "application/json", True)
        try:
            meta = fetch(DT_VESSELS, "application/json", True)
        except Exception:
            meta = None
        vessels = parse_digitraffic(loc, meta, int(now_utc().timestamp() * 1000))
        st.update(ok=True, count=len(vessels))
    except Exception as exc:
        vessels = (previous or {}).get("vessels", [])
        st.update(error=f"{type(exc).__name__}: {str(exc)[:120]}", count=len(vessels), stale=bool(vessels))
    return {"generated": iso(), "coverage": "Baltic Sea and approaches (Finnish AIS network). Worldwide AIS needs a keyed source.",
            "sources": [st], "vessels": vessels}


# ---------------- FAA TFRs ----------------
_DMS = re.compile(r"^([0-9.]+)([NSEW])$")


def _coord(s):
    m = _DMS.match((s or "").strip())
    if not m:
        return None
    v = float(m.group(1))
    return -v if m.group(2) in "SW" else v


def parse_tfr_detail(raw: bytes):
    root = ET.fromstring(raw)
    lats, lons, name, ctype, eff = [], [], "", "", ""
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        txt = (el.text or "").strip()
        if tag == "geoLat":
            v = _coord(txt)
            if v is not None:
                lats.append(v)
        elif tag == "geoLong":
            v = _coord(txt)
            if v is not None:
                lons.append(v)
        elif tag == "txtLocalName" and not name:
            name = txt
        elif tag == "codeType" and not ctype:
            ctype = txt
        elif tag == "dateEffective" and not eff:
            eff = txt
    n = min(len(lats), len(lons))
    if not n:
        return None
    return {"lat": round(sum(lats[:n]) / n, 4), "lon": round(sum(lons[:n]) / n, 4), "name": name, "code": ctype, "effective": eff}


def fetch_airspace(previous, fetch=http_get, max_detail=80):
    st = {"id": "faa-tfr", "name": "FAA temporary flight restrictions", "ok": False, "count": 0, "error": None}
    try:
        items = json.loads(fetch(TFR_LIST))
        prev = {t["notam"]: t for t in (previous or {}).get("tfrs", [])}
        out = []
        for it in items[:max_detail]:
            nid = it.get("notam_id") or ""
            if nid in prev:
                out.append(dict(prev[nid], type=it.get("type", prev[nid].get("type")), description=it.get("description", "")))
                continue
            m = re.match(r"^(\d+)/(\d+)$", nid)
            if not m:
                continue
            try:
                d = parse_tfr_detail(fetch(TFR_DETAIL.format(a=m.group(1), b=m.group(2)), "application/xml, */*"))
            except Exception:
                d = None
            if not d:
                continue
            out.append({"notam": nid, "type": it.get("type", ""), "state": it.get("state", ""), "facility": it.get("facility", ""),
                        "description": it.get("description", ""), "created": it.get("creation_date", ""),
                        "url": f"https://tfr.faa.gov/tfr3/?page=detail_{m.group(1)}_{m.group(2)}", **d})
        st.update(ok=True, count=len(out))
        return {"generated": iso(), "sources": [st], "tfrs": out}
    except Exception as exc:
        kept = (previous or {}).get("tfrs", [])
        st.update(error=f"{type(exc).__name__}: {str(exc)[:120]}", count=len(kept), stale=bool(kept))
        return {"generated": iso(), "sources": [st], "tfrs": kept}


# ---------------- correlation ----------------
def build_hotspots(news, feeds, flights, vessels, airspace, now=None, channels=None):
    now = now or now_utc()
    now_ms = int(now.timestamp() * 1000)
    day = 24 * 3600 * 1000
    reports = [e for e in (news or {}).get("events", []) if e.get("t") and now_ms - e["t"] <= day]
    cells = defaultdict(list)
    for e in reports:
        cells[(math.floor(e["lat"] / HOTSPOT_CELL_DEG), math.floor(e["lon"] / HOTSPOT_CELL_DEG))].append(e)
    cand = []
    for key, evs in cells.items():
        outlets = {e.get("domain") for e in evs}
        if len(evs) < 5 or len(outlets) < 3:
            continue
        w = [math.log2(2 + (e.get("mentions") or 1)) for e in evs]
        score = sum(w)
        lat = sum(e["lat"] * x for e, x in zip(evs, w)) / score
        lon = sum(e["lon"] * x for e, x in zip(evs, w)) / score
        cand.append((score, lat, lon, evs, outlets))
    cand.sort(key=lambda c: -c[0])
    hazards = [e for e in (feeds or {}).get("events", []) if e.get("t") and now_ms - e["t"] <= 3 * day]
    mil = (flights or {}).get("military", [])
    ves = [v for v in (vessels or {}).get("vessels", []) if v["cat"] in ("Military", "Law enforcement", "SAR / service")]
    tfrs = (airspace or {}).get("tfrs", [])
    vids = [(c, v) for c in (channels or {}).get("channels", []) for v in c.get("videos", []) if v.get("t") and now_ms - v["t"] <= day]
    out = []
    for score, lat, lon, evs, outlets in cand[:HOTSPOT_MAX]:
        near = lambda items: [i for i in items if i.get("lat") is not None and km(lat, lon, i["lat"], i["lon"]) <= HOTSPOT_RADIUS_KM]  # noqa: E731
        n_mil, n_haz, n_ves, n_tfr = near(mil), near(hazards), near(ves), near(tfrs)
        conflict = sum(1 for e in evs if e.get("conflict")) / len(evs)
        place = Counter(e.get("place", "") for e in evs).most_common(1)[0][0]
        cats = [c for c, _ in Counter(e.get("cat", "") for e in evs).most_common(3)]
        sensors = [k for k, v in (("military aircraft", n_mil), ("hazard events", n_haz), ("government vessels", n_ves), ("airspace restrictions", n_tfr)) if v]
        confidence = "Moderate" if (len(outlets) >= 8 and sensors) else "Low"
        top = sorted(evs, key=lambda e: -(e.get("mentions") or 0))[:4]
        token = place.split(",")[0].strip()
        cov = []
        if len(token) >= 4:
            rx = re.compile(r"\b" + re.escape(token) + r"\b", re.I)
            cov = sorted(((c, v) for c, v in vids if rx.search(v["title"])), key=lambda cv: -cv[1]["t"])
        cov_channels = len({c["id"] for c, _ in cov})
        out.append({
            "id": f"hs-{round(lat, 1)}-{round(lon, 1)}", "place": place, "lat": round(lat, 4), "lon": round(lon, 4),
            "radius_km": HOTSPOT_RADIUS_KM, "score": round(score, 1), "reports": len(evs), "outlets": len(outlets),
            "conflict_share": round(conflict, 2), "top_categories": cats,
            "headlines": [{"title": e["title"], "url": e["url"], "domain": e.get("domain", ""), "t": e.get("t")} for e in top],
            "corroboration": {"military_aircraft": [{"call": a["call"], "type": a["type"], "desc": a["desc"], "hex": a["hex"]} for a in n_mil[:8]],
                              "military_aircraft_count": len(n_mil), "hazards_count": len(n_haz),
                              "hazards": [{"title": h["title"], "src": h["src"]} for h in n_haz[:5]],
                              "government_vessels_count": len(n_ves), "airspace_restrictions_count": len(n_tfr)},
            "channel_coverage": {"channels": cov_channels, "term": token,
                                 "videos": [{"channel": c["name"], "country": c.get("country", ""), "title": v["title"], "url": v["url"], "t": v["t"]} for c, v in cov[:8]]},
            "confidence": confidence,
            "assessment": (f"Open-source reporting is concentrated near {place}: {len(evs)} geolocated reports from {len(outlets)} outlets "
                           f"in the past 24 h, {round(conflict * 100)}% coded as conflict. "
                           + (f"Co-located sensor data: {', '.join(sensors)} within {HOTSPOT_RADIUS_KM} km. " if sensors else "No co-located sensor data. ")
                           + (f"{cov_channels} news channel{'s' if cov_channels != 1 else ''} posted video mentioning {token} in the past 24 h. " if cov_channels else "")
                           + "Automated co-location only; it does not show the items are related."),
        })
    alerts = []
    for e in (flights or {}).get("emergencies", []):
        alerts.append({"kind": "Aircraft emergency", "title": f"Squawk {e['squawk']} ({e['meaning']}) {e['call'] or e['icao']}",
                       "lat": e["lat"], "lon": e["lon"], "severity": "High" if e["squawk"] == "7500" else "Medium", "src": "OpenSky / ADS-B"})
    for h in (feeds or {}).get("events", []):
        if h.get("src") == "GDACS" and (h.get("severity") or "").lower() in ("red", "orange"):
            alerts.append({"kind": "Disaster alert", "title": h["title"], "lat": h["lat"], "lon": h["lon"], "severity": "High" if h["severity"].lower() == "red" else "Medium",
                           "src": "GDACS", "url": h.get("url", "")})
        elif h.get("src") == "USGS" and (h.get("mag") or 0) >= 6 and h.get("t") and now_ms - h["t"] <= 3 * day:
            alerts.append({"kind": "Major earthquake", "title": h["title"], "lat": h["lat"], "lon": h["lon"], "severity": "High", "src": "USGS", "url": h.get("url", "")})
    for t in tfrs:
        if (t.get("type") or "").upper() in ("SECURITY", "VIP", "SPECIAL SECURITY INSTRUCTIONS"):
            alerts.append({"kind": "Security airspace restriction", "title": f"{t['type']} TFR {t['notam']}: {t.get('description', '')}",
                           "lat": t["lat"], "lon": t["lon"], "severity": "Medium", "src": "FAA", "url": t.get("url", "")})
    return {"generated": iso(now), "method": (f"News reports from the past 24 h are grouped into {HOTSPOT_CELL_DEG}-degree cells; cells with at least 5 reports "
                                             f"from 3 or more outlets become hotspots, ranked by citation-weighted volume. Sensor layers within "
                                             f"{HOTSPOT_RADIUS_KM} km are attached as corroboration. Confidence follows ICD 203 wording: Moderate needs "
                                             "8+ outlets and at least one independent sensor layer; otherwise Low. Automated correlation is never rated High."),
            "hotspots": out, "alerts": alerts}


def main(out_root="."):
    p = lambda n: os.path.join(out_root, "data", n)  # noqa: E731
    status = {}

    def section(name, fn):
        try:
            fn()
            status[name] = "OK"
        except Exception as exc:
            status[name] = f"FAIL {type(exc).__name__}: {str(exc)[:120]} (kept previous)"

    section("flights", lambda: save_json(p("flights.json"), fetch_flights(load_json(p("flights.json")))))
    section("vessels", lambda: save_json(p("vessels.json"), fetch_vessels(load_json(p("vessels.json")))))
    section("airspace", lambda: save_json(p("airspace.json"), fetch_airspace(load_json(p("airspace.json")))))
    section("hotspots", lambda: save_json(p("hotspots.json"), build_hotspots(
        load_json(p("news.json")), load_json(p("feeds.json")), load_json(p("flights.json")),
        load_json(p("vessels.json")), load_json(p("airspace.json")), channels=load_json(p("channels.json")))))
    for k, v in status.items():
        print(f"{k:<10} {v}")
    f, v, a, h = (load_json(p(n), {}) for n in ("flights.json", "vessels.json", "airspace.json", "hotspots.json"))
    print(f"military {len(f.get('military', []))}, traffic {len(f.get('traffic', []))}, emergencies {len(f.get('emergencies', []))}; "
          f"vessels {len(v.get('vessels', []))} {[s.get('error') for s in v.get('sources', []) if s.get('error')]}; "
          f"tfrs {len(a.get('tfrs', []))}; hotspots {len(h.get('hotspots', []))}, alerts {len(h.get('alerts', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
