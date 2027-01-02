"""Public-source FX series, release cutoffs, atomic handoff and deployment isolation."""
import copy
import csv
from datetime import date, datetime, timezone
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from scripts import generated_branch
from scripts import research_monthly_fx as fx
from scripts import research_publish

ROOT = Path(__file__).resolve().parents[1]
CLOCK = datetime(2027, 1, 2, tzinfo=timezone.utc)


def zipped(name, data):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(name, data)
    return stream.getvalue()


def fixture(folder):
    ecb = io.StringIO()
    currencies = sorted((fx.ECB_CODES - {"EUR"}) | {"USD"})
    table = csv.DictWriter(ecb, fieldnames=["Date", *currencies])
    table.writeheader()
    for day, usd, yen in [("2026-03-02", 2, 100), ("2026-03-31", 1, 200),
                          ("2026-12-31", 1, 120), ("2027-01-01", 5, 100)]:
        table.writerow({**dict.fromkeys(currencies, 2), "USD": usd, "JPY": yen, "Date": day})
    (folder / "ecb.zip").write_bytes(zipped("eurofxref-hist.csv", ecb.getvalue()))

    series = []
    for code, country in fx.FED_CODES.items():
        name = ("RXI$US_N.B." if code in {"AUD", "EUR", "GBP"} else "RXI_N.B.") + country
        observations = "".join(f'<f:Obs OBS_STATUS="{status}" OBS_VALUE="{n}" TIME_PERIOD="{day}"/>'
                               for day, n, status in [("2026-03-02", 20, "A"), ("2026-03-31", 40, "A"),
                                                       ("2026-12-24", 25, "A"), ("2026-12-25", 0, "ND")])
        series.append(f'<h:Series CURRENCY="{code}" FREQ="9" SERIES_NAME="{name}" UNIT="Currency" '
                      f'UNIT_MULT="1">{observations}</h:Series>')
    xml = ('<root xmlns:h="http://www.federalreserve.gov/structure/compact/H10_H10" '
           'xmlns:f="http://www.federalreserve.gov/structure/compact/common">' + "".join(series) + '</root>')
    (folder / "h10.zip").write_bytes(zipped("H10_data.xml", xml))
    rows = [{"country_currency_desc": fx.TREASURY_KEYS[code][0], "record_date": "2026-03-31",
             "effective_date": "2026-03-31", "exchange_rate": "100"} for code in sorted(fx.QUARTERLY | {"JPY"})]
    rows.append({**rows[0], "effective_date": "2026-04-12", "exchange_rate": "99"})
    (folder / "treasury-1.json").write_text(json.dumps({"data": rows, "meta": {"count": len(rows),
                                                "total-count": len(rows), "total-pages": 1}}))


class OfficialFx(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fixture(self.root)

    def cli(self, previous, output, *extra):
        return subprocess.run([sys.executable, str(ROOT / "scripts/research_monthly_fx.py"),
                               "--inputs", str(self.root), "--as-of", "2027-01-02", "--previous", str(previous),
                               "--output", str(output), *extra], cwd=ROOT, capture_output=True, text=True)

    def test_real_entrypoint_official_orientation_and_sparse_months(self):
        path, log = self.root / "rates.json", self.root / "audit.csv"
        result = self.cli(path, path, "--audit", str(log))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(path.read_text())
        self.assertEqual(set(data["currencies"]), set(fx.TREASURY_KEYS))
        c = data["currencies"]
        self.assertEqual(c["TWD"]["average"], {"2026-03": 0.0375})
        self.assertEqual(c["TWD"]["end"], {"2026-03": 0.025})  # Dec is not complete in the release.
        self.assertEqual(c["JPY"]["end"], {"2026-03": 0.005, "2026-12": 0.00833333333333})
        self.assertEqual(c["JPY"]["average"]["2026-03"], (2/100 + 1/200)/2)
        self.assertEqual(c["EUR"]["average"]["2026-03"], 1.5)
        self.assertEqual(c["ARS"]["end"], {"2026-03": .01})
        self.assertEqual(c["ARS"]["average"], {})
        self.assertEqual(c["ARS"]["method"], "quarterly")
        with log.open() as fh:
            rows = list(csv.DictReader(fh))
        self.assertTrue(any(r["currency"] == "JPY" and r["field"] == "end" and r["right"] == "Treasury" for r in rows))
        self.assertTrue(all(abs(float(r["percentDifference"])) > 1 for r in rows))
        old = path.read_bytes()
        no_fetch = Mock(side_effect=AssertionError("same day must not fetch"))
        self.assertFalse(fx.collect(path, path, now=CLOCK, fetch=no_fetch))
        no_fetch.assert_not_called()
        self.assertEqual(path.read_bytes(), old)

    def test_failure_and_omitted_history_do_not_replace_published_file(self):
        path = self.root / "old.json"
        first = self.cli(path, path)
        self.assertEqual(first.returncode, 0)
        self.assertIn("JPY 2026-03 end: ECB", first.stdout)
        old = json.loads(path.read_bytes())
        old["generatedAt"] = "2027-01-01T02:00:00+00:00"
        path.write_text(json.dumps(old))
        original = path.read_bytes()
        self.assertEqual(self.cli(path, path).returncode, 0)
        self.assertEqual(path.read_bytes(), original)  # Later day, no new data.
        names = sorted(fx.ECB_CODES - {"EUR"})
        rows = "Date,USD," + ",".join(names) + "\n2026-12-31,1," + ",".join(["10"] * len(names)) + "\n"
        (self.root / "ecb.zip").write_bytes(zipped("eurofxref-hist.csv", rows))
        self.assertNotEqual(self.cli(path, path).returncode, 0)
        self.assertEqual(path.read_bytes(), original)
        (self.root / "ecb.zip").write_bytes(b"truncated")
        self.assertEqual(self.cli(path, path, "--best-effort").returncode, 0)
        self.assertEqual(path.read_bytes(), original)

    def test_conflicting_treasury_rate_not_averaged_or_assumed_newer(self):
        r = {"country_currency_desc": "Argentina-Peso", "record_date": "2025-12-31",
             "effective_date": "2025-12-31", "exchange_rate": 1400}
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            fx.treasury_rows([[r, {**r, "exchange_rate": 1450}]], CLOCK.date())
        self.assertEqual(fx.treasury_rows([[{**r, "country_currency_desc": "Argentina-Austral"}]], CLOCK.date()), {})

    def test_invalid_treasury_pagination(self):
        get = Mock(return_value=json.dumps({"data": [{}], "meta": {"count": 1, "total-pages": 1, "total-count": 10}}))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            list(fx.treasury_pages(get))

    def test_quarterly_dates_and_averages_checked_before_overlay(self):
        old, dest = self.root / "old", self.root / "docs/report/research"
        dest.mkdir(parents=True)
        directory = self.root / "artifact/world"
        directory.mkdir(parents=True)
        (directory / "world-assets.json").write_text('{"version":1,"series":{}}')
        staged = directory / fx.STAGED
        self.assertEqual(self.cli(old, staged).returncode, 0)
        research_publish.overlay(directory.parent, dest)
        target = self.root / fx.PATH
        self.assertEqual(target.read_bytes(), staged.read_bytes())
        doc = json.loads(target.read_bytes())
        for key, change in [("average", {"2026-03": 1}), ("end", {"2026-01": 0.001})]:
            bad = copy.deepcopy(doc)
            bad["currencies"]["ARS"][key] = change
            staged.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                research_publish.overlay(directory.parent, dest)
            self.assertEqual(json.loads(target.read_bytes()), doc)

    def test_source_date_is_not_an_output_month_and_nd_is_not_zero(self):
        rates = fx.monthly({"TWD": {date(2026, 12, 30): .031}}, {"TWD": date(2026, 12, 31)}, CLOCK.date(),
                           lambda d: d.weekday() < 5)
        self.assertEqual(rates["TWD"]["2026-12"], (.031, .031, "2026-12-30"))

    def test_exactly_one_generated_world_window_and_no_other_writer(self):
        import yaml
        workflow = yaml.load((ROOT / ".github/workflows/research-data.yml").read_text(), Loader=yaml.BaseLoader)
        steps = [(job, s) for job, spec in workflow["jobs"].items() for s in spec.get("steps", [])
                 if "research_monthly_fx.py" in s.get("run", "")]
        self.assertEqual(len(steps), 1)
        step = steps[0][1]
        self.assertEqual(steps[0][0], "refresh")
        for cond in ("matrix.module == 'world'", "github.run_attempt == '1'", "github.event.schedule == '23 11 * * 1-5'",
                     "vars.GENERATED_BRANCH_MODE == '1'"):
            self.assertIn(cond, step["if"])
        cfg = json.loads((ROOT / ".github/generated-paths.json").read_text())
        owners = [owner for owner, patterns in cfg["owners"].items() if generated_branch.matches(str(fx.PATH), patterns)]
        self.assertEqual(owners, ["research"])
        for name in ("index.html", "assets/main/file.js", "company-overview/TW.json", "symbols/us.json", "valuation/us.json"):
            self.assertTrue(generated_branch.matches("docs/atlas/" + name, cfg["owners"]["atlas"]))
