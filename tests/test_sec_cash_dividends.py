"""Offline SEC submissions, decision frames and daily incremental collection."""

from datetime import date, datetime
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS
from breakout_alert.market_data_provider import MarketDataProvider

import pandas as pd

from breakout_alert.cash_evidence_reader import PublicCashReader
from breakout_alert.us_cash import NY, normal_ex, terms, timeline
from scripts.analytical_cash_series import local_ledger, metric_frame, signal_frame, scaled, span
from scripts.collect_us_cash import collect, empty, ingest, pilot
from scripts import collect_us_cash, build_breakouts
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


def candles(days=("2026-12-21", "2026-12-22"), closes=(25, 24), splits=()):
    frame = pd.DataFrame({"Close": closes, "Volume": [100] * len(days)}, index=pd.to_datetime(days))
    frame.attrs["splitEvents"] = splits
    return frame


def decisions(doc, frame=None):
    return list(timeline(doc, symbol_only="AAPL", frame=candles() if frame is None else frame))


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
        self.assertEqual(decisions(doc)[-1][-1], "conflicting-terms")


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
        self.assertEqual(decisions(doc)[-1][-1], "large-without-direct-ex")
        doc = empty()
        add(
            doc,
            NOTICE.replace("cash dividend of $1.25", "special cash dividend of $6.25")
            + " The ex-dividend date is December 31, 2026.",
        )
        add(doc, PRICE.replace("21,", "30,"), 2, "20261230161000")
        entry = decisions(doc, candles(("2026-12-30", "2026-12-31")))[-1]
        self.assertEqual((entry[1], entry[3]), (date(2026, 12, 31), D(".75")))

    def test_no_yahoo_no_nearby_or_future_close_no_inferred_late_ex(self):
        for at, price in [("20261221155900", PRICE), ("20261221170000", PRICE.replace("21,", "18,"))]:
            doc = empty()
            add(doc, NOTICE)
            add(doc, price, 2, at)
            self.assertEqual(list(timeline(doc))[-1][-1], "missing-prior-close")
            self.assertFalse(any("price" in e for e in doc["receipts"]))
            self.assertEqual(
                decisions(doc, candles(("2026-12-18", "2026-12-22")))[-1][-1], "missing-prior-close"
            )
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
            rows = decisions(doc)
            self.assertEqual(rows[-2][3], D(".95"))
            self.assertEqual(rows[-1][3], expect)
        doc = decision_doc()
        add(doc, NOTICE.replace("1.25", "1.5"), 3, "20261222120000", form="8-K/A")
        self.assertEqual(decisions(doc)[-1][-1], "late-notice")
        doc = decision_doc()
        add(
            doc,
            NOTICE.replace("1.25", "1.5") + " The ex-dividend date is December 22, 2026.",
            3,
            "20261222120000",
            form="8-K/A",
        )
        self.assertEqual(decisions(doc)[-1][3], D(".94"))
        doc = decision_doc()
        add(doc, NOTICE.replace("22,", "23,"), 3, "20261222130000", form="8-K/A")
        self.assertEqual(
            [(e[1], e[3]) for e in decisions(doc)[-2:]], [(DAY, D(1)), (date(2026, 12, 23), None)]
        )

    def test_live_ma_receives_only_known_us_evidence(self):
        data = decision_doc()
        data["receipts"][0]["amount"] = "5"
        provider = MarketDataProvider(cash_reader=PublicCashReader(fetch_us=lambda: data))
        bars = pd.DataFrame(
            {"Close": [100.0, 100.0, 100.0, 91.0], "Volume": [100] * 4},
            index=pd.to_datetime(["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"]),
        )
        bars.attrs["splitEvents"] = []
        bars["Dividends"] = [0, 0, 0, 5]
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
        bars.loc[bars.index[-1], "Dividends"] = 3
        with self.assertLogs("breakout_alert.yahoo_cash", level="INFO"):
            changed = provider.build_analytics([cfg], quotes, {"US": session})["AAPL"]
        self.assertEqual(changed.ma_values, {"3": 97.0})
        provider.get_daily_frames.return_value = {"AAPL": bars.drop(columns="Dividends")}
        missing = provider.build_analytics([cfg], quotes, {"US": session})["AAPL"]
        self.assertEqual(missing.ma_values, {"3": 100.0})
        self.assertEqual(missing.metadata["cashDecision"]["3"]["status"], "除息未確認")

    def test_live_download_carries_its_own_splits_and_no_yahoo_dividend(self):
        # The deployed alert image has no docs/, so the bars must bring their splits.
        days = pd.to_datetime(["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"])
        table = pd.DataFrame(
            {
                ("Close", "AAPL"): [25.0, 25.0, 24.0, 24.0],
                ("Volume", "AAPL"): [100] * 4,
                ("Dividends", "AAPL"): [0, 0, 9.0, 0],
                ("Stock Splits", "AAPL"): [0, 0, 0, 2.0],
            },
            index=days,
        )
        cfg = [dict(ticker="AAPL", market="US", ma_list=[3])]
        target = "breakout_alert.market_data_provider.yf.download"
        with patch(target, return_value=table) as download:
            bars = MarketDataProvider(cash_reader=None).get_daily_frames(cfg, "US")["AAPL"]
            self.assertIs(download.call_args.kwargs["actions"], True)
        from breakout_alert.yahoo_cash import ATTR
        self.assertEqual(bars.attrs[ATTR]["factors"], {"2026-12-22": "0.64"})
        self.assertEqual({k: v for k, v in bars.attrs.items() if k != ATTR},
                         {"splitEvents": [("2026-12-23", 2.0)]})
        self.assertEqual(list(bars), ["Close", "Volume"])
        with patch("pathlib.Path.read_bytes", side_effect=FileNotFoundError):
            # The close before the ex-date traded at 50 before the 2-for-1 split.
            self.assertEqual(decisions(decision_doc(), bars)[-1][3], D(".975"))
        del table[("Stock Splits", "AAPL")]
        with patch(target, return_value=table):
            bars = MarketDataProvider(cash_reader=None).get_daily_frames(cfg, "US")["AAPL"]
        self.assertEqual(decisions(decision_doc(), bars)[-1][-1], "unverified-split-basis")
        cfg = [dict(ticker="2330.TW", market="TW", ma_list=[3])]
        with patch(target, return_value=table) as download:
            MarketDataProvider(cash_reader=None).get_daily_frames(cfg, "TW")
            self.assertIs(download.call_args.kwargs["actions"], False)

    def test_live_and_daily_same_factor_preserve_raw_data_and_cut_late_revision(self):
        doc = decision_doc()
        doc["receipts"][0]["amount"] = "5"
        add(
            doc,
            "The board cancelled the dividend for holders of record on December 22, 2026.",
            3,
            "20261222180000",
        )
        fetch = Mock(return_value=doc)
        reader = PublicCashReader(fetch_us=fetch)
        at = datetime(2026, 12, 22, 15, tzinfo=NY)
        evidence = reader.read_us("AAPL", at, PREV, frame=candles(closes=(100, 95)))
        self.assertEqual(evidence.basis.factor(PREV), D(".95"))
        self.assertEqual(evidence.today_cash, D("5"))
        self.assertIsNone(reader.read_us("MSFT", at, PREV))
        self.assertEqual(
            reader.read_us("AAPL", at.replace(hour=19), PREV, frame=candles(closes=(100, 95))).basis.factor(
                PREV
            ),
            1,
        )
        fetch.assert_called_once_with()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "us.json").write_text(json.dumps(doc))
            ledger = local_ledger(Path(d))
        raw = pd.DataFrame(
            {"Close": [100.0, 95.0, 96.0], "Volume": [1, 2, 3]}, index=pd.date_range(PREV, periods=3)
        )
        raw.attrs["splitEvents"] = []
        # The SEC timeline remains auditable, but cannot supply a missing Yahoo
        # dividend or cancel the Yahoo adjustment after the close.
        unadjusted, status = metric_frame(raw.iloc[:2], "AAPL", "us", ledger)
        self.assertEqual(unadjusted.Close.tolist(), [100, 95])
        self.assertEqual(status["status"], "除息未確認")
        with_cash = raw.assign(Dividends=[0, 5, 0])
        self.assertEqual(metric_frame(with_cash, "AAPL", "us", ledger)[0].Close.tolist(), [95, 95, 96])
        self.assertEqual(signal_frame(with_cash, "AAPL", "us", ledger)[1], ())
        # Exercise the original point-in-time revision contract separately.
        fs, pending = ledger.for_close("AAPL", PREV, DAY, frame=raw.iloc[:2])
        self.assertEqual(pending, [])
        adj = scaled(raw.iloc[:2], fs, forward=False)
        self.assertEqual(adj.Close.tolist(), [95.0, 95.0])
        self.assertEqual(list(fs), [DAY])
        self.assertFalse(ledger.for_close("AAPL", *span(raw), frame=raw)[0])
        self.assertIs(metric_frame(raw, "AAPL", "US", ledger)[0], raw)
        fs, cuts = ledger.as_traded("AAPL", *span(raw), frame=raw)
        self.assertEqual(cuts, [date(2026, 12, 23)])
        stream = scaled(raw, fs, forward=True)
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


class FilingRegressions(unittest.TestCase):
    def rows(self, symbol, acc, text):
        issuer = next(v for v in pilot().values() if v["symbol"] == symbol)
        body = filing("See release.", acc=acc, exhibits=[("EX-99.1", text)]).replace(
            ISSUER["cik"].encode(), issuer["cik"].encode()
        )
        return extract(body, issuer, acc)

    def test_adm_prior_rate_not_a_second_declaration(self):
        text = (
            "ADM’s Board of Directors has declared a cash dividend of 52.0 cents per share, "
            "up from 51.0 cents per share, on the company’s common stock. The dividend is payable "
            "on March 10, 2026 to shareholders of record on February 17, 2026."
        )
        (row,) = self.rows("ADM", "0000007084-26-000005", text)
        self.assertEqual((row["amount"], row["record"], row["pay"]), ("0.52", "2026-02-17", "2026-03-10"))
        self.assertIn("51.0", row["excerpt"])

    def test_per_class_payable(self):
        text = (
            "Alphabet’s Board of Directors declared a quarterly cash dividend of $0.21 payable on "
            "September 15, 2025 to stockholders of record for each of the Company’s Class A, Class B, "
            "and Class C shares as of September 8, 2025."
        )
        (row,) = self.rows("GOOGL", "0001652044-25-000056", text)
        self.assertEqual(
            (row["amount"], row["record"], row["pay"], row["shareClass"], row["matched"]),
            ("0.21", "2025-09-08", "2025-09-15", "A,B,C", True),
        )
        self.assertIsNone(
            self.rows("GOOGL", "0001652044-25-000056", text.replace("for each of ", "for "))[0]["amount"]
        )

    def test_pg_common_record_only(self):
        text = (
            "declared a quarterly dividend of $1.0885 per share on the Common Stock and on the Series A and Series B "
            "ESOP Convertible Class A Preferred Stock of the Company, payable on or after November 16, 2026 "
            "to Common Stock shareholders of record at the close of business on October 23, 2026, and to "
            "Series A and Series B ESOP Convertible Class A Preferred Stock shareholders of record at the "
            "start of business on October 23, 2026."
        )
        for sentence in (
            text,
            text.replace("start of business on October 23", "start of business on October 24"),
        ):
            (row,) = self.rows("PG", "0000080424-26-000214", sentence)
            self.assertEqual(
                (row["amount"], row["record"], row["pay"], row["shareClass"]),
                ("1.0885", "2026-10-23", "2026-11-16", "common"),
            )
            self.assertIn("on or after", row["excerpt"])
        self.assertFalse(
            self.rows("PG", "0000080424-26-000214", text.replace("on the Common Stock and ", ""))
        )

    def test_glad_caption_year_only_and_not_preferred(self):
        text = (
            "Cash Distributions: Common Stock: $0.165 per share of common stock for each of July, August and September 2025, "
            "payable per the table below. Record Date Payment Date Cash Distribution July 21 July 31 $ 0.165 "
            "August 20 August 29 $ 0.165 September 22 September 30 $ 0.165 Total for the Quarter: $ 0.495 "
            "Series A Preferred Stock (Unlisted): $0.130208 per share of 6.25% Series A Cumulative Redeemable Preferred Stock "
            "for each of July, August and September 2025, payable per the table below: Record Date Payment Date "
            "Cash Distribution July 25 August 4 $ 0.130208 August 27 September 5 $ 0.130208 September 24 October 3 $ 0.130208"
        )
        rows = self.rows("GLAD", "0001193125-25-157605", text)
        self.assertEqual(
            [(r["record"], r["pay"], r["amount"]) for r in rows],
            [
                ("2025-07-21", "2025-07-31", "0.165"),
                ("2025-08-20", "2025-08-29", "0.165"),
                ("2025-09-22", "2025-09-30", "0.165"),
            ],
        )
        self.assertFalse(self.rows("GLAD", "0001193125-25-157605", text.replace(" 2025", "", 1)))
        self.assertFalse(
            self.rows("GLAD", "0001193125-25-157605", text.replace("July 31 $ 0.165", "July 31 $ 0.125"))
        )


class AnnouncementRecall(unittest.TestCase):
    @staticmethod
    def parse(symbol, text, at="20240416073534", exhibits=()):
        issuer = next(r for r in pilot().values() if r["symbol"] == symbol)
        accession = issuer["cik"] + ACC[10:]
        raw = filing(text, acc=accession, at=at, exhibits=exhibits).replace(ISSUER["cik"].encode(), issuer["cik"].encode())
        return extract(raw, issuer, accession)

    def test_announced_future_payment_with_post_date_class_list(self):
        # Alphabet 0001652044-24-000076, abbreviated EX-99.1.
        text = (
            "Alphabet announced a cash dividend of $0.20 per share that will be paid on September 16, 2024, "
            "to stockholders of record as of September 9, 2024, on each of the company's Class A, Class B, and Class C shares."
        )
        (row,) = self.parse("GOOGL", text, "20240723160154")
        self.assertEqual(
            (row["amount"], row["record"], row["pay"], row["shareClass"], row["matched"]),
            ("0.2", "2024-09-09", "2024-09-16", "A,B,C", True),
        )
        self.assertFalse(self.parse("GOOGL", text, "20240923080000"))
        self.assertFalse(self.parse("GOOGL", text.replace("announced", "expects to announce"), "20240723160154"))
        self.assertFalse(self.parse("GOOGL", text.replace("September 9, 2024", "a later date"), "20240723160154"))
        (row,) = self.parse("GOOGL", text.replace("per share", "per ADS"), "20240723160154")
        self.assertFalse(row["matched"])

    def test_announced_amount_must_not_ignore_a_trailing_qualifier(self):
        text = (
            "The company announced a cash dividend of $0.20 per share that will be paid on September 16, 2024, "
            "to stockholders of record as of September 9, 2024"
        )
        self.assertEqual(self.parse("MS", text + ".", "20240723160154")[0]["amount"], "0.2")
        for tail in (
            " on Series A Preferred Stock.",
            ", subject to board approval.",
            ", if the pending transaction closes.",
            " at an annualized rate.",
        ):
            with self.subTest(tail=tail):
                self.assertFalse(self.parse("MS", text + tail, "20240723160154"))

    def test_may_date_does_not_make_payment_hypothetical(self):
        # MS 0000895421-24-000315, EX-99.1; May is a month, not a modal.
        text = (
            "The Board declared a $0.85 quarterly dividend per share, payable May 15, 2024 to "
            "common shareholders of record April 30, 2024."
        )
        (row,) = self.parse("MS", text)
        self.assertEqual((row["amount"], row["record"], row["pay"], row["shareClass"]),
                         ("0.85", "2024-04-30", "2024-05-15", "common"))
        self.assertFalse(self.parse("MS", text.replace("declared", "may declare")))
        self.assertFalse(self.parse("MS", text.replace("declared", "authorized").replace("$0.85", "up to $0.85")))

    def test_mixed_common_preferred_tables_and_totals(self):
        # GLAD 0001193125-24-257247, EX-99.1.
        text = (
            "Our Board of Directors declared the following distributions to common and preferred stockholders: "
            "Record Date Payment Date Distribution per Common Share "
            "October 22, 2024 October 31, 2024 $0.165 November 20, 2024 November 29, 2024 0.165 "
            "December 20, 2024 December 31, 2024 0.165 Total for the Quarter $0.495 "
            "Record Date Payment Date Distribution per Series A Preferred Stock October 24, 2024 November 4, 2024 $0.130208"
        )
        rows = self.parse("GLAD", text, "20241113162532")
        self.assertEqual([(r["record"], r["amount"], r["shareClass"]) for r in rows], [
            ("2024-10-22", "0.165", "common"), ("2024-11-20", "0.165", "common"), ("2024-12-20", "0.165", "common"),
        ])
        self.assertFalse(self.parse("GLAD", text.replace("declared the following", "may declare potential"), "20241113162532"))

    def test_vroc_and_ordinary_dividend_keep_distinct_legs(self):
        # COP 0001163165-24-000018, abbreviated EX-99.1.
        text = (
            "The company declared an ordinary dividend of $0.58 per share and a VROC of $0.20 per share, both payable "
            "June 3, 2024, to stockholders of record on May 13, 2024."
        )
        rows = self.parse("COP", text, "20240502082024")
        self.assertEqual([(r["kind"], r["amount"], r["record"], r["pay"]) for r in rows], [
            ("regular", "0.58", "2024-05-13", "2024-06-03"), ("variable", "0.2", "2024-05-13", "2024-06-03"),
        ])

    def test_shared_yearless_regular_and_supplemental_dates_stay_unconfirmed(self):
        # F 0000037996-24-000008 omits years and share class in its release.
        text = (
            "The company declared a regular dividend of 15 cents per share and a supplemental dividend of 18 cents per "
            "share. The dividends are payable March 1 to shareholders of record on Feb. 16."
        )
        rows = self.parse("F", text, "20240206160843")
        self.assertEqual([(r["kind"], r["amount"], r["matched"], r["record"], r["pay"]) for r in rows], [
            ("regular", "0.15", False, None, None), ("supplemental", "0.18", False, None, None),
        ])
        self.assertTrue(all(terms(row)[0] is None for row in rows))

    def test_explicit_postsplit_amount_needs_matching_split_record(self):
        # NVDA 0001045810-24-000113: both figures are printed; never divide to make one.
        text = (
            "Trading is expected to commence on a split-adjusted basis at market open on June 10, 2024. "
            "The company is increasing its quarterly cash dividend by 150% from $0.04 per share to $0.10 per share of "
            "common stock. The increased dividend is equivalent to $0.01 per share on a post-split basis and will "
            "be paid on June 28, 2024, to all shareholders of record on June 11, 2024."
        )
        (row,) = self.parse("NVDA", text, "20240522162129")
        self.assertEqual((row["amount"], row["record"], row["pay"], row["splitEffective"], row["directEx"]),
                         ("0.01", "2024-06-11", "2024-06-28", "2024-06-10", None))
        self.assertFalse(self.parse("NVDA", text.replace("June 10, 2024", "June 12, 2024"), "20240522162129"))
        frame = candles(("2024-06-10", "2024-06-11"), (25, 24), ())
        state = dict(empty(), receipts=[row])
        self.assertEqual(list(timeline(state, symbol_only="NVDA", frame=frame))[-1][-1], "unverified-split-basis")
        frame.attrs["splitEvents"] = [("2024-06-10", 10, 1)]
        self.assertEqual(list(timeline(state, symbol_only="NVDA", frame=frame))[-1][-1], "verified")

    def test_conflicting_exhibits_keep_both_receipts_but_no_guessed_ex_date(self):
        raw = filing(NOTICE, exhibits=[("EX-99.1", NOTICE.replace("$1.25", "$1.50"))])
        state = empty()
        ingest(state, ISSUER, ACC, raw)
        self.assertEqual(len(state["receipts"]), 2)
        for row in state["receipts"]:
            self.assertEqual(row["pendingReason"], "conflicting-terms")
            self.assertIsNone(row["candidateEx"])


class DecisionRegression(unittest.TestCase):
    def test_prior_session_actual_close_and_later_splits(self):
        doc = decision_doc()
        bars = candles(
            ("2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"),
            (10, 9, 9, 9),
            [("2026-12-23", 5, 1), ("2026-12-24", 1, 2)],
        )
        bars["Adj Close"] = 100
        self.assertEqual(decisions(doc, bars)[-1][3], D(".95"))
        for splits in (
            None,
            [("2026-12-23", 0)],
            [("2026-12-22", 2)],
            [("2026-12-23", 2), ("2026-12-23", 3)],
        ):
            bars.attrs["splitEvents"] = splits
            self.assertEqual(decisions(doc, bars)[-1][-1], "unverified-split-basis")
        bars.attrs["splitEvents"] = []
        bars.loc["2026-12-21", "Volume"] = 0
        self.assertEqual(decisions(doc, bars)[-1][-1], "missing-prior-close")
        self.assertEqual(
            decisions(doc, candles(("2026-12-21", "2026-12-21", "2026-12-22"), (50, 25, 25)))[-1][3], None
        )
        self.assertEqual(decisions(doc, candles(closes=(50, 49)))[-1][3], D(".975"))
        self.assertEqual(decisions(doc, candles().drop(columns="Volume"))[-1][-1], "missing-prior-close")
        self.assertFalse(any("price" in r for r in doc["receipts"]))

    def test_unconfirmed_sessions_do_not_break_any_lookback(self):
        from scripts.analytical_cash_series import Ledger
        from breakout_alert.us_cash import calendar

        days = pd.DatetimeIndex(calendar().sessions_in_range("2025-10-01", "2026-12-29"))
        bars = pd.DataFrame(
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1000}, index=days
        )
        frames = {k: bars for k in ("KO", "AAPL", "MSFT", "PG", "JNJ")}
        ledger = Ledger()
        bad_days = days[[-196, -131, -66, -2]]
        baseline = build_breakouts.build_market(frames, "pilot", "us", cash_ledger=Ledger())
        bars["Dividends"] = 0.
        bars.loc[bad_days, "Dividends"] = -1.
        for symbol in frames:
            for stamp in bad_days:
                ledger.add(symbol, stamp.date(), stamp.to_pydatetime().replace(tzinfo=NY), None)
            pending = set()
            self.assertEqual(signal_frame(bars, symbol, "us", ledger, pending=pending)[1], ())
            self.assertEqual(pending, set(bad_days.date))
            self.assertEqual(len(ledger.for_close(symbol, *span(bars), frame=bars)[1]), 4)
            self.assertEqual(metric_frame(bars, symbol, "us", ledger)[1]["status"], "除息未確認")
        actual = build_breakouts.build_market(frames, "pilot", "us", cash_ledger=ledger)
        self.assertEqual(actual["evaluated"], 5)
        self.assertEqual(actual["windows"], baseline["windows"])
        for window in ("1w", "1m"):
            for strategy in ("high20", "high60", "high120", "box20", "ema20"):
                self.assertEqual(actual["windows"][window]["strategies"][strategy]["eligible"], 5)
        self.assertEqual(set(actual["cashDecision"]["unconfirmed"]), set(frames))
        ledger.add("2330.TW", days[-2].date(), days[-2].to_pydatetime().replace(tzinfo=NY), None)
        self.assertEqual(signal_frame(bars, "2330.TW", "tw", ledger)[1], (days[-2],))

    def test_late_unconfirmed_and_superseded_pending_events_are_advisory(self):
        from scripts.analytical_cash_series import Ledger

        ledger = Ledger()
        ledger.add("AAPL", DAY, datetime(2026, 12, 22, 17, tzinfo=NY), None)
        raw = candles(("2026-12-21", "2026-12-22", "2026-12-23"), (25, 24, 23))
        pending = set()
        result, cuts = signal_frame(raw, "AAPL", "us", ledger, pending=pending)
        self.assertIs(result, raw)
        self.assertEqual((cuts, pending), ((), {span(raw)[1]}))
        pending.clear()
        self.assertEqual(ledger.as_traded("AAPL", *span(raw), frame=raw, pending=pending), ({}, []))
        self.assertEqual(pending, {DAY})
        ledger.add("AAPL", DAY, datetime(2026, 12, 23, 9, tzinfo=NY), D(1))
        self.assertEqual(signal_frame(raw, "AAPL", "us", ledger)[1], ())

    def test_collection_abort_cannot_commit_partial_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "us.json"
            marker = p.with_suffix(".ready")
            original = json.dumps(empty()).encode()
            p.write_bytes(original)

            def failure(state, *args):
                state["processed"].append(ACC)
                raise TimeoutError

            with (
                patch.object(collect_us_cash, "PUBLIC", p),
                patch("sys.argv", ["collect", "--ready", str(marker)]),
                patch.object(collect_us_cash, "configured_agent"),
                patch.object(collect_us_cash, "Edgar"),
                patch.object(collect_us_cash, "collect", side_effect=failure),
                patch("builtins.print") as log,
            ):
                collect_us_cash.main()
                self.assertIn("::warning::", log.call_args.args[0])
            self.assertFalse(marker.exists())
            self.assertEqual(p.read_bytes(), original)

    def test_failed_optional_collection_preserves_file_and_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "us.json"
            for content in (b"{", b"{}", json.dumps(empty()).encode()):
                p.write_bytes(content)
                with (
                    patch.object(collect_us_cash, "PUBLIC", p),
                    patch("sys.argv", ["collect"]),
                    patch.object(collect_us_cash, "configured_agent", side_effect=TimeoutError),
                    patch("builtins.print") as log,
                ):
                    collect_us_cash.main()
                    self.assertIn("::warning::", log.call_args.args[0])
                self.assertEqual(p.read_bytes(), content)
        workflow = Path(".github/workflows/market-extras.yml").read_text()
        self.assertLess(workflow.index("id: publish_quotes"), workflow.index("scripts.collect_us_cash"))
        self.assertIn("timeout -k 5s", workflow)
        owners = json.loads(Path(".github/generated-paths.json").read_text())["owners"]
        self.assertNotIn("docs/report/cash-decision/us.json", owners["marketExtras"])
