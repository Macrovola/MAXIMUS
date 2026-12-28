#!/usr/bin/env python3
"""Data guard: protects published data from bad fetches before anything is pushed.

Compares each freshly written file in OUT with the previous snapshot in PREV.
A file is restored from PREV when it is missing, unreadable, or its main list
collapsed (empty, or under 15% of a previous count of 50+). Writes
data/health.json describing counts and any action taken, so the site and the
watchdog can show it. Exit code is always 0 unless every guarded file failed.

Usage: python backend/guard.py PREV_DIR OUT_DIR
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone

# file -> (list key, minimum previous count for the collapse rule)
GUARDED = {
    "data/feeds.json": ("events", 50),
    "data/news.json": ("events", 50),
    "data/wires.json": ("items", 50),
    "data/flights.json": ("traffic", 200),
    "data/vessels.json": ("vessels", 50),
    "data/airspace.json": ("tfrs", 10),
    "data/hotspots.json": ("hotspots", 3),
    "data/streams.json": ("items", 5),
    "data/channels.json": ("channels", 20),
}
COLLAPSE_RATIO = 0.15


def count(path, key):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    v = data.get(key) if isinstance(data, dict) else None
    return len(v) if isinstance(v, list) else None


def guard(prev_dir, out_dir, now=None):
    now = now or datetime.now(timezone.utc)
    report, guarded, failed = {}, [], 0
    for rel, (key, min_prev) in GUARDED.items():
        new_p, old_p = os.path.join(out_dir, rel), os.path.join(prev_dir, rel)
        n, o = count(new_p, key), count(old_p, key)
        action, reason = "ok", ""
        if n is None:
            reason = "missing or unreadable"
        elif o is not None and o >= min_prev and (n == 0 or n < o * COLLAPSE_RATIO):
            reason = f"collapsed from {o} to {n}"
        if reason:
            if o is not None:
                shutil.copyfile(old_p, new_p)
                action = "restored previous"
                guarded.append(rel)
            else:
                action = "no previous copy"
                failed += 1
        report[rel] = {"count": n, "previous": o, "action": action, "reason": reason or None}
    health = {"generated": now.isoformat(timespec="seconds"), "run_id": os.environ.get("GITHUB_RUN_ID"),
              "guarded": guarded, "files": report,
              "status": "degraded" if guarded or failed else "ok"}
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    with open(os.path.join(out_dir, "data", "health.json"), "w", encoding="utf-8") as fh:
        json.dump(health, fh, indent=1)
    return health, failed


if __name__ == "__main__":
    prev, out = sys.argv[1], sys.argv[2]
    h, failed = guard(prev, out)
    for rel, r in h["files"].items():
        print(f"{r['action']:<18} {rel:<22} {r['count']} (prev {r['previous']}) {r['reason'] or ''}")
    print("status:", h["status"])
    sys.exit(1 if failed == len(GUARDED) else 0)
