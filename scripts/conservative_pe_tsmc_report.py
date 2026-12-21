"""TSMC's quarterly Management Report: net revenue by geography (China share), read automatically.

`fetch` runs in the daily conservative PE workflow: one request for TSMC's public quarterly-results page and,
only when a newer report is listed, one request for its PDF. The China row of the "Net Revenue by Geography"
table is kept in the SEC releases cache folder (saved by the same step), so no new cache is needed.
`receipts` is offline and gives 2330.TW one geography source row for the analysis. When the page or the
PDF changes shape, nothing new is kept and the last report stays until it is too old to use.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/conservative-pe/sec-releases/issuer-tsmc-geography.json"
LIST_URL = "https://investor.tsmc.com/english/quarterly-results"
HOST = "https://investor.tsmc.com"
SYMBOL = "2330.TW"
MAX_PDF = 10_000_000
KEEP_DAYS = 90  # same age limit as the site gives an issuer release; the next report is out about then
VERSION = 1
LINK = re.compile(r"(?P<path>/(?:english|chinese)/encrypt/files/encrypt_file/reports/[0-9]{4}-[0-9]{2}/[0-9a-f]{40}/"
                  r"(?P<q>[1-4])Q(?P<yy>[0-9]{2})(?:%20| )?ManagementReport\.pdf)", re.I)
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
DATE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+([0-9]{1,2}),\s+(20[0-9]{2})\b")
HEADING = re.compile(r"Net\s+Revenue\s+by\s+Geography\s+(?P<q>[1-4])Q(?P<yy>[0-9]{2})\s+(?P<q2>[1-4])Q(?P<yy2>[0-9]{2})"
                     r"\s+(?P<q3>[1-4])Q(?P<yy3>[0-9]{2})", re.I)
CHINA = re.compile(r"\bChina\s+([0-9]{1,2})\s?%\s+([0-9]{1,2})\s?%\s+([0-9]{1,2})\s?%")


def newest_report(page):
    """The newest Management Report link on the quarterly-results page, or None."""
    text = page.decode("utf-8", errors="replace") if isinstance(page, bytes) else page
    found = [(int(m["yy"]), int(m["q"]), m["path"]) for m in LINK.finditer(text)]
    if not found:
        return None
    yy, q, path = max(found)
    return dict(quarter=f"20{yy:02d}Q{q}", url=HOST + path.replace(" ", "%20"))


def pdf_text(pdf):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join((page.extract_text() or "") for page in reader.pages[:20])


def layout_text(pdf):
    """Second reading with poppler's pdftotext, when installed, for a table pypdf reads column by column."""
    import shutil
    import subprocess

    if not shutil.which("pdftotext"):
        return ""
    return subprocess.run(("pdftotext", "-layout", "-l", "20", "-", "-"), input=pdf, check=True,
                          capture_output=True, timeout=35).stdout.decode("utf-8", errors="replace")


def parse(text, quarter):
    """China's share in the report's own quarter and the two compared quarters; None unless the table matches."""
    flat = " ".join(text.split())
    heading = HEADING.search(flat)
    if not heading or f"20{heading['yy']}Q{heading['q']}" != quarter:
        return None
    china = CHINA.search(flat, heading.end(), heading.end() + 400)
    dated = DATE.search(flat)
    if not china or not dated:
        return None
    day = dt.date(int(dated[3]), MONTHS.index(dated[1]) + 1, int(dated[2]))
    labels = [f"{heading[k]}Q{heading[y]}" for k, y in (("q", "yy"), ("q2", "yy2"), ("q3", "yy3"))]
    shares = [f"{int(n)}%" for n in china.groups()]
    if not all(0 <= int(n) <= 100 for n in china.groups()):
        return None
    return dict(date=day.isoformat(), labels=labels, china=shares)


def read(path=CACHE):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    keys = {"version", "quarter", "url", "date", "labels", "china"}
    if not isinstance(data, dict) or set(data) != keys or data["version"] != VERSION:
        return None
    if (not isinstance(data["url"], str) or not LINK.search(data["url"]) or not data["url"].startswith(HOST + "/")
            or not re.fullmatch(r"20[0-9]{2}Q[1-4]", str(data["quarter"]))
            or not all(isinstance(v, list) and len(v) == 3 for v in (data["labels"], data["china"]))
            or not all(isinstance(v, str) and re.fullmatch(r"[0-9]{1,3}%", v) for v in data["china"])):
        return None
    try:
        dt.date.fromisoformat(data["date"])
    except (TypeError, ValueError):
        return None
    return data


def fetch(path=CACHE, *, http=None):
    """Returns 'kept', 'current' or 'unchanged' (page or PDF not usable). Never raises for an outage."""
    if http is None:
        import requests

        session = requests.Session()
        # The investor site turns away clients that do not look like a browser.
        session.headers.update({
            "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/131.0 Safari/537.36"),
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })

        def http(url):
            response = session.get(url, timeout=30)
            response.raise_for_status()
            if len(response.content) > MAX_PDF:
                raise ValueError("too large")
            return response.content
    try:
        report = newest_report(http(LIST_URL))
        old = read(path)
        if report is None:
            return "unchanged"
        if old and old["quarter"] >= report["quarter"]:
            return "current"
        pdf = http(report["url"])
        if not pdf.startswith(b"%PDF-"):
            return "unchanged"
        found = parse(pdf_text(pdf), report["quarter"]) or parse(layout_text(pdf), report["quarter"])
    except Exception as error:  # noqa: BLE001 - optional context; the analysis goes on without it
        status = getattr(getattr(error, "response", None), "status_code", None)
        print(f"TSMC management report not read ({type(error).__name__}{f' {status}' if status else ''})", flush=True)
        return "unchanged"
    if not found:
        print(f"TSMC management report {report['quarter']}: geography table not found", flush=True)
        return "unchanged"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(path).with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(version=VERSION, quarter=report["quarter"], url=report["url"], **found)))
    temporary.replace(path)
    return "kept"


def receipts(public, today, *, path=CACHE):
    """One geography row for TSMC: the China share of its newest quarterly report."""
    from scripts import conservative_pe_quantitative as quantitative

    if public.get("symbol") != SYMBOL:
        return []
    data = read(path)
    if not data:
        return []
    day = dt.date.fromisoformat(data["date"])
    if not 0 <= (today - day).days <= KEEP_DAYS:
        return []
    now, *earlier = data["china"]
    label, *earlier_labels = data["labels"]
    excerpt = (f"TSMC {label} Management Report, net revenue by geography: China {now} of net revenue "
               f"({earlier_labels[0]} {earlier[0]}, {earlier_labels[1]} {earlier[1]}).")
    share = int(now[:-1]) / 100
    if not 0 < share <= 1:
        return []
    return [quantitative.source_row("geography", "official-issuer-release", data["url"], day.isoformat(), excerpt,
                                    now, share, period=data["quarter"])]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["fetch"])
    cli.parse_args()
    print(f"TSMC management report: {fetch()}")


if __name__ == "__main__":
    main()
