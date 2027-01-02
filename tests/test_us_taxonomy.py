"""Cross-source identity, precedence and offline SEC outage regressions; no external I/O."""
import json
from copy import deepcopy
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from scripts import us_listed_equity as eq
from scripts import us_taxonomy as tax
from scripts import us_taxonomy_collect as tc

CIK, OTHER = "0000046619", "0000000009"
FIELDS = ["symbol", "name", "sector", "industry"]
DATE = "2027-01-02"
MAP = {"3724": ["Industrials", "Aerospace"], "6022": ["Finance", "Commercial Banks"]}


def proof(sic="3724", peers=("HEI",), cik=CIK):
    return {"name": "Preferred common class", "cik": cik, "checked": DATE,
            "sic": sic, "peers": list(peers)}


def stock(symbol="HEI-A", name="Preferred common class", a=None, b=None):
    return [symbol, name, a, b]


class Taxonomy(TestCase):
    def test_two_independent_sec_sources_shell_and_crosslisted_venues(self):
        entries = {"fields": ["exchange", "cik", "ticker"], "data": [
            ["NYSE", 46619, "HEI.A"], ["NYSE", 46619, "HEI"], ["NYSE", 9, "HEI-B"],
            ["TXSE", 9, "ET"], ["TXSE", 9, "ET"], ["NYSE", 9, "ABC"], ["NYSE", 10, "ABC"]]}
        directory = tax.directory_bindings(entries)
        self.assertNotIn("ABC", directory)
        sub = {"cik": 46619, "tickers": ["HEI-A", "HEI", "HEI-B"], "exchanges": ["NYSE"] * 3,
               "sic": 3724}
        got = tax.checked_receipt("HEI-A", "Preferred common class", CIK, sub, directory, DATE)
        self.assertEqual(got, proof())
        self.assertEqual(tax.checked_receipt("HEI-B", "Other", CIK, sub, directory, DATE)["reason"],
                         "listing-not-in-submissions")
        self.assertEqual(tax.checked_receipt("ET", "Energy Transfer", OTHER,
                         {"cik": 9, "sic": 4922, "tickers": ["ET"], "exchanges": ["TXSE"]},
                         directory, DATE)["sic"], "4922")
        rows = [stock(), stock("HEI", "Other class", "Trading", "Donor"), stock("HEI-B", "Unrelated", "X", "Y")]
        data = tax.apply(rows, FIELDS, {"HEI-A": got}, mapping=MAP)
        self.assertEqual(rows[0][2:], ["Trading", "Donor"])
        self.assertEqual(data["overrides"]["HEI-A"]["donors"], ["HEI"])
        for sic, reason in (("6770", "blank-check"), (None, "no-sic")):
            rows[0] = stock()
            self.assertEqual(tax.apply(rows, FIELDS, {"HEI-A": proof(sic)}, mapping=MAP)["unresolved"],
                             {"HEI-A": reason})
            self.assertEqual(rows[0][2:], [None, None])

    def test_dont_mix_conflicting_classes_or_override_nasdaq(self):
        rows = [stock(a="Finance"), stock("HEI", "Other class", "Industrials", "Aerospace")]
        self.assertEqual(tax.apply(rows, FIELDS, {"HEI-A": proof()}, mapping=MAP)["unresolved"]["HEI-A"],
                         "conflicts-with-nasdaq")
        rows[0] = stock(a="Industrials")
        self.assertEqual(tax.apply(rows, FIELDS, {"HEI-A": proof()}, mapping=MAP)["overrides"]
                         ["HEI-A"]["fields"], {"industry": "same-cik"})
        rows.extend([stock("HEI-B", "2nd class", "Finance", "Commercial Banks")])
        rows[0] = stock()
        self.assertEqual(tax.apply(rows, FIELDS, {"HEI-A": proof(peers=["HEI", "HEI-B"])},
                         mapping=MAP)["unresolved"]["HEI-A"], "conflicting-sibling-labels")
        rows[0] = stock(a="Published", b="By Nasdaq")
        before = deepcopy(rows)
        result = tax.apply(rows, FIELDS, {"HEI-A": proof()}, mapping=MAP)
        self.assertEqual((rows, result["overrides"], result["defaultSource"]), (before, {}, "nasdaq"))

    def test_sic_conflict_prior_and_reassignment(self):
        origin = stock()
        rows = [origin.copy(), stock("HEI", "Other class", "Industrials", "Donor")]
        result = tax.apply(rows, FIELDS, {"HEI-A": proof()}, mapping=MAP)
        for receipt, expected in (({}, ["Industrials", "Donor"]),
                                  ({"HEI-A": proof("6022", [])}, ["Finance", "Commercial Banks"]),
                                  ({"HEI-A": proof("9999", [], OTHER)}, [None, None]),
                                  ({"HEI-A": proof("6770", [])}, [None, None])):
            new = [origin.copy()]
            tax.apply(new, FIELDS, receipt, result, MAP)
            self.assertEqual(new[0][2:], expected)
        renamed = [stock(name="Different issuer")]
        self.assertEqual(tax.apply(renamed, FIELDS, {}, result, MAP)["unresolved"],
                         {"HEI-A": "no-verified-identity"})

    def test_current_directory_failure_keeps_proven_data_and_once_per_day(self):
        receipt = proof()
        day = "2027-02-10"
        directory = {f"AAA{n}": (str(n).zfill(10), "NYSE" if n % 2 else "NASDAQ") for n in range(5_000)}
        directory.update({"HEI-A": (CIK, "NYSE"), "HEI": (CIK, "NYSE")})
        prior = {"HEI-A": {"evidence": receipt}}
        state = {}  # private cache evicted but last published data available
        get = tc.Budget(Mock(side_effect=[b"{}", HTTPError("sec", 403, "", None, None)]))
        with patch.object(tax, "directory_bindings", return_value=directory):
            tc.refresh(state, {"HEI-A": receipt["name"]}, day, get, monotonic() + 2, prior=prior)
            self.assertEqual(state[tax.CACHE_KEY]["HEI-A"], receipt)
            self.assertTrue(get.stopped)
            tc.refresh(state, {"HEI-A": receipt["name"]}, day, get, monotonic() + 2, prior=prior)
            self.assertEqual(get.count, 2)
            directory["HEI-A"] = (OTHER, "NYSE")
            get = tc.Budget(Mock(side_effect=[b"{}", TimeoutError()]))
            tc.refresh(state, {"HEI-A": receipt["name"]}, "2027-02-11", get, monotonic() + 2, prior=prior)
            self.assertNotIn("sic", state[tax.CACHE_KEY]["HEI-A"])

    def test_request_cap_and_secure_subset(self):
        get = tc.Budget(Mock(return_value=b"{}"))
        self.assertEqual(get(eq.MAPPING, 100, 10), get(eq.MAPPING, 100, 10))
        self.assertEqual(get.count, 1)
        for _ in range(tc.LANE_REQUEST_CAP - 1):
            get("sec", 100, 10)
        with self.assertRaises(TimeoutError):
            get("sec", 100, 10)
        self.assertEqual(get.count, tc.LANE_REQUEST_CAP)

    def test_one_day_rotation_limited_and_published_targets_revisited(self):
        directory = {f"S{n}": (str(n + 1).zfill(10), "NYSE" if n % 2 else "NASDAQ") for n in range(5_010)}
        targets = {f"S{n}": f"Company {n}" for n in range(20)}
        def read(url, limit, deadline):
            if url == eq.MAPPING:
                return b"{}"
            n = int(url.split("CIK")[1].split(".")[0])
            return json.dumps({"cik": n, "tickers": [f"S{n-1}"], "exchanges": [directory[f"S{n-1}"][1]],
                               "sic": "3724"}).encode()
        get, state = tc.Budget(read), {}
        with patch.object(tax, "directory_bindings", return_value=directory):
            tc.refresh(state, targets, DATE, get, monotonic() + 2)
            self.assertEqual(get.count, tc.EXTRA_CAP)
            tc.refresh(state, targets, DATE, get, monotonic() + 2)
            self.assertEqual(get.count, tc.EXTRA_CAP)
        doc = {"fields": FIELDS, "markets": {"US": {"scope": "full", "rows": [stock(a="A", b="B"), stock("XYZ")],
               "profileTaxonomy": {"overrides": {"HEI-A": {"fields": {"sector": "same-cik"}}}}}}}
        self.assertEqual(tax.collect_input(doc), {"HEI-A": "Preferred common class", "XYZ": "Preferred common class"})
