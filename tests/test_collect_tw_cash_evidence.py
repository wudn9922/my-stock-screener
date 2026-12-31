"""No exchange is contacted. Test the production collector, receipt persistence and trigger scope."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from breakout_alert.cash_dividend_basis import SessionBook, basis_for
from scripts.collect_tw_cash_evidence import (
    TPEX_DELAYS, collect, install_receipts, listed_universe, previous_market_session, public_receipt, read_source, save,
)
from scripts.scheduled_workflow_guard import clock_for, cron_for_slot, dispatch_slot
from scripts.tw_cash_decision import TPEX_ANNOUNCEMENTS, TPEX_REFERENCE, TWSE_ANNOUNCEMENTS, TWSE_REFERENCE

DAY = date(2026, 12, 30)
PREV = date(2026, 12, 29)
AT = datetime(2026, 12, 30, 0, 36, tzinfo=timezone.utc)
TW_PLAN = {"Code":"1707","Date":"1151230","Exdividend":"息","CashDividend":"1.9"}
TW_REF = {"證券代號":"1707","最近成交日":"115.12.29","前日收盤價":"78.7","本日開盤競價基準":"76.8"}


class PublicCashReceiptTests(unittest.TestCase):
    def test_ordinary_registry_and_calendar_exclude_noncommon_and_holidays(self):
        registry = {"version":1, "entries":[{"symbol":"1707.TW","ticker":"1707","market":"TWSE","kind":"stock"},
                    {"symbol":"0050.TW","ticker":"0050","market":"TWSE","kind":"etf"}]}
        self.assertEqual(listed_universe(registry), {"1707"})
        cal = {"validFrom":"2026-12-24","validTo":"2026-12-30",
               "markets":{"TW":{"sessions":{"2026-12-24":{}, "2026-12-28":{}, "2026-12-29":{}, "2026-12-30":{}}}}}
        self.assertIsNone(previous_market_session(cal, date(2026, 12, 25)))
        self.assertEqual(previous_market_session(cal, DAY), PREV)

    def test_reference_denial_makes_known_event_pending_with_no_retry(self):
        calls = []

        def no_ref(url):
            calls.append(url)
            if url == TWSE_ANNOUNCEMENTS:
                return [TW_PLAN]
            raise HTTPError(url, 403, "denied", {}, None)

        with tempfile.TemporaryDirectory() as d:
            result = collect(DAY, PREV, {"1707"}, Path(d), reader=no_ref, clock=lambda: AT)
        self.assertEqual(calls, [TWSE_ANNOUNCEMENTS, TWSE_REFERENCE, TPEX_ANNOUNCEMENTS, TPEX_REFERENCE])
        (listed, notes), (otc, _) = result
        self.assertEqual((listed.events[0].symbol, listed.events[0].amount, listed.events[0].kind),
                         ("1707.TW", D("1.9"), "pending"))
        self.assertFalse(listed.complete or otc.complete)
        self.assertEqual(notes, ["reference:HTTPError"])
        self.assertEqual(basis_for("1707.TW","TWSE",AT,[PREV,DAY],[listed]).pending, (DAY,))

    def test_interrupted_tpex_read_is_repeated_but_a_refusal_and_other_hosts_are_not(self):
        def run(url, *results):
            queue, waits = list(results), []

            def read(_url):
                item = queue.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

            try:
                return read_source(url, read=read, wait=waits.append), waits
            except (HTTPError, TimeoutError) as error:
                return type(error), waits

        def http(code):
            return HTTPError(TPEX_REFERENCE, code, "", {}, None)

        # The two failures of 2026-12-31, then an answer.
        self.assertEqual(run(TPEX_ANNOUNCEMENTS, TimeoutError("read"), URLError(TimeoutError()), ["ok"]), (["ok"], [*TPEX_DELAYS]))
        self.assertEqual(run(TPEX_REFERENCE, http(525), ["ok"]), (["ok"], [TPEX_DELAYS[0]]))
        self.assertEqual(run(TPEX_REFERENCE, *[TimeoutError()]*3), (TimeoutError, [*TPEX_DELAYS]))
        self.assertEqual(run(TPEX_REFERENCE, http(403)), (HTTPError, []))
        self.assertEqual(run(TPEX_REFERENCE, http(429)), (HTTPError, []))
        self.assertEqual(run(TWSE_REFERENCE, TimeoutError()), (TimeoutError, []))
        # All reads of one morning finish well before the 09:00 open of the 08:43 step.
        self.assertLess(2 * (3 * 20 + sum(TPEX_DELAYS)), 10 * 60)

    def test_listed_security_outside_our_symbol_format_does_not_void_the_market_sheet(self):
        # 2026-12-30: one unreadable row in the all-market sheet left every ex-dividend stock unconfirmed.
        preferred = {**TW_REF, "證券代號":"2887Z1"}
        untraded = {**TW_REF, "證券代號":"9999", "最近成交日":"無成交"}
        plan = [TW_PLAN, {**TW_PLAN, "Code":"2887Z1"}]
        def run(reference):
            data = {TWSE_ANNOUNCEMENTS:plan, TWSE_REFERENCE:reference, TPEX_ANNOUNCEMENTS:[], TPEX_REFERENCE:[]}
            with tempfile.TemporaryDirectory() as d, patch("builtins.print") as log:
                (book, failures), _ = collect(DAY, PREV, {"1707"}, Path(d), reader=data.__getitem__, clock=lambda: AT)
            return book, failures, " ".join(str(c.args[0]) for c in log.call_args_list)
        book, failures, _ = run([preferred, untraded, TW_REF])
        self.assertEqual(failures, [])
        self.assertEqual([(e.symbol, e.kind) for e in book.events], [("1707.TW", "cash")])
        for broken, reason in (({**TW_REF, "證券代號":"合計"}, "invalid reference symbol"),
                               (TW_REF, "repeated reference symbol: 1707")):
            book, failures, log = run([TW_REF, broken])
            self.assertEqual(failures, ["validation:ValueError"])
            self.assertEqual(book.events[0].kind, "pending")
            self.assertIn(reason, log)
        book, failures, log = run([{**TW_REF, "最近成交日":"115.12.28"}])
        self.assertEqual(book.events[0].kind, "pending")
        self.assertIn("2026-12-28, expected 2026-12-29", log)

    def test_same_data_does_not_republish_and_later_revision_cannot_erase_history(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "2026-12-30.json"
            data = {TWSE_ANNOUNCEMENTS:[TW_PLAN], TWSE_REFERENCE:[TW_REF], TPEX_ANNOUNCEMENTS:[], TPEX_REFERENCE:[]}
            first = collect(DAY, PREV, {"1707"}, root, reader=data.__getitem__, clock=lambda: AT)
            self.assertTrue(save(path, DAY, first))
            # Generated public record includes attribution, not RAW vendor files.
            item = public_receipt(*first[0])
            self.assertEqual(item["source"], "data.gov.tw:89748+11873")
            self.assertIn("data.gov.tw/license", item["license"])
            self.assertEqual(item["events"][0]["amount"], "1.9")
            raw = path.read_bytes()
            later = AT + timedelta(minutes=2)
            self.assertFalse(save(path, DAY, collect(DAY, PREV, {"1707"}, root, reader=data.__getitem__, clock=lambda: later)))
            self.assertEqual(path.read_bytes(), raw)
            data[TWSE_REFERENCE] = []
            self.assertTrue(save(path, DAY, collect(DAY, PREV, {"1707"}, root, reader=data.__getitem__, clock=lambda: later)))
            snaps = json.loads(path.read_bytes())["observations"]
            self.assertEqual(snaps[0]["knownAt"], AT.isoformat())
            self.assertEqual((snaps[0]["events"][0]["kind"],snaps[-1]["events"][0]["kind"]), ("cash","pending"))

    def test_invalid_live_bundle_leaves_both_published_outputs_byte_identical(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            data = {TWSE_ANNOUNCEMENTS:[TW_PLAN], TWSE_REFERENCE:[TW_REF], TPEX_ANNOUNCEMENTS:[], TPEX_REFERENCE:[]}
            records = collect(DAY, PREV, {"1707"}, root, reader=data.__getitem__, clock=lambda: AT)
            (root / "tw-recent.json").write_text("corrupt", encoding="utf-8")
            with self.assertRaises(ValueError):
                install_receipts(root, DAY, records)
            self.assertFalse((root / "tw" / (DAY.isoformat() + ".json")).exists())
            self.assertEqual((root / "tw-recent.json").read_text(), "corrupt")

    def test_corrupt_existing_file_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.json"
            path.write_text("bad",encoding="utf8")
            with self.assertRaises(ValueError):
                save(path, DAY, ())
            self.assertEqual(path.read_text(encoding="utf8"), "bad")

    def test_collection_uses_only_existing_preopen_slot_and_owns_derived_files(self):
        root = Path(__file__).resolve().parents[1]
        wf = (root / ".github/workflows/data-status.yml").read_text(encoding="utf-8")
        step = wf.split("- name: Collect licensed cash-event evidence", 1)[1].split("- name:", 1)[0]
        # The external delivery is a workflow_dispatch: its slot comes from the guard, not from github.event.schedule.
        self.assertIn("(github.event.schedule || needs.delivery-slot.outputs.cron) == '35 0 * * *'", step)
        self.assertNotIn("github.event_name", step)
        clock = clock_for("data-status.yml", external=True)
        for hour, cron in ((0, "35 0 * * *"), (10, "35 10 * * *"), (15, "35 15 * * *")):
            slot = dispatch_slot(clock, datetime(2026, 12, 30, hour, 40, tzinfo=timezone.utc))
            self.assertEqual(cron_for_slot("data-status.yml", slot), cron)
        self.assertNotIn("continue-on-error", step)
        self.assertIn("previous receipts retained", step)
        self.assertIn("integrity=error", step)
        self.assertIn("::error::", step)
        self.assertNotIn("LINE", step)
        owner = json.loads((root / ".github/generated-paths.json").read_bytes())
        self.assertIn("docs/report/cash-decision/tw/*.json", owner["owners"]["status"])

    def test_tape_keeps_first_future_notice_not_hundreds_of_copies(self):
        following=DAY+timedelta(days=1)
        planned=((following,"1707.TW"),)
        before=SessionBook("TWSE",PREV,AT-timedelta(days=1),False,(),announced=planned)
        today=SessionBook("TWSE",DAY,AT,False,(),announced=planned)
        cleared=SessionBook("TWSE",following,AT+timedelta(days=1),False,(),unchanged=frozenset({"1707.TW"}))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for b in (before,today,cleared):
                self.assertTrue(install_receipts(root,b.effective,[(b,[])]))
            sessions=json.loads((root/"tw-recent.json").read_bytes())["sessions"]
            self.assertEqual(sessions[PREV.isoformat()][0]["announced"],[[following.isoformat(),"1707.TW"]])
            self.assertEqual(sessions[DAY.isoformat()][0]["announced"],[])
            self.assertEqual(sessions[following.isoformat()][0]["cleared"],["1707.TW"])
            self.assertFalse(install_receipts(root,following,[(cleared,[])]))

    def test_delayed_scheduled_read_can_prove_the_event_only_after_its_real_receipt_time(self):
        at=AT.replace(hour=1, minute=5)  # Taipei 09:05: not a pre-open receipt
        values={TWSE_ANNOUNCEMENTS:[TW_PLAN],TWSE_REFERENCE:[TW_REF],TPEX_ANNOUNCEMENTS:[],TPEX_REFERENCE:[]}
        with tempfile.TemporaryDirectory() as d:
            records=collect(DAY,PREV,{"1707"},Path(d),reader=values.__getitem__,clock=lambda:at,delayed_slot=True)
        book,_=records[0]
        self.assertEqual(book.known_at,at)
        self.assertEqual(book.events[0].kind,"cash")
        early=basis_for("1707.TW","TWSE",at-timedelta(minutes=10),(PREV,DAY),(book,))
        later=basis_for("1707.TW","TWSE",at,(PREV,DAY),(book,))
        self.assertTrue(early.pending)
        self.assertFalse(early.events)
        self.assertFalse(later.pending)
        self.assertAlmostEqual(float(later.factor(PREV)),(78.7-1.9)/78.7)
