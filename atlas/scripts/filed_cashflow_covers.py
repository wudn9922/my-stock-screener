"""Independent filing-cover witnesses, never amounts or additional HTTP requests.

Companyfacts sometimes calls an amended accession a 10-K/10-Q on *every* GAAP fact.
The small historical CSV lists SEC submissions headers of candidate accessions only.
Going forward preserve headers from the very same FSDS ZIP the EPS lane already opens.
Missing/disagreeing forms, report dates or filing dates cannot authorize a fill.
"""

import csv
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from financial_basis_evidence import ACC, day

SEED = Path(__file__).with_suffix(".csv")
CACHE = "cashflowFilingCovers"
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}


def from_quarter(path, ciks):
    """Read just sub.txt of an already-downloaded quarterly dataset, never trigger a fetch."""
    headers = []
    try:
        with ZipFile(path) as z, z.open("sub.txt") as stream:
            fields = csv.DictReader(
                (line.decode("utf-8") for line in stream), delimiter="\t"
            )
            if not {"adsh", "cik", "form", "period", "filed"} <= set(
                fields.fieldnames or ()
            ):
                return []
            for row in fields:
                cik = row["cik"]
                if (
                    not cik
                    or not cik.isdigit()
                    or int(cik) not in ciks
                    or row["form"] not in FORMS
                ):
                    continue
                times = [row["period"], row["filed"]]
                if any(not v or len(v) != 8 or not v.isdigit() for v in times):
                    continue
                dates = [f"{v[:4]}-{v[4:6]}-{v[6:]}" for v in times]
                if ACC.fullmatch(row["adsh"] or "") and all(day(v) for v in dates):
                    headers.append([str(int(cik)), row["adsh"], row["form"], *dates])
    except (OSError, BadZipFile, UnicodeError, KeyError, csv.Error):
        return []  # Optional receipt; must never change success or budget of the existing EPS job.
    return headers


def load(store_path=None, seed=SEED):
    with seed.open(newline="") as src:
        rows = list(csv.reader(src))[1:]
    if store_path and store_path.is_file():
        try:
            batches = json.loads(store_path.read_bytes()).get(CACHE) or {}
            rows.extend(row for batch in batches.values() for row in batch)
        except (OSError, ValueError, AttributeError, TypeError):
            pass  # No additional evidence, never treat an unknown filing as original.
    result = {}
    for row in rows:
        if (
            not isinstance(row, (tuple, list))
            or len(row) != 5
            or not all(isinstance(item, str) for item in row)
        ):
            continue
        cik, accn, form, end, filed = row
        if (
            not cik.isdecimal()
            or not ACC.fullmatch(accn)
            or not day(end)
            or not day(filed)
            or form not in FORMS
        ):
            continue
        key, value = (int(cik), accn), (form, end, filed)
        result[key] = value if key not in result or result[key] == value else None
    return result


def verified(proof, cik, fq, covers):
    for form, accession, end, filed in (
        ("10-K" if fq == 4 else "10-Q", proof["accn"], proof["end"], proof["filed"]),
        ("10-Q", proof["priorAccn"], proof["priorEnd"], proof["priorFiled"]),
    ):
        if covers.get((int(cik), accession)) != (form, end, filed):
            return False
    return True
