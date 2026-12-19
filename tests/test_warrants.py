from collections import defaultdict
from contextlib import chdir, redirect_stderr
from datetime import date, datetime
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts import build_warrants as w


SESSION = date(2026, 11, 26)
AS_OF = {"TWSE": "2026-11-25", "TPEx": "2026-11-25"}
INDEX = {"entries": [
    {"ticker": "2454", "symbol": "2454.TW", "name": "聯發科"},
    {"ticker": "3526", "symbol": "3526.TWO", "name": "凡甲"},
    {"ticker": "00635U", "symbol": "00635U.TW", "name": "期元大S&amp;P黃金(原名：元大S&amp;P黃金)"},
]}
TWSE = {
    "出表日期": "1151125", "權證代號": "066186", "權證簡稱": "聯發科元大64購06",
    "權證類型": "認購", "標的證券/指數": "聯發科", "最後交易日": "1160401", "履約截止日": "1160407",
    "最新履約價格(元)/履約指數": "4,279.4300", "最新標的履約配發數量(每仟單位權證)": "1.00",
}
EARLY = {
    "出表日期": "1151125", "權證代號": "72984U", "權證簡稱": "凡甲國票61售01",
    "權證類型": "認售", "標的證券/指數": "凡甲", "最後交易日": "1151126", "履約截止日": "1151130",
    "最新履約價格(元)/履約指數": "250.0000", "最新標的履約配發數量(每仟單位權證)": "20.00",
    "備註": "權證提前到期終止上櫃",
}
ISSUES = {
    "72984U": {"Date": "1151125", "Code": "72984U", "Name": EARLY["權證簡稱"],
              "ListedDate": "20260729", "ExpiryDate": "20270128", "UnderlyingStockCode": "3526",
              "LatestExercisePrice": "250", "Latest ExerciseRatio": "0.02"},
}
ISSUER = "元大證券股份有限公司"
ISSUER_SELECTOR_URL = f"{w.MOPS}/t110sb02"
ISSUER_SELECTOR = f'<select name="co_id"><option value="9800">{ISSUER}</option></select>'.encode()


def tls_alert(reason):
    exc = ssl.SSLError(ssl.SSL_ERROR_SSL, reason)
    exc.reason = reason
    return URLError(exc)


class WarrantTests(unittest.TestCase):
    def test_exchange_retry_525_timeout_then_success_and_no_429_retry(self):
        for url in (*w.MASTERS.values(), w.ISSUE_URL):
            with self.subTest(url=url):
                errors = [HTTPError(url, 525, "unavailable", {}, None), TimeoutError(), "healthy"]
                fake = Mock(side_effect=errors)
                pause = Mock()
                self.assertEqual(w.tpex_read(fake, url, wait=pause, allow_twse=True), "healthy")
                self.assertEqual([c.args for c in pause.call_args_list], [(2,), (5,)])
                fake = Mock(side_effect=HTTPError(url, 429, "rate limited", {}, None))
                with self.assertRaises(HTTPError):
                    w.tpex_read(fake, url, wait=Mock(), allow_twse=True)
                fake.assert_called_once()

    def test_failed_release_never_treats_incomplete_or_expired_files_as_success(self):
        empty = {}
        incomplete = {"2454.TW": [{"market": "TWSE", "name": "listed", "code": "066186",
                                    "lastTradingDate": "2099-01-01", "expiryDate": "2099-01-02"}]}
        expired = {"2454.TW": [{"market": market, "name": "expired", "code": code,
                               "lastTradingDate": "2023-01-01", "expiryDate": "2023-01-02"}
                              for market, code in (("TWSE", "066186"), ("TPEx", "72984U"))]}
        for prior in (empty, incomplete, expired):
            with self.subTest(prior=prior), TemporaryDirectory() as directory:
                output = Path(directory)
                for symbol, rows in prior.items():
                    (output / f"{symbol}.json").write_text(json.dumps(
                        {"version": 1, "underlying": symbol, "asOf": AS_OF, "warrants": rows}))
                before = {path.name: path.read_bytes() for path in output.iterdir()}
                error = StringIO()
                with (patch.object(w, "fetch", side_effect=TimeoutError),
                      patch.object(w, "sleep"), redirect_stderr(error)):
                    with self.assertRaises(TimeoutError):
                        w.main(["--output", str(output)])
                self.assertEqual({path.name: path.read_bytes() for path in output.iterdir()}, before)
                self.assertIn("TWSE warrant master unavailable", error.getvalue())
                self.assertIn("no publication or delivery receipt", error.getvalue())

    def test_official_failure_identifies_market_and_stage_without_using_response_text(self):
        for stage, url in (("master", w.MASTERS["TPEx"]), ("new listings", w.ISSUE_URL)):
            with self.subTest(stage=stage):
                stderr = StringIO()
                with (patch.object(w, "fetch", side_effect=TimeoutError("source detail not for status logs")) as fetch,
                      patch.object(w, "sleep") as pause, redirect_stderr(stderr)):
                    with self.assertRaises(TimeoutError):
                        w.official_warrant_release(url, "TPEx", stage)
                self.assertEqual(fetch.call_count, 3)
                self.assertEqual([c.args for c in pause.call_args_list], [(2,), (5,)])
                self.assertIn(f"TPEx warrant {stage} unavailable", stderr.getvalue())
                self.assertNotIn("source detail", stderr.getvalue())

    def test_held_catalogue_requires_recent_pinned_official_commit_and_live_trading_terms(self):
        with TemporaryDirectory() as directory, chdir(directory):
            w.git("init", "-q")
            stamp = "2026-11-25T09:00:00Z"
            identity = {**os.environ, "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "test@example.test",
                        "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "test@example.test",
                        "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
            output = w.OUTPUT
            output.mkdir(parents=True)
            git_dir = Path(w.git("rev-parse", "--absolute-git-dir").decode().strip())
            state_file = git_dir / "generated-state.json"
            terms = [
                {"market": m, "code": f"{i:06d}", "name": f"Synthetic {m} {i}", "type": "call",
                 "symbol": f"{i:06d}." + ("TW" if m == "TWSE" else "TWO"),
                 "lastTradingDate": "2026-12-30", "expiryDate": "2026-12-31"}
                for m in w.MASTERS for i in range(w.MIN_WARRANTS)
            ]
            path = output / "2454.TW.json"

            def set_publication(rows, subject="Regenerate warrants outputs"):
                path.write_text(json.dumps({"version": 1, "underlying": path.stem, "asOf": AS_OF, "warrants": rows}))
                w.git("add", "--", path.as_posix())
                w.git("commit", "-qm", subject, "--allow-empty", env=identity)
                tip = w.git("rev-parse", "HEAD").decode().strip()
                state_file.write_text(json.dumps({"generated": tip, "main": tip}))
                return tip[:12]

            proof = set_publication(terms)
            self.assertEqual(w.verified_previous_catalogue(output, SESSION), proof)
            self.assertIsNone(w.verified_previous_catalogue(output, date(2026, 12, 10)))
            original = path.read_bytes()
            actions_output = Path("actions-output")
            with (patch.dict(os.environ, {"GITHUB_OUTPUT": str(actions_output)}),
                  patch.object(w, "fetch", side_effect=TimeoutError), patch.object(w, "sleep"),
                  patch.object(w, "datetime", wraps=w.datetime) as clock):
                clock.now.return_value = datetime.fromisoformat("2026-11-26T15:00:00+08:00")
                w.main(["--allow-verified-hold"])
            self.assertEqual(actions_output.read_text(), "retained=true\n")
            self.assertEqual(path.read_bytes(), original)
            path.write_bytes(original + b" ")
            self.assertIsNone(w.verified_previous_catalogue(output, SESSION))
            set_publication([{**terms[0], "name": "Changed without a verified publication"}, *terms[1:]],
                            "Copy old outputs (not verified official publication)")
            self.assertIsNone(w.verified_previous_catalogue(output, SESSION))
            set_publication(terms[:-1])
            self.assertIsNone(w.verified_previous_catalogue(output, SESSION))
            set_publication([{**row, "lastTradingDate": "2026-11-24"} for row in terms])
            self.assertIsNone(w.verified_previous_catalogue(output, SESSION))
            actions_output.unlink()
            expired = path.read_bytes()
            with (patch.dict(os.environ, {"GITHUB_OUTPUT": str(actions_output)}),
                  patch.object(w, "fetch", side_effect=TimeoutError), patch.object(w, "sleep"),
                  patch.object(w, "datetime", wraps=w.datetime) as clock):
                clock.now.return_value = datetime.fromisoformat("2026-11-26T15:00:00+08:00")
                with self.assertRaises(TimeoutError):
                    w.main(["--allow-verified-hold"])
            self.assertFalse(actions_output.exists())
            self.assertEqual(path.read_bytes(), expired)
            set_publication([{**row, "lastTradingDate": "2026-13-01"} for row in terms])
            self.assertIsNone(w.verified_previous_catalogue(output, SESSION))

    def test_workflow_exposes_held_without_publishing_or_receipting(self):
        # The monitoring consumer reads the persisted Actions step name and
        # outcome, not a generic successful workflow conclusion or raw logs.
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/warrant-data.yml").read_text()
        held, publish, receipt = (
            "Warrant catalogue held (official source unavailable)",
            "Publish the warrant-owned files",
            "Scheduled delivery receipt",
        )
        marker = workflow.split(held, 1)[1].split(publish, 1)[0]
        writer = workflow.split(publish, 1)[1].split(receipt, 1)[0]
        receipt_step = workflow.split(receipt, 1)[1].split("notify-system-failure:", 1)[0]
        self.assertIn("if: steps.build_warrants.outputs.retained == 'true'", marker)
        self.assertIn("if: steps.build_warrants.outputs.retained != 'true'", writer)
        self.assertIn("steps.publish_warrants.outcome == 'success'", receipt_step)

    def test_listed_otc_terms_and_early_expiry(self):
        self.assertEqual(w.parse_master([TWSE], "TWSE", SESSION)[0], "2026-11-25")
        listed = w.parse_master([TWSE], "TWSE", SESSION)[1]
        otc = w.parse_master([EARLY], "TPEx", SESSION)[1]
        lookup = {("066186", TWSE["權證簡稱"]): {ISSUER}}
        docs, unmapped = w.documents(listed + otc, AS_OF, SESSION, ISSUES, w.Underlyings(INDEX), lookup, {})
        self.assertFalse(unmapped)
        self.assertEqual(docs["2454.TW"], {
            "version": 1, "underlying": "2454.TW", "asOf": AS_OF,
            "warrants": [{
                "code": "066186", "symbol": "066186.TW", "name": TWSE["權證簡稱"], "type": "call",
                "strikePrice": 4279.43, "exerciseRatio": 0.001, "expiryDate": "2027-04-07",
                "lastTradingDate": "2027-04-01", "issuer": ISSUER, "market": "TWSE",
            }],
        })
        rows = docs["3526.TWO"]["warrants"]
        self.assertEqual(rows[0]["expiryDate"], "2026-11-30")
        self.assertEqual(rows[0]["lastTradingDate"], "2026-11-26")
        self.assertEqual(rows[0]["exerciseRatio"], 0.02)
        self.assertEqual(rows[0]["type"], "put")
        self.assertIsNone(rows[0]["issuer"])
        later = w.parse_master([EARLY, TWSE], "TPEx", date(2026, 11, 27))[1]
        self.assertNotIn("72984U", [item.code for item in later])

    def test_missing_terms_stay_null_while_malformed_terms_fail(self):
        values = {"最新履約價格(元)/履約指數": " - ", "最新標的履約配發數量(每仟單位權證)": "0"}
        _, (row,) = w.parse_master([{**TWSE, **values}], "TWSE", SESSION)
        self.assertIsNone(row.strike_price)
        self.assertIsNone(row.exercise_ratio)
        for invalid in ("NaN", "-1", "1,00", "Infinity"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                w.positive_decimal(invalid)

    def test_invalid_exchange_response_is_rejected_before_output(self):
        for payload in (None, [], {}, ["oops"], [TWSE, TWSE],
                        [{**TWSE, "出表日期": "1151127"}],
                        [{**TWSE, "最後交易日": "1160408"}],
                        [{**TWSE, "履約截止日": "1160230"}],
                        [{**TWSE, "權證代號": "../066186"}]):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                w.parse_master(payload, "TWSE", SESSION)

    def test_issue_listed_date_and_direct_code(self):
        _, otc = w.parse_master([EARLY], "TPEx", SESSION)
        future = {"72984U": {**ISSUES["72984U"], "ListedDate": "20261127"}}
        docs, _ = w.documents(otc, AS_OF, SESSION, future, w.Underlyings(INDEX), {}, {})
        self.assertEqual(docs, {})
        names = w.Underlyings(INDEX)
        self.assertEqual(names.resolve("期元大S&P黃金"), "00635U.TW")
        self.assertEqual(names.resolve("臺股指數", "IX0001"), "^TWII")
        self.assertEqual(names.resolve("電子類", "IX0007"), "IX0007")
        names.names["同名"] = {"2454.TW", "3526.TWO"}
        self.assertIsNone(names.resolve("同名"))
        self.assertEqual(names.resolve("同名", "3526"), "3526.TWO")

    def test_official_otc_daily_list_can_confirm_an_etf_venue(self):
        names = w.Underlyings(INDEX)
        names.add_official_directory([
            {"SecuritiesCompanyCode": "00679B", "CompanyName": "元大美債20年"},
            {"SecuritiesCompanyCode": "714060", "CompanyName": "群聯富邦65購05"},
        ], "TWO", "SecuritiesCompanyCode", "CompanyName", {"元大美債20年"})
        self.assertEqual(names.resolve("元大美債20年", "00679B"), "00679B.TWO")
        self.assertIsNone(names.resolve("群聯富邦65購05", "714060"))

    def test_mops_selector_identity_and_abnormal_pages(self):
        body = f"""<html>
          <select name="co_id"><option value="9800" selected="selected">{ISSUER}</option></select>
          <select name="warrant_class"><option value="1" selected>認購權證</option></select>
          <select name="warrant_id"><option></option><option value="066186">{TWSE['權證簡稱']}</option></select>
          <select name="stock_no"><option value="2454">聯發科</option></select>
          </html>"""
        self.assertEqual(w.parse_issuer_names(body), {"9800": ISSUER})
        self.assertEqual(w.parse_issuer_options(body, "9800", "1"),
                         ([("066186", TWSE["權證簡稱"])], [("2454", "聯發科")]))
        for raw, code in [(body, "9600"), (body[:-8], "9800"), ("<html>Service unavailable</html>", "9800")]:
            with self.subTest(code=code), self.assertRaises(ValueError):
                w.parse_issuer_options(raw, code, "1")

    def test_issuer_selector_retries_only_the_same_get_after_transport_error(self):
        for exc in (tls_alert("SSLV3_ALERT_HANDSHAKE_FAILURE"), TimeoutError(),
                    URLError(ConnectionResetError()), URLError(socket.gaierror(socket.EAI_AGAIN, "temporary"))):
            with self.subTest(exc=exc):
                opener = Mock()
                opener.open.side_effect = [exc, BytesIO(ISSUER_SELECTOR)]
                with patch.object(w, "build_opener", return_value=opener), patch.object(w, "sleep") as wait:
                    self.assertEqual(w.fetch_issuer_names(), {"9800": ISSUER})
                self.assertEqual([(args[0].get_method(), args[0].full_url) for args, _ in opener.open.call_args_list],
                                 [("GET", ISSUER_SELECTOR_URL)] * 2)
                wait.assert_called_once_with(10)

    def test_issuer_selector_stops_after_one_retry(self):
        with patch.object(w, "fetch", side_effect=TimeoutError) as fetch, patch.object(w, "sleep") as wait:
            with self.assertRaises(TimeoutError):
                w.fetch_issuer_names()
        self.assertEqual(fetch.call_count, 2)
        wait.assert_called_once_with(10)

    def test_issuer_selector_never_retries_http_cert_or_invalid_body(self):
        outcomes = [
            (HTTPError(ISSUER_SELECTOR_URL, 503, "unavailable", {}, None), HTTPError),
            (URLError(ssl.SSLCertVerificationError("certificate verify failed")), URLError),
            (tls_alert("WRONG_VERSION_NUMBER"), URLError),
            (BytesIO(b""), ValueError),
            (BytesIO(b"x" * 1_000_001), ValueError),
            (BytesIO(b"<html>FOR SECURITY REASONS</html>"), ValueError),
        ]
        for response, error in outcomes:
            with self.subTest(response=response):
                opener = Mock()
                opener.open.side_effect = [response]
                with patch.object(w, "build_opener", return_value=opener), patch.object(w, "sleep") as wait:
                    with self.assertRaises(error):
                        w.fetch_issuer_names()
                opener.open.assert_called_once()
                wait.assert_not_called()

    def test_mops_detail_uses_issuer_and_not_the_appointed_broker(self):
        body = f"""<table><tr><td>權證代號</td><td>066186</td></tr>
          <tr><td>申請機構名稱</td><td>{ISSUER}</td></tr>
          <tr><td>發行人委任證券商</td><td>別家證券</td></tr></table>
          <table><tr><td>標的代號</td><td>中/英文名稱</td></tr>
          <tr><td>2454</td><td>聯發科</td></tr></table>"""
        self.assertEqual(w.parse_detail(body, "066186", "聯發科"), (ISSUER, "2454"))
        self.assertEqual(w.parse_detail(body, "066186", "另一檔"), (ISSUER, None))
        with self.assertRaises(ValueError):
            w.parse_detail(body, "066187", "聯發科")

    def test_reuses_only_the_same_official_warrant_and_rejects_regressive_snapshots(self):
        _, listed = w.parse_master([TWSE], "TWSE", SESSION)
        with TemporaryDirectory() as temp:
            target = Path(temp) / "warrants"
            lookup = defaultdict(set, {("066186", TWSE["權證簡稱"]): {ISSUER}})
            docs, _ = w.documents(listed, AS_OF, SESSION, ISSUES, w.Underlyings(INDEX), lookup, {})
            w.write_documents(target, docs)
            previous = w.read_previous(target, AS_OF)
            rebuilt, _ = w.documents(listed, AS_OF, SESSION, ISSUES, w.Underlyings(INDEX), {}, previous)
            self.assertEqual(rebuilt, docs)
            ambiguous = {("066186", TWSE["權證簡稱"]): {ISSUER, "另一發行商"}}
            unknown, _ = w.documents(listed, AS_OF, SESSION, ISSUES, w.Underlyings(INDEX), ambiguous, previous)
            self.assertIsNone(unknown["2454.TW"]["warrants"][0]["issuer"])
            with self.assertRaisesRegex(ValueError, "move backwards"):
                w.read_previous(target, {"TWSE": "2026-11-24", "TPEx": AS_OF["TPEx"]})
            with self.assertRaises(ValueError):
                w.write_documents(target, {})
            self.assertEqual(json.loads((target / "2454.TW.json").read_text()), docs["2454.TW"])
            w.write_documents(target, {"3526.TWO": {"version": 1, "underlying": "3526.TWO", "asOf": AS_OF, "warrants": []}}, retired={"2454.TW"})
            self.assertEqual([p.name for p in target.iterdir()], ["3526.TWO.json"])

    def test_rejects_oversized_upstream_body(self):
        opener = type("Opener", (), {"open": lambda _self, *_args, **_kwargs: BytesIO(b"123")})()
        with patch.object(w, "build_opener", return_value=opener), self.assertRaises(ValueError):
            w.fetch(w.MASTERS["TWSE"], max_bytes=2)

    def test_generated_storage_owns_the_per_underlying_reports(self):
        config = json.loads(Path(".github/generated-paths.json").read_text())
        self.assertEqual(config["owners"]["warrants"], ["docs/report/warrants/*.json"])
        self.assertNotIn("warrants", config["records"])

    def test_publication_retains_active_market_codes_and_allows_expiry(self):
        from scripts.output_guard import OutputRejected
        def doc(symbol, market, codes, expiry="2027-04-07"):
            return {"version": 1, "underlying": symbol, "asOf": AS_OF,
                    "warrants": [{"market": market, "code": code, "expiryDate": expiry} for code in codes]}
        codes = [f"{i:06d}" for i in range(20)]
        old = {"2454.TW": doc("2454.TW", "TWSE", codes), "3526.TWO": doc("3526.TWO", "TPEx", codes),
               "00635U.TW": doc("00635U.TW", "TWSE", ["999999"], "2026-11-25")}
        with TemporaryDirectory() as temp:
            target = Path(temp) / "warrants"
            w.write_documents(target, old)
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            for bad in ({}, {"2454.TW": doc("2454.TW", "TWSE", codes[:16]), "3526.TWO": old["3526.TWO"]},
                        {"2454.TW": doc("2454.TW", "TWSE", codes[:16] + ["123456"]), "3526.TWO": old["3526.TWO"]},
                        {"2454.TW": doc("2454.TW", "TWSE", codes + [codes[0]]), "3526.TWO": old["3526.TWO"]}):
                with self.subTest(bad=bad), self.assertRaises(OutputRejected):
                    w.publish_documents(target, bad, AS_OF, SESSION)
                self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, before)
            good = {"2454.TW": doc("2454.TW", "TWSE", codes[:17]), "3526.TWO": old["3526.TWO"]}
            w.publish_documents(target, good, AS_OF, SESSION)
            self.assertEqual({p.stem for p in target.iterdir()}, set(good))
            self.assertEqual(len(json.loads((target / "2454.TW.json").read_text())["warrants"]), 17)

    def test_retirement_does_not_discard_an_entire_underlying_despite_market_guard_pass(self):
        from scripts.output_guard import OutputRejected
        def doc(symbol, market, codes, expiry="2027-04-07"):
            return {"version": 1, "underlying": symbol, "asOf": AS_OF,
                    "warrants": [{"market": market, "code": c, "expiryDate": expiry} for c in codes]}
        active = {s: doc(s, market, [f"{i:06d}" for i in range(20)])
                  for s, market in (("2454.TW", "TWSE"), ("3526.TWO", "TPEx"))}
        old = {**active,
               "2330.TW": doc("2330.TW", "TWSE", ["999993"]),  # missing but unexpired
               "0050.TW": doc("0050.TW", "TWSE", ["999994"], "2026-11-25"),
               "0056.TW": doc("0056.TW", "TWSE", ["999995"]),  # remapped below
               "00878.TW": doc("00878.TW", "TWSE", ["999991", "999992"])}  # partly remapped
        with TemporaryDirectory() as temp:
            target = Path(temp) / "warrants"
            w.write_documents(target, old)
            (target / "foreign.json").write_text("unowned artifact")
            private = Path(temp) / "outside.json"
            private.write_text("outside owner")
            (target / "006208.TW.json").symlink_to(private)
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            with self.assertRaises(OutputRejected):
                w.publish_documents(target, active, {"TWSE": AS_OF["TWSE"]}, SESSION)
            with self.assertRaises(OutputRejected):
                w.publish_documents(target, {}, AS_OF, SESSION)
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, before)
            current = {**active, "00679B.TW": doc("00679B.TW", "TWSE", ["999995", "999992"])}
            self.assertEqual(w.publish_documents(target, current, AS_OF, SESSION), {"0050.TW", "0056.TW"})
            self.assertEqual((target / "2330.TW.json").read_bytes(), before["2330.TW.json"])
            self.assertEqual((target / "foreign.json").read_bytes(), before["foreign.json"])
            self.assertTrue((target / "006208.TW.json").is_symlink())
            self.assertEqual(private.read_text(), "outside owner")
            remaining = json.loads((target / "00878.TW.json").read_text())
            self.assertEqual(remaining, doc("00878.TW", "TWSE", ["999991"]))
            self.assertEqual(w.publish_documents(target, current, AS_OF, SESSION), set())
            self.assertEqual(json.loads((target / "00878.TW.json").read_text()), remaining)

    def test_terms_that_left_both_masters_are_retired_before_expiry(self):
        from scripts.output_guard import OutputRejected
        def doc(symbol, market, codes, expiry="2027-04-07"):
            return {"version": 1, "underlying": symbol, "asOf": AS_OF,
                    "warrants": [{"market": market, "code": c, "expiryDate": expiry} for c in codes]}
        active = {s: doc(s, market, [f"{i:06d}" for i in range(20)])
                  for s, market in (("2454.TW", "TWSE"), ("3526.TWO", "TPEx"))}
        listed = {(d["warrants"][0]["market"], r["code"]) for d in active.values() for r in d["warrants"]}
        listed.add(("TWSE", "999992"))  # still listed, underlying temporarily unresolved
        old = {**active, "2330.TW": doc("2330.TW", "TWSE", ["999993"]),  # knocked out
               "00878.TW": doc("00878.TW", "TWSE", ["999992", "999991"])}  # one listed, one gone
        with TemporaryDirectory() as temp:
            target = Path(temp) / "warrants"
            w.write_documents(target, old)
            self.assertEqual(w.publish_documents(target, active, AS_OF, SESSION, listed), {"2330.TW"})
            self.assertEqual(json.loads((target / "00878.TW.json").read_text()), doc("00878.TW", "TWSE", ["999992"]))
            broken = doc("0056.TW", "TWSE", ["999990"])
            broken["asOf"] = {**AS_OF, "TWSE": None}
            (target / "0056.TW.json").write_text(json.dumps(broken))
            with self.assertRaises(OutputRejected):
                w.publish_documents(target, active, AS_OF, SESSION, listed)
            with self.assertRaisesRegex(ValueError, "Invalid previous warrant file"):
                w.read_previous(target, AS_OF)
            broken["asOf"], broken["warrants"][0]["expiryDate"] = AS_OF, "2027-13-01"
            (target / "0056.TW.json").write_text(json.dumps(broken))
            with self.assertRaises(OutputRejected):
                w.publish_documents(target, active, AS_OF, SESSION, listed)

    def test_unmapped_counts_warrants_not_names(self):
        from dataclasses import replace
        _, listed = w.parse_master([TWSE], "TWSE", SESSION)
        unknown = replace(listed[0], underlying_name="unknown")
        skipped = defaultdict(int)
        docs, names = w.documents([unknown, replace(unknown, code="066187")], AS_OF, SESSION, {}, w.Underlyings(INDEX), {}, {}, skipped=skipped)
        self.assertEqual(docs, {})
        self.assertEqual(names, ["unknown"])
        self.assertEqual(skipped["TWSE"], 2)
