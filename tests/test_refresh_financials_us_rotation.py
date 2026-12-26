"""Test the resumable full-market 10-Q rotation without provider calls."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import build_growth
import refresh_financials_us_rotation as rotation
from sec_client import FetchError, SecForbidden
from sec_merge import update_index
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

    def test_two_real_index_rebuilds_leave_next_rotation_on_the_next_batch(self):
        fin = rotation.fin
        names = ["BRK-B", *(f"CASE{i:02d}" for i in range(69))]
        ciks = {name: f"{i:010d}" for i, name in enumerate(names, 1)}
        sec = Mock()
        sec.ticker_map.return_value = ciks
        sec.company_facts.return_value = None
        old_checks = {"secCheckedAt": "2026-03-20", "secGapCheckedAt": "2026-09-13",
                      "secFillCheckedAt": "2026-11-03"}
        with TemporaryDirectory() as root:
            report = Path(root)
            out = report / "financials"
            out.mkdir()
            for key in [*names, "BRK.B"]:
                (out / f"{key}.json").write_text(json.dumps(history(key)))
            index_path = out / "index.json"
            index_path.write_text(json.dumps({"version": 1, "items": {
                "BRK-B": old_checks,
                "BRK.B": {rotation.ATTEMPT: NOW.date().isoformat(),
                          rotation.OUTCOME: "advanced", rotation.STATUS: "unavailable"},
            }}))
            # Both class spellings are in this real roster; only the canonical
            # BRK-B row can carry the checkpoint and consume a CompanyFacts slot.
            universe_rows = [["BRK.B"], ["BRK-B"], *[[key] for key in names[1:]]]
            (report / "universe.json").write_text(json.dumps({
                "fields": ["symbol"], "markets": {"US": {
                    "scope": "full", "asOf": "2026-12-11", "rows": universe_rows}},
            }))

            first = rotation.run(report, out, NOW, sec, max_facts=32)
            self.assertEqual(first["listed"], 70)
            self.assertEqual(first["requested"], 32)
            first_calls = [entry.args[0] for entry in sec.company_facts.call_args_list]
            self.assertEqual(first_calls, [ciks[key] for key in names[:32]])
            saved = json.loads(index_path.read_text())

            def unexpected(*_):
                self.fail("Missing/dormant Yahoo core must not contact a provider in this replay")

            def rebuild(stamp):
                # The same writer used by Financial Statement History. It
                # rebuilds full-market index entries even when no core is due.
                fin.run_refresh([], str(out), unexpected, stamp, budget_seconds=120,
                                universe=names, sleep=lambda _: None)
                return json.loads(index_path.read_text())

            rebuilt = rebuild(NOW + timedelta(hours=2))
            self.assertEqual(rebuilt[fin.SEC_MARKET_ROTATION_KEY], saved[fin.SEC_MARKET_ROTATION_KEY])
            for key in names[:32]:
                for field in (rotation.ATTEMPT, rotation.OUTCOME, rotation.HELD, rotation.STATUS):
                    self.assertEqual(rebuilt["items"][key][field], saved["items"][key][field], (key, field))
            self.assertTrue(all(rebuilt["items"]["BRK-B"][key] == value for key, value in old_checks.items()))
            self.assertTrue(all(field not in rebuilt["items"]["BRK.B"] for field in (
                rotation.ATTEMPT, rotation.OUTCOME, rotation.STATUS)))

            # The separate SEC seeder also replaces its touched index item:
            # it may not erase a valid in-progress full-market cursor.
            state, _, _ = update_index(out, {"BRK-B": history("BRK-B")}, NOW.date().isoformat())
            self.assertEqual(state, "updated")
            post_seed = json.loads(index_path.read_text())["items"]["BRK-B"]
            for field in (*old_checks, rotation.ATTEMPT, rotation.OUTCOME, rotation.STATUS):
                self.assertEqual(post_seed[field], rebuilt["items"]["BRK-B"][field])

            sec.company_facts.reset_mock()
            second = rotation.run(report, out, NOW + timedelta(hours=3), sec, max_facts=32)
            self.assertEqual(second["requested"], 32)
            second_calls = [entry.args[0] for entry in sec.company_facts.call_args_list]
            self.assertEqual(second_calls, [ciks[key] for key in names[32:64]])
            self.assertTrue(set(first_calls).isdisjoint(second_calls))

            rebuild(NOW + timedelta(days=1))
            sec.company_facts.reset_mock()
            third = rotation.run(report, out, NOW + timedelta(days=1, hours=1), sec, max_facts=32)
            self.assertEqual(third["requested"], 6)
            self.assertEqual([entry.args[0] for entry in sec.company_facts.call_args_list],
                             [ciks[key] for key in names[64:]])
            completed = json.loads(index_path.read_text())["items"]["BRK-B"]
            self.assertEqual(completed[rotation.ATTEMPT], NOW.date().isoformat())
            self.assertTrue(all(completed[key] == value for key, value in old_checks.items()))
            # At days 6/7 supply a fresh universe again: the roster gate
            # must not mask the precise per-issuer cooldown boundary.
            universe = report / "universe.json"
            universe.write_text(universe.read_text().replace("2026-12-11", "2026-12-18"))
            sec.company_facts.reset_mock()
            sixth = rotation.run(report, out, NOW + timedelta(days=6), sec, max_facts=32)
            self.assertEqual(sixth["requested"], 0)
            sec.company_facts.assert_not_called()
            seventh = rotation.run(report, out, NOW + timedelta(days=7), sec, max_facts=32)
            self.assertEqual(seventh["requested"], 32)
            self.assertEqual([entry.args[0] for entry in sec.company_facts.call_args_list], first_calls)

    def test_bad_checkpoint_cannot_suppress_a_due_canonical_us_issuer(self):
        fin = rotation.fin
        bogus = {rotation.ATTEMPT: "2099-01-01", rotation.OUTCOME: "advanced",
                 rotation.HELD: "share-basis", rotation.STATUS: "unknown"}
        for key, doc in (("MISSING", history("OTHER")), ("BRK.B", history("BRK.B")),
                         ("2330.TW", history("2330.TW")), ("BRK-B", history("BRK-B"))):
            with self.subTest(key=key):
                row = {}
                fin.carry_sec_market_checkpoint(row, bogus, key, doc, NOW.date())
                self.assertEqual(row, {})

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

    def market(self, root, companies, *, as_of="2026-12-11"):
        """companies: {key: (cik, market cap, SEC frames quarter end or None)}, each stored through 2026-07-31."""
        report = Path(root)
        out = report / "financials"
        (report / "fundamentals").mkdir(parents=True)
        out.mkdir()
        for key in companies:
            (out / f"{key}.json").write_text(json.dumps(history(key)))
        (out / "index.json").write_text(json.dumps({"version": 1, "items": {}}))
        (report / "universe.json").write_text(json.dumps({"fields": ["symbol", "marketCap"], "markets": {"US": {
            "scope": "full", "asOf": "2026-12-11", "rows": [[key, row[1]] for key, row in companies.items()]}}}))
        (report / "fundamentals/us-sec.json").write_text(json.dumps({
            "version": 1, "asOf": as_of, "fields": ["symbol", "cik", "qEnd"],
            "rows": [[key, int(row[0]), row[2]] for key, row in companies.items()]}))
        sec = Mock()
        sec.ticker_map.return_value = {key: row[0] for key, row in companies.items()}

        def facts(cik):
            return {**company(), "cik": int(cik)}
        sec.company_facts.side_effect = facts
        return report, out, sec

    @staticmethod
    def calls(sec):
        return [int(entry.args[0]) for entry in sec.company_facts.call_args_list]

    def test_companies_with_a_newer_sec_quarter_come_first_large_ones_without_starving_small(self):
        companies = {f"BIG{i}": (f"{i + 10:010d}", 1000 - i, END) for i in range(6)}
        companies |= {"AWAIT": ("0000000001", 1, END), "SAME": ("0000000002", 5000, "2026-07-31"),
                      "NOROW": ("0000000003", 5000, None)}
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, companies)
            first = rotation.run(report, out, NOW, sec, max_facts=4)
            self.assertEqual(self.calls(sec), [10, 11, 12, 1])
            self.assertEqual((first["behind"], first["due"], first["updated"]), (7, 9, 4))
            sec.company_facts.reset_mock()
            second = rotation.run(report, out, NOW + timedelta(days=1), sec)
            # Without evidence of a newer quarter a file waits for the rest; one SEC shows as current waits longest.
            self.assertEqual(self.calls(sec), [13, 14, 15, 3, 2])
            self.assertEqual(second["heldReasons"], {})
            sec.company_facts.reset_mock()
            self.assertEqual(rotation.run(report, out, NOW + timedelta(days=2), sec)["requested"], 0)

    def test_a_stock_with_a_conservative_scenario_comes_before_larger_companies(self):
        companies = {f"BIG{i}": (f"{i + 10:010d}", 1000 - i, END) for i in range(3)}
        companies |= {"REPORT": ("0000000001", 2, END), "STRESS": ("0000000002", 3, END), "RISING": ("0000000003", 1, END)}
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, companies)
            (report / "conservative-pe").mkdir()
            (report / "conservative-pe/REPORT.json").write_text("{}")
            (report / "conservative-pe-stress.json").write_text(json.dumps({"rows": {"STRESS": []}}))
            # Its scenario is already withdrawn; five rising years make it a candidate again.
            rising = history("RISING")
            ends = [f"{year}-01-31" for year in range(2022, 2027)]
            rising["annual"] = {"end": ends, "fy": list(range(2022, 2027)), "src": ["sec"] * 5,
                                "values": {"epsDiluted": [1.0, 1.1, 1.2, 1.3, 1.4]}}
            (out / "RISING.json").write_text(json.dumps(rising))
            stats = rotation.run(report, out, NOW, sec, max_facts=4)
            self.assertEqual(self.calls(sec), [2, 1, 3, 10])
            self.assertEqual(stats["requested"], 4)

    def test_stored_revenue_in_the_wrong_scale_is_corrected_without_a_request(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"PLXS": ("0000000001", 1, "2026-07-31")})
            document = history("PLXS")
            document["quarterly"]["values"].update(revenue=[1_304_778], costOfRevenue=[1_173_399_000], grossProfit=[131_379_000])
            (out / "PLXS.json").write_text(json.dumps(document))
            stats = rotation.run(report, out, NOW, sec, max_facts=0)
            stored = json.loads((out / "PLXS.json").read_text())
            self.assertEqual(stored["quarterly"]["values"]["revenue"], [1_304_778_000])
            self.assertEqual(stored["quality"]["revisions"][-1]["old"], 1_304_778)
            self.assertEqual(stats["revenueCorrected"], 1)
            sec.company_facts.assert_not_called()
            self.assertNotIn("revenueCorrected", rotation.run(report, out, NOW, sec, max_facts=0))

    def test_a_stored_loss_without_its_minus_sign_is_corrected_without_a_request(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"TMC": ("0000000001", 1, "2026-07-31")})
            document = history("TMC")
            document["quarterly"]["values"].update(epsDiluted=[0.14], netIncome=[-60_123_000], dilutedShares=[433_243_064])
            # The natural archive pass already verified this observation; a new upstream
            # download restored the unsigned tag. Reapplying its immutable receipt costs no request.
            end = document["quarterly"]["end"][0]
            document["quality"]["revisions"] = [{"kind":"filed-loss-sign","period":"quarterly","end":end,
                "field":"epsDiluted","old":.14,"new":-.14,"evidence":{"secEnd":end,"storedNetIncome":-60123000,
                "symbol":"TMC","cik":"0000000001","accession":"0000000001-26-000001",
                "start":"2026-05-01","filed":"2026-08-15","url":"https://www.sec.gov/Archives/edgar/data/1/000000000126000001/",
                "numerator":-60123000,"shares":433243064,"eps":.14,"splitFactor":1}}]
            (out / "TMC.json").write_text(json.dumps(document))
            stats = rotation.run(report, out, NOW, sec, max_facts=0)
            stored = json.loads((out / "TMC.json").read_text())
            self.assertEqual(stored["quarterly"]["values"]["epsDiluted"], [-0.14])
            self.assertEqual(stats["lossSignCorrected"], 1)
            sec.company_facts.assert_not_called()
            self.assertNotIn("lossSignCorrected", rotation.run(report, out, NOW, sec, max_facts=0))

    def test_fallback_is_capped_only_while_sec_frames_can_tell(self):
        companies = {f"CASE{i}": (f"{i + 1:010d}", 1, "2026-07-31") for i in range(5)}
        for as_of, requested in (("2026-12-11", 2), ("2026-11-01", 5)):
            with self.subTest(as_of=as_of), TemporaryDirectory() as tmp, \
                    patch.object(rotation, "FALLBACK_FACTS", 2), patch.object(rotation.history, "due", return_value=False):
                report, out, sec = self.market(tmp, companies, as_of=as_of)
                self.assertEqual(rotation.run(report, out, NOW, sec)["requested"], requested)

    def test_the_nightly_archive_lifts_the_company_limits(self):
        companies = {f"CASE{i}": (f"{i + 1:010d}", 1, "2026-07-31") for i in range(5)}
        for archive, requested in ((None, 2), (Mock(spec=rotation.FactsArchive, names=set()), 5)):
            with self.subTest(archive=archive), TemporaryDirectory() as tmp, patch.object(rotation, "MAX_FACTS", 2):
                report, out, sec = self.market(tmp, companies)
                sec.archive = archive
                self.assertEqual(rotation.run(report, out, NOW, sec)["requested"], requested)

    def test_a_company_behind_is_read_again_every_night_from_the_archive(self):
        for archive, requested in ((None, 0), (Mock(spec=rotation.FactsArchive, names=set()), 1)):
            with self.subTest(archive=archive), TemporaryDirectory() as tmp:
                report, out, sec = self.market(tmp, {"LATE": ("0000000001", 1, "2026-04-30")})
                late = json.loads((out / "LATE.json").read_text())
                late["quarterly"]["end"] = ["2026-04-30"]
                (out / "LATE.json").write_text(json.dumps(late))
                sec.archive, sec.company_facts.side_effect = archive, None
                sec.company_facts.return_value = None
                self.assertEqual(rotation.run(report, out, NOW, sec)["requested"], 1)
                self.assertEqual(rotation.run(report, out, NOW + timedelta(days=1), sec)["requested"], requested)

    def test_a_new_correction_rule_looks_at_every_file_once(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"DONE": ("0000000001", 1, "2026-04-30")})
            sec.archive, sec.company_facts.side_effect = Mock(spec=rotation.FactsArchive, names=set()), None
            sec.company_facts.return_value = None
            asked = []
            for rules in (1, 1, 2, 2):
                index = json.loads((out / "index.json").read_text())
                index["items"].setdefault("DONE", {})[rotation.ATTEMPT] = NOW.date().isoformat()
                (out / "index.json").write_text(json.dumps(index))
                with patch.object(rotation, "CORRECTION_RULES", rules), patch.object(rotation.history, "due", return_value=False):
                    asked.append(rotation.run(report, out, NOW, sec)["requested"])
            self.assertEqual(asked, [1, 0, 1, 0])

    def test_share_classes_of_one_issuer_use_one_request(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"HEI": ("0000000005", 9, END), "OTHER": ("0000000006", 8, END),
                                                 "HEI-A": ("0000000005", 1, END)})
            stats = rotation.run(report, out, NOW, sec)
            self.assertEqual((self.calls(sec), stats["requested"], stats["updated"]), ([5, 6], 2, 3))
            for key in ("HEI", "HEI-A"):
                self.assertEqual(json.loads((out / f"{key}.json").read_text())["quarterly"]["end"][-1], END)

    def test_held_file_records_its_reason_and_retries_behind_new_work(self):
        companies = {"STUCK": ("0000000001", 900, END), "NEXT": ("0000000002", 5, END),
                     "LAST": ("0000000003", 4, END), "NOCIK": ("0000000004", 3, END)}
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, companies)
            stuck = history("STUCK")
            stuck["split"] = {"events": [["2026-09-30", 2]]}
            values = stuck["quarterly"]["values"]       # neither the filed basis nor the one after the split
            values["dilutedShares"] = [count * 3 for count in values["dilutedShares"]]
            (out / "STUCK.json").write_text(json.dumps(stuck))
            sec.ticker_map.return_value.pop("NOCIK")
            stats = rotation.run(report, out, NOW, sec, max_facts=1)
            self.assertEqual(self.calls(sec), [1])
            self.assertEqual(json.loads((out / "STUCK.json").read_text()), stuck)
            self.assertEqual(stats["heldReasons"], {"no-sec-ticker": 1, "share-basis": 1})
            index = json.loads((out / "index.json").read_text())
            self.assertEqual(index["items"]["STUCK"][rotation.HELD], "share-basis")
            self.assertEqual(index["items"]["STUCK"][rotation.OUTCOME], "no-verified-new-quarter")
            self.assertEqual(index[rotation.fin.SEC_MARKET_ROTATION_KEY]["heldReasons"],
                             {"no-sec-ticker": 1, "share-basis": 1})
            sec.company_facts.reset_mock()
            later = NOW + timedelta(days=7)
            for name in ("universe.json", "fundamentals/us-sec.json"):
                path = report / name
                path.write_text(path.read_text().replace("2026-12-11", "2026-12-18"))
            stats = rotation.run(report, out, later, sec)
            self.assertEqual(self.calls(sec), [2, 3, 1])
            self.assertEqual(stats["heldReasons"], {"no-sec-ticker": 1, "share-basis": 1})
            # Once another writer brought the file up to date its old reason goes.
            (out / "STUCK.json").write_text((out / "NEXT.json").read_text().replace("NEXT", "STUCK"))
            self.assertEqual(rotation.run(report, out, later, sec)["heldReasons"], {"no-sec-ticker": 1})

    def test_gaps_use_what_the_newest_quarters_leave_and_their_verdict_survives_index_rebuilds(self):
        fin = rotation.fin
        companies = {"BEHIND": ("0000000001", 1, END), "HOLE": ("0000000002", 9, "2026-07-31"),
                     "NOCIK": ("0000000003", 8, "2026-07-31"), "SMALL": ("0000000004", 2, "2026-07-31")}
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, companies)
            sec.ticker_map.return_value.pop("NOCIK")
            recent = {"items": {key: {rotation.ATTEMPT: (NOW - timedelta(days=1)).date().isoformat(),
                                      rotation.OUTCOME: "advanced"} for key in ("HOLE", "NOCIK", "SMALL")}}
            (out / "index.json").write_text(json.dumps({"version": 1, **recent}))
            doc = history("HOLE")
            doc["annual"]["values"]["epsBasic"][1] = doc["annual"]["values"]["epsDiluted"][1] = None
            (out / "HOLE.json").write_text(json.dumps(doc))
            first = rotation.run(report, out, NOW, sec, max_facts=1)
            self.assertEqual((self.calls(sec), first["gapsDue"]), ([1], 4))
            self.assertGreater(first["gaps"]["unchecked"], 0)
            sec.company_facts.reset_mock()
            second = rotation.run(report, out, NOW, sec)
            self.assertEqual(self.calls(sec), [2, 4])           # BEHIND was healed with its newest quarter
            self.assertEqual((second["healed"], second["updated"], second["gaps"]["unchecked"]), (1, 2, 0))
            self.assertEqual(json.loads((out / "HOLE.json").read_text())["annual"]["values"]["epsDiluted"], [1, 1])
            saved = json.loads((out / "index.json").read_text())[fin.SEC_GAPS_KEY]
            self.assertEqual(saved["items"]["HOLE"], {"on": NOW.date().isoformat(), "lineRules": rotation.history.RULES["lineRules"][0], "gaps": {
                "no-concept": [f"{kind}:*:totalAssets,equity,operatingCashFlow" for kind in "aq"]}})
            self.assertEqual(list(saved["items"]["NOCIK"]["gaps"]), ["no-sec-ticker"])
            self.assertGreater(second["gaps"]["needsPerson"], 0)

            fin.run_refresh([], str(out), self.fail, NOW + timedelta(hours=2), budget_seconds=120,
                            universe=list(companies), sleep=lambda _: None)
            update_index(str(out), {"HOLE": json.loads((out / "HOLE.json").read_text())}, NOW.date().isoformat())
            self.assertEqual(json.loads((out / "index.json").read_text())[fin.SEC_GAPS_KEY], saved)
            sec.company_facts.reset_mock()
            self.assertEqual(rotation.run(report, out, NOW + timedelta(days=1), sec)["requested"], 0)
            # Another writer closed the gaps: the verdict goes with them.
            with patch.object(rotation.history, "gaps", return_value=[]):
                rotation.run(report, out, NOW + timedelta(days=1), sec)
            self.assertEqual(json.loads((out / "index.json").read_text())[fin.SEC_GAPS_KEY]["items"], {})

    def test_a_history_that_cannot_be_repaired_does_not_cost_the_newest_quarter(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"CASE": ("0000000001", 1, END)})
            with patch.object(rotation.history, "heal", side_effect=ValueError("conflict")):
                self.assertEqual(rotation.run(report, out, NOW, sec)["updated"], 1)
            self.assertEqual(json.loads((out / "CASE.json").read_text())["quarterly"]["end"][-1], END)
            index = json.loads((out / "index.json").read_text())
            self.assertEqual(list(index[rotation.GAPS]["items"]["CASE"]["gaps"]), ["invalid-facts"])

    def test_refusal_stops_at_once_and_a_single_lost_answer_does_not(self):
        companies = {f"CASE{i}": (f"{i + 1:010d}", 9 - i, END) for i in range(7)}
        timeout = FetchError("TimeoutError", None)
        for failures, requested, status in (({2: SecForbidden("url")}, 1, "source-hold"),
                                            ({2: FetchError("HTTP 429", 429)}, 1, "source-hold"),
                                            ({2: timeout}, 6, "checked"),
                                            ({2: timeout, 3: timeout, 4: timeout, 5: timeout}, 1, "source-hold")):
            with self.subTest(failures=failures), TemporaryDirectory() as tmp, \
                    patch.object(rotation, "SMALL_SHARE", 0):
                report, out, sec = self.market(tmp, companies)

                def facts(cik, failures=failures):
                    if int(cik) in failures:
                        raise failures[int(cik)]
                    return {**company(), "cik": int(cik)}
                sec.company_facts.side_effect = facts
                stats = rotation.run(report, out, NOW, sec)
                self.assertEqual((stats["requested"], stats["updated"], stats["status"]),
                                 (requested, requested, status))
                items = json.loads((out / "index.json").read_text())["items"]
                self.assertEqual(items["CASE0"][rotation.OUTCOME], "advanced")
                self.assertNotIn(rotation.ATTEMPT, items["CASE1"])      # still due next time

    def test_a_file_that_gained_figures_is_asked_again_until_nothing_is_added(self):
        with TemporaryDirectory() as tmp:
            report, out, sec = self.market(tmp, {"CASE0": ("0000000001", 9, END)})
            sec.archive = Mock(spec=rotation.FactsArchive, names=set())
            asked = []
            for _ in range(3):
                rotation.run(report, out, NOW, sec)
                asked.append((sec.company_facts.call_count, json.loads(
                    (out / "index.json").read_text())[rotation.fin.OLDER_PERIODS_KEY]["asked"]))
            self.assertEqual(asked, [(1, []), (2, ["CASE0"]), (2, ["CASE0"])])

    def test_a_run_killed_midway_keeps_finished_files_and_checkpoints(self):
        companies = {f"CASE{i}": (f"{i + 1:010d}", 9 - i, END) for i in range(5)}
        with TemporaryDirectory() as tmp, patch.object(rotation, "SAVE_EVERY", 2):
            report, out, sec = self.market(tmp, companies)
            answers = iter([company()] * 3)
            sec.company_facts.side_effect = lambda cik: {**next(answers), "cik": int(cik)}
            with self.assertRaises(StopIteration):          # anything that ends the process, e.g. the job timeout
                rotation.run(report, out, NOW, sec)
            index = json.loads((out / "index.json").read_text())
            done = [key for key, item in index["items"].items() if item.get(rotation.OUTCOME) == "advanced"]
            self.assertEqual(len(done), 2)
            self.assertEqual(index[rotation.fin.SEC_MARKET_ROTATION_KEY]["requested"], 2)
            sec.company_facts.side_effect = lambda cik: {**company(), "cik": int(cik)}
            resumed = rotation.run(report, out, NOW, sec)
            # The third file was written but not indexed: its open gaps are unchecked, so it is asked once more
            self.assertEqual((resumed["requested"], resumed["updated"]), (3, 2))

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
