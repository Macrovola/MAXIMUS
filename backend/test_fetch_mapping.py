"""Fixture tests for mapping-layer parsers. Run: python -m unittest discover -s backend -p "test_*.py" """
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))
import fetch_mapping as fmap  # noqa: E402

JPEG = b"\xff\xd8" + b"\x10" * 200000
PNG = b"\x89PNG" + b"\x10" * 200000
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "mapping_sources.json")))
REGIONS = [{"id": "global", "name": "Global", "box": [-180, -90, 180, 90], "width": 400},
           {"id": "mideast", "name": "Middle East", "box": [25, 12, 63, 42], "width": 300}]


class Lidar(unittest.TestCase):
    def test_polygon_box_and_geojson(self):
        doc = {"Datasets": [
            {"Dataset": {"name": "Alpha survey", "identifier": {"value": "OT.012020.1"},
                         "url": "https://portal.opentopography.org/x", "temporalCoverage": "2019-03-01 / 2020-04-02",
                         "spatialCoverage": {"geo": {"@type": "GeoShape",
                                                     "polygon": "37.0,-122.0 37.0,-121.0 38.0,-121.0 38.0,-122.0 37.0,-122.0"}}}},
            {"Dataset": {"name": "USGS LPC project", "identifier": {"value": "USGS_LPC_X"},
                         "spatialCoverage": [{"geo": {"box": "40 -105 41 -104"}}], "temporalCoverage": "2018"}},
            {"Dataset": {"name": "NOAA coastal", "spatialCoverage": {"geo": {"type": "Polygon",
                         "coordinates": [[[-80, 25], [-79, 25], [-79, 26], [-80, 26], [-80, 25]]]}}}},
            {"Dataset": {"name": "2020 DC OCTO Lidar: Washington, DC", "identifier": {"propertyID": "NOAAID", "value": "9492"},
                         "spatialCoverage": {"@type": "Place", "geo": {"@type": "GeoShape", "geojson": {"type": "FeatureCollection",
                         "features": [{"type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": [
                             [[[-77.1, 38.8], [-77.0, 38.8], [-77.0, 38.9], [-77.1, 38.8]]],
                             [[[-76.9, 38.8], [-76.8, 38.8], [-76.8, 38.9], [-76.85, 38.95], [-76.9, 38.8]]]]}}]}}}}},
            {"Dataset": {"name": "no geometry"}},
        ]}
        f = fmap.parse_ot_catalog(doc)
        self.assertEqual(len(f), 4)
        dc = f[3]["geometry"]
        self.assertEqual(dc["type"], "MultiPolygon")
        self.assertEqual(len(dc["coordinates"][0][0]), 5)  # largest part first
        a = f[0]
        self.assertEqual(a["geometry"]["coordinates"][0][0], [-122.0, 37.0])
        self.assertEqual(a["properties"]["years"], "2019–2020")
        self.assertEqual(a["properties"]["host"], "OpenTopography")
        self.assertEqual(f[1]["properties"]["host"], "USGS 3DEP")
        self.assertEqual(f[1]["geometry"]["coordinates"][0][0], [-105.0, 40.0])
        self.assertEqual(f[2]["properties"]["host"], "NOAA")

    def test_decimate_keeps_closed_ring(self):
        ring = [(i, 0) for i in range(500)] + [(0, 0)]
        d = fmap.decimate(ring, 60)
        self.assertEqual(len(d), 60)
        self.assertEqual(d[0], d[-1])

    def test_failure_keeps_previous(self):
        prev = {"generated": "2020-01-01T00:00:00+00:00", "features": [{"x": 1}], "error": None}
        def boom(url): raise OSError("down")
        out, new = fmap.fetch_lidar(CFG, prev, fetch=boom)
        self.assertFalse(new)
        self.assertEqual(out["features"], [{"x": 1}])
        self.assertIn("OSError", out["error"])

    def test_fresh_is_skipped(self):
        prev = {"generated": datetime.now(timezone.utc).isoformat(), "features": [], "error": None}
        out, new = fmap.fetch_lidar(CFG, prev, fetch=lambda u: self.fail("should not fetch"))
        self.assertFalse(new)


class Infra(unittest.TestCase):
    def test_parse_and_category_fallback(self):
        doc = {"elements": [
            {"type": "node", "id": 1, "lat": 25.25, "lon": 55.36, "tags": {"name": "Dubai International", "iata": "DXB", "icao": "OMDB"}},
            {"type": "way", "id": 2, "center": {"lat": 10.0, "lon": 20.0}, "tags": {"name": "X"}},
            {"type": "relation", "id": 3, "tags": {}},
        ]}
        pts = fmap.parse_overpass(doc, "airport")
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[0]["iata"], "DXB")
        self.assertEqual(pts[1]["id"], "osm-w2")
        calls = []

        def post(url, body):
            calls.append(url)
            if b"nuclear" in body:
                raise OSError("timeout")
            return json.dumps(doc).encode()
        prev = {"generated": "2020-01-01T00:00:00+00:00", "points": [{"cat": "nuclear", "name": "Old"}]}
        out, new = fmap.fetch_infra(CFG, prev, post=post)
        self.assertTrue(new)
        cats = {c["id"]: c for c in out["categories"]}
        self.assertFalse(cats["nuclear"]["ok"])
        self.assertTrue(cats["port"]["ok"])  # "port" must not be marked failed by other ids
        self.assertIn({"cat": "nuclear", "name": "Old"}, out["points"])
        self.assertIn("nuclear", out["error"])


class Rasters(unittest.TestCase):
    def test_relief_and_3dep(self):
        urls = []

        def fetch(u):
            urls.append(u)
            return PNG if "nationalmap" in u else JPEG
        cfg = json.loads(json.dumps(CFG))
        cfg["relief"]["us3dep"] = {"id": "conus", "name": "CONUS", "box": [-125, 24, -66, 50], "width": 400, "rendering": "Hillshade Gray"}
        with tempfile.TemporaryDirectory() as d:
            out, new = fmap.fetch_relief(cfg, REGIONS, None, d, fetch=fetch)
            self.assertTrue(new)
            self.assertEqual(set(out["regions"]), {"global", "mideast", "conus"})
            self.assertTrue(out["regions"]["conus"]["overlay"])
            self.assertTrue(os.path.exists(os.path.join(d, "media/relief/conus.png")))
            self.assertNotIn("TIME=", urls[0])
            self.assertIn("Hillshade%20Gray", [u for u in urls if "nationalmap" in u][0])
            # fresh: no refetch
            out2, new2 = fmap.fetch_relief(cfg, REGIONS, out, d, fetch=lambda u: self.fail("refetch"))
            self.assertFalse(new2)

    def test_night_falls_back_to_static(self):
        cfg = json.loads(json.dumps(CFG))
        cfg["night"]["daily_layers"] = ["VIIRS_NOAA20_DayNightBand_At_Sensor_Radiance"]

        def fetch(u):
            if "TIME=" in u:
                return b"\xff\xd8tiny"
            return JPEG
        with tempfile.TemporaryDirectory() as d:
            out, new = fmap.fetch_night(cfg, REGIONS, None, d, fetch=fetch, today=date(2027, 1, 2))
            self.assertEqual(out["date"], "2027-01-01")
            self.assertEqual(out["regions"]["global"]["layer"], "VIIRS_Black_Marble")
            self.assertIsNone(out["regions"]["global"]["date"])
            # composite-only config: fresh output is not refetched the next day
            out2, new2 = fmap.fetch_night(CFG, REGIONS, out, d, fetch=lambda u: self.fail("refetch"), today=date(2027, 1, 3))
            self.assertFalse(new2)


if __name__ == "__main__":
    unittest.main()
