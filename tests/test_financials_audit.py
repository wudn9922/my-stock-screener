"""Daily completeness check of the stored statements (scripts/financials_audit.py)."""
import ast
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import _test_paths  # noqa: F401
import build_data_status
import build_financials as fin
import financials_audit as audit
import foreign_statements as foreign
import sec_ifrs
import tw_statement_gaps as tw_gaps

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 22, 0, 35, tzinfo=timezone.utc)
TODAY = NOW.date()
CODE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+")
QUARTERS = [f"{year}-{end}" for year in range(2023, 2027) for end in ("03-31", "06-30", "09-30", "12-31")][:15]
YEARS = ["2023-12-31", "2024-12-31", "2025-12-31"]
FIELDS = tuple(dict.fromkeys((*tw_gaps.FIELDS, *foreign.CORE_FIELDS)))


def document(key, quarters=QUARTERS, years=YEARS, src="sec", **extra):
    def section(ends):
        return {"end": list(ends), "src": [src] * len(ends), "fq": [int(end[5:7]) // 3 for end in ends],
                "values": {name: [1000.0] * len(ends) for name in FIELDS}}
    taiwan = key.endswith((".TW", ".TWO"))
    return {"version": 1, "symbol": key, "market": "TW" if taiwan else "US", "currency": "TWD" if taiwan else "USD",
            "annual": section(years), "quarterly": section(quarters), "quality": {"level": "good", "issues": []}, **extra}


def abroad(key, **extra):
    return {**document(key, **extra), "foreignReporter": True}


def without(doc, kind, end, name):
    doc[kind]["values"][name][doc[kind]["end"].index(end)] = None
    return doc


def codes_in(path, functions=None):
    """Codes a producer can return or record: the literals of its return statements, skips, outcomes and Held()."""
    tree = ast.parse((ROOT / "atlas/scripts" / path).read_text())
    found = set()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef) or functions and function.name not in functions:
            continue
        for node in ast.walk(function):
            targets = node.targets if isinstance(node, ast.Assign) else ()
            named = {getattr(target, "id", getattr(target, "attr", "")) for target in targets} | {
                item.id for target in targets if isinstance(target, ast.Tuple) for item in target.elts
                if isinstance(item, ast.Name)}
            if isinstance(node, ast.Return) or named & {"reason", "outcome", "skip"}:
                literals = ast.walk(node)
                compared = {id(leaf) for part in ast.walk(node) if isinstance(part, ast.Compare) for leaf in ast.walk(part)}
                found |= {leaf.value for leaf in literals if isinstance(leaf, ast.Constant) and id(leaf) not in compared
                          and isinstance(leaf.value, str) and CODE.fullmatch(leaf.value)}
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Held":
                found |= {leaf.value for leaf in node.args if isinstance(leaf, ast.Constant)}
    return found


class PhraseTests(unittest.TestCase):
    def test_every_ledger_code_has_a_phrase(self):
        cases = {
            "US gaps": ({*fin.SEC_GAPS_NONE, *fin.SEC_GAPS_PENDING, *fin.SEC_GAPS_HELD}, audit.US_GAPS),
            "US quarters": ({*fin.SEC_MARKET_HELD_REASONS, *codes_in("sec_quarter_append.py")}, audit.US_QUARTERS),
            "US files": (codes_in("fill_us_sec_coverage.py", {"screen", "seed", "check_listing", "run_files"})
                         | codes_in("sec_parse.py", {"_extract_periods"}) | codes_in("sec_ifrs.py", {"_extract", "_build"})
                         | {getattr(basis, name) for basis in (sec_ifrs.IFRS_BASIS, sec_ifrs.US_GAAP_FOREIGN_BASIS)
                            for name in ("no_facts", "unusable")} | {"fetch-error"}, audit.US_FILES),
            "foreign": (codes_in("foreign_statements.py", {"refresh", "rebuild_currency", "data_conflict"})
                        | codes_in("refresh_financials_foreign.py", {"check", "run"}) - {"no-index", "no-list"}, audit.FOREIGN),
            "Taiwan": (set(tw_gaps.REASONS) | set(tw_gaps.HELD.values()), audit.TW),
        }
        for name, (codes, phrases) in cases.items():
            with self.subTest(name):
                self.assertGreater(len(codes), 10)
                self.assertEqual(codes - set(phrases), set())
        self.assertEqual(set(audit.US_GAP_GROUPS), set(audit.US_GAPS))
        self.assertEqual({tw_gaps.NONE, tw_gaps.PENDING, tw_gaps.PERSON}, set(audit.TW_GROUPS))

    def test_no_company_statement_types_are_distinct_from_conflicting_filed_history(self):
        for code in ("registered-closed-end", "royalty-trust", "bank-reports", "bank-occ-reports"):
            self.assertEqual(audit.US_FILES[code][0], audit.NONE)
        self.assertEqual(audit.US_FILES["filed-history-preserved"][0], audit.STUCK)

    def test_no_internal_code_reaches_the_screen(self):
        texts = [*audit.US_GAPS.values(), *audit.US_QUARTERS.values(), *(text for _, text in audit.US_FILES.values()),
                 *audit.FOREIGN.values(), *audit.TW.values()]
        for text in texts:
            self.assertRegex(text, r"[\u4e00-\u9fff]{3}")
            self.assertNotRegex(text, r"[a-z_]{2,}|-")
            self.assertLessEqual(len(text), 30)


class AuditTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.report = Path(folder.name) / "docs/report"
        (self.report / "financials").mkdir(parents=True)
        (self.report / "fundamentals").mkdir()

    def write(self, name, value):
        (self.report / name).write_text(json.dumps(value))

    def universe(self, us=(), tw=(), us_outside=0, scope="full"):
        """us / tw: symbols, largest market cap first."""
        def market(keys, outside=0):
            return {"scope": scope, "asOf": "2026-12-21", "counts": {"listed": len(keys) + outside, "rows": len(keys)},
                    "rows": [[key, 1000 - at] for at, key in enumerate(keys)]}
        self.write("universe.json", {"fields": ["symbol", "marketCap"], "markets": {
            "US": market(us, us_outside), "TW": market(tw)}})

    def files(self, *documents):
        for doc in documents:
            self.write(f"financials/{doc['symbol']}.json", doc)

    def index(self, items=None, gaps=None, foreign_files=None, files=None, day="2026-12-21", status="checked", **extra):
        self.write("financials/index.json", {
            "version": 1, "items": items or {},
            "usSecMarketRotation": {"checkedOn": day, "status": status},
            "usSecGaps": {"version": 1, "items": {key: {"on": day, "gaps": found} for key, found in (gaps or {}).items()}},
            "foreignCoverage": {"version": 1, "checkedOn": day, "status": "checked", "files": foreign_files or {}},
            "usSecCoverage": {"files": files or {}}, **extra})

    def taiwan(self, gaps=None, fetch=None, pages=None, day="2026-12-21"):
        self.write("fundamentals/tw-financials-finmind.json", {
            "version": 1, "generatedAt": f"{day}T20:00:00Z", "fetch": fetch or {}, "gaps": gaps or {},
            "gapsSince": "2026-12-01", "gapsCheckedOn": day, "mopsPages": pages or {}})

    def run_audit(self, now=NOW, previous=None, behind=0):
        with mock.patch("builtins.print"):
            result = audit.audit(self.report, now, lambda lane, day: behind, previous)
        for lane in result["lanes"]:
            if lane["groups"]:
                self.assertEqual(sum(lane["groups"].values()), lane["total"])
                for group, reasons in lane["reasons"].items():
                    self.assertEqual(sum(count for _, count in reasons), lane["groups"][group])
        return result, {lane["id"]: lane for lane in result["lanes"]}

    def test_every_listed_us_stock_is_in_one_group(self):
        self.files(document("GOOD"), without(document("NONE"), "quarterly", "2026-06-30", "revenue"),
                   without(document("OPEN"), "quarterly", "2026-06-30", "revenue"),
                   without(without(document("BOTH"), "quarterly", "2026-06-30", "revenue"), "annual", "2025-12-31", "equity"),
                   document("OLD", QUARTERS[:-3]), document("HELD", QUARTERS[:-3]),
                   abroad("ADR"), without(abroad("NEW"), "annual", "2025-12-31", "equity"))
        self.write("financials/BAD.json", {"version": 7})
        self.universe(["GOOD", "NONE", "OPEN", "BOTH", "OLD", "HELD", "ADR", "NEW", "BAD", "LOST", "FUND", "TSM"], us_outside=4)
        self.index(items={"HELD": {fin.SEC_MARKET_HELD_KEY: "anchor-conflict"}},
                   gaps={"NONE": {"no-concept": ["q:2026-06-30:revenue"]},
                         "BOTH": {"no-concept": ["q:2026-06-30:revenue"], "conflict": ["a:2025-12-31:equity"]}},
                   foreign_files={"ADR": {"freq": "quarterly", "state": "ok"}},
                   files={"FUND": {"checkedOn": "2026-12-20", "outcome": "investment-company"}})
        result, lanes = self.run_audit()
        self.assertEqual(lanes["us"]["groups"], {"stuck": 3, "queued": 3, "none": 2, "complete": 1})
        self.assertEqual(lanes["us"]["stuck"], [["BOTH", audit.US_GAPS["conflict"] + " · 差 2025-12-31 全年股東權益"], [
            "HELD", audit.US_QUARTERS["anchor-conflict"]], ["BAD", audit.UNREADABLE]])      # by market cap
        self.assertEqual(dict(lanes["us"]["reasons"]["queued"]),
                         {audit.NOT_CHECKED: 1, "季報過期，等系統補": 1, "還沒有檔案，等系統查 SEC": 1})
        # A foreign file the ledger does not know, and a known issuer without a file
        self.assertEqual(lanes["foreign"]["groups"], {"stuck": 0, "queued": 2, "none": 0, "complete": 1})
        self.assertEqual(lanes["us"]["total"] + lanes["foreign"]["total"] + result["unquoted"]["US"], 16)
        self.assertEqual({lane["status"] for lane in (lanes["us"], lanes["foreign"])}, {"ok"})

    def test_confirmed_aapl_gap_shows_only_an_exact_still_blank_cell(self):
        self.files(without(document("AAPL"), "quarterly", "2026-09-30", "epsBasic"))
        self.universe(["AAPL"])
        self.index(gaps={"AAPL": {"unproven": ["q:2026-09-30:epsBasic", "a:2025-12-31:epsDiluted"]}})
        _, lanes = self.run_audit()
        why = audit.US_GAPS["unproven"]
        self.assertEqual(lanes["us"]["stuck"], [["AAPL", why + " · 差 2026-09-30 單季基本每股盈餘"]])
        self.assertEqual(lanes["us"]["reasons"]["stuck"], [[why, 1]])
        self.files(document("AAPL"))
        _, lanes = self.run_audit()
        self.assertEqual(lanes["us"]["stuck"], [])

    def test_whole_missing_column_does_not_invent_an_exact_period(self):
        doc = document("AAPL")
        doc["quarterly"]["values"]["epsBasic"] = [None] * len(QUARTERS)
        self.files(doc)
        self.universe(["AAPL"])
        self.index(gaps={"AAPL": {"unproven": ["q:*:epsBasic"]}})
        _, lanes = self.run_audit()
        self.assertEqual(lanes["us"]["stuck"], [["AAPL", audit.US_GAPS["unproven"]]])

    def test_half_yearly_and_yearly_reporters_miss_no_quarters(self):
        half = abroad("HALF", quarters=["2025-06-30", "2025-12-31", "2026-06-30"])
        for name in ("revenue", "netIncome", "epsBasic", "epsDiluted", "operatingCashFlow"):
            half["quarterly"]["values"][name] = [None] * 3
        self.universe(["HALF", "YEAR"])
        self.files(half, abroad("YEAR", quarters=[]))
        self.index(foreign_files={"HALF": {"freq": "semiannual", "state": "ok"}, "YEAR": {"freq": "annual", "state": "ok"}})
        _, lanes = self.run_audit()
        self.assertEqual(lanes["foreign"]["groups"], {"stuck": 0, "queued": 0, "none": 0, "complete": 2})

    def test_foreign_states(self):
        gap = [without(abroad(key), "annual", "2024-12-31", "equity") for key in ("WAIT", "DONE", "PERS", "HIDE")]
        self.files(*gap)
        self.universe(["WAIT", "DONE", "PERS", "HIDE"])
        self.index(foreign_files={"WAIT": {"freq": "quarterly", "state": "pending", "secAt": "2026-12-20"},
                                  "DONE": {"freq": "quarterly", "state": "none", "secAt": "2026-12-20"},
                                  "PERS": {"freq": "quarterly", "state": "person", "reason": "currency-ready"},
                                  "HIDE": {"freq": "quarterly", "state": "ok"}})
        result, lanes = self.run_audit()
        self.assertEqual(lanes["foreign"]["groups"], {"stuck": 1, "queued": 2, "none": 1, "complete": 0})
        self.assertEqual(dict(lanes["foreign"]["reasons"]["queued"]), {audit.US_GAPS["not-filed-yet"]: 1, audit.NOT_CHECKED: 1})
        self.assertEqual(result["history"][-1]["foreign"], ["2026-12-21", 2, 1])     # waiting is not work

    def test_taiwan_ledger_and_independent_guards(self):
        full = ("1101.TW", "1102.TW", "1103.TW", "1104.TWO", "1105.TW", "1106.TW")
        docs = {key: document(key, src="finmind") for key in full}
        for key in full[1:4]:
            without(docs[key], "quarterly", "2026-06-30", "cash")
        docs["1105.TW"] = document("1105.TW", QUARTERS[:-1], src="finmind")
        self.files(*docs.values())
        self.universe(tw=[*full, "1107.TW", "1108.TW"])
        season = {code.split(".")[0]: ["2026-12-01", "2026Q3", "ok"] for code in full}
        self.taiwan({"1102": [["2026Q2", "cash", "none", "no-line"]], "1103": [["2026Q2", "cash", "person", "mops-layout"]]},
                    {**season, "1105": ["2026-11-01", "2026Q2", "ok"], "1107": ["2026-12-01", None, "empty"]})
        _, lanes = self.run_audit()
        self.assertEqual(lanes["tw"]["groups"], {"stuck": 1, "queued": 3, "none": 2, "complete": 2})
        self.assertEqual(lanes["tw"]["stuck"], [["1103.TW", audit.TW["mops-layout"]]])
        self.assertEqual(dict(lanes["tw"]["reasons"]["queued"]), {audit.TW["refetch"]: 2, audit.NOT_CHECKED: 1})
        self.assertEqual(lanes["tw"]["warnings"], [])        # one company's odd row is not a changed layout

    def test_before_the_first_run_nothing_is_reported_as_zero(self):
        self.files(document("GOOD"), document("1101.TW"))
        self.universe(["GOOD"], ["1101.TW"])
        self.write("financials/index.json", {"version": 1, "items": {}, "usSecMarketRotation": {"checkedOn": "2026-12-21"}})
        self.write("fundamentals/tw-financials-finmind.json", {"version": 1, "generatedAt": "2026-12-21T20:00:00Z", "fetch": {}})
        result, lanes = self.run_audit()
        for lane in lanes.values():
            self.assertEqual((lane["status"], lane["groups"], lane["reasons"], lane["checkedOn"]), ("unchecked", None, None, None))
        waited = {"history": [{"date": (TODAY - timedelta(days=at)).isoformat()} for at in range(1, 6)]}
        self.assertEqual({lane["status"] for lane in self.run_audit(previous=waited)[1].values()}, {"late"})
        lost = {"history": [{"date": "2026-12-20", "tw": ["2026-12-20", 5, 5]}]}
        self.assertEqual(self.run_audit(previous=lost)[1]["tw"]["status"], "stale")
        self.assertEqual(self.run_audit(previous=lost)[1]["us"]["status"], "unchecked")

    def test_partial_or_missing_universe_is_not_zero_gaps(self):
        self.index()
        self.taiwan()
        self.assertEqual({lane["groups"] is None for lane in self.run_audit()[1].values()}, {True})
        self.universe(["GOOD"], ["1101.TW"], scope="core")
        self.assertEqual({lane["groups"] is None for lane in self.run_audit()[1].values()}, {True})

    def test_stopped_job_and_source_holds(self):
        self.files(document("GOOD"))
        self.universe(["GOOD"])
        self.index()
        self.assertEqual(self.run_audit(behind=3)[1]["us"]["status"], "ok")
        stopped = self.run_audit(behind=4)[1]["us"]
        self.assertEqual(stopped["status"], "stale")
        self.assertIn("4 個交易日", stopped["warnings"][0]["text"])
        for status in ("source-hold", "no-contact"):
            self.index(status=status)
            self.assertEqual(self.run_audit()[1]["us"]["status"], "late")

    def test_mops_format_holds(self):
        key = "1101.TW"
        self.files(without(document(key, src="finmind"), "quarterly", "2026-06-30", "cash"))
        self.universe(tw=[key])
        fetch = {"1101": ["2026-12-01", "2026Q3", "ok"]}
        for reason, page in (("mops-layout", "mops-layout"), ("mops-page-disagrees", "mops-page-disagrees")):
            self.taiwan({"1101": [["2026Q2", "cash", "person", reason]]}, fetch, {"bs:2026Q2:sii": {"status": page}})
            self.assertEqual(self.run_audit()[1]["tw"]["status"], "late")

    def test_level_queue_warns_and_a_shrinking_or_waiting_one_does_not(self):
        # A page on the income producer's current plan is work, unlike a filing not yet due.
        self.assertTrue(audit.tw_gap("income-refresh").work)
        self.assertFalse(audit.tw_gap("filing-open").work)
        def entry(work, total=1000):
            return {"id": "us", "checkedOn": "2026-12-21", "total": total, "work": work}

        def rows(*work):
            return [{"date": f"2026-12-{14 + at}", "us": [f"2026-12-{14 + at}", n + 50, n], "foreign": None, "tw": None}
                    for at, n in enumerate(work)]
        self.assertEqual(audit.trend(entry(500), rows(500, 500, 500, 500, 500))[1][0]["text"],
                         "該補的清單最近 5 次檢查沒有變少（500 檔 → 500 檔）。")
        self.assertEqual(audit.trend(entry(204), rows(52, 61, 93, 150, 200))[1][0]["text"],
                         "該補的清單最近 5 次檢查反而變多（52 檔 → 204 檔）。")
        self.assertIn("僅小幅減少", audit.trend(entry(499), rows(500, 500, 500, 500, 500))[1][0]["text"])
        self.assertFalse(audit.trend(entry(300), rows(500, 460, 420, 380, 340))[1])
        self.assertFalse(audit.trend(entry(500), rows(500, 500, 500))[1])               # too few runs
        self.assertFalse(audit.trend(entry(9), rows(9, 9, 9, 9, 9))[1])                 # a small remainder is normal
        self.assertFalse(audit.trend(entry(800), rows(5, 5, 5, 5, 5))[1])               # a new quarter just became due
        self.assertEqual(audit.trend(entry(300), rows(500, 460, 420, 380, 340))[0], {"date": "2026-12-14", "queued": 550})
        weekend = [{**row, "us": ["2026-12-18", 500, 500]} for row in rows(500, 500, 500, 500, 500)]
        self.assertFalse(audit.trend(entry(500), weekend)[1])                           # one run seen five times

    def test_history_is_one_bounded_row_a_day(self):
        self.files(document("GOOD"))
        self.universe(["GOOD"])
        self.index()
        result = None
        for hour in range(0, 24 * 45, 12):
            result, _ = self.run_audit(NOW + timedelta(hours=hour), result)
        days = [row["date"] for row in result["history"]]
        self.assertEqual(len(days), audit.HISTORY_DAYS)
        self.assertEqual(days, sorted(set(days)))
        broken = {"history": [{"date": "2026-12-20", "us": ["x", 1, 1]}, {"date": 5}, None, {"date": "2027-01-01"}]}
        rows = audit.past_rows(broken, TODAY)
        self.assertEqual(rows, [{"date": "2026-12-20", "us": None, "foreign": None, "tw": None}])

    def test_stuck_list_is_bounded(self):
        keys = [f"{code}.TW" for code in range(2000, 2070)]
        self.files(*(without(document(key, src="finmind"), "quarterly", "2026-06-30", "cash") for key in keys))
        self.universe(tw=keys)
        self.taiwan({key[:4]: [["2026Q2", "cash", "person", "corrected-cell"]] for key in keys},
                    {key[:4]: ["2026-12-01", "2026Q3", "ok"] for key in keys})
        lane = self.run_audit()[1]["tw"]
        self.assertEqual(lane["groups"]["stuck"], 70)
        self.assertEqual([code for code, _ in lane["stuck"]], keys[:audit.MAX_STUCK])

    def test_status_page_carries_the_audit_and_its_history(self):
        self.files(document("GOOD"))
        self.universe(["GOOD"])
        self.index(day="2026-12-10")
        root = self.report.parents[1]
        first = build_data_status.build(root, NOW)
        lane = first["financialsAudit"]["lanes"][0]
        self.assertEqual((lane["id"], lane["status"]), ("us", "stale"))
        self.write("data-status.json", first)
        second = build_data_status.build(root, NOW + timedelta(days=1))
        self.assertEqual([row["date"] for row in second["financialsAudit"]["history"]], ["2026-12-22", "2026-12-23"])
        self.assertNotIn("financials-audit", Counter(row["id"] for row in second["sources"]))

    def test_an_unexpected_input_never_costs_the_status_page(self):
        with mock.patch.object(audit, "us_lanes", side_effect=KeyError("rows")):
            lanes = self.run_audit()[1]
        self.assertEqual({lane["status"] for lane in lanes.values()}, {"late"})
        self.assertEqual({lane["groups"] for lane in lanes.values()}, {None})


class QuietDayTests(unittest.TestCase):
    def test_taiwan_record_day_survives_the_state_file(self):
        import build_financials_tw_finmind as statements
        state = statements.load_state({"version": 1, "gapsSince": "2026-12-01", "gapsCheckedOn": "2026-12-21"})
        self.assertEqual(statements.dump_state(state, NOW)["gapsCheckedOn"], "2026-12-21")
        self.assertEqual(date.fromisoformat(state["gapsSince"]), date(2026, 12, 1))


if __name__ == "__main__":
    unittest.main()
