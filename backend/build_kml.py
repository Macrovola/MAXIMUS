#!/usr/bin/env python3
"""Google Earth feed for the Geospatial Intelligence Tracker.

Writes OUT/kml/tracker.kml (the data) and OUT/kml/live.kml (a NetworkLink that
Google Earth reloads every 15 minutes). Folders: correlated hotspots,
high-profile alerts, military aircraft, vessels, airspace restrictions and
major hazards. All-traffic aircraft are left out to keep the file light.
Raw URL after publishing:
  https://raw.githubusercontent.com/<repo>/feeds-data/kml/live.kml

Usage: python backend/build_kml.py OUT_DIR [REPO]
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from xml.sax.saxutils import escape

ICON = "http://maps.google.com/mapfiles/kml/shapes/{}.png"
STYLES = {
    "hot-mod": ("target", "ff3aa8f0", 1.3), "hot-low": ("target", "ffc8a078", 1.1),
    "alert-high": ("caution", "ff4040ff", 1.2), "alert-med": ("caution", "ff20b0ff", 1.0),
    "mil": ("airports", "ffb2ff7c", 1.0), "emg": ("airports", "ff3c3cff", 1.2),
    "ship-mil": ("ferry", "ff5a5aff", 0.9), "ship-law": ("ferry", "ff66d1ff", 0.9), "ship": ("ferry", "fff0c94c", 0.7),
    "tfr": ("forbidden", "ffff82be", 0.9),
    "quake": ("earthquake", "ff5b6bff", 1.0), "hazard": ("placemark_circle", "ff3ab0ff", 0.9),
}


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def ts(ms):
    if not ms:
        return ""
    return f"<TimeStamp><when>{datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}</when></TimeStamp>"


def pm(name, style, lon, lat, desc="", heading=None, when=None):
    if lon is None or lat is None:
        return ""
    hd = f"<Style><IconStyle><heading>{float(heading):.0f}</heading></IconStyle></Style>" if heading is not None else ""
    return (f"<Placemark><name>{escape(str(name))}</name><styleUrl>#{style}</styleUrl>{hd}{ts(when)}"
            f"<description><![CDATA[{desc}]]></description><Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>")


def folder(name, items, open_=False):
    return f"<Folder><name>{escape(name)} ({len(items)})</name><open>{1 if open_ else 0}</open>{''.join(items)}</Folder>"


def h(s):
    return escape(str(s or ""))


def build(data_dir, generated=None):
    H, F, V, A, FE = (load(os.path.join(data_dir, n)) for n in ("hotspots.json", "flights.json", "vessels.json", "airspace.json", "feeds.json"))
    gen = generated or F.get("generated") or H.get("generated") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    hot = []
    for x in H.get("hotspots", []):
        c = x.get("corroboration", {})
        heads = "".join(f'<li><a href="{h(e["url"])}">{h(e["title"])}</a> ({h(e.get("domain"))})</li>' for e in x.get("headlines", []))
        desc = (f"<b>{h(x['confidence'])} confidence</b> (ICD 203; automated assessment)<br>{h(x['assessment'])}<br>"
                f"Within {x['radius_km']} km: {c.get('military_aircraft_count', 0)} military aircraft, {c.get('hazards_count', 0)} hazards, "
                f"{c.get('government_vessels_count', 0)} government vessels, {c.get('airspace_restrictions_count', 0)} airspace restrictions.<ul>{heads}</ul>")
        hot.append(pm(f"{x['place'].split(',')[0]} · {x['confidence']}", "hot-mod" if x["confidence"] == "Moderate" else "hot-low", x["lon"], x["lat"], desc))
    alerts = [pm(a["title"][:90], "alert-high" if a.get("severity") == "High" else "alert-med", a["lon"], a["lat"],
                 f"<b>{h(a['kind'])}</b> · {h(a.get('severity'))}<br>{h(a['title'])}<br>Source: {h(a.get('src'))}"
                 + (f'<br><a href="{h(a["url"])}">Source record</a>' if a.get("url") else ""))
              for a in H.get("alerts", [])]
    mil = [pm(a.get("call") or a.get("hex"), "mil", a["lon"], a["lat"],
              f"<b>{h(a.get('desc') or a.get('type') or 'Military aircraft')}</b><br>ICAO {h(a.get('hex'))}"
              f"{' · reg ' + h(a['reg']) if a.get('reg') else ''}<br>Altitude {h(a.get('alt_ft'))} ft · {h(a.get('gs_kt'))} kt · hdg {h(a.get('trk'))}<br>"
              f"Squawk {h(a.get('squawk'))}<br>Fact: self-reported ADS-B ({h(a.get('src'))})", heading=a.get("trk"))
           for a in F.get("military", [])]
    emg = [pm(f"Squawk {e['squawk']} {e.get('call') or e.get('icao')}", "emg", e["lon"], e["lat"],
              f"<b>{h(e['meaning'])}</b><br>{h(e.get('country'))} · ICAO {h(e.get('icao'))}<br>Fact: transponder code; cause not known")
           for e in F.get("emergencies", [])]
    ships = []
    for s in V.get("vessels", []):
        st = "ship-mil" if s["cat"] == "Military" else ("ship-law" if s["cat"] == "Law enforcement" else "ship")
        hdg = s.get("hdg") if s.get("hdg") is not None and s.get("hdg") < 360 else s.get("cog")
        ships.append(pm(s.get("name") or f"MMSI {s['mmsi']}", st, s["lon"], s["lat"],
                        f"<b>{h(s['cat'])}</b> · MMSI {h(s['mmsi'])}<br>{h(s.get('sog'))} kn{(' · to ' + h(s['dest'])) if s.get('dest') else ''}<br>Fact: self-reported AIS (Digitraffic)",
                        heading=hdg, when=s.get("t")))
    tfr = [pm(f"{t['type']} TFR {t['notam']}", "tfr", t["lon"], t["lat"],
              f"{h(t.get('description'))}<br>State {h(t.get('state'))}<br>Point is the area center." + (f'<br><a href="{h(t["url"])}">NOTAM</a>' if t.get("url") else ""))
           for t in A.get("tfrs", [])]
    haz = []
    for e in FE.get("events", []):
        major = (e.get("src") == "USGS" and (e.get("mag") or 0) >= 5) or (e.get("src") == "GDACS" and (e.get("severity") or "").lower() in ("orange", "red")) \
            or e.get("src") in ("NASA EONET",)
        if major:
            haz.append(pm(e["title"][:90], "quake" if e.get("src") == "USGS" else "hazard", e["lon"], e["lat"],
                          f"<b>{h(e.get('cat'))}</b> · {h(e.get('src'))}<br>{h(e['title'])}" + (f'<br><a href="{h(e["url"])}">Source record</a>' if e.get("url") else ""),
                          when=e.get("t")))
    styles = "".join(f'<Style id="{k}"><IconStyle><color>{c}</color><scale>{s}</scale><Icon><href>{ICON.format(i)}</href></Icon></IconStyle>'
                     f'<LabelStyle><scale>0.75</scale></LabelStyle></Style>' for k, (i, c, s) in STYLES.items())
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
           f"<name>Geospatial Intelligence Tracker · {escape(gen)}</name>"
           f"<description><![CDATA[Open-source data snapshot generated {h(gen)} UTC. Facts are as reported by each source; hotspots are automated "
           f"assessments (ICD 203 confidence). Aircraft and vessels broadcast their own positions; absence is not evidence of absence.]]></description>"
           f"{styles}"
           + folder("Correlated hotspots", hot, True) + folder("High-profile alerts", alerts, True)
           + folder("Military aircraft (ADS-B)", mil) + folder("Aircraft emergencies", emg)
           + folder("Vessels (AIS, Baltic)", ships) + folder("Airspace restrictions (FAA)", tfr)
           + folder("Major hazards", haz) + "</Document></kml>")
    return doc, {"hotspots": len(hot), "alerts": len(alerts), "military": len(mil), "emergencies": len(emg),
                 "vessels": len(ships), "tfrs": len(tfr), "hazards": len(haz)}


def network_link(url):
    return ('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            "<name>Geospatial Intelligence Tracker (live)</name><open>1</open>"
            f"<NetworkLink><name>Live snapshot</name><open>1</open><refreshVisibility>0</refreshVisibility><flyToView>0</flyToView>"
            f"<Link><href>{escape(url)}</href><refreshMode>onInterval</refreshMode><refreshInterval>900</refreshInterval></Link>"
            "</NetworkLink></Document></kml>")


if __name__ == "__main__":
    out = sys.argv[1]
    repo = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("GITHUB_REPOSITORY", "Macrovola/MAXIMUS")
    doc, counts = build(os.path.join(out, "data"))
    os.makedirs(os.path.join(out, "kml"), exist_ok=True)
    with open(os.path.join(out, "kml", "tracker.kml"), "w", encoding="utf-8") as fh:
        fh.write(doc)
    with open(os.path.join(out, "kml", "live.kml"), "w", encoding="utf-8") as fh:
        fh.write(network_link(f"https://raw.githubusercontent.com/{repo}/feeds-data/kml/tracker.kml"))
    print("kml:", counts, f"{len(doc) / 1024:.0f} KiB")
