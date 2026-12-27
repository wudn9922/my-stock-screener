"""Two clean runners, real request budget and real scheduled run() path; no network."""

import io
import json
import sys
import unittest
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas/scripts"), str(ROOT / "tests")]
import filed_quarter_progress as progress
import filed_quarter_queue as queue
import filed_quarter_recovery as recovery
import refresh_filed_quarters as job
import sec_client
import sec_history_heal as history
from test_filed_quarter_recovery import CIK, F, doc, listing, xml


class Reply(io.BytesIO):
    headers = {}


class Rotation(unittest.TestCase):
    def test_recent_then_exactly_remaining_http_and_next_runner_resumes_legacy(self):
        def shifted(s):
            for x, y in (("2027", "2018"), ("2026", "2017"), ("2025", "2016"),
                         ("-26-", "-17-"), ("-25-", "-16-")):
                s = s.replace(x, y)
            return s

        old_list = json.loads(shifted(json.dumps(listing())))
        cols = old_list["filings"]["recent"]
        for k, v in dict(form="8-K", filingDate="2017-12-07", reportDate="2017-12-06",
                         accessionNumber="0001193125-17-100054", primaryDocument="late.htm").items():
            cols[k].append(v)
        old_xml = shifted(xml().decode()).replace(
            "</xbrl>", '<dei:EntityShellCompany contextRef="q">false</dei:EntityShellCompany>'
            '<dei:SecurityExchangeName contextRef="q">NASDAQ</dei:SecurityExchangeName></xbrl>')
        oldacc = shifted(F.accession)
        index = f"https://www.sec.gov/Archives/edgar/data/{CIK}/{oldacc.replace('-', '')}/{oldacc}-index.htm"
        attachment = index.rsplit("/", 1)[0] + "/issuer-20170331.xml"
        exhibit = (f'<table><tr><td>1</td><td>instance</td><td><a href="{attachment}">file</a>'
                   '</td><td>EX-101.INS</td></tr></table>')
        recent_list = listing()
        recent_list["cik"] = str(CIK + 1)
        recent_url = f"https://data.sec.gov/submissions/CIK{CIK + 1:010d}.json"
        old_url = f"https://data.sec.gov/submissions/CIK{CIK:010d}.json"
        recent_xml = F.url(True).replace(f"/{CIK}/", f"/{CIK + 1}/")
        payloads = {recent_url: json.dumps(recent_list), old_url: json.dumps(old_list),
                    recent_xml: xml().decode().replace(f"{CIK:010d}", f"{CIK + 1:010d}"),
                    index: exhibit, attachment: old_xml}
        visits = []

        def fetch(req, timeout):
            visits.append(req.full_url)
            return Reply(payloads[req.full_url].encode())

        def source(used):
            src = job.Source(fetch=fetch, user_agent="Test owner@example.org", sleep=lambda _: None, clock=lambda: 0)
            src.n = used
            return src

        with TemporaryDirectory() as name:
            p = Path(name)
            files = p / "financials"
            files.mkdir()
            (files / "index.json").write_text("{}")
            for k, old in (("ALEG", True), ("ZREC", False)):
                d = doc()
                d["symbol"] = k
                body = json.dumps(d)
                (files / (k + ".json")).write_text(shifted(body) if old else body)
            with ZipFile(p / "archive.zip", "w") as z:
                for cik in (CIK, CIK + 1):
                    z.writestr(f"CIK{cik:010d}.json", json.dumps({"cik": cik, "facts": {}}))
            archive = sec_client.FactsArchive(p / "archive.zip")
            self.addCleanup(archive.members.close)
            mapping = {"ALEG": str(CIK), "ZREC": str(CIK + 1)}
            day = date(2026, 12, 27)
            src = source(13)
            a = job.run(files, archive, mapping, src, day)
            self.assertEqual(src.n, 16)
            self.assertEqual(visits, [recent_url, recent_xml, old_url])
            self.assertEqual((a["budget"], a["quarters"]), (1, 1))
            self.assertIn("legacyResumeV1", json.loads((files / "index.json").read_text())[job.KEY])
            b = job.run(files, archive, mapping, source(0), day)
            self.assertEqual(b["quarters"], 1)
            self.assertEqual(Counter(visits), Counter([recent_url, recent_xml, old_url, index, attachment]))
            content = json.loads((files / "ALEG.json").read_text())
            row = content["quarterly"]["end"].index("2017-03-31")
            self.assertEqual(content["quarterly"]["values"]["revenue"][row], 240424000)
            self.assertEqual(content["quarterly"]["filedQuarter"][row]["source"], attachment)
            self.assertNotIn("legacyResumeV1", json.loads((files / "index.json").read_text())[job.KEY])
            before = {f: f.read_bytes() for f in files.iterdir()}
            c = job.run(files, archive, mapping, source(0), day)
            self.assertEqual(c["changedSymbols"], 0)
            self.assertEqual(before, {f: f.read_bytes() for f in files.iterdir()})
            self.assertEqual(len(visits), 5)

    def test_non_inline_primary_html_and_text_cover_are_allowed_but_remote_paths_are_not(self):
        for name in ("issuer.htm", "issuer.html", "2012_10Q.TXT"):
            self.assertIsNotNone(progress.COVER_FILE.fullmatch(name))
        for name in ("https://other.example/filing.htm", "../old.htm", "issuer.xml", "issuer.txt?raw=1"):
            self.assertIsNone(progress.COVER_FILE.fullmatch(name))

    def test_disappeared_cik_clears_old_pending_in_scheduled_index_without_http(self):
        target = "q:2017-09-30/2018-03-31"
        with TemporaryDirectory() as name:
            root = Path(name)
            entry = {"gaps": {"filing-list-pending": [target]}}
            (root / "index.json").write_text(json.dumps({"usSecGaps": {"items": {"LOST": entry}}}))
            d = doc()
            d["symbol"] = "LOST"
            (root / "LOST.json").write_text(json.dumps(d))
            src = job.Source(fetch=lambda *_: self.fail("no CIK must never contact SEC"),
                             user_agent="Test owner@example.org", sleep=lambda _: None, clock=lambda: 0)
            job.run(root, object(), {}, src, date(2026, 12, 27))
            got = json.loads((root / "index.json").read_bytes())["usSecGaps"]["items"]["LOST"]
            self.assertEqual(got["gaps"], {"unproven": [target]})
            self.assertEqual(src.n, 0)

    def test_old_unproved_absence_is_shown_as_queued_while_the_worker_will_ask_for_it(self):
        d = json.loads(json.dumps(doc()).replace("2025", "2016").replace("2026", "2017"))
        d["symbol"] = "TEST"
        target = next(queue.interval(a, b) for a, b in recovery.holes(d, era="legacy") if recovery.labels(a, b))
        groups = history.verified_gap_groups({"gaps": {"no-filed-period": [target]}}, d)
        self.assertEqual(groups, {"filing-list-pending": [target]})
        d["currency"] = "CNY"      # nobody will ask for it: do not advertise a queue
        self.assertEqual(history.verified_gap_groups({"gaps": {"no-filed-period": [target]}}, d), {"unproven": [target]})

    def test_invalid_cache_never_proves_a_missing_filing(self):
        self.assertEqual(progress.unpack("not a compressed object"), {})
        self.assertEqual(progress.unpack("X" * (progress.MAX_CHECKPOINT + 1)), {})
