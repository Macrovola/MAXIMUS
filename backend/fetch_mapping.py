#!/usr/bin/env python3
"""Fetch mapping layers for the Geospatial Intelligence Tracker.

Writes, under an output root (default "."):
  data/relief.json   index of shaded-relief images: NASA GIBS ASTER GDEM per region,
                     plus a USGS 3DEP (lidar-derived where collected) hillshade of the contiguous U.S.
  media/relief/<region>.jpg, media/relief/conus.png
  data/night.json    index of night-lights images per region (NASA VIIRS Day/Night Band,
                     previous UTC night, falling back to the Black Marble composite)
  media/night/<region>.jpg
  data/lidar.json    public lidar coverage footprints (OpenTopography catalog, with
                     federated USGS 3DEP and NOAA collections), GeoJSON
  data/infra.json    OpenStreetMap infrastructure points (airports, military airfields,
                     naval bases, seaports, nuclear and 1 GW+ power plants)

Each section refreshes only when older than its refresh_days in mapping_sources.json, and
keeps its previous output if a fetch fails. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_feeds import USER_AGENT, http_get  # noqa: E402
from fetch_media import GIBS, image_size, load_json, save_json  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GIBS_STATIC = GIBS.replace("&TIME={date}", "")
USGS_3DEP = ("https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
             "?bbox={w},{s},{e},{n}&bboxSR=4326&imageSR=4326&size={W},{H}&format=png&f=image"
             "&renderingRule={rule}")
OT_CATALOG = ("https://portal.opentopography.org/API/otCatalog?productFormat=PointCloud"
              "&minx=-180&miny=-90&maxx=180&maxy=90&detail=true&outputFormat=json&include_federated=true")
OVERPASS_TIMEOUT = 180


def now_utc():
    return datetime.now(timezone.utc)


def is_fresh(previous, days, now=None):
    """True when previous output exists, has no error, and is younger than `days`."""
    if not previous or not previous.get("generated") or previous.get("error"):
        return False
    try:
        t = datetime.fromisoformat(previous["generated"])
    except ValueError:
        return False
    return (now or now_utc()) - t < timedelta(days=days) - timedelta(minutes=30)


def files_exist(out_root, index):
    return all(os.path.exists(os.path.join(out_root, r["file"])) for r in (index or {}).get("regions", {}).values())


def write_bytes(out_root, rel, data):
    os.makedirs(os.path.dirname(os.path.join(out_root, rel)), exist_ok=True)
    with open(os.path.join(out_root, rel), "wb") as fh:
        fh.write(data)


def is_image(b: bytes, min_bytes=1500):
    return (b.startswith(b"\xff\xd8") or b.startswith(b"\x89PNG")) and len(b) >= min_bytes


# ---------------- relief ----------------
def fetch_relief(cfg, regions, previous, out_root, fetch=http_get):
    rc = cfg["relief"]
    if is_fresh(previous, rc["refresh_days"]) and files_exist(out_root, previous):
        return previous, False
    out, errors = {}, []
    for reg in regions:
        W, H = image_size(reg["box"], reg["width"])
        w, s, e, n = reg["box"]
        for layer in rc["gibs_layers"]:
            try:
                img = fetch(GIBS_STATIC.format(layer=layer, w=w, s=s, e=e, n=n, W=W, H=H))
            except Exception as exc:
                errors.append(f"{reg['id']}/{layer}: {type(exc).__name__}")
                continue
            if not is_image(img, 4000):
                errors.append(f"{reg['id']}/{layer}: not an image")
                continue
            rel = f"media/relief/{reg['id']}.jpg"
            write_bytes(out_root, rel, img)
            out[reg["id"]] = {"name": reg["name"], "box": reg["box"], "width": W, "height": H, "file": rel,
                              "layer": layer, "source": "NASA GIBS, ASTER GDEM v3 shaded relief (stereo, ~30 m)",
                              "bytes": len(img)}
            break
    us = rc.get("us3dep")
    if us:
        W, H = image_size(us["box"], us["width"])
        w, s, e, n = us["box"]
        rule = urllib.parse.quote(json.dumps({"rasterFunction": us["rendering"]}, separators=(",", ":")))
        try:
            img = fetch(USGS_3DEP.format(w=w, s=s, e=e, n=n, W=W, H=H, rule=rule))
            if is_image(img, 4000):
                rel = f"media/relief/{us['id']}.png"
                write_bytes(out_root, rel, img)
                out[us["id"]] = {"name": us["name"], "box": us["box"], "width": W, "height": H, "file": rel,
                                 "layer": us["rendering"], "overlay": True,
                                 "source": "USGS 3D Elevation Program (lidar-derived 1 m-1/3 arc-second where collected)",
                                 "bytes": len(img)}
            else:
                errors.append(f"{us['id']}: not an image ({img[:80]!r})")
        except Exception as exc:
            errors.append(f"{us['id']}: {type(exc).__name__}")
    if not out:
        if previous:
            return dict(previous, error="; ".join(errors)[:300]), False
        raise RuntimeError("; ".join(errors)[:300] or "no relief images")
    return {"generated": now_utc().isoformat(timespec="seconds"), "regions": out,
            "error": "; ".join(errors)[:300] or None}, True


# ---------------- night lights ----------------
def fetch_night(cfg, regions, previous, out_root, fetch=http_get, today=None):
    nc = cfg["night"]
    date = ((today or now_utc().date()) - timedelta(days=1)).isoformat()
    if not nc["daily_layers"] and is_fresh(previous, nc["refresh_days"]) and files_exist(out_root, previous):
        return previous, False  # composite only: refresh on the long cycle
    if previous and previous.get("date") == date and not previous.get("error") and files_exist(out_root, previous):
        return previous, False
    out, errors = {}, []
    for reg in regions:
        W, H = image_size(reg["box"], reg["width"])
        w, s, e, n = reg["box"]
        tries = [(l, GIBS.format(layer=l, w=w, s=s, e=e, n=n, W=W, H=H, date=date), date) for l in nc["daily_layers"]]
        tries += [(l, GIBS_STATIC.format(layer=l, w=w, s=s, e=e, n=n, W=W, H=H), None) for l in nc["static_layers"]]
        for layer, url, day in tries:
            try:
                img = fetch(url)
            except Exception as exc:
                errors.append(f"{reg['id']}/{layer}: {type(exc).__name__}")
                continue
            # Night images are mostly black, so size says little; a no-data reply is a tiny uniform JPEG.
            if not is_image(img, max(3000, W * H * 0.006)):
                continue
            rel = f"media/night/{reg['id']}.jpg"
            write_bytes(out_root, rel, img)
            out[reg["id"]] = {"name": reg["name"], "box": reg["box"], "width": W, "height": H, "file": rel,
                              "layer": layer, "date": day, "bytes": len(img)}
            break
        else:
            errors.append(f"{reg['id']}: no layer had data")
    if not out:
        if previous:
            return dict(previous, error="; ".join(errors)[:300]), False
        raise RuntimeError("; ".join(errors)[:300])
    return {"generated": now_utc().isoformat(timespec="seconds"), "date": date,
            "source": ("NASA GIBS, VIIRS Day/Night Band (previous night), Black Marble composite as fallback"
                       if nc["daily_layers"] else "NASA GIBS, VIIRS Black Marble night-lights composite"),
            "regions": out, "error": "; ".join(errors)[:300] or None}, True


# ---------------- lidar footprints ----------------
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?")


def _pairs(text):
    v = [float(x) for x in _NUM.findall(str(text))]
    return [(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)]


def _lonlat(pairs):
    """schema.org GeoShape points are "lat lon"; accept "lon lat" when the numbers say so."""
    if not pairs:
        return []
    if any(abs(a) > 90 for a, _ in pairs) and all(abs(b) <= 90 for _, b in pairs):
        return [(a, b) for a, b in pairs]
    return [(b, a) for a, b in pairs]


def decimate(ring, max_v):
    if len(ring) <= max_v:
        return ring
    step = len(ring) / (max_v - 1)
    out = [ring[int(i * step)] for i in range(max_v - 1)]
    return out + [ring[0]]


def _geojson_polys(g):
    """Outer rings of every polygon in a GeoJSON geometry, Feature or FeatureCollection."""
    if not isinstance(g, dict):
        return []
    t = g.get("type")
    if t == "FeatureCollection":
        return [r for f in g.get("features") or [] for r in _geojson_polys(f)]
    if t == "Feature":
        return _geojson_polys(g.get("geometry"))
    if t == "GeometryCollection":
        return [r for x in g.get("geometries") or [] for r in _geojson_polys(x)]
    c = g.get("coordinates") or []
    if t == "Polygon":
        return [c[0]] if c and c[0] else []
    if t == "MultiPolygon":
        return [p[0] for p in c if p and p[0]]
    return []


def ot_geometry(geo, max_v, max_parts=12):
    """GeoJSON Polygon/MultiPolygon from an OpenTopography spatialCoverage.geo value."""
    if isinstance(geo, list):
        geo = geo[0] if geo else None
    if not isinstance(geo, dict):
        return None
    gj = geo.get("geojson") or (geo if geo.get("type") in ("Polygon", "MultiPolygon", "Feature", "FeatureCollection") else None)
    if isinstance(gj, str):
        try:
            gj = json.loads(gj)
        except ValueError:
            gj = None
    if gj:
        parts = sorted(_geojson_polys(gj), key=len, reverse=True)[:max_parts]  # keep the largest parts
        rings = [[(round(p[0], 3), round(p[1], 3)) for p in decimate(r, max_v)] for r in parts]
    elif geo.get("polygon"):
        raw = geo["polygon"]
        parts = raw if isinstance(raw, list) else [raw]
        rings = [[(round(x, 3), round(y, 3)) for x, y in decimate(_lonlat(_pairs(p)), max_v)] for p in parts]
    elif geo.get("box"):
        pts = _lonlat(_pairs(geo["box"]))
        if len(pts) < 2:
            return None
        (x1, y1), (x2, y2) = pts[0], pts[1]
        rings = [[(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]]
    else:
        return None
    rings = [r for r in rings if len(r) >= 4 and all(-180 <= x <= 180 and -90 <= y <= 90 for x, y in r)]
    if not rings:
        return None
    if len(rings) == 1:
        return {"type": "Polygon", "coordinates": [[list(p) for p in rings[0]]]}
    return {"type": "MultiPolygon", "coordinates": [[[list(p) for p in r]] for r in rings]}


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def parse_ot_catalog(doc, max_v=60, max_features=6000, max_parts=12):
    items = doc.get("Datasets") or doc.get("datasets") or []
    feats = []
    for it in items:
        d = it.get("Dataset", it) if isinstance(it, dict) else None
        if not isinstance(d, dict):
            continue
        sc = _first(d.get("spatialCoverage")) or {}
        geom = ot_geometry(sc.get("geo") if isinstance(sc, dict) else None, max_v, max_parts)
        if not geom:
            continue
        ident = _first(d.get("identifier"))
        ident = ident.get("value") if isinstance(ident, dict) else ident
        prov = _first(d.get("provider")) or _first(d.get("publisher")) or {}
        prov = prov.get("name") if isinstance(prov, dict) else prov
        tc = str(_first(d.get("temporalCoverage")) or "")
        years = sorted(set(re.findall(r"(?:19|20)\d\d", tc)))
        name = str(d.get("name") or d.get("alternateName") or ident or "Lidar dataset")
        src = str(ident or "")
        host = ("USGS 3DEP" if "usgs" in (src + name + str(prov)).lower()
                else "NOAA" if "noaa" in (src + name + str(prov)).lower() else "OpenTopography")
        feats.append({"type": "Feature", "geometry": geom, "properties": {
            "name": name[:160], "id": str(ident or "")[:80], "host": host,
            "years": "–".join([years[0], years[-1]]) if len(years) > 1 and years[0] != years[-1] else (years[0] if years else ""),
            "url": str(d.get("url") or "")[:300]}})
        if len(feats) >= max_features:
            break
    return feats


def fetch_lidar(cfg, previous, fetch=http_get):
    lc = cfg["lidar"]
    if is_fresh(previous, lc["refresh_days"]):
        return previous, False
    try:
        feats = parse_ot_catalog(json.loads(fetch(OT_CATALOG)), lc["max_vertices"], lc["max_features"], lc.get("max_parts", 12))
        if not feats:
            raise RuntimeError("catalog returned no footprints")
    except Exception as exc:
        if previous:
            return dict(previous, error=f"{type(exc).__name__}: {str(exc)[:160]}"), False
        raise
    hosts = {}
    for f in feats:
        hosts[f["properties"]["host"]] = hosts.get(f["properties"]["host"], 0) + 1
    return {"generated": now_utc().isoformat(timespec="seconds"),
            "source": "OpenTopography catalog (with federated USGS 3DEP and NOAA collections), point-cloud datasets",
            "counts": hosts, "type": "FeatureCollection", "features": feats, "error": None}, True


# ---------------- OpenStreetMap infrastructure ----------------
def http_post(url, body: bytes, timeout=OVERPASS_TIMEOUT + 30):
    req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT,
                                                           "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def overpass_query(selector):
    return f"[out:json][timeout:{OVERPASS_TIMEOUT}];({selector};);out center tags;"


def parse_overpass(doc, cat_id):
    out = []
    for el in doc.get("elements", []):
        lat = el.get("lat", (el.get("center") or {}).get("lat"))
        lon = el.get("lon", (el.get("center") or {}).get("lon"))
        if lat is None or lon is None:
            continue
        t = el.get("tags", {})
        name = t.get("name:en") or t.get("name") or t.get("iata") or t.get("icao") or ""
        p = {"id": f"osm-{el.get('type', 'n')[0]}{el.get('id')}", "cat": cat_id, "name": name[:100],
             "lat": round(lat, 4), "lon": round(lon, 4)}
        for k, key in (("iata", "iata"), ("icao", "icao"), ("op", "operator"), ("mw", "plant:output:electricity"),
                       ("cc", "addr:country")):
            if t.get(key):
                p[k] = t[key][:60]
        out.append(p)
    return out


def fetch_infra(cfg, previous, post=http_post):
    ic = cfg["infra"]
    if is_fresh(previous, ic["refresh_days"]):
        return previous, False
    prev_by_cat = {}
    for p in (previous or {}).get("points", []):
        prev_by_cat.setdefault(p["cat"], []).append(p)
    points, cats, errors, failed = [], [], [], set()
    for c in ic["categories"]:
        body = urllib.parse.urlencode({"data": overpass_query(c["query"])}).encode()
        got, err = None, None
        for ep in ic["endpoints"]:
            try:
                doc = json.loads(post(ep, body))
                if doc.get("remark") and "error" in doc["remark"].lower():
                    raise RuntimeError(doc["remark"][:120])
                got = parse_overpass(doc, c["id"])
                break
            except Exception as exc:
                err = f"{type(exc).__name__}: {str(exc)[:100]}"
        if got is None:
            errors.append(f"{c['id']}: {err}")
            failed.add(c["id"])
            got = prev_by_cat.get(c["id"], [])
        cats.append({"id": c["id"], "name": c["name"], "count": len(got), "ok": c["id"] not in failed})
        points.extend(got)
    if not points:
        if previous:
            return dict(previous, error="; ".join(errors)[:300]), False
        raise RuntimeError("; ".join(errors)[:300])
    return {"generated": now_utc().isoformat(timespec="seconds"),
            "source": "OpenStreetMap via Overpass API. © OpenStreetMap contributors, ODbL",
            "categories": cats, "points": points, "error": "; ".join(errors)[:300] or None}, True


# ---------------- run ----------------
def main(out_root="."):
    cfg = load_json(os.path.join(HERE, "mapping_sources.json"))
    regions = load_json(os.path.join(HERE, "media_sources.json"))["imagery"]["regions"]
    p = lambda name: os.path.join(out_root, "data", name)  # noqa: E731
    os.makedirs(os.path.join(out_root, "data"), exist_ok=True)
    status = {}

    def section(name, fn):
        try:
            data, new = fn(load_json(p(name + ".json")))
            save_json(p(name + ".json"), data)
            status[name] = ("updated" if new else "kept") + (f" (errors: {data['error'][:120]})" if data.get("error") else "")
        except Exception as exc:
            status[name] = f"FAIL {type(exc).__name__}: {str(exc)[:120]} (kept previous)"

    section("relief", lambda prev: fetch_relief(cfg, regions, prev, out_root))
    section("night", lambda prev: fetch_night(cfg, regions, prev, out_root))
    section("lidar", lambda prev: fetch_lidar(cfg, prev))
    section("infra", lambda prev: fetch_infra(cfg, prev))
    for k, v in status.items():
        print(f"{k:<8} {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
