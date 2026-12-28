#!/usr/bin/env python3
"""Daily archive record: hotspots, high-profile alerts and source health for one UTC day.

Writes OUT_FILE (gzip JSON). The workflow commits one file per UTC day to the
`archive` branch (YYYY/MM/DD.json.gz), so past reporting survives the rolling
24-hour live window.

Usage: python backend/build_archive.py DATA_DIR OUT_FILE
"""
import gzip
import json
import os
import sys
from datetime import datetime, timezone


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def build(data_dir):
    h = load(os.path.join(data_dir, "hotspots.json"))
    f = load(os.path.join(data_dir, "flights.json"))
    v = load(os.path.join(data_dir, "vessels.json"))
    feeds = load(os.path.join(data_dir, "feeds.json"))
    health = load(os.path.join(data_dir, "health.json"))
    return {
        "archived": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "hotspots": h.get("hotspots", []), "alerts": h.get("alerts", []), "method": h.get("method"),
        "military_aircraft": f.get("military", []), "emergencies": f.get("emergencies", []),
        "counts": {"air_traffic": len(f.get("traffic", [])), "vessels": len(v.get("vessels", [])),
                   "hazard_events": len(feeds.get("events", []))},
        "sources": {"feeds": feeds.get("sources", []), "flights": f.get("sources", []), "vessels": v.get("sources", [])},
        "health": health,
    }


if __name__ == "__main__":
    rec = build(sys.argv[1])
    os.makedirs(os.path.dirname(sys.argv[2]) or ".", exist_ok=True)
    with gzip.open(sys.argv[2], "wt", encoding="utf-8") as fh:
        json.dump(rec, fh, separators=(",", ":"))
    print(f"archive: {len(rec['hotspots'])} hotspots, {len(rec['alerts'])} alerts -> {sys.argv[2]}")
