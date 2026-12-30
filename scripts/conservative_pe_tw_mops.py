"""Taiwan filing receipts; the default builder reads local receipts only.

The downloaded annual source and official metadata come from an authorized
operator. A public link is not a grant to automate retrieval or republish prose.
Daily disclosure batches are the separately licensed open datasets 18415/18418.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
import datetime as dt
from decimal import Decimal
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

import requests

from scripts import conservative_pe_quantitative as q

TAIPEI = ZoneInfo("Asia/Taipei")
CACHE = Path(__file__).resolve().parents[1] / ".cache/conservative-pe/tw-mops"
ANNUAL_INDEX = "https://mops.twse.com.tw/mops/web/t57sb01_q5"
RIGHTS_POLICY = Path(__file__).resolve().parents[1] / "config/conservative-pe-tw-mops-rights.json"
LICENSE = "https://data.gov.tw/license"
DATASETS = {"TW": ("https://data.gov.tw/dataset/18415", "上市公司每日重大訊息"),
            "TWO": ("https://data.gov.tw/dataset/18418", "上櫃公司每日重大訊息")}
NOTICE_OPEN_API = {"TW": "https://openapi.twse.com.tw/v1/opendata/t187ap04_L",
                   "TWO": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"}
NOTICE_CSV = {"TW": "https://mopsfin.twse.com.tw/opendata/t187ap04_L.csv",
              "TWO": "https://mopsfin.twse.com.tw/opendata/t187ap04_O.csv"}
NOTICE_ORIGINS = {"official-api": NOTICE_OPEN_API, "operator-attested-csv": NOTICE_CSV}
NOTICE_FIELDS = {"公司代號", "發言日期", "發言時間", "主旨", "說明"}
# The TPEx API names some columns in English where the listed-market file uses Chinese.
NOTICE_ALIASES = {"SecuritiesCompanyCode": "公司代號"}
# Our own fixed wording and public column names only, never announcement text or addresses.
SAFE_REASON = re.compile(r"[\w ,()/|-]{1,300}")
TENORS = 183  # daily lists kept for a stock's first, half-year analysis
REFRESH_TENORS = 90  # announcements read by later refreshes
ANNUAL_ID = ("version", "symbol", "source", "url", "periodEnd", "date", "sha256")
SYMBOL = re.compile(r"([1-9][0-9]{3}[A-Z]?)\.(TW|TWO)")
HEX = re.compile(r"[0-9a-f]{64}")
MAX_INPUT = 18 * 1024 * 1024
MAX_TEXT = 3 * 1024 * 1024
FILING_WORDS = re.compile(r"年\s*報|年度合併財務報告|Annual\s+Report|Consolidated\s+Financial\s+Statements", re.I)
SYMBOL_LABEL = r"(?:股票代[號号]|證券代號|stock\s+code|ticker(?:\s+symbol)?)"
BRACKET = re.compile(r"^\s*(?:[（(][一二三四五六七八九十0-9]+[）)]|[一二三四五六七八九十]+[、.]|[0-9]+[.、)]|[•●])\s*")
RISK_HEADING = re.compile(r"^(?:(?:第[一二三四五六七八九十]+章|[0-9.]+)\s*)?風險事項(?:之分析(?:及|與)?評估|與因應措施|分析與評估)?$|^Risk Factors$", re.I)
RISK_SENTENCE = re.compile(r"(?:可能|恐|不確定|難以|風險|受影響|could|may|risk|uncertain)", re.I)
RISK_END = re.compile(r"^\s*(?:重要契約|特別記載事項|財務報告|關係企業相關資料|主要產品|重大消息|\[|第.{1,4}章)")
REVENUE = r"(?:合併(?:淨)?營(?:業收|收)入?|consolidated (?:net )?(?:sales|revenue))"
BAD_SCOPE = re.compile(r"資產|市占|產能|出貨|外銷|變動|毛利|稅前|利潤|assets|market share|growth|margin|capacity", re.I)
CATEGORIES = {
    "product": r"產品(?:別|線)?|部門|products?|segments?",
    "geography": r"地區(?:別)?|區域|地理|regions?|geograph(?:ic|ical)",
    "customer": r"主要客戶|重要客戶|客戶集中|major customers?|customer concentration",
}
PCT_ROW = re.compile(r"^([\w\s·（）()&、\-/]{1,75}?)\s+((?:[0-9]{1,3})(?:\.[0-9]{1,4})?\s*[%％])\s*$")
AMOUNT_PCT_ROW = re.compile(r"^([\w\s·（）()&、\-/]{1,75}?)\s+(\d{1,3}(?:,\d{3})+|\d{4,})\s+((?:[0-9]{1,3})(?:\.[0-9]{1,4})?\s*[%％])\s*$")
ONE_SHARE_COLUMN = re.compile(r"^(?:項目|名稱|產品別|地區別|客戶|Item|Category)\s+(?:營收金額|金額|Revenue|Amount)\s+(?:比重|比例|占比|Share|[%％])$", re.I)
AMBIGUOUS_ROW = re.compile(r"變動|增減|成長|成長率|總計|合計|total|year.over.year|growth", re.I)
FINANCIAL_DEAL = re.compile(r"營收|訂單|重大|損失|停工|訴訟|客戶|財務|關係人|資產|投資|營運")
EXCERPT_LIMIT = 400
# Filing boilerplate in 說明: who/when/which rule, not what happened.
NOTICE_BOILERPLATE = re.compile(
    r"(?:事實發生日|公司名稱|發言人|聯絡電話|與公司關係|符合條款|相互持股比例|代表人|職稱|電子郵件|發言人職稱)(?:[(（][^)）]{0,30}[)）])?\s*[:：]")
EMPTY_FIELD = re.compile(r"^[^:：]{1,20}[:：]\s*(?:無|不適用|N/?A|none)?[。.]?$", re.I)
CONTACT = re.compile(r"https?://|www\.|@[A-Za-z0-9._-]+|\(?0\d{1,2}\)?[- ]?\d{3,4}[- ]?\d{4}", re.I)


@dataclass(frozen=True)
class Evidence:
    risk: tuple[dict, ...] = ()
    facts: tuple[dict, ...] = ()
    notices: tuple[dict, ...] = ()
    # Calendar dates backed by imported licensed files, not a statement that
    # every date/company has been queried or has no announcements.
    coverage_days: int = 0


def safe_json(path, limit=MAX_TEXT):
    try:
        with Path(path).open("rb") as stream:
            body = stream.read(limit + 1)
        obj = json.loads(body) if len(body) <= limit else None
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def safe_date(value):
    val = (value or "").strip() if isinstance(value, str) else ""
    if q.iso_day(val):
        return q.iso_day(val)
    # Source files publish ROC YYYY? only an unambiguous seven-digit ROC calendar date.
    val = val.replace("/", "").replace("-", "")
    try:
        return dt.date(int(val[:3]) + 1911, int(val[3:5]), int(val[5:])) if re.fullmatch(r"[0-9]{7}", val) else None
    except ValueError:
        return None


def valid_annual_url(url, source, symbol, fiscal):
    host = q.public_url(url)
    if not host or not SYMBOL.fullmatch(symbol):
        return False
    location = urlsplit(url)
    if source == "official-mops-annual":
        if host == "doc.twse.com.tw" and location.path == "/server-java/t57sb01":
            params = parse_qs(location.query)
            return params.get("co_id") == [symbol.split(".")[0]] and (
                params.get("year") in ([str(fiscal.year - 1911)], [str(fiscal.year + 1 - 1911)]))
        return False
    if source == "official-issuer-annual" and symbol == "2330.TW" and host == "investor.tsmc.com":
        return bool(re.fullmatch(rf"/sites/ir/annual-report/{fiscal.year}/[^/]+\.pdf", unquote(location.path), re.I))
    return False


def annual_metadata(meta, *, today):
    if not isinstance(meta, dict) or meta.get("version") != 1:
        return None
    symbol, url, basis = (meta.get(k) for k in ("symbol", "url", "source"))
    fiscal, filed = (q.iso_day(meta.get(k)) for k in ("periodEnd", "date"))
    digest = meta.get("sha256")
    if (not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol)
            or not fiscal or not filed or not fiscal <= filed <= today
            or (today - fiscal).days > 540 or not valid_annual_url(url, basis, symbol, fiscal)
            or not isinstance(digest, str) or not HEX.fullmatch(digest)):
        return None
    return fiscal, filed


def risk_quote_budget(text):
    # Count script without whitespace conservatively; a short original item is
    # safer than splicing arbitrary paragraphs into a purported quotation.
    return len(re.findall(r"[㐀-鿿]|[A-Za-z0-9]+", text))


def verified_quote_permission(meta):
    # A metadata claim alone cannot turn a public PDF into reusable prose.
    # Require a separately reviewed grant *bound to the exact original PDF*.
    permission = meta.get("riskQuotePermission")
    if not isinstance(permission, dict) or permission.get("basis") != "publisher-reviewed-short-quotation":
        return False
    url = permission.get("url")
    if not q.public_url(url):
        return False
    policy = safe_json(RIGHTS_POLICY, 32768)
    grants = policy.get("riskQuoteGrants") if policy.get("version") == 1 else None
    target = {"file": meta.get("url"), "sha256": meta.get("sha256"), "permission": url}
    return isinstance(grants, list) and target in grants

def risk_items(pages):
    found = []
    budget = 25
    for i, page in enumerate(pages):
        lines = [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        for offset, heading in enumerate(lines):
            if not RISK_HEADING.fullmatch(heading):
                continue
            for line in lines[offset + 1:offset + 22]:
                if RISK_END.match(line):
                    break
                if not BRACKET.match(line):
                    continue
                item = BRACKET.sub("", line, count=1)
                count = risk_quote_budget(item)
                if (item not in [x["text"] for x in found] and 5 <= count <= budget and len(item) <= 150
                        and item.endswith((".", "。", "！")) and RISK_SENTENCE.search(item)
                        and not re.search(r"https?://|www\.", item, re.I)):
                    found.append({"text": item, "page": i + 1})
                    budget -= count
    return found[:4]


def period_pattern(year):
    return rf"(?<![0-9])(?:{year}|{year - 1911}\s*年)(?![0-9])"


def revenue_items(pages, fiscal):
    findings = {}
    conflicts = set()
    for i, page in enumerate(pages):
        lines = [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        for offset, title in enumerate(lines):
            # One period, explicit consolidated *revenue* share, one category,
            # and no geography-assets/market-share/multi-year crossover.
            years = {int(v) for v in re.findall(r"(?<![0-9])((?:19|20)[0-9]{2})(?![0-9])", title)}
            roc = {int(v) for v in re.findall(r"(?<![\d.])([0-9]{3})\s*年", title)}
            if years - {fiscal.year} or roc - {fiscal.year - 1911} or not re.search(period_pattern(fiscal.year), title):
                continue
            if (len(title) > 135 or not re.search(REVENUE, title, re.I) or BAD_SCOPE.search(title)
                    or not re.search(r"占比|比重|比例|share|percentage|composition", title, re.I)):
                continue
            categories = [k for k, pattern in CATEGORIES.items() if re.search(pattern, title, re.I)]
            if len(categories) != 1:
                continue
            kind, = categories
            body = lines[offset + 1:offset + 20]
            has_amount = bool(body and ONE_SHARE_COLUMN.fullmatch(body[0]))
            for line in body[1:] if has_amount else body:
                match = (AMOUNT_PCT_ROW if has_amount else PCT_ROW).fullmatch(line)
                if not match:
                    break
                label, value = (match[1], match[3]) if has_amount else match.groups()
                compact = value.replace(" ", "")
                share = Decimal(compact[:-1]) / 100
                if AMBIGUOUS_ROW.search(label) or not 0 < share <= 1:
                    continue
                key = kind, label.casefold()
                new = {"kind": kind, "label": label, "number": value, "page": i + 1}
                if key in findings and Decimal(findings[key]["number"].replace(" ", "")[:-1]) != Decimal(compact[:-1]):
                    conflicts.add(key)
                else:
                    findings.setdefault(key, new)
    # Overlapping partitions are kept separate, never aggregated as exposures.
    # Within a category, a total beyond rounding indicates mismatched rows/bases.
    rows = [row for key, row in findings.items() if key not in conflicts]
    bad = {kind for kind in CATEGORIES
           if sum((Decimal(r["number"].replace(" ", "")[:-1]) for r in rows if r["kind"] == kind), Decimal(0)) > 101}
    return [row for row in rows if row["kind"] not in bad][:12]


def annual_pages(meta, text, *, today):
    info = annual_metadata(meta, today=today)
    if not info or not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT:
        raise ValueError("unverified annual filing metadata or extracted text")
    fiscal, _ = info
    pages = text.split("\f")
    code = meta["symbol"].split(".")[0]
    front = "\n".join(pages[:3])
    if (not FILING_WORDS.search(front) or not re.search(period_pattern(fiscal.year), front)
            or not re.search(SYMBOL_LABEL + rf"\s*[:：]?\s*{re.escape(code)}(?![0-9A-Z])", front, re.I)):
        raise ValueError("annual cover does not prove issuer and fiscal period")
    return fiscal, pages


def parse_annual(meta, text, *, today):
    fiscal, pages = annual_pages(meta, text, today=today)
    quote_permitted = verified_quote_permission(meta)
    return {k: meta[k] for k in ANNUAL_ID} | {
        "riskQuotePermission": meta.get("riskQuotePermission") if quote_permitted else None,
        "riskFactors": risk_items(pages) if quote_permitted else [],
        "revenue": revenue_items(pages, fiscal),
    }


def write_once(path, payload):
    """Atomic no-replacement publish; a successful issuer/FY copy stays stable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
        stream.flush()
        try:
            os.link(stream.name, path)
        except FileExistsError:
            return False
    return True


def annual_path(cache, symbol, fiscal):
    return cache / "annual" / f"{symbol}-{fiscal.year}.json"


def read_verified_pdf(document, digest):
    with Path(document).open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT or not raw.startswith(b"%PDF-") or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("annual PDF bytes or digest not verified")
    return raw


def extract_pdf(pdf):
    # Local binary only. No document-supplied commands or external resources.
    return subprocess.run(("pdftotext", "-layout", "-l", "320", "-", "-"), input=pdf,
                          check=True, capture_output=True, timeout=35).stdout.decode("utf-8")


def identical_annual(earlier, later):
    return all(key in earlier and earlier[key] == later.get(key) for key in ANNUAL_ID)


def risk_receipt_path(path):
    return path.with_suffix(".risk.json")


def reviewed_risk_rows(stored, path, current):
    # Do not read a sidecar for a different issuer, fiscal period, or PDF.
    # Revocation also applies to already-cached excerpts.
    extra = safe_json(risk_receipt_path(path))
    base_seen = q.iso_day(stored.get("observedOn"))
    try:
        extra_time = dt.datetime.fromisoformat(extra.get("observedAt", ""))
    except (TypeError, ValueError):
        extra_time = None
    for row in (stored, extra):
        if (row is extra and (not identical_annual(stored, extra) or not base_seen
                              or not extra_time or extra_time.utcoffset() != dt.timedelta(hours=8)
                              or extra_time.date() < base_seen or extra_time > current)):
            continue
        if verified_quote_permission(row) and isinstance(row.get("riskFactors"), list) and row["riskFactors"]:
            return row["riskFactors"]
    return []


def ingest_annual(cache, metadata, document, *, today=None, extract=None, enrich_risk=False, current=None):
    current = current or dt.datetime.now(TAIPEI)
    today = today or current.date()
    source = safe_json(metadata)
    if not (info := annual_metadata(source, today=today)):
        raise ValueError("unknown annual filing manifest")
    path = annual_path(cache, source["symbol"], info[0])
    if enrich_risk:
        if current.utcoffset() is None or current.astimezone(TAIPEI).date() != today:
            raise ValueError("quotation review must have a valid current Taipei timestamp")
        current = current.astimezone(TAIPEI)
        stored = safe_json(path)
        seen = q.iso_day(stored.get("observedOn"))
        if not seen or seen > today or not identical_annual(stored, source):
            raise ValueError("no identical reviewed annual receipt to enrich")
        if not verified_quote_permission(source):
            raise ValueError("the exact annual source has no independent quotation grant")
        extra = risk_receipt_path(path)
        if extra.exists() or reviewed_risk_rows(stored, path, current):
            return False
        raw = read_verified_pdf(document, source["sha256"])
        _, pages = annual_pages(source, (extract or extract_pdf)(raw), today=today)
        risks = risk_items(pages)
        if not risks:
            raise ValueError("no attributable short original risk item found")
        addon = {k: stored[k] for k in ANNUAL_ID} | {
            "riskQuotePermission": source["riskQuotePermission"],
            "riskFactors": risks,
            "observedAt": current.isoformat(),
        }
        return write_once(extra, addon)
    if path.exists():
        return False
    raw = read_verified_pdf(document, source["sha256"])
    return write_once(path, parse_annual(source, (extract or extract_pdf)(raw), today=today) | {"observedOn": today.isoformat()})


def official_notice_source(venue):
    url, label = DATASETS[venue]
    return {"url": url, "attribution": f"金融監督管理委員會證券期貨局｜{label}｜政府資料開放授權條款第1版",
            "license": LICENSE}


def notice_columns(row):
    """The documented column names, or None when the row is not a rectangular, unambiguous record."""
    if not isinstance(row, dict) or not all(isinstance(key, str) for key in row):
        return None
    named = {NOTICE_ALIASES.get(key.strip(), key.strip()): value for key, value in row.items()}
    return named if len(named) == len(row) else None


def receipt_timestamp(row):
    if not (pub := safe_date(row.get("發言日期"))):
        return None
    time = row.get("發言時間", "")
    if type(time) is int:
        time = str(time)
    if isinstance(time, str):
        time = time.strip()
    if isinstance(time, str) and re.fullmatch(r"[0-9]{1,2}:[0-9]{2}:[0-9]{2}", time):
        time = time.replace(":", "")
    if not isinstance(time, str) or not re.fullmatch(r"[0-9]{1,6}", time):
        return None
    time = time.zfill(6)
    try:
        return dt.datetime.combine(pub, dt.time(int(time[:2]), int(time[2:4]), int(time[4:]), tzinfo=TAIPEI))
    except ValueError:
        return None


def notice_summary(text):
    if not isinstance(text, str):
        return ""
    for line in re.split(r"[\r\n]+|(?<=。)", text[:5000]):
        clean = BRACKET.sub("", " ".join(line.split())).strip()
        if (8 <= len(clean) <= 100 and FINANCIAL_DEAL.search(clean)
                and not re.match(r"(?:事實發生日|公司名稱|發言人|聯絡電話|與公司關係|符合條款)\s*[:：]", clean)
                and not re.search(r"https?://|www\.|@[A-Za-z0-9._-]+", clean, re.I)):
            return clean
    return ""


def strip_brackets(line):
    while (cleaned := BRACKET.sub("", line)) != line:
        line = cleaned
    return line.strip()


def notice_excerpt(text):
    """The substance of 說明 (cause, impact, response), without filing boilerplate or contact details."""
    if not isinstance(text, str):
        return ""
    kept, size = [], 0
    for line in re.split(r"[\r\n]+", text[:5000]):
        clean = strip_brackets(" ".join(line.split()))
        if (not clean or NOTICE_BOILERPLATE.match(clean) or EMPTY_FIELD.match(clean) or CONTACT.search(clean)):
            continue
        if size + len(clean) + bool(kept) > EXCERPT_LIMIT:
            if not kept:
                kept.append(clean[:EXCERPT_LIMIT].rstrip())
            break
        kept.append(clean)
        size += len(clean) + (len(kept) > 1)
    return "\n".join(kept)


def valid_excerpt(excerpt):
    return (isinstance(excerpt, str) and len(excerpt) <= EXCERPT_LIMIT and "\r" not in excerpt
            and not CONTACT.search(excerpt))


def ingest_notices(cache, venue, csv_path, day, *, source_url=None):
    """Record an operator-attested licensed daily CSV, not an authenticated download."""
    if not notice_origin_matches(venue, {"kind": "operator-attested-csv", "url": source_url}):
        raise ValueError("attest the exact licensed CSV source and market")
    with Path(csv_path).open("rb") as stream:
        raw = stream.read(MAX_TEXT + 1)
    return ingest_notice_bytes(cache, venue, raw, day, source_url=source_url)


def ingest_notice_bytes(cache, venue, raw, day, *, source_url):
    if venue not in DATASETS or len(raw) > MAX_TEXT:
        raise ValueError("invalid or oversized daily announcement input")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not NOTICE_FIELDS <= {field.strip() for field in reader.fieldnames or ()}:
        raise ValueError("not the documented announcement export")
    return ingest_notice_rows(cache, venue, raw, day, list(reader),
                              origin={"kind": "operator-attested-csv", "url": source_url})


def notice_origin_matches(venue, origin):
    if venue not in DATASETS or not isinstance(origin, dict) or not isinstance(origin.get("kind"), str):
        return False
    origins = NOTICE_ORIGINS.get(origin["kind"])
    return origins is not None and origin.get("url") == origins[venue]


def ingest_notice_rows(cache, venue, raw, day, rows, *, origin):
    if not notice_origin_matches(venue, origin):
        raise ValueError("unsupported daily announcement source")
    if not isinstance(rows, list) or not 0 < len(rows) <= 1000 or venue not in DATASETS:
        raise ValueError("invalid official announcement rows")
    cleaned = []
    for row in rows:
        normalized = notice_columns(row)
        if normalized is None:
            raise ValueError("official announcement row is not rectangular")
        if not NOTICE_FIELDS <= normalized.keys():
            names = "|".join(re.sub(r"\W", "", key)[:24] for key in list(normalized)[:10])
            raise ValueError(f"missing official announcement column, has {names}")
        cleaned.append(normalized)
    stamped = [(row, receipt_timestamp(row)) for row in cleaned]
    # An empty or wrong-day download is not positive proof of coverage.
    if any(not stamp or stamp.date() != day for _, stamp in stamped):
        raise ValueError("missing or inconsistent announcement date")
    frozen = []
    for r, stamp in stamped:
        code, subject = r["公司代號"], r["主旨"]
        if not isinstance(code, str) or not isinstance(subject, str):
            continue
        symbol = f'{code.strip()}.{venue}'
        title = " ".join(subject.split())
        if SYMBOL.fullmatch(symbol) and 0 < len(title) <= 150 and not re.search(r"https?://|www\.", title, re.I):
            frozen.append(dict(symbol=symbol, title=title, summary=notice_summary(r.get("說明")),
                               excerpt=notice_excerpt(r.get("說明")), publishedAt=stamp.isoformat()))
    if not frozen:
        raise ValueError("no usable listed/OTC announcement rows")
    stored = write_once(cache / "daily" / venue / f"{day}.json",
                        {"version": 2, "day": day.isoformat(), "venue": venue,
                         "origin": origin, "sha256": hashlib.sha256(raw).hexdigest(), "rows": frozen})
    if stored:
        daily_history.cache_clear()
    return stored


def read_open_api(venue, get):
    try:
        return read_open_api_once(venue, get)
    except (requests.Timeout, requests.ConnectionError):
        return read_open_api_once(venue, get)  # TPEx is slow at times; one more try, then the next run.


def read_open_api_once(venue, get):
    with get(NOTICE_OPEN_API[venue], stream=True, timeout=(5, 30), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f"live OpenData receipt unavailable (HTTP {response.status_code})")
        mime = response.headers.get("Content-Type", "").lower().split(";", 1)[0].strip()
        if mime != "application/json":
            raise ValueError("live OpenData receipt was not JSON")
        raw = bytearray()
        for part in response.iter_content(chunk_size=32768):
            raw.extend(part)
            if len(raw) > MAX_TEXT:
                raise ValueError("live OpenData receipt exceeded size bound")
    return raw, json.loads(raw)


def with_session(call):
    with requests.Session() as session:
        session.trust_env = False
        return call(session.get)


def download_daily_notices(cache, venue, day, *, get=None, today=None):
    """Explicit one-off read of the licensed daily OpenAPI, never MOPS history."""
    today = today or dt.datetime.now(TAIPEI).date()
    if venue not in DATASETS or not 0 <= (today - day).days < TENORS:
        raise ValueError("unsupported market or expected publication day")
    if (cache / "daily" / venue / f"{day}.json").exists():
        return False
    if get is None:
        return with_session(lambda session_get: download_daily_notices(cache, venue, day, get=session_get, today=today))
    raw, rows = read_open_api(venue, get)
    return ingest_notice_rows(cache, venue, raw, day, rows,
                              origin={"kind": "official-api", "url": NOTICE_OPEN_API[venue]})


def download_latest_notices(cache, venue, *, get=None, now=None):
    """One read of the daily OpenAPI, kept under the day it shows.

    Today's list is kept only from 22:00 Taipei, so after-hours announcements are not cut off;
    a finished earlier day (e.g. Friday's list read on Saturday) is kept whenever it is read."""
    now = now or dt.datetime.now(TAIPEI)
    if venue not in DATASETS:
        raise ValueError("unsupported market")
    if get is None:
        return with_session(lambda session_get: download_latest_notices(cache, venue, get=session_get, now=now))
    raw, rows = read_open_api(venue, get)
    by_day = {}
    for row in rows if isinstance(rows, list) else ():
        named = notice_columns(row)
        if named is None or not NOTICE_FIELDS <= named.keys():
            by_day = {}
            break
        stamp = receipt_timestamp(named)
        if stamp is None:
            raise ValueError("missing or inconsistent announcement date")
        by_day.setdefault(stamp.date(), []).append(row)
    origin = {"kind": "official-api", "url": NOTICE_OPEN_API[venue]}
    if not by_day:  # reports exactly what is wrong with the list
        return ingest_notice_rows(cache, venue, raw, now.date(), rows, origin=origin)
    if max(by_day) > now.date():
        return None
    # A list can carry late announcements of the evening before; each belongs to its own finished day.
    finished = [day for day in sorted(by_day) if (day < now.date() or now.hour >= 22) and (now.date() - day).days < TENORS]
    if not finished:
        return None
    new = [day for day in finished if not (cache / "daily" / venue / f"{day}.json").exists()]
    return any([ingest_notice_rows(cache, venue, raw, day, by_day[day], origin=origin) for day in new])


def valid_notice(row, venue, day):
    if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not (code := SYMBOL.fullmatch(row["symbol"])):
        return False
    try:
        stamp = dt.datetime.fromisoformat(row["publishedAt"])
        title, summary = row["title"], row["summary"]
    except (TypeError, KeyError, ValueError):
        return False
    return (code[2] == venue and stamp.utcoffset() == dt.timedelta(hours=8) and stamp.date() == day
            and isinstance(title, str) and 0 < len(title) <= 150 and not re.search(r"https?://|www\.", title, re.I)
            and isinstance(summary, str) and len(summary) <= 100
            and (not summary or summary == notice_summary(summary))
            # Receipts from before excerpts were kept have none.
            and valid_excerpt(row.get("excerpt", "")))


def notice_receipt(cache, venue, day):
    path = cache / "daily" / venue / f"{day}.json"
    if path.is_symlink():
        return "unverified", ()
    if not path.exists():
        return "missing", ()
    obj = safe_json(path)
    if (obj.get("version") != 2 or obj.get("day") != day.isoformat() or obj.get("venue") != venue
            or not notice_origin_matches(venue, obj.get("origin"))
            or not isinstance(obj.get("sha256"), str) or not HEX.fullmatch(obj["sha256"])
            or not isinstance(obj.get("rows"), list) or not 0 < len(obj["rows"]) <= 1000
            or not all(valid_notice(row, venue, day) for row in obj["rows"])):
        return "unverified", ()
    return obj["origin"]["kind"], obj["rows"]


def notice_days(today, days=TENORS):
    return (today - dt.timedelta(days=n) for n in range(min(days, TENORS)))


def notice_coverage(cache, today):
    """Read-only TENORS-calendar-day receipt audit. Missing is unknown, not zero events."""
    report = {"timezone": "Asia/Taipei", "through": today.isoformat(),
              "from": (today - dt.timedelta(days=TENORS - 1)).isoformat(), "calendarDays": TENORS,
              "markets": {}}
    for venue, (dataset, _) in DATASETS.items():
        dates = {kind: [] for kind in (*NOTICE_ORIGINS, "missing", "unverified")}
        for day in notice_days(today):
            kind, _ = notice_receipt(Path(cache), venue, day)
            dates[kind].append(day.isoformat())
        report["markets"][venue] = {
            "dataset": dataset, "officialApiDates": dates["official-api"],
            "operatorAttestedCsvDates": dates["operator-attested-csv"],
            "missingDates": dates["missing"], "unverifiedDates": dates["unverified"],
        }
    return report


@lru_cache(maxsize=8)
def daily_history(cache, venue, today, window=REFRESH_TENORS):
    days, records = 0, []
    for day in notice_days(today, window):
        origin, rows = notice_receipt(cache, venue, day)
        if rows:
            days += 1
            records.extend(row | {"receiptOrigin": origin} for row in rows)
    return days, tuple(records)


def load_evidence(public, current, *, cache=CACHE, days=REFRESH_TENORS):
    symbol = public.get("symbol")
    if public.get("market") != "TW" or not isinstance(symbol, str) or not (matched := SYMBOL.fullmatch(symbol)):
        return Evidence()
    if current.utcoffset() is None:
        return Evidence()
    current = current.astimezone(TAIPEI)
    today = current.date()
    risk, facts, notices = [], [], []
    cache = Path(cache)
    annual = q.iso_day(public.get("baseline", {}).get("annualEnd"))
    if annual:
        path = annual_path(cache, symbol, annual)
        stored = safe_json(path)
        seen_on = q.iso_day(stored.get("observedOn"))
        if (stored.get("symbol") == symbol and stored.get("periodEnd") == annual.isoformat()
                and annual_metadata(stored, today=today) and seen_on and seen_on <= today):
            meta = {k: stored[k] for k in ("url", "date", "periodEnd", "source")}
            budget = 25
            for row in reviewed_risk_rows(stored, path, current)[:4]:
                if not isinstance(row, dict):
                    continue
                item, page = row.get("text"), row.get("page")
                if isinstance(item, str) and 5 <= (words := risk_quote_budget(item)) <= budget and type(page) is int and 1 <= page <= 320:
                    risk.append(meta | {"text": item, "page": page})
                    budget -= words
            revenue = stored.get("revenue")
            for row in revenue[:12] if isinstance(revenue, list) else ():
                if not isinstance(row, dict) or row.get("kind") not in CATEGORIES:
                    continue
                kind, label, literal, page = (row.get(k) for k in ("kind", "label", "number", "page"))
                if not (isinstance(label, str) and len(label) <= 75 and isinstance(literal, str)
                        and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,4})?\s*[%％]", literal)
                        and type(page) is int and 1 <= page <= 320):
                    continue
                number = literal.replace(" ", "")
                # No exact literal if typographic whitespace would need inventing
                # a string the official source did not provide.
                if number != literal or not 0 < (share := float(Decimal(number[:-1]) / 100)) <= 1:
                    continue
                cap = min(q.CUSTOMER_CAP, share) if kind == "customer" else share
                excerpt = f"{label}：{literal}（合併營收占比，PDF 第 {page} 頁）"
                facts.append(q.source_row(kind, stored["source"], stored["url"], stored["date"],
                                          excerpt, literal, cap, period=stored["periodEnd"]))
    venue = matched[2]
    days = min(days, TENORS)
    coverage, received = daily_history(cache, venue, today, days)
    seen = set()
    for row in received:
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            continue
        try:
            stamp = dt.datetime.fromisoformat(row["publishedAt"])
            age = (today - stamp.date()).days
            title, summary = row["title"], row["summary"]
        except (TypeError, KeyError, ValueError):
            continue
        if (stamp.utcoffset() != dt.timedelta(hours=8) or not 0 <= age < days or stamp > current
                or not isinstance(title, str) or not 0 < len(title) <= 150 or not isinstance(summary, str)
                or len(summary) > 100 or (stamp, title) in seen):
            continue
        seen.add((stamp, title))
        notices.append(official_notice_source(venue) | {"date": stamp.date().isoformat(), "publishedAt": stamp.isoformat(),
                                                        "title": title, "summary": summary, "excerpt": row.get("excerpt", ""),
                                                        "receiptOrigin": row["receiptOrigin"]})
    notices.sort(key=lambda row: row["publishedAt"], reverse=True)
    return Evidence(tuple(risk), tuple(facts), tuple(notices[:4]), coverage)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache", type=Path, default=CACHE)
    choices = cli.add_subparsers(dest="command", required=True)
    annual = choices.add_parser("annual", help="import one authorized PDF + reviewed filing metadata")
    annual.add_argument("--metadata", type=Path, required=True)
    annual.add_argument("--pdf", type=Path, required=True)
    annual.add_argument("--enrich-risk", action="store_true", help="append approved short quotes from identical local PDF, never overwrite receipt")
    daily = choices.add_parser("daily", help="import one licensed daily CSV obtained from dataset 18415/18418")
    daily.add_argument("--market", choices=DATASETS, required=True)
    daily.add_argument("--day", type=dt.date.fromisoformat)
    source = daily.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=Path)
    source.add_argument("--fetch-published", action="store_true", help="one read of current official OpenData, not date backfill")
    daily.add_argument("--csv-source", help="operator attests this exact licensed dataset export URL was the source")
    audit = choices.add_parser("notice-coverage", help="list receipt provenance and unknown gaps, offline only")
    audit.add_argument("--through", type=dt.date.fromisoformat, default=dt.datetime.now(TAIPEI).date())
    opts = cli.parse_args()
    try:
        if opts.command == "notice-coverage":
            print(json.dumps(notice_coverage(opts.cache, opts.through), ensure_ascii=False, separators=(",", ":")))
            return
        if opts.command == "annual":
            stored = ingest_annual(opts.cache, opts.metadata, opts.pdf, enrich_risk=opts.enrich_risk)
        elif opts.fetch_published:
            if opts.csv_source:
                raise ValueError("CSV attribution is only for local import")
            if opts.day is None:
                stored = download_latest_notices(opts.cache, opts.market)
                if stored is None:
                    print("today's list is kept only from 22:00 Taipei")
                    return
            else:
                stored = download_daily_notices(opts.cache, opts.market, opts.day)
        elif opts.day is None:
            raise ValueError("a local CSV import needs its day")
        else:
            stored = ingest_notices(opts.cache, opts.market, opts.csv, opts.day, source_url=opts.csv_source)
    except (OSError, UnicodeError, ValueError, requests.RequestException, subprocess.SubprocessError) as error:
        # Do not print input documents, endpoint details or arbitrary exception text.
        reason = f" ({error})" if type(error) is ValueError and SAFE_REASON.fullmatch(str(error)) else ""
        cli.exit(1, f"official receipt not written: {type(error).__name__}{reason}\n")
    print("cached" if stored else "existing receipt kept")


if __name__ == "__main__":
    main()
