"""Offline SEC submissions, decision frames and daily incremental collection."""

from datetime import date, datetime
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from types import SimpleNamespace as NS
from breakout_alert.market_data_provider import MarketDataProvider

import pandas as pd

from breakout_alert.cash_evidence_reader import PublicCashReader
from breakout_alert.us_cash import NY, normal_ex, terms, timeline
from scripts.analytical_cash_series import local_ledger, metric_frame, signal_frame
from scripts.collect_us_cash import collect, empty, ingest, pilot
from scripts.sec_cash_dividends import extract

ISSUER = next(r for r in pilot().values() if r["symbol"] == "AAPL")
ACC = "0000320193-26-000001"
NOTICE = (
    "The board declared a cash dividend of $1.25 per share of common stock, "
    "payable on December 30, 2026 to holders of record on December 22, 2026."
)
PRICE = "The closing price of our common stock on December 21, 2026 was $25."
DAY = date(2026, 12, 22)
PREV = date(2026, 12, 21)


def filing(text, *, acc=ACC, at="20261201133000", form="8-K", exhibits=()):
    data = (
        f"<SEC-DOCUMENT>{acc}.txt\n<ACCEPTANCE-DATETIME>{at}\nACCESSION NUMBER: {acc}\n"
        f"CONFORMED SUBMISSION TYPE: {form}\nCENTRAL INDEX KEY: {ISSUER['cik']}\n"
    )
    for i, (typ, content) in enumerate([(form, text), *exhibits]):
        data += (
            f"<DOCUMENT>\n<TYPE>{typ}\n<FILENAME>report{i}.htm\n<TEXT><p>{content}</p></TEXT>\n</DOCUMENT>\n"
        )
    return (data + "</SEC-DOCUMENT>").encode()


def add(doc, text, n=1, at="20261201133000", **kwargs):
    acc = ACC[:-1] + str(n)
    ingest(doc, ISSUER, acc, filing(text, acc=acc, at=at, **kwargs))


def decision_doc():
    doc = empty()
    add(doc, NOTICE)
    add(doc, PRICE, 2, "20261221161000")
    return doc


class Extraction(unittest.TestCase):
    def test_scoped_exhibits_identity_dedup_and_provenance(self):
        doc = filing(NOTICE, exhibits=[("EX-99.1", NOTICE), ("EX-10", NOTICE.replace("1.25", "13"))])
        (row,) = extract(doc, ISSUER, ACC)
        self.assertEqual(
            (row["amount"], row["currency"], row["shareClass"], row["kind"]),
            ("1.25", "USD", "common", "regular"),
        )
        self.assertIn("$1.25", row["excerpt"])
        self.assertEqual(row["accession"], ACC)
        with self.assertRaises(ValueError):
            extract(doc, dict(ISSUER, cik="123"), ACC)
        with self.assertRaises(ValueError):
            extract(doc[:-20], ISSUER, ACC)
        with self.assertRaises(ValueError):
            extract(doc, ISSUER, ACC[:-1] + "2")

    def test_preferred_bonds_wrong_class_and_non_usd(self):
        for label in ("Series A preferred stock", "convertible bonds", "senior notes due 2028"):
            self.assertEqual(extract(filing(NOTICE.replace("common stock", label)), ISSUER, ACC), [])
        (row,) = extract(
            filing(NOTICE.replace("common stock", "Class B common stock")), dict(ISSUER, shareClass="A"), ACC
        )
        self.assertFalse(row["matched"])
        (row,) = extract(filing(NOTICE.replace("$", "C$")), ISSUER, ACC)
        self.assertEqual(terms(row)[1], "currency-or-class")
        rows = extract(
            filing(NOTICE.replace("common stock", "Class A and Class B common stock")),
            dict(ISSUER, shareClass="A"),
            ACC,
        )
        self.assertEqual(rows[0]["shareClass"], "A,B")
        self.assertTrue(rows[0]["matched"])

    def test_monthly_table_stops_before_other_series_and_aggregate(self):
        text = (
            "Quarterly Regular Monthly Dividends Declared Ex-Dividend Date Record Date Payment Date Amount Per Share "
            "11/2/2026 1/8/2027 1/8/2027 1/15/2027 $0.27 11/2/2026 2/5/2027 2/5/2027 2/12/2027 $0.27 "
            "Total $0.54 Series A Preferred Stock 11/2/2026 2/5/2027 2/5/2027 2/12/2027 $0.123"
        )
        rows = extract(filing("See the exhibit", exhibits=[("EX-99.2", text)]), ISSUER, ACC)
        self.assertEqual([e["directEx"] for e in rows], ["2027-01-08", "2027-02-05"])
        self.assertEqual(rows[1]["file"], "report1.htm")

    def test_separate_preferred_dates_and_negation(self):
        text = (
            "The board declared a dividend of $20 per share of preferred stock and a quarterly cash dividend of "
            "$0.22 per share on our Class A and Class B stock. The convertible preferred stock dividend is payable "
            "on December 14, 2026 to holders of record on December 7, 2026, and the common stock dividend is payable "
            "on December 30, 2026 to holders of record on December 22, 2026."
        )
        (row,) = extract(filing(text), dict(ISSUER, shareClass="A"), ACC)
        self.assertEqual((row["amount"], row["record"], row["pay"]), ("0.22", "2026-12-22", "2026-12-30"))
        for word in ("has not declared", "may declare", "expects to declare"):
            self.assertEqual(extract(filing(NOTICE.replace("declared", word)), ISSUER, ACC), [])

    def test_6k_requires_us_security(self):
        issuer = dict(ISSUER, foreign="1", shareClass="ADS")
        self.assertEqual(extract(filing(NOTICE, form="6-K"), issuer, ACC), [])
        text = (
            "Cash dividend of US$0.50 per ADS. It will be paid on 30 December 2026 "
            "to holders of record on 22 December 2026."
        )
        (row,) = extract(filing(text, form="6-K"), issuer, ACC)
        self.assertEqual((row["record"], row["amount"], row["currency"]), ("2026-12-22", "0.5", "USD"))

    def test_incomplete_and_conflicting_terms_never_adjust(self):
        for text in (
            NOTICE.replace("$1.25", "an amount"),
            NOTICE.replace("December 30, 2026", "a later date"),
            NOTICE.replace("December 22, 2026", "an unspecified date"),
        ):
            (row,) = extract(filing(text), ISSUER, ACC)
            self.assertIsNotNone(terms(row)[1])
        doc = decision_doc()
        add(doc, NOTICE.replace("1.25", "1.75"), 3, "20261221170000")
        self.assertEqual(list(timeline(doc))[-1][-1], "conflicting-terms")


class RuleAndConsumers(unittest.TestCase):
    def test_settlement_transitions_non_delivery_and_closures(self):
        for rec, ex in [
            ("2017-09-01", "2017-08-30"),
            ("2017-09-03", "2017-08-30"),
            ("2017-09-05", "2017-09-01"),
            ("2023-12-28", "2023-12-27"),
            ("2024-05-27", "2024-05-23"),
            ("2024-05-28", "2024-05-28"),
            ("2026-07-04", "2026-07-02"),
            ("2025-01-09", "2025-01-08"),
        ]:
            self.assertEqual(normal_ex(date.fromisoformat(rec)), date.fromisoformat(ex))

    def test_large_threshold_includes_both_legs_and_needs_explicit_proof(self):
        doc = empty()
        add(
            doc,
            NOTICE.replace(
                "a cash dividend of $1.25 per share",
                "a base dividend of $5 per share and a supplemental dividend of $1.25 per share",
            ),
        )
        add(doc, PRICE, 2, "20261221161000")
        self.assertEqual(list(timeline(doc))[-1][-1], "large-without-direct-ex")
        doc = empty()
        add(
            doc,
            NOTICE.replace("cash dividend of $1.25", "special cash dividend of $6.25")
            + " The ex-dividend date is December 31, 2026.",
        )
        add(doc, PRICE.replace("21,", "30,"), 2, "20261230161000")
        entry = list(timeline(doc))[-1]
        self.assertEqual((entry[1], entry[3]), (date(2026, 12, 31), D(".75")))

    def test_no_yahoo_no_nearby_or_future_close_no_inferred_late_ex(self):
        for at, price in [("20261221155900", PRICE), ("20261221170000", PRICE.replace("21,", "18,"))]:
            doc = empty()
            add(doc, NOTICE)
            add(doc, price, 2, at)
            self.assertEqual(list(timeline(doc))[-1][-1], "no-unique-sec-close")
        (row,) = extract(filing(NOTICE, at="20261222100000"), ISSUER, ACC)
        self.assertEqual(terms(row)[1], "late-notice")

    def test_cancel_delay_and_correction_with_history(self):
        for verb, expect in [("cancelled", D(1)), ("postponed", None)]:
            doc = decision_doc()
            add(
                doc,
                f"The board {verb} the cash dividend for holders of record on December 22, 2026.",
                3,
                "20261222180000",
            )
            rows = list(timeline(doc))
            self.assertEqual(rows[-2][3], D(".95"))
            self.assertEqual(rows[-1][3], expect)
        doc = decision_doc()
        add(doc, NOTICE.replace("1.25", "1.5"), 3, "20261222120000", form="8-K/A")
        self.assertEqual(list(timeline(doc))[-1][-1], "late-notice")
        doc = decision_doc()
        add(
            doc,
            NOTICE.replace("1.25", "1.5") + " The ex-dividend date is December 22, 2026.",
            3,
            "20261222120000",
            form="8-K/A",
        )
        self.assertEqual(list(timeline(doc))[-1][3], D(".94"))
        doc = decision_doc()
        add(doc, NOTICE.replace("22,", "23,"), 3, "20261222130000", form="8-K/A")
        self.assertEqual(
            [(e[1], e[3]) for e in list(timeline(doc))[-2:]], [(DAY, D(1)), (date(2026, 12, 23), None)]
        )

    def test_live_ma_receives_only_known_us_evidence(self):
        data = decision_doc()
        provider = MarketDataProvider(cash_reader=PublicCashReader(fetch_us=lambda: data))
        bars = pd.DataFrame(
            {"Close": [100.0, 100.0, 100.0, 91.0]},
            index=pd.to_datetime(["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"]),
        )
        provider.get_daily_frames = Mock(return_value={"AAPL": bars})
        provider.get_minute_frames = Mock(return_value={})
        cfg = dict(ticker="AAPL", market="US", group_id="g", group_name="group", ma_list=[3])
        stamp = datetime(2026, 12, 22, 11, tzinfo=NY).isoformat()
        quotes = {"AAPL": NS(price=91.0, display_name="", source="offline", quoted_at=stamp)}
        session = NS(
            session_type="regular",
            local_time=stamp,
            session_date=DAY.isoformat(),
            slot_key="1",
            interval_minutes=1,
        )
        analysis = provider.build_analytics([cfg], quotes, {"US": session})["AAPL"]
        self.assertEqual(analysis.ma_values, {"3": 95.0})
        self.assertEqual(bars.Close.tolist(), [100.0, 100.0, 100.0, 91.0])

    def test_live_and_daily_same_factor_preserve_raw_data_and_cut_late_revision(self):
        doc = decision_doc()
        add(
            doc,
            "The board cancelled the dividend for holders of record on December 22, 2026.",
            3,
            "20261222180000",
        )
        fetch = Mock(return_value=doc)
        reader = PublicCashReader(fetch_us=fetch)
        at = datetime(2026, 12, 22, 15, tzinfo=NY)
        evidence = reader.read_us("AAPL", at, PREV)
        self.assertEqual(evidence.basis.factor(PREV), D(".95"))
        self.assertEqual(evidence.today_cash, D("1.25"))
        self.assertIsNone(reader.read_us("MSFT", at, PREV))
        self.assertEqual(reader.read_us("AAPL", at.replace(hour=19), PREV).basis.factor(PREV), 1)
        fetch.assert_called_once_with()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "us.json").write_text(json.dumps(doc))
            ledger = local_ledger(Path(d))
        raw = pd.DataFrame(
            {"Close": [100.0, 95.0, 96.0], "Volume": [1, 2, 3]}, index=pd.date_range(PREV, periods=3)
        )
        adj, info = metric_frame(raw.iloc[:2], "AAPL", "us", ledger)
        self.assertEqual(adj.Close.tolist(), [95.0, 95.0])
        self.assertEqual(info["effectiveSessions"], [DAY.isoformat()])
        self.assertIs(metric_frame(raw, "AAPL", "US", ledger)[0], raw)
        stream, cuts = signal_frame(raw, "AAPL", "US", ledger)
        self.assertEqual(cuts, (pd.Timestamp("2026-12-23"),))
        self.assertAlmostEqual(stream.Close.iloc[1], 100)
        self.assertEqual(stream.Volume.tolist(), [1, 2, 3])
        self.assertEqual(raw.Close.tolist(), [100.0, 95.0, 96.0])
        self.assertIs(signal_frame(raw, "^GSPC", "US", ledger)[0], raw)


class Daily(unittest.TestCase):
    def test_only_new_pilot_filings_and_replay_unchanged(self):
        state = empty()
        idx = (
            "Company Name          Form Type  CIK     Date Filed File Name\n-----\n"
            f"Apple                 8-K        320193  20261201 edgar/data/320193/{ACC}.txt\n"
            f"Other                 8-K        111111  20261201 edgar/data/111111/{ACC}.txt\n"
        )
        listing = json.dumps({"directory": {"item": [{"name": "company.20261201.idx"}]}})
        c = Mock()
        c.read.side_effect = [listing, idx, filing(NOTICE).decode(), listing]
        collect(state, c, date(2026, 12, 2))
        self.assertEqual(state["processed"], [ACC])
        before = json.dumps(state)
        collect(state, c, date(2026, 12, 2))
        self.assertEqual(json.dumps(state), before)
        self.assertEqual(c.read.call_count, 4)
