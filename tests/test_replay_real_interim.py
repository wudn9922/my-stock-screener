import gzip
import hashlib
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import _test_paths  # noqa: F401
import replay_real_interim as replay
from test_filed_halfyear_cadence import fixture
from test_filed_interim_tables import sample

CIK = "0000000777"
A = "0000000777-25-000002"
B = "0000000777-26-000003"
D = "0000000777-26-000004"
SYMBOL = "RIO"
WHEN = date(2027, 1, 2)


def uri(acc, filename):
    return replay.directory_url(CIK, acc).rsplit("/", 1)[0] + "/" + filename


def fixture_pack():
    # Small authored test inputs (not the real pack). Pad to the ordinary
    # production minimum attachment size. The large same-day decoy is NOT
    # a financial table; the genuine statements need an independent original.
    raw = [
        ("2025-07-20", A, "interim2025.htm", sample(2025, (21, 3, 2, "0.5", 90))),
        ("2026-07-20", B, "interim2026.htm", sample(2026, (30, 6, 4, "0.8", 99))),
        ("2026-07-20", D, "buyback.htm", "<p>Repurchase of shares.</p>"),
    ]
    manifest, directory, files, listed = [], [], {}, []
    for day, acc, name, body in raw:
        body = (body + "<!--" + (" " * 16000) + "-->").encode()
        row = {
            "accession": acc,
            "filed": day,
            "url": uri(acc, name),
            "bytes": len(body),
        }
        directory.append(row)
        listed.append([day, "6-K", acc, 200000 if acc == D else len(body)])
        path = f"html/{name}.gz"
        manifest.append(
            {
                **row,
                "symbol": SYMBOL,
                "path": path,
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        )
        files[path] = gzip.compress(body)
    # Force a resumable issuer discovery pass using listed but omitted originals,
    # including one omitted body in an available index. The real pack is sparse.
    for i in range(60):
        acc = f"0000000777-26-{i + 1000:06d}"
        listed.append(["2026-07-20", "6-K", acc, 16001])
    omitted = listed[-1]
    directory.append(
        {
            "filed": omitted[0],
            "accession": omitted[2],
            "url": uri(omitted[2], "not-in-pack.htm"),
            "bytes": omitted[3],
        }
    )
    files["manifest.json"] = json.dumps(manifest).encode()
    files["filings.json"] = json.dumps(
        {SYMBOL: {"cik": CIK, "sixK": listed, "documents": directory}}
    ).encode()
    return files


class ReplayRealInterimTests(TestCase):
    def test_pack_rejects_tampered_sha_length_and_identity(self):
        files = fixture_pack()
        for key, val in (
            ("sha256", "a" * 64),
            ("bytes", 20),
            ("url", "https://example.org/report.htm"),
            ("filed", "2025-07-21"),
            ("path", "../report.gz"),
        ):
            manifest = json.loads(files["manifest.json"])
            manifest[0][key] = val
            corrupt = {**files, "manifest.json": json.dumps(manifest).encode()}
            with self.assertRaises(ValueError):
                replay.load_pack(corrupt.__getitem__)

    def test_no_network_or_excess_requests(self):
        _, _, catalog, bodies, _ = replay.load_pack(fixture_pack().__getitem__)
        sec = replay.OfflineSec(CIK, catalog[SYMBOL], bodies[SYMBOL])
        with self.assertRaises(ValueError):
            sec.get_text("https://other.invalid/")
        self.assertEqual(sec.requests, 0)
        self.assertIsNotNone(sec.get_text(replay.directory_url(CIK, B)))
        self.assertIsNone(
            sec.get_text(replay.directory_url(CIK, "0000000777-26-001000"))
        )
        self.assertEqual(sec.events[-1]["result"], "directory-not-in-pack")
        self.assertIsNone(sec.get_text(uri("0000000777-26-001059", "not-in-pack.htm")))
        self.assertEqual(sec.events[-1]["result"], "body-not-in-pack")
        sec.budget = sec.requests
        with self.assertRaises(replay.lane.releases.OutOfBudget):
            sec.get_text(uri(B, "interim2026.htm"))

    def test_actual_reviewer_writer_restart_and_second_pass_zero(self):
        issuers, rows, catalog, bodies, counts = replay.load_pack(
            fixture_pack().__getitem__
        )
        self.assertEqual(counts[SYMBOL]["verifiedBodies"], 3)
        self.assertEqual(counts[SYMBOL]["listed6K"], 63)
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "RIO.json").write_text(json.dumps(d))
            (root / "index.json").write_text(json.dumps({"items": {}}))
            result = replay.replay_symbol(
                root,
                SYMBOL,
                issuers[SYMBOL],
                rows[SYMBOL],
                catalog[SYMBOL],
                bodies[SYMBOL],
                {"2025-12-31": A},
                WHEN,
            )
            revised = json.loads((root / "RIO.json").read_text())
            self.assertEqual(revised["quarterly"], d["quarterly"])
            self.assertEqual(revised["annual"], d["annual"])
            self.assertEqual(
                revised["halfYear"]["values"]["revenue"], [21_000_000, 30_000_000]
            )
            self.assertEqual(revised["halfYear"]["end"], ["2025-06-30", "2026-06-30"])
            self.assertEqual(result["repeatChanges"], 0)
            self.assertTrue(result["repeatFileUnchanged"])
            self.assertTrue(result["requests"]["directory-not-in-pack"])
            self.assertTrue(result["requests"]["body-not-in-pack"])
            self.assertEqual(len(result["documentsRead"]), 3)
            self.assertGreater(len(result["roundRequests"]), 1)
            self.assertLessEqual(max(result["roundRequests"]), replay.REQUEST_LIMIT)

    def test_operator_owned_currency_migration_is_not_replayed_as_publishable(self):
        d, _ = fixture()
        pack = replay.load_pack(fixture_pack().__getitem__)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / "RIO.json"
            file.write_text(json.dumps(d))
            index = root / "index.json"
            index.write_text(
                json.dumps(
                    {
                        "items": {},
                        "foreignCoverage": {
                            "files": {
                                "RIO": {"state": "person", "reason": "currency-ready"}
                            }
                        },
                    }
                )
            )
            before = file.read_bytes(), index.read_bytes()
            (result,) = replay.drive(pack, root, WHEN)
            self.assertFalse(result["eligibleForProduction"])
            self.assertEqual(result["reasons"], {"operator-review-currency-ready": 1})
            self.assertEqual(result["changes"], [])
            self.assertEqual((file.read_bytes(), index.read_bytes()), before)

    def test_no_saved_fiscal_label_without_filing_proof(self):
        d, _ = fixture()
        self.assertEqual(replay.saved_annual_ends(d, WHEN.isoformat()), {})
        d["annual"]["secPeriodReceipt"] = [
            {
                "form": "20-F",
                "end": "2025-12-31",
                "currency": "USD",
                "filed": "2026-04-01",
                "accn": A,
                "standard": "IFRS",
            }
        ]
        self.assertEqual(
            replay.saved_annual_ends(d, WHEN.isoformat()), {"2025-12-31": A}
        )
