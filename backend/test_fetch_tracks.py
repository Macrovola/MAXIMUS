"""Fixture tests for live tracks and hotspot correlation. Run: python -m unittest discover -s backend"""
import gzip
import json
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(__file__))
import fetch_tracks as ft  # noqa: E402

MIL_A = json.dumps({"ac": [
    {"hex": "ae1460", "flight": "RCH532  ", "r": "06-6162", "t": "C17", "alt_baro": 34000, "gs": 462.2, "track": 309.8, "squawk": "1777", "lat": 57.97, "lon": -140.12, "seen_pos": 2.0},
    {"hex": "nopos", "flight": "X"}]}).encode()
MIL_B = json.dumps({"ac": [
    {"hex": "ae1460", "flight": "RCH532", "t": "C17", "desc": "Boeing C-17A Globemaster III", "alt_baro": 34000, "lat": 57.98, "lon": -140.13, "seen_pos": 0.5},
    {"hex": "43c6f1", "flight": "RRR123", "t": "A400", "alt_baro": "ground", "lat": 51.0, "lon": -1.0, "squawk": "7700"}]}).encode()
OPENSKY = json.dumps({"time": 1798419372, "states": [
    ["e8027c", "LPE2391 ", "Chile", 1, 1, -76.76, -7.23, 11582.4, False, 223.0, 189.1, 0, None, 12428.2, "6625", False, 0],
    ["ae1460", "RCH532", "United States", 1, 1, -140.1, 57.9, 10000, False, 230, 300, 0, None, 10300, "1777", False, 0],
    ["abc123", "TST7500", "Canada", 1, 1, -75.0, 45.0, 3000, False, 120, 90, 0, None, 3100, "7500", False, 0],
    ["def456", "GND1", "Canada", 1, 1, -75.0, 45.0, None, True, 0, 0, 0, None, None, "", False, 0],
    ["nopos1", "X", "Y", 1, 1, None, None, None, False, None, None, 0, None, None, None, False, 0]]}).encode()


class Flights(unittest.TestCase):
    def test_merge_and_opensky(self):
        def fake(url, *a, **k):
            return {ft.MIL_SOURCES[0][1]: MIL_A, ft.MIL_SOURCES[1][1]: MIL_B, ft.OPENSKY: OPENSKY}[url]
        out = ft.fetch_flights(None, fetch=fake)
        mil = {a["hex"]: a for a in out["military"]}
        self.assertEqual(len(mil), 2)
        self.assertEqual(mil["ae1460"]["src"], "adsb.fi, adsb.lol")
        self.assertEqual(mil["ae1460"]["desc"], "Boeing C-17A Globemaster III")
        self.assertEqual(mil["43c6f1"]["alt_ft"], 0)
        icaos = [r[0] for r in out["traffic"]]
        self.assertNotIn("ae1460", icaos)          # military shown once, in its own layer
        self.assertNotIn("def456", icaos)          # on-ground excluded
        self.assertIn("e8027c", icaos)
        sq = sorted(e["squawk"] for e in out["emergencies"])
        self.assertEqual(sq, ["7500", "7700"])

    def test_source_outage_keeps_previous_traffic(self):
        prev = {"traffic": [["x", "c", "n", 1, 2, 3, 4, 5, "", False]], "military": []}

        def fake(url, *a, **k):
            if url == ft.OPENSKY:
                raise TimeoutError()
            return MIL_A
        out = ft.fetch_flights(prev, fetch=fake)
        osk = next(s for s in out["sources"] if s["id"] == "opensky")
        self.assertTrue(osk.get("stale"))
        self.assertEqual(out["traffic"], prev["traffic"])


class Vessels(unittest.TestCase):
    def test_join_categories_and_staleness(self):
        now = 1798419000000
        loc = json.dumps({"features": [
            {"geometry": {"coordinates": [24.9, 60.1]}, "properties": {"mmsi": 1, "sog": 12.1, "cog": 90, "heading": 91, "timestampExternal": now - 60000}},
            {"geometry": {"coordinates": [22.0, 59.0]}, "properties": {"mmsi": 2, "sog": 0, "timestampExternal": now - 60000}},
            {"geometry": {"coordinates": [20.0, 58.0]}, "properties": {"mmsi": 3, "sog": 5, "timestampExternal": now - 5 * 3600000}}]}).encode()
        meta = json.dumps([{"mmsi": 1, "name": "TANKER ONE ", "shipType": 84}, {"mmsi": 2, "name": "NAVY", "shipType": 35}]).encode()
        v = ft.parse_digitraffic(gzip.decompress(gzip.compress(loc)), meta, now)
        self.assertEqual([x["mmsi"] for x in v], [2, 1])   # military first; stale one dropped
        self.assertEqual(v[1]["cat"], "Tanker")
        self.assertEqual(v[1]["name"], "TANKER ONE")


TFR_XML = b"""<?xml version="1.0"?><XNOTAM-Update><Group><Add><Not><TfrNot><TFRAreaGroup><aseTFRArea>
<txtName>A</txtName><codeType>SECURITY</codeType></aseTFRArea><abdMergedArea>
<Avx><geoLat>38.80000000N</geoLat><geoLong>077.00000000W</geoLong></Avx>
<Avx><geoLat>39.00000000N</geoLat><geoLong>077.20000000W</geoLong></Avx></abdMergedArea></TFRAreaGroup>
<txtLocalName>Washington, DC</txtLocalName></TfrNot></Not></Add></Group></XNOTAM-Update>"""


class Airspace(unittest.TestCase):
    def test_detail_centroid(self):
        d = ft.parse_tfr_detail(TFR_XML)
        self.assertEqual((d["lat"], d["lon"], d["code"], d["name"]), (38.9, -77.1, "SECURITY", "Washington, DC"))

    def test_fetch_uses_cache(self):
        listing = json.dumps([{"notam_id": "6/5170", "type": "SECURITY", "state": "DC", "description": "Washington, DC"}]).encode()
        calls = []

        def fake(url, *a, **k):
            calls.append(url)
            return listing if url == ft.TFR_LIST else TFR_XML
        out = ft.fetch_airspace(None, fetch=fake)
        self.assertEqual(out["tfrs"][0]["notam"], "6/5170")
        calls.clear()
        ft.fetch_airspace(out, fetch=fake)
        self.assertEqual(calls, [ft.TFR_LIST])  # details not re-fetched


class Hotspots(unittest.TestCase):
    def test_cluster_corroborate_confidence(self):
        now = datetime(2026, 12, 27, 20, 0, tzinfo=timezone.utc)
        t = int(now.timestamp() * 1000) - 3600000
        news = {"events": [{"lat": 48.0 + i * 0.01, "lon": 37.8, "t": t, "mentions": 5, "domain": f"o{i}.com", "conflict": i % 2 == 0,
                            "place": "Donetsk, Ukraine", "cat": "Fighting", "title": f"Report {i}", "url": f"https://o{i}.com/x"} for i in range(9)]
                + [{"lat": 10.0, "lon": 10.0, "t": t, "mentions": 1, "domain": "a.com", "place": "X", "cat": "Appeal", "title": "lone", "url": "u"}]}
        flights = {"military": [{"hex": "h1", "call": "FORTE10", "type": "Q4", "desc": "RQ-4", "lat": 47.0, "lon": 37.0}], "emergencies": []}
        out = ft.build_hotspots(news, {"events": []}, flights, {"vessels": []}, {"tfrs": []}, now=now)
        self.assertEqual(len(out["hotspots"]), 1)
        h = out["hotspots"][0]
        self.assertEqual(h["outlets"], 9)
        self.assertEqual(h["corroboration"]["military_aircraft_count"], 1)
        self.assertEqual(h["confidence"], "Moderate")
        self.assertIn("does not show the items are related", h["assessment"])
        out2 = ft.build_hotspots(news, {"events": []}, {"military": [], "emergencies": []}, {"vessels": []}, {"tfrs": []}, now=now)
        self.assertEqual(out2["hotspots"][0]["confidence"], "Low")


if __name__ == "__main__":
    unittest.main()
