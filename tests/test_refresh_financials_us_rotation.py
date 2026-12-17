"""Test the resumable full-market 10-Q rotation without provider calls."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_growth
import refresh_financials_us_rotation as rotation
from sec_client import SecForbidden
from test_refresh_sec_eps_gaps import CIK, END, NOW, company, history
from us_history_freshness import domestic_quarter_stale


class MarketRotationTests(unittest.TestCase):
    def setup(self, root, *, scope="full", as_of="2026-12-11"):
        report = Path(root)
        out = report / "financials"
        out.mkdir()
        names = ("DELL", "OUTSIDE", "STILL", "NOFILE", "FOREIGN")
        thesis = history()
        older = history("OUTSIDE")
        older["quarterly"]["end"] = ["2026-06-30"]
        foreign = history("FOREIGN")
        foreign["foreignReporter"] = True
        docs = [thesis, older, history("STILL"), foreign]
        for d in docs:
            (out / (d["symbol"] + ".json")).write_text(json.dumps(d))
        (out / "index.json").write_text(json.dumps({"version": 1, "items": {d["symbol"]: {"checkedAt": "2026-10-15"}
                                                                           for d in docs}}))
        (report / "universe.json").write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {
            "scope": scope, "asOf": as_of, "rows": [[name] for name in names]}}}))
        return report, out

    def test_non_core_rotation_marks_unavailable_keeps_statement_and_advances_verified_quarter(self):
        sec = Mock()
        sec.ticker_map.return_value = {"DELL": CIK, "OUTSIDE": "0000000002", "STILL": "0000000003",
                                      "FOREIGN": "0000000004"}
        sec.company_facts.side_effect = lambda cik: company() if cik == CIK else None
        with TemporaryDirectory() as tmp:
            report, out = self.setup(tmp)
            original = (out / "OUTSIDE.json").read_bytes()
            first = rotation.run(report, out, NOW, sec, max_facts=1)
            self.assertEqual(first["listed"], 5)
            self.assertEqual(first["requested"], 1)
            self.assertEqual(first["updated"], 0)  # oldest stale company gets the bounded first slot
            sec.company_facts.assert_called_once_with("0000000002")
            self.assertEqual((out / "OUTSIDE.json").read_bytes(), original)
            second = rotation.run(report, out, NOW, sec, max_facts=1)
            self.assertEqual(second["updated"], 1)
            self.assertEqual(sec.company_facts.call_args.args, (CIK,))
            newer = json.loads((out / "DELL.json").read_text())
            self.assertEqual(newer["quarterly"]["end"][-1], END)
            self.assertEqual(newer["quarterly"]["end"][:-1], history()["quarterly"]["end"])
            self.assertEqual(newer["annual"], history()["annual"])
            self.assertEqual(newer["q4EpsSources"], history()["q4EpsSources"])
            index = json.loads((out / "index.json").read_text())
            self.assertEqual(index["items"]["OUTSIDE"][rotation.STATUS], "stale")
            self.assertEqual(index["items"]["DELL"]["checkedAt"], "2026-10-15")
            self.assertEqual(index["items"]["FOREIGN"][rotation.STATUS], "independent-basis")
            self.assertFalse((out / "NOFILE.json").exists())

    def test_held_index_and_stale_inventory_do_not_fetch_or_rewrite_prior_facts(self):
        sec = Mock()
        with TemporaryDirectory() as tmp:
            report, out = self.setup(tmp, scope="partial")
            old = (out / "DELL.json").read_bytes()
            self.assertEqual(rotation.run(report, out, NOW, sec)["listed"], 0)
            sec.ticker_map.assert_not_called()
            universe = report / "universe.json"
            universe.write_text(universe.read_text().replace("partial", "full"))
            sec.ticker_map.side_effect = SecForbidden("https://www.sec.gov/files/company_tickers.json")
            self.assertEqual(rotation.run(report, out, NOW, sec)["status"], "source-hold")
            self.assertEqual((out / "DELL.json").read_bytes(), old)
            sec.company_facts.assert_not_called()

    def test_verified_fresher_frames_can_compete_but_stale_quarter_cannot(self):
        doc = deepcopy(history())
        doc["quarterly"]["end"] = ["2026-06-30"]
        self.assertTrue(domestic_quarter_stale(doc, NOW.date()))
        annual_grace = deepcopy(doc)
        annual_grace["quarterly"]["fq"] = [3]
        self.assertFalse(domestic_quarter_stale(annual_grace, NOW.date()))
        self.assertFalse(domestic_quarter_stale(doc, date(2026, 11, 28)))
        stale = {"end": "2026-06-30", "eps": [20.0], "rev": [12.0], "mask": 0, "src": "frames"}
        fresh = {**stale, "end": "2026-09-30"}
        dropped = build_growth.build_document([("DELL", doc)], NOW, {"DELL": [(None, stale, None)]})
        self.assertNotIn("2026-06-30", json.dumps(dropped["rows"]))
        kept = build_growth.build_document([("DELL", doc)], NOW, {"DELL": [(None, fresh, None)]})
        self.assertEqual(kept["rows"][0][kept["fields"].index("qEnd")], "2026-09-30")
