"""Tests for the Google Earth KML feed. Run: python -m unittest discover -s backend"""
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(__file__))
import build_kml as bk  # noqa: E402

NS = "{http://www.opengis.net/kml/2.2}"


class Kml(unittest.TestCase):
    def test_build_valid_and_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            def w(n, obj):
                with open(os.path.join(d, n), "w") as fh:
                    json.dump(obj, fh)
            w("hotspots.json", {"hotspots": [{"place": "Gaza, Israel", "confidence": "Moderate", "lat": 31.5, "lon": 34.4, "radius_km": 300,
                                              "assessment": "A & B <test>", "corroboration": {}, "headlines": [{"title": "T&C", "url": "https://x/?a=1&b=2", "domain": "x"}]}],
                                "alerts": [{"kind": "Disaster alert", "title": "Red flood", "lat": 1, "lon": 2, "severity": "High", "src": "GDACS"}]})
            w("flights.json", {"generated": "2026-12-28T01:00:00+00:00", "military": [{"hex": "ae1460", "call": "RCH532", "lat": 57.9, "lon": -140.1, "trk": 309}],
                               "emergencies": []})
            w("vessels.json", {"vessels": [{"mmsi": 1, "name": "NAVY", "cat": "Military", "lat": 60, "lon": 25, "hdg": 511, "cog": 90, "t": 1798419000000}]})
            w("airspace.json", {"tfrs": [{"notam": "6/5170", "type": "SECURITY", "lat": 38.9, "lon": -77.1}]})
            w("feeds.json", {"events": [{"src": "USGS", "mag": 5.5, "title": "M5.5", "lat": 1, "lon": 1, "t": 1798419000000},
                                        {"src": "USGS", "mag": 3.0, "title": "small", "lat": 1, "lon": 1}]})
            doc, counts = bk.build(d)
            root = ET.fromstring(doc.encode())  # parses = well-formed
            self.assertEqual(root.tag, NS + "kml")
            self.assertEqual(counts, {"hotspots": 1, "alerts": 1, "military": 1, "emergencies": 0, "vessels": 1, "tfrs": 1, "hazards": 1})
            self.assertIn("<heading>90</heading>", doc)     # 511 = not available -> course used
            self.assertIn("&amp;", doc)

    def test_network_link(self):
        root = ET.fromstring(bk.network_link("https://raw.githubusercontent.com/a/b/feeds-data/kml/tracker.kml").encode())
        self.assertEqual(root.find(f".//{NS}refreshInterval").text, "900")


if __name__ == "__main__":
    unittest.main()
