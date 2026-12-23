"""Exercise the scheduled producer with a durable cache and separate simulated runs."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_insider_buys_us import ARCHIVES, DAILY_INDEX, LocalBudget, main
from insider_collection import PROGRESS, publish_verified_window, snapshot_progress

END = date(2026, 12, 22)
XML = (Path(__file__).with_name("fixtures") / "sec_ownership" / "form4.xml").read_bytes()
# One known purchase per indexed accession. Strip unrelated sales and late filings
# from the comprehensive parser fixture; those retain their own parser tests.
XML = XML.split(b"</nonDerivativeTransaction>", 1)[0] + b"</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"
HEAD = b"Form Type  Company Name  CIK  Date Filed  File Name\n-----\n"


class PacedFixture:
    user_agent = "Atlas data admin contact@example.com"

    def __init__(self, limit, end):
        self.limit, self.requests, self.urls = limit, 0, []
        self.dates = [end - timedelta(days=i) for i in range(94) if (end - timedelta(days=i)).weekday() < 5
                      and (end - timedelta(days=i)) not in (date(2026, 10, 12), date(2026, 11, 11), date(2026, 11, 26))]
        self.by_id = {self.accession(d, n): d for d in self.dates for n in (1, 2)}

    @staticmethod
    def accession(day, n):
        return f"0001090001-26-{day.month * 1000 + day.day * 10 + n:06d}"

    def get(self, url):
        if url.endswith("index.json"):
            return json.dumps({"directory": {"item": [{"name": f"form.{d:%Y%m%d}.idx"} for d in self.dates
                              if f"QTR{(d.month - 1)//3+1}/" in url]}}).encode()
        self.urls.append(url)
        if self.requests >= self.limit:
            raise LocalBudget("fixture local request budget")
        self.requests += 1
        if url.startswith(DAILY_INDEX):
            d = date.fromisoformat(url.split(".")[-2])
            return HEAD + b"".join(f"4  FIXTURE  1090001  {d:%Y%m%d}  edgar/data/1090001/{self.accession(d, n)}.txt\n".encode()
                                   for n in (1, 2))
        assert url.startswith(ARCHIVES)
        d = self.by_id[url.rsplit("/", 1)[1][:-4]]
        return XML.replace(b"2026-11-24", d.isoformat().encode()).replace(b"2026-11-23", d.isoformat().encode())


class ResumeTest(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.cache, self.report, self.out = (self.root / k for k in ("receipts.sqlite", "report.json", "output"))
        self.roster = self.root / "universe.json"
        self.roster.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))

    def run_day(self, limit, end):
        cli = PacedFixture(limit, end)
        self.out.write_text("")
        with patch("build_insider_buys_us.Client", return_value=cli), patch("build_insider_buys_us.previous_edgar_date", return_value=end), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--cache", str(self.cache), "--universe", str(self.roster), "--report", str(self.report),
                                   "--github-output", str(self.out)]), 0)
        return cli, dict(line.split("=") for line in self.out.read_text().splitlines())

    def test_health_imports_as_package_without_collectors_scripts_path(self):
        # Isolate the console/MEXC package entry point. Other discovery modules add
        # scripts/ to sys.path and can otherwise conceal a missing relative import.
        repo = Path(__file__).resolve().parents[1]
        subprocess.run([sys.executable, "-I", "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); from scripts import build_data_status",
                        str(repo)], check=True, cwd=self.root)

    def test_separate_runs_resume_next_accession_and_only_publish_verified_days(self):
        first, output = self.run_day(56, END)
        self.assertEqual(output, {"progress": "true", "publishable": "false", "complete": "false"})
        self.assertFalse(self.report.exists())
        health = json.loads((self.root / PROGRESS).read_text())
        self.assertLess(health["nextIndexDate"], END.isoformat())
        self.assertEqual(first.urls[-1], f"{ARCHIVES}edgar/data/1090001/{health['nextAccession']}.txt")
        self.assertEqual(health["coveredTradingDays"], 18)  # the half-read day is not covered
        second, output = self.run_day(12, END + timedelta(days=1))
        self.assertEqual(second.urls[0], first.urls[-1])  # exact day/accession despite a new latest day
        self.assertFalse(set(first.urls[:-1]) & set(second.urls))  # no completed file/index fetched twice
        self.assertEqual(output, {"publishable": "true", "complete": "false"})
        report = json.loads(self.report.read_text())
        self.assertTrue(report["incomplete"])
        c = report["coverage"]
        self.assertEqual(report["asOf"], c["through"])
        self.assertEqual(c["through"], "2026-12-23")
        self.assertGreaterEqual(c["coveredTradingDays"], 20)
        self.assertAlmostEqual(c["coverageRatio"], c["coveredTradingDays"] / c["expectedTradingDays"])
        days_in_report = sum(c["from"] <= d.isoformat() <= c["through"] for d in second.dates)
        self.assertEqual(report["stocks"]["EXMP"]["totalAmount"], days_in_report * 2 * 1050)
        # A cold restore cannot downgrade yesterday's output or claim unverified coverage.
        prior = self.report.read_bytes()
        self.cache.unlink()
        _, output = self.run_day(10, END + timedelta(days=1))
        self.assertEqual(output["publishable"], "false")
        self.assertEqual(self.report.read_bytes(), prior)
        # It is possible to finish later, replacing partial coverage with the full report.
        _, output = self.run_day(1000, END + timedelta(days=1))
        self.assertEqual(output, {"publishable": "true", "complete": "true"})
        self.assertNotIn("incomplete", json.loads(self.report.read_text()))
        self.assertEqual(json.loads((self.root / PROGRESS).read_text())["state"], "finished")
        full = self.report.read_bytes()
        self.cache.unlink()
        _, output = self.run_day(66, END + timedelta(days=1))
        self.assertEqual(output["publishable"], "false")
        self.assertEqual(self.report.read_bytes(), full)

    def test_incomplete_day_counts_zero_and_unseen_amendment_blocks_older_purchases(self):
        source, _ = self.run_day(1000, END)
        before = self.report.read_bytes()
        hole = sorted(source.dates)[-5]
        accession = source.accession(hole, 2)
        with sqlite3.connect(self.cache) as db:
            db.execute("DELETE FROM filing WHERE accession = ?", (accession,))
            args = dict(db=db, indices=set(source.dates), target=END)
            _, safe, n = snapshot_progress(**args)
            self.assertNotIn(hole.isoformat(), safe["indexDates"])
            self.assertEqual(safe["coveredTradingDays"], n)
            self.assertGreaterEqual(n, 20)
            # Same absent receipt, but now the SEC index identifies it as a 4/A:
            # all older purchases may be affected. They no longer qualify.
            day_index = json.loads(db.execute("SELECT records FROM day_index WHERE day = ?", (hole.isoformat(),)).fetchone()[0])
            day_index[accession]["form"] = "4/A"
            db.execute("UPDATE day_index SET records = ? WHERE day = ?", (json.dumps(day_index), hole.isoformat()))
            docs, unsafe, _ = snapshot_progress(**args)
            self.assertLess(unsafe["coveredTradingDays"], 5)
            self.assertTrue(all(d["filed"] > hole.isoformat() for d in docs.values()))
            self.assertIsNone(publish_verified_window(db, report=self.report, indices=set(source.dates), expected=END,
                                                      previous=None, symbols={"EXMP"}))
            self.assertEqual(self.report.read_bytes(), before)
            # No newer data is claimed when the latest day isn't fully verified.
            db.execute("DELETE FROM day_index WHERE day = ?", (END.isoformat(),))
            self.assertLess(snapshot_progress(**args)[1]["through"], END.isoformat())

    def test_expired_cursor_does_not_fetch_an_out_of_window_filing(self):
        first, _ = self.run_day(2, END)
        # More than the entire 94-day rolling window has elapsed.
        later, output = self.run_day(2, date(2027, 4, 6))
        self.assertEqual(output["publishable"], "false")
        self.assertNotIn(first.urls[-1], later.urls)
        self.assertTrue(any("20270406" in url for url in later.urls))
