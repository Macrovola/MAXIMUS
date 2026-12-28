"""Tests for the outlet catalog parser. Run: python -m unittest discover -s backend"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import build_outlet_catalog as bc  # noqa: E402

WT = """{{short description|News channels around the world}}
==General news channels==
===Africa===
{| class="wikitable sortable"
|-
! Network
! Country
! Owner
! Language
|- 
| [[Africanews]]
| {{flag|Africa}}
| [[Euronews SA]]
| [[English language|English]] and [[French language|French]]
|-
| [[TV3 (Algerian TV channel)|TV3]]
| {{ALG}}
| [[Public Establishment of Television|EPTV]]
| [[Arabic language|Arabic]]
|-
| BTV News
| {{BWA}}
| [[Botswana Television|BTV]]
| [[English language|English]]
|}
===Europe===
{| class="wikitable"
|-
! Network !! Country !! Owner !! Language
|-
| [[Euronews]] || {{flag|Europe}} || Alpac Capital || [[English language|English]]<ref>x</ref>
|}
==Business news channels==
===Americas===
{| class="wikitable"
|-
| [[Bloomberg Television]]
| {{USA}}
| [[Bloomberg L.P.]]
| [[English language|English]]
|}
==See also==
"""


class Parse(unittest.TestCase):
    def test_rows(self):
        rows = bc.parse_tables(WT)
        names = [(r["name"], r["wiki"], r["category"], r["continent"]) for r in rows]
        self.assertEqual(names, [("Africanews", "Africanews", "General", "Africa"),
                                 ("TV3", "TV3 (Algerian TV channel)", "General", "Africa"),
                                 ("BTV News", None, "General", "Africa"),
                                 ("Euronews", "Euronews", "General", "Europe"),
                                 ("Bloomberg Television", "Bloomberg Television", "Business", "Americas")])
        self.assertEqual(rows[0]["languages"], ["English", "French"])
        self.assertEqual(rows[3]["owner"], "Alpac Capital")
        self.assertEqual(rows[3]["languages"], ["English"])

    def test_regions(self):
        self.assertEqual(bc.regions_for(49.0, 32.0, "Europe"), ["eeurope"])
        self.assertEqual(sorted(bc.regions_for(38.0, -97.0, "Americas")), ["namerica"])
        self.assertEqual(bc.regions_for(None, None, "Africa"), ["africa"])
        self.assertEqual(bc.regions_for(66.0, 94.0, "Europe", "Russia"), ["arctic", "eeurope"])


if __name__ == "__main__":
    unittest.main()
