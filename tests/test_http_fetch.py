"""No live calls: shared HTTP policy and the three migrated public GET adapters."""
from contextlib import closing
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from scripts import http_fetch


URL = "https://example.test/data"


def status_error(code):
    return HTTPError(URL, code, "test status", {}, BytesIO(b"error"))


class BoundedGetTests(unittest.TestCase):
    def test_preserves_bytes_get_headers_timeout_and_exact_limit(self):
        raw = b"\xef\xbb\xbf\xffa"
        stream = BytesIO(raw)
        with patch.object(stream, "read", wraps=stream.read) as read:
            opener = Mock(return_value=closing(stream))
            self.assertEqual(http_fetch.get_bytes(URL, timeout=12, max_bytes=len(raw),
                user_agent="Atlas fixture", headers={"user-agent": "superseded", "Accept": "text/plain"},
                opener=opener), raw)
        req = opener.call_args.args[0]
        self.assertEqual((req.full_url, req.get_method()), (URL, "GET"))
        self.assertIsNone(req.data)
        self.assertEqual(req.header_items(), [("Accept", "text/plain"), ("User-agent", "Atlas fixture")])
        self.assertEqual(opener.call_args.kwargs, {"timeout": 12})
        read.assert_called_once_with(len(raw) + 1)
        self.assertTrue(stream.closed)

    def test_rejects_oversize_without_retry_and_rejects_truncated_length(self):
        opener = Mock(side_effect=lambda *args, **kwargs: BytesIO(b"abcdef"))
        with self.assertRaises(http_fetch.ResponseTooLarge):
            http_fetch.get_bytes(URL, timeout=1, max_bytes=5, retries=2, opener=opener)
        self.assertEqual(opener.call_count, 1)

        # A bounded http.client read can silently return b'{}' on a truncated
        # response; the original unbounded consumer would reject it.
        wire = b"HTTP/1.1 200 OK\r\nContent-Length: 8\r\n\r\n{}"
        response = HTTPResponse(Mock(**{"makefile.return_value": BytesIO(wire)}))
        response.begin()
        with self.assertRaises(IncompleteRead) as caught:
            http_fetch.get_bytes(URL, timeout=1, max_bytes=16, opener=Mock(return_value=response))
        self.assertEqual((caught.exception.partial, caught.exception.expected), (b"{}", 6))

    def test_retries_only_opted_in_transient_errors_and_preserves_last_error(self):
        first = status_error(503)
        timeout = URLError(TimeoutError())
        opener = Mock(side_effect=[first, timeout, BytesIO(b"ok")])
        sleep = Mock()
        self.assertEqual(http_fetch.get_bytes(URL, timeout=2, max_bytes=20, retries=2,
                                             opener=opener, sleep=sleep), b"ok")
        self.assertTrue(first.fp.closed)
        self.assertEqual(opener.call_count, 3)
        self.assertEqual([item.args for item in sleep.call_args_list], [(0.25,), (0.5,)])
        errors = [
            (status_error(429), 2), (status_error(403), 2), (status_error(404), 2),
            (status_error(503), 0), (URLError(ssl.SSLCertVerificationError()), 2),
            (URLError(socket.gaierror(socket.EAI_NONAME, "permanent")), 2),
        ]
        for error, retries in errors:
            with self.subTest(error=error, retries=retries):
                opener.reset_mock()
                sleep.reset_mock()
                opener.side_effect = error
                with self.assertRaises(type(error)) as caught:
                    http_fetch.get_bytes(URL, timeout=2, max_bytes=20, retries=retries,
                                         opener=opener, sleep=sleep)
                self.assertIs(caught.exception, error)
                opener.assert_called_once()
                sleep.assert_not_called()
                if isinstance(error, HTTPError):
                    error.close()

    def test_invalid_limits_and_retries_make_no_requests(self):
        opener = Mock()
        for bad in ({"timeout": float("inf")}, {"timeout": 0}, {"max_bytes": 0}, {"retries": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                http_fetch.get_bytes(URL, opener=opener, **({"timeout": 2, "max_bytes": 100} | bad))
        opener.assert_not_called()


class PublicGetAdaptersTests(unittest.TestCase):
    def test_official_daily_preserves_url_agent_bom_json_and_cache(self):
        import kline_integrity as integrity

        integrity._official_payload.cache_clear()
        self.addCleanup(integrity._official_payload.cache_clear)
        for market, host, query_day in (("TW", "www.twse.com.tw", "20261202"),
                                        ("TWO", "www.tpex.org.tw", "2026/12/02")):
            fixture = {"date": query_day, "name": "臺股"}
            body = json.dumps(fixture, ensure_ascii=False).encode("utf-8-sig")
            with patch("urllib.request.urlopen", return_value=BytesIO(body)) as network, \
                    patch.object(integrity, "utcnow", return_value="fixture-clock"):
                row, url, fetched = integrity._official_payload(market, "2026-12-02")
                self.assertEqual((row, fetched), (fixture, "fixture-clock"))
                self.assertEqual(urlsplit(url).hostname, host)
                self.assertEqual(parse_qs(urlsplit(url).query)["date"], [query_day])
                req = network.call_args.args[0]
                self.assertEqual((req.full_url, req.get_header("User-agent")), (url, "Mozilla/5.0"))
                self.assertEqual(network.call_args.kwargs, {"timeout": 30})
                self.assertEqual(integrity._official_payload(market, "2026-12-02"), (row, url, fetched))
                network.assert_called_once()

    def test_nasdaq_listing_preserves_decode_and_default_agent(self):
        from scripts.breadth_signals import calibrate

        nasdaq = b"Symbol|Security Name|Test Issue|ETF|NextShares\nZOZO|Z\xff Inc|N|N|N\n"
        other = b"ACT Symbol|Security Name|Exchange|ETF|Test Issue\nXYXY|X Inc|N|N|N\n"
        with patch("urllib.request.urlopen", side_effect=[BytesIO(nasdaq), BytesIO(other)]) as network:
            self.assertEqual(calibrate.site_universe(), ["XYXY", "ZOZO"])
        self.assertEqual([item.args[0].full_url for item in network.call_args_list], list(calibrate.NASDAQ_URLS))
        for call in network.call_args_list:
            self.assertEqual(call.kwargs, {"timeout": 60})
            self.assertIsNone(call.args[0].get_header("User-agent"))

    def test_tpex_monthly_preserves_raw_bytes_query_headers_and_parsing(self):
        import pandas as pd
        from scripts import backfill_ohlcv
        import tpex_otc

        sources = [b'\xef\xbb\xbf{"part":"index"}\r\n', b'\xef\xbb\xbf{"part":"volume"}\n']
        frame = pd.DataFrame({"Open": [20.0], "High": [23.0], "Low": [19.0], "Close": [22.0]},
                             index=pd.DatetimeIndex(["2026-12-02"]))
        with tempfile.TemporaryDirectory() as tmp, patch.object(backfill_ohlcv, "ROOT", Path(tmp)), \
                patch("urllib.request.urlopen", side_effect=[BytesIO(raw) for raw in sources]) as network, \
                patch.object(tpex_otc, "parse_tpex_index_payload", return_value=frame.copy()) as index, \
                patch.object(tpex_otc, "parse_tpex_trading_payload",
                             return_value=pd.Series([123.0], index=frame.index)) as volume, \
                patch.object(backfill_ohlcv.time, "sleep") as pacing:
            cache = Path(tmp)
            rows, evidence, _ = backfill_ohlcv.tpex("2026-12-01", "2026-12-03", cache)
            self.assertEqual(rows, [{"Date": "2026-12-02", "Open": 20.0, "High": 23.0,
                                     "Low": 19.0, "Close": 22.0, "Volume": 123.0}])
            self.assertEqual(evidence, "./tpex-*")
            for name, body in zip(("index", "volume"), sources, strict=False):
                self.assertEqual((cache / f"tpex-2026-12-{name}.json").read_bytes(), body)
            index.assert_called_once_with({"part": "index"})
            volume.assert_called_once_with({"part": "volume"})
            pacing.assert_called_once_with(tpex_otc.TPEX_REQUEST_DELAY)
            self.assertEqual(len(network.call_args_list), 2)
            for call in network.call_args_list:
                self.assertEqual(call.kwargs, {"timeout": 20})
                self.assertEqual(dict(call.args[0].header_items()),
                                 {key.capitalize(): value for key, value in tpex_otc.TPEX_HTTP_HEADERS.items()})
            urls = [call.args[0].full_url for call in network.call_args_list]
            self.assertEqual(parse_qs(urlsplit(urls[0]).query), {"l": ["zh-tw"], "d": ["115/12"], "o": ["json"]})
            self.assertEqual(parse_qs(urlsplit(urls[1]).query), {"date": ["2026/12/01"], "response": ["json"]})
            self.assertEqual(backfill_ohlcv.tpex("2026-12-01", "2026-12-03", cache)[0], rows)
            self.assertEqual(network.call_count, 2)
