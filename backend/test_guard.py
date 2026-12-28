"""Tests for the data guard. Run: python -m unittest discover -s backend"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import guard as g  # noqa: E402


def write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        json.dump(data, fh)


class Guard(unittest.TestCase):
    def test_restores_collapsed_and_missing(self):
        with tempfile.TemporaryDirectory() as prev, tempfile.TemporaryDirectory() as out:
            write(prev, "data/feeds.json", {"events": [1] * 300})
            write(out, "data/feeds.json", {"events": [1] * 20})          # collapsed: 20 < 15% of 300
            write(prev, "data/vessels.json", {"vessels": [1] * 400})
            write(out, "data/vessels.json", {"vessels": [1] * 380})      # normal change
            write(prev, "data/airspace.json", {"tfrs": [1] * 40})        # new one missing -> restore
            write(prev, "data/news.json", {"events": [1] * 10})
            write(out, "data/news.json", {"events": []})                 # prev under threshold -> accept
            h, failed = g.guard(prev, out)
            self.assertEqual(h["files"]["data/feeds.json"]["action"], "restored previous")
            with open(os.path.join(out, "data/feeds.json")) as fh:
                self.assertEqual(len(json.load(fh)["events"]), 300)
            self.assertEqual(h["files"]["data/vessels.json"]["action"], "ok")
            self.assertEqual(h["files"]["data/airspace.json"]["action"], "restored previous")
            self.assertEqual(h["files"]["data/news.json"]["action"], "ok")
            self.assertEqual(h["status"], "degraded")
            self.assertTrue(os.path.exists(os.path.join(out, "data/health.json")))

    def test_all_ok(self):
        with tempfile.TemporaryDirectory() as prev, tempfile.TemporaryDirectory() as out:
            for rel, (key, _) in g.GUARDED.items():
                write(out, rel, {key: [1] * 100})
            h, failed = g.guard(prev, out)
            self.assertEqual(h["status"], "ok")
            self.assertEqual(failed, 0)


if __name__ == "__main__":
    unittest.main()
