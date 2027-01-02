"""
Builds public/valuation/us.json from Yahoo Finance (git-ignored; built in GitHub Actions).

SEC (data.sec.gov / www.sec.gov) answers 403 to GitHub Actions runners whatever the User-Agent,
and Yahoo's quote / fundamentals endpoints answer 429 to Node's fetch, so this step is Python with
curl_cffi (Chrome TLS impersonation, the same library yfinance uses for the daily report).

  python scripts/build_valuation_us.py
  Env: ATLAS_DIRECTORY_PATH (default public/symbols/directory.json),
       ATLAS_VALUATION_OUT_DIR (default public/valuation),
       ATLAS_FINANCIALS_DIR (default ../docs/report/financials): the reported EPS of ttm_supported and
       newer_annual,
       YAHOO_ANNUAL_BUDGET_SECONDS (default 900): time allowed for annual-EPS requests per run.

- EPS TTM: v7/finance/quote epsTrailingTwelveMonths, 250 symbols per request, refreshed every run.
- EPS annual: fundamentals-timeseries annualDilutedEPS (fallback annualBasicEPS), one request per
  symbol, only for symbols whose stored fiscal year is missing or older than ~13 months; the rest keep
  the previous run's value (the workflow seeds public/valuation from the last deployment).
- Companies reporting in another currency (ADRs such as TSM, NVO, BABA): Yahoo's per-share EPS
  series are in the home currency and not reliably per ADR, so the ADR ratio is avoided altogether:
  ADR count = market cap / price, and EPS per ADR = net income (home currency → USD at today's
  rate) / ADR count. EPS TTM keeps Yahoo's quote value only when it agrees with that (same sign,
  within 35%); otherwise the symbol gets no record rather than a wrong one. Annual EPS per ADR =
  latest fiscal-year net income in USD / ADR count. Re-computed every run (a few hundred symbols).
  Yahoo can lag a 10-K by weeks, so a newer complete fiscal year in the site's own financials replaces it
  (newer_annual; annualSource names the origin).
- An EPS TTM above the share price is kept only when reported EPS supports it (ttm_supported); otherwise
  epsTtm is null, on a share count from before a reverse split it says nothing about the P/E.
- Opposite EPS signs: compare the latest four contiguous financial quarters. A proven same-basis
  report wins; otherwise withhold the P/E and label the inconsistency (ttmSign).

A failure keeps previous quotes (but checks their TTM signs against local financials) and exits 1.
"""
import json
import math
import os
import sys
import time
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts import us_market_cap_basis as cap_basis  # noqa: E402
from scripts import jsonio  # noqa: E402
from atlas.scripts import us_annual_pe
from atlas.scripts.us_ttm_evidence import sign_evidence  # noqa: E402

QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
TIMESERIES_URL = (
    "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}"
)
QUOTE_BATCH = 250
QUOTE_DELAY = 0.5
ANNUAL_DELAY = 0.12
# Re-check the annual figure once the stored fiscal year ended more than this long ago
ANNUAL_STALE_DAYS = 400
# Symbols without any annual data are retried at most this often
ANNUAL_RETRY_DAYS = 7
MAX_CONSECUTIVE_FAILURES = 8
MIN_US_RECORDS = 1000
# The new file may not shrink below this share of the previous one.
MAX_SHRINK_RATIO = 0.85
SOURCE = "Yahoo Finance"
# ADR EPS TTM from the quote must agree with net income / ADR count within this ratio
ADR_TTM_TOLERANCE = 0.35
ADR_BUDGET_SECONDS = 300
# EPS TTM above the price: reported EPS of the same sign within this factor supports it
EPS_EVIDENCE_FACTOR = 10
# ... and above this multiple of the price only the reported quarters do (P/E below 0.05)
ABSURD_EPS_TO_PRICE = 20
TRAILING_YEAR_DAYS = 300        # from the oldest to the newest quarter end of one trailing year
SEC_ANNUAL_SOURCE = "SEC（財報）"
# A fiscal year ending at least this long after the stored one is a newer year, not another date for the same one
NEXT_FISCAL_YEAR_DAYS = 300
# Shares now (market cap / price) over the shares behind the reported EPS. Outside this the EPS may be on a count from
# before a split (3-for-2 = 1.5, less a year of buybacks: RUSHA 1.44; 1-for-2 = 0.5) or of another share class.
SHARE_BASIS_RANGE = (0.55, 1.35)
CONTRADICTION = 0.05            # relative to the reported diluted EPS
RECENT_SHARE_TOLERANCE = 0.20   # latest quarter's weighted average vs shares outstanding today
ISSUANCE_TOLERANCE = 0.05       # stronger confirmation when the annual count no longer matches
SPLIT_TOLERANCE = 0.03          # rounding in the pre-split EPS
QUARTERS_TOLERANCE = 0.03
INCOME_TOLERANCE = 0.10         # preferred dividends come off net income first (DLR 2025: 3.58 of 3.76)


def round4(value):
    return round(float(value), 4)


def finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def us_symbols_from_directory(document):
    items = (document or {}).get("items") or []
    return [
        item[0]
        for item in items
        if isinstance(item, list)
        and len(item) >= 3
        and isinstance(item[0], str)
        and item[2] not in ("TWSE", "TPEx")
    ]


def parse_quotes(payload):
    """quoteResponse → {symbol: {eps, currency, marketCap, price}} for equities with EPS TTM."""
    result = {}
    for quote in ((payload or {}).get("quoteResponse") or {}).get("result") or []:
        symbol = quote.get("symbol")
        eps = finite_number(quote.get("epsTrailingTwelveMonths"))
        if not isinstance(symbol, str) or eps is None:
            continue
        if quote.get("quoteType") not in (None, "EQUITY"):
            continue
        currency = quote.get("financialCurrency") or "USD"
        timestamp = finite_number(quote.get("regularMarketTime"))
        day = (datetime.fromtimestamp(timestamp, timezone.utc).astimezone(ZoneInfo("America/New_York")).date().isoformat()
               if timestamp is not None and 0 < timestamp < 4102444800 else None)
        result[symbol] = {
            **({"priceDate": day} if day else {}),
            "eps": round4(eps),
            "currency": currency if isinstance(currency, str) else "USD",
            "marketCap": finite_number(quote.get("marketCap")),
            "price": finite_number(quote.get("regularMarketPrice")),
        }
    return result


def parse_fx(payload):
    """quotes of '<CUR>=X' (units of CUR per USD) → {CUR: rate}."""
    rates = {"USD": 1.0}
    for quote in ((payload or {}).get("quoteResponse") or {}).get("result") or []:
        symbol = quote.get("symbol")
        rate = finite_number(quote.get("regularMarketPrice"))
        if isinstance(symbol, str) and symbol.endswith("=X") and rate and rate > 0:
            rates[symbol[:-2]] = rate
    return rates


def parse_net_income(payload):
    """timeseries → {'ttm'|'annual': (value, currency, 'YYYY-MM-DD')} of the latest net income."""
    kinds = {
        "trailingNetIncomeCommonStockholders": "ttm",
        "annualNetIncomeCommonStockholders": "annual",
    }
    result = {}
    for series in ((payload or {}).get("timeseries") or {}).get("result") or []:
        kind = ((series.get("meta") or {}).get("type") or [None])[0]
        if kind not in kinds:
            continue
        for point in series.get(kind) or []:
            if not point:
                continue
            date = point.get("asOfDate")
            value = finite_number((point.get("reportedValue") or {}).get("raw"))
            currency = point.get("currencyCode")
            if not isinstance(date, str) or value is None or not isinstance(currency, str):
                continue
            current = result.get(kinds[kind])
            if current is None or date > current[2]:
                result[kinds[kind]] = (value, currency, date)
    return result


def adr_valuation(quote, net_income, rates):
    """
    (epsTtm, (epsAnnual, period_end) or None) per ADR in USD, or None when the inputs are missing or
    Yahoo's EPS TTM disagrees with net income / ADR count.
    """
    market_cap, price = quote.get("marketCap"), quote.get("price")
    ttm = net_income.get("ttm")
    if not market_cap or not price or market_cap <= 0 or price <= 0 or not ttm:
        return None
    rate = rates.get(ttm[1])
    if not rate:
        return None
    adr_count = market_cap / price
    implied = ttm[0] / rate / adr_count
    eps = quote["eps"]
    if implied == 0 or (implied > 0) != (eps > 0):
        return None
    if abs(implied - eps) / max(abs(implied), abs(eps)) > ADR_TTM_TOLERANCE:
        return None
    annual = None
    yearly = net_income.get("annual")
    if yearly and rates.get(yearly[1]):
        annual = (round4(yearly[0] / rates[yearly[1]] / adr_count), yearly[2])
    return eps, annual


def parse_annual(payload, currency="USD", prefer=("annualDilutedEPS", "annualBasicEPS")):
    """timeseries → (eps, period_end 'YYYY-MM-DD') of the latest fiscal year in `currency`, or None."""
    best = {}
    for series in ((payload or {}).get("timeseries") or {}).get("result") or []:
        kind = ((series.get("meta") or {}).get("type") or [None])[0]
        if kind not in prefer:
            continue
        for point in series.get(kind) or []:
            if not point:
                continue
            date = point.get("asOfDate")
            value = finite_number((point.get("reportedValue") or {}).get("raw"))
            if not isinstance(date, str) or value is None:
                continue
            if point.get("currencyCode") not in (None, currency):
                continue
            current = best.get(kind)
            if current is None or date > current[1]:
                best[kind] = (round4(value), date)
    for kind in prefer:
        if best.get(kind):
            return best[kind]
    return None


def needs_annual(previous, today):
    if not previous:
        return True
    period_end = previous.get("annualPeriodEnd")
    if isinstance(period_end, str):
        try:
            ended = datetime.strptime(period_end, "%Y-%m-%d").date()
        except ValueError:
            return True
        return (today - ended).days > ANNUAL_STALE_DAYS
    checked = previous.get("annualCheckedAt")
    if isinstance(checked, str):
        try:
            last = datetime.strptime(checked, "%Y-%m-%d").date()
        except ValueError:
            return True
        return (today - last).days >= ANNUAL_RETRY_DAYS
    return True


def trailing_quarters(document):
    """(sum of the reported quarterly EPS of the newest trailing year, all four known) of a USD financials file, or None."""
    if not isinstance(document, dict) or document.get("currency") != "USD" or document.get("foreignReporter"):
        return None
    section = document.get("quarterly") or {}
    ends, values = section.get("end") or [], section.get("values") or {}
    if not ends:
        return None
    columns = [values.get(name) or [None] * len(ends) for name in ("epsDiluted", "epsBasic")]
    if any((m or {}).get("epsDiluted") for m in (section.get("yearBasis") or [])[-4:]):
        return None
    newest = datetime.strptime(ends[-1], "%Y-%m-%d")
    known = [finite_number(diluted if diluted is not None else basic)
             for end, diluted, basic in zip(ends, *columns, strict=False)
             if (newest - datetime.strptime(end, "%Y-%m-%d")).days <= TRAILING_YEAR_DAYS]
    present = [value for value in known if value is not None]
    return (sum(present), len(present) == 4) if present else None


def ttm_supported(eps, price, annual, quarters):
    """
    Whether a quoted EPS TTM can be a per-share figure of this price. Nothing is asked of one up to the price; above
    it Yahoo often divides by a share count from before a reverse split (CDT: 1,816,250 at 1.35 after annual losses),
    while a genuine one-off gain (LE: 10.75 at 7.21, one quarter of 10.56) or a cheap shipper shows in the reports.
    annual: latest fiscal-year EPS or None; quarters: trailing_quarters().
    """
    if price is None or price <= 0 or eps <= price:
        return True

    def agrees(value):
        return value is not None and value > 0 and eps / EPS_EVIDENCE_FACTOR <= value <= eps * EPS_EVIDENCE_FACTOR

    if quarters is not None and (agrees(quarters[0]) or quarters[1]):
        return agrees(quarters[0])
    return agrees(annual) and eps <= ABSURD_EPS_TO_PRICE * price


def proven_year(eps, stated, income, shares, quarters):
    """The four quarters add up to this EPS, and net income / diluted shares is close to it and not to `stated`."""
    if None in (eps, income, shares) or shares <= 0 or len(quarters) != 4 or None in quarters:
        return False
    off = abs(income - shares * eps)
    return (abs(sum(quarters) - eps) <= max(0.02, QUARTERS_TOLERANCE * abs(eps))
            and off <= shares * max(0.02, INCOME_TOLERANCE * abs(eps)) and 3 * off < abs(income - shares * stated))


def quarters_of_year(document, end):
    """Diluted EPS of the four quarters that end with the fiscal year, or []."""
    block = document.get("quarterly") or {}
    ends, eps = block.get("end") or [], (block.get("values") or {}).get("epsDiluted") or []
    if end not in ends or ends.index(end) < 3:
        return []
    last = ends.index(end)
    if any((m or {}).get("epsDiluted") for m in (block.get("yearBasis") or [])[last - 3:last + 1]):
        return []
    days = (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(ends[last - 3], "%Y-%m-%d")).days
    return [finite_number(value) for value in eps[last - 3:last + 1]] if days < TRAILING_YEAR_DAYS else []


def matches_basis(current, shares):
    return bool(shares and shares > 0 and SHARE_BASIS_RANGE[0] <= current / shares <= SHARE_BASIS_RANGE[1])


def recent_shares(document, end):
    """A later quarter can confirm today's count even after substantial issuance since the 10-K."""
    section = document.get("quarterly") or {}
    ends = section.get("end") or []
    shares = (section.get("values") or {}).get("dilutedShares") or []
    if not ends or ends[-1] <= end or len(shares) != len(ends):
        return None
    return finite_number(shares[-1])


def same_year_supported(document, end, current, stated, filed, income, shares):
    """Verify the unit of a reported EPS. Weighted averages change and quarterly EPS need not add up."""
    if not filed or not income or income * filed <= 0 or not shares or shares <= 0:
        return False
    split = document.get("split") or {}
    events = [(day, ratio) for day, ratio in split.get("events") or [] if day > end]
    if any(day > end for day, _ in split.get("proven") or []):
        return False  # an undated split may not be reflected in the carried history
    quarters = quarters_of_year(document, document["annual"]["end"][-1])
    annual_matches = matches_basis(current, shares)
    recent = recent_shares(document, end)
    if recent is not None and (recent <= 0 or abs(current / recent - 1) > RECENT_SHARE_TOLERANCE):
        return False
    # Keep the original independent proof for files without a subsequent quarter (e.g. ABNB).
    if (not events and annual_matches and matches_basis(current, income / filed)
            and proven_year(filed, stated, income, shares, quarters)):
        return True

    if recent is None:
        return False
    if events:
        # 'adjusted' alone can refer to an earlier split. Require the entire history through
        # the last event, the same factor in the two EPS, and reject a plausible old basis.
        if not split.get("adjusted") or (split.get("carried") or "") < max(day for day, _ in events):
            return False
        if any(not finite_number(ratio) or ratio <= 0 for _, ratio in events):
            return False
        factor = math.prod(ratio for _, ratio in events)
        return (factor > 0 and math.isclose(stated, filed * factor, rel_tol=SPLIT_TOLERANCE)
                and not matches_basis(current, shares / factor)
                and not matches_basis(current, recent / factor))

    # No split record: never infer a rescaling from a large EPS discrepancy. For ordinary
    # differences, require the annual count too, or unusually close confirmation from the
    # later quarter and the full year's EPS (VMRK: 390M annual, 774M latest).
    if not math.isclose(abs(stated), abs(filed), rel_tol=0.25):  # below a 3-for-2 discrepancy
        return False
    return annual_matches or (abs(current / recent - 1) <= ISSUANCE_TOLERANCE
                              and proven_year(filed, stated, income, shares, quarters))


def newer_annual(record, quote, document):
    """
    (eps, 'YYYY-MM-DD', fiscal year) of the newest complete fiscal year in a financials file (SEC, 350-380 days) when
    it is newer than the record's, contradicts Yahoo's figure for the same year with a proven one (ABNB 2025: 1.03 for
    4.03), or updates a value that came from here; None whenever anything is unsure: another
    currency or a foreign issuer (EPS per ordinary share, not per ADR), a rejected EPS grade, a share count that does
    not match today's (ITP: -1.68 on 14.5M shares, 0.5M after a reverse split), or no older year to replace
    (preferred shares carry the common stock's EPS in these files).
    """
    known = record.get("annualPeriodEnd")
    if not known or record.get("method") or not isinstance(document, dict) or document.get("currency") != "USD" \
            or document.get("foreignReporter"):
        return None
    if {"foreign-filer", "foreign-currency", "currency-changed", "eps-annual-summed"} & set(
            (document.get("quality") or {}).get("issues") or []):
        return None
    section = document.get("annual") or {}
    ends, values = section.get("end") or [], section.get("values") or {}
    if (not ends or not us_annual_pe.AnnualRow(document, len(ends) - 1).full_period()
            or not us_annual_pe.valid_split_entries(document.get('split') or {})):
        return None

    def last(name):
        column = section.get(name) or []
        return column[len(ends) - 1] if len(column) >= len(ends) else None

    def value(name):
        column = values.get(name) or []
        return finite_number(column[-1]) if len(column) == len(ends) else None

    grades, sources = last("epsQuality") or {}, last("fieldSrc") or {}
    # Annual EPS grades as in build_growth.eps_usable: B, C and D never count
    field = next((name for name in ("epsDiluted", "epsBasic")
                  if value(name) is not None and grades.get(name) not in ("B", "C", "D")), None)
    end, fiscal_year = last("secEnd") or ends[-1], last("fy")
    if field is None or not isinstance(fiscal_year, int) or sources.get(field, last("src")) != "sec":
        return None
    gap = (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(known, "%Y-%m-%d")).days
    market_cap, price = finite_number(quote.get("marketCap")), finite_number(quote.get("price"))
    if not market_cap or market_cap <= 0 or not price or price <= 0:
        return None
    current = quote.get("filedClassShares") or market_cap / price
    eps, income, shares = value(field), value("netIncome"), value("dilutedShares")
    if gap == 0 and record.get("annualSource") != SEC_ANNUAL_SOURCE:
        stated = finite_number(record.get("epsAnnual"))
        if field != "epsDiluted" or stated is None or round(abs(stated - eps) - CONTRADICTION * abs(eps), 10) <= 0:
            return None
        if quote.get("currency", "USD") != "USD" or document.get("adrRatio") or last("epsClass") \
                or last("shareBasisUnproven") or sources.get("dilutedShares", last("src")) != "sec":
            return None
        if not same_year_supported(document, end, current, stated, eps, income, shares):
            return None
        return round4(eps), end, fiscal_year

    if gap != 0 and gap < NEXT_FISCAL_YEAR_DAYS:
        return None
    split = document.get("split") or {}
    if not split.get("adjusted") and any(event[0] > end for event in split.get("events") or []):
        return None
    if not matches_basis(current, income / eps if income and eps else shares):
        return None
    return round4(eps), end, fiscal_year


def foreign_filed_annual(document, record, quote, rates):
    """The filed EPS per listed unit of the latest year, converted to USD, where its receipt is stored (filedEps) and it
    was filed on the stored net income's accounting basis. None without such a receipt: the record keeps the
    estimate from net income it has today. Without a rate the last conversion of the same filing stays.
    """
    if not document or not document.get("foreignReporter"):
        return None
    row = us_annual_pe.latest(document, quote.get("priceDate") or record.get("asOf"))
    stamp = (row.at("filedEps") or {}).get("epsDiluted") if row else None
    if not stamp:
        return None
    if (stamp.get("currency") != document.get("currency") or
            any(d > stamp.get("basisThrough", "") for d, _ in (document.get("split") or {}).get("events", []))):
        return {"epsAnnual": None, "annualPeriodEnd": row.end, "fiscalYear": row.year,
                "annualAssessment": {"status": "review", "reason": "share-basis"}}
    if (stamp["value"] != row.at("epsDiluted", values=True) or
                     abs(stamp["income"] - (row.at("netIncome", values=True) or 0)) > stamp["incomeRounding"]):
        return None
    prior = (record.get("foreignFiledAnnual") or {})
    rate = rates.get(stamp["currency"]) or (prior.get("rate") if prior.get("accession") == stamp["accn"]
                                            and prior.get("currency") == stamp["currency"] else None)
    if not rate and stamp["value"] > 0:
        return None                      # no rate today: a profit keeps today's estimate instead of a blank
    eps = round4(stamp["value"] / rate) if rate and rate > 0 else None
    status = "filed" if eps is not None else ("loss" if stamp["value"] < 0 else "review")
    if eps is not None and us_annual_pe.out_of_range(eps, quote.get("price")):
        eps, status = None, "review"
    return {"epsAnnual": eps, "annualPeriodEnd": row.end, "fiscalYear": row.year, "annualSource": "SEC（財報）",
            "annualAssessment": {"status": status, "reason": {"filed": "reported", "review": "share-basis", "loss": "filed-loss"}[status]},
            "foreignFiledAnnual": {"accession": stamp["accn"], "currency": stamp["currency"], "rate": rate,
                                   "period": row.end, "reportedPerListedShare": stamp["value"]}}


def annual_gap_valuation_inputs(document, record, quote, rates):
    """Do not let a historical blank-fill alone withdraw an existing usable P/E. Reapply the
    original decision with the newly filled cells masked when their currency/valuation basis
    is unusable. Old safety gates, independently confirmed losses/actions and TTM are untouched."""
    if not document or not document.get("foreignReporter") or (finite_number(record.get("epsAnnual")) or 0) <= 0:
        return document
    row = us_annual_pe.latest(document, quote.get("priceDate") or record.get("asOf"))
    stamp = ((row.at("filedEps") or {}).get("epsDiluted") or {}) if row else {}
    if stamp.get("rule") != "annual-diluted-gap-v1":
        return document
    decision = foreign_filed_annual(document, record, quote, rates)
    if decision is not None and (decision.get("epsAnnual") or (decision.get("annualAssessment") or {}).get("status") == "loss"):
        return document
    section = document["annual"]
    stamps = section["filedEps"]
    filled = {i for i, rec in enumerate(stamps) if ((rec or {}).get("epsDiluted") or {}).get("rule") ==
              "annual-diluted-gap-v1"}
    values = dict(section["values"], epsDiluted=[None if i in filled else v
                                                for i, v in enumerate(section["values"]["epsDiluted"])])
    old = [({k: v for k, v in r.items() if k != "epsDiluted"} or None) if i in filled else r
           for i, r in enumerate(stamps)]
    return {**document, "annual": {**section, "values": values, "filedEps": old}}


def guard_first_filing_pe(record, document, through):
    """A first SEC-only short history does not prove a full trailing year or a filed annual EPS.
    Only this explicitly marked cohort is considered. Existing vetted and ordinary records are unchanged.
    """
    if not (document or {}).get("secFirstFilingCik"):
        return False
    changed = False
    quarter = document.get("quarterly") or {}
    fy, fq = quarter.get("fy") or [], quarter.get("fq") or []
    ids = [y * 4 + q for y, q in zip(fy[-4:], fq[-4:], strict=False)
           if type(y) is int and type(q) is int and 1 <= q <= 4]
    full = trailing_quarters(document)
    valid_eps = bool(full and full[1])
    if document.get("foreignReporter"):
        # Do not reinterpret currency/share/GAAP for a complete foreign series. The ordinary
        # foreign PE builder retains its own basis and period protections.
        vals = quarter.get("values") or {}
        length = len(quarter.get("end") or [])
        valid_eps = length >= 4 and all(any(i < len(vals.get(k) or ()) and finite_number(vals[k][i]) is not None
                            for k in ("epsDiluted", "epsBasic")) for i in range(max(0, length - 4), length))
    if (not valid_eps or len(ids) != 4 or ids != list(range(ids[0], ids[0] + 4))):
        changed = record.get("epsTtm") is not None or "ttmSign" in record
        record["epsTtm"] = None
        record.pop("ttmSign", None)
    annual = us_annual_pe.latest(document, through)
    if (not annual or all(annual.filed(k) is None for k in ("epsDiluted", "epsBasic"))) and record.get("epsAnnual") is not None:
        record["epsAnnual"] = None
        changed = True
    return changed


def apply_newer_annuals(items, quotes, financials_dir, rates=None):
    """Annual EPS from the site's own financials where newer_annual has one, in place. → symbols no longer on
    Yahoo's figure since this run."""
    replaced = []
    ratios = read_json(os.path.join(os.path.dirname(__file__), "../../config/us-ads-ratios.json")) or {}
    for symbol, record in items.items():
        document = read_json(os.path.join(financials_dir, symbol.replace(".", "-") + ".json"))
        old_decision = record.get("annualAssessment") or {}
        seed = old_decision.get("input") or {}
        original = {**record, **seed}
        quote = quotes.get(symbol) or {}
        document = annual_gap_valuation_inputs(document, record, quote, rates or {"USD": 1})
        annual = newer_annual(original, quote, document)
        decision = foreign_filed_annual(document, record, quote, rates or {"USD": 1}) or us_annual_pe.review(
            original | {"annualAssessment": old_decision}, quote, document, annual, ratios.get("ratios", {}).get(symbol))
        if decision is not None:
            if any(record.get(k) != v for k, v in decision.items()):
                replaced.append(symbol)
            record.update(decision)
        elif annual is not None:
            if annual[1] != record.get("annualPeriodEnd") or record.get("annualSource") != SEC_ANNUAL_SOURCE or old_decision:
                replaced.append(symbol)
            record.pop("annualAssessment", None)
            record.update(epsAnnual=annual[0], annualPeriodEnd=annual[1], fiscalYear=annual[2], annualSource=SEC_ANNUAL_SOURCE)
        elif old_decision and document and quote.get("price") and seed:
            # Re-evaluate from the original observation, not an estimate/held value from yesterday.
            if old_decision.get("reason") == "range" and not us_annual_pe.out_of_range(seed.get("epsAnnual"), quote["price"]):
                record.pop("annualAssessment")
                for k, v in seed.items():
                    if v is not None:
                        record[k] = v
                    else:
                        record.pop(k, None)
                replaced.append(symbol)
        if guard_first_filing_pe(record, document, quote.get("priceDate") or record.get("asOf")) and symbol not in replaced:
            replaced.append(symbol)
    return replaced


def drop_unsupported_ttm(items, quotes, financials_dir):
    """Blank the EPS TTM values nothing supports, in place; the records stay. → symbols. The screener falls back to
    the annual P/E, so an annual EPS on the same impossible scale (SPRC: 98.07 at 0.33) goes too and is asked again."""
    dropped = []
    for symbol, record in items.items():
        price = (quotes.get(symbol) or {}).get("price")
        if record.get("ttmSign") or record["epsTtm"] is None or price is None or record["epsTtm"] <= price:
            continue
        document = read_json(os.path.join(financials_dir, symbol.replace(".", "-") + ".json"))
        if not ttm_supported(record["epsTtm"], price, record.get("epsAnnual"), trailing_quarters(document)):
            record["epsTtm"] = None
            if (record.get("epsAnnual") or 0) > ABSURD_EPS_TO_PRICE * price:
                record.update(epsAnnual=None, fiscalYear=None)
                record.pop("annualPeriodEnd", None)
                record.pop("annualSource", None)
            dropped.append(symbol)
    return dropped


def reconcile_ttm_signs(items, financials_dir, observation):
    """One published decision for all US readers. Recheck retained, still-unmarked quotes as well."""
    changed = []
    for symbol, record in items.items():
        quoted = finite_number(record.get("epsTtm"))
        # A previously reconciled snapshot preserves its result until a fresh quote is built.
        if not quoted or record.get("ttmSign"):
            continue
        path = os.path.join(financials_dir, symbol.replace(".", "-") + ".json")
        evidence = sign_evidence(read_json(path), quoted, observation, vendor_adr=bool(record.get("method")))
        if evidence is not None:
            record["epsTtm"], record["ttmSign"] = evidence
            changed.append(symbol)
    return changed


def hold_extreme_ttm(items, quotes):
    # Preserve the rejected input separately so every consumer agrees why the P/E is absent.
    changed = []
    for symbol, record in items.items():
        if us_annual_pe.out_of_range(record.get("epsTtm"), (quotes.get(symbol) or {}).get("price")):
            record["ttmRangeEps"], record["epsTtm"] = record["epsTtm"], None
            changed.append(symbol)
    return changed


def reconcile_retained_ttm():
    """The ordinary scheduled job also checks retained quotes if Yahoo fails before producing a file."""
    out_dir = os.environ.get("ATLAS_VALUATION_OUT_DIR") or "public/valuation"
    path = os.path.join(out_dir, "us.json")
    financials_dir = os.environ.get("ATLAS_FINANCIALS_DIR") or "../docs/report/financials"
    doc = read_json(path)
    if not isinstance(doc, dict) or doc.get("market") != "US" or doc.get("version") != 1:
        return
    items = doc.get("items")
    if not isinstance(items, dict):
        return
    # Retain the vendor's original asOf and document timestamp, even when a conflict is newly recognized.
    observation = datetime.now(timezone.utc).date().isoformat()
    universe = read_json(os.path.join(os.path.dirname(financials_dir), "universe.json")) or {}
    market = (universe.get("markets") or {}).get("US") or {}
    quotes = {}
    for raw in market.get("rows") or []:
        row = dict(zip(universe.get("fields") or [], raw, strict=False))
        if isinstance(row.get("symbol"), str) and row.get("asOf") == market.get("asOf"):
            quotes[row["symbol"]] = {"price": row.get("close"), "marketCap": row.get("marketCap"),
                                      "priceDate": row.get("asOf")}
    annual_changes = apply_newer_annuals(items, quotes, financials_dir)
    changed = reconcile_ttm_signs(items, financials_dir, observation)
    range_changes = hold_extreme_ttm(items, quotes)
    if changed or annual_changes or range_changes:
        write_atomic(path, doc)
    print(json.dumps({"retainedTtmSignConflicts": changed, "reviewedAnnual": len(annual_changes),
                      "withheldTtmRange": len(range_changes)}))


def build_record(eps_ttm, annual, previous, today_iso, annual_checked, adr=False):
    previous = previous or {}
    if adr:
        # Re-computed every run from net income; never carry over a per-share value
        previous = {}
    record = {
        "epsTtm": eps_ttm,
        "epsAnnual": previous.get("epsAnnual"),
        "fiscalYear": previous.get("fiscalYear"),
        "asOf": today_iso,
        "source": SOURCE,
    }
    if adr:
        record["method"] = "net income / ADR count"
    if previous.get("annualPeriodEnd"):
        record["annualPeriodEnd"] = previous["annualPeriodEnd"]
    if annual is None and previous.get("annualSource"):
        record["annualSource"] = previous["annualSource"]
    if annual is None and previous.get("annualAssessment"):
        record["annualAssessment"] = previous["annualAssessment"]
    if annual is not None:
        eps, period_end = annual
        record["epsAnnual"] = eps
        record["fiscalYear"] = int(period_end[:4])
        record["annualPeriodEnd"] = period_end
    if annual_checked:
        record["annualCheckedAt"] = today_iso
    elif previous.get("annualCheckedAt"):
        record["annualCheckedAt"] = previous["annualCheckedAt"]
    return record


def check_shrink(items, previous_items):
    """A partial symbol directory or failed quote batches must not silently drop thousands of
    stocks; failing keeps the previously deployed file."""
    if previous_items and len(items) < len(previous_items) * MAX_SHRINK_RATIO:
        raise RuntimeError(f"only {len(items)} records vs {len(previous_items)} previously")


def read_json(path):
    return jsonio.read_json(path, None)


def write_atomic(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return jsonio.write_json_atomic(path, value, compact=True, newline=True, allow_nan=True,
                                   create_dirs=False, mode=0o666)


class Yahoo:
    def __init__(self):
        from curl_cffi import requests as curl_requests

        self.session = curl_requests.Session(impersonate="chrome")
        self.session.get("https://fc.yahoo.com/", timeout=20)
        response = self.session.get(
            "https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=20
        )
        crumb = response.text.strip()
        if response.status_code != 200 or not crumb or "<" in crumb:
            raise RuntimeError(f"Yahoo crumb HTTP {response.status_code}: {crumb[:80]!r}")
        self.crumb = crumb

    def get_json(self, url, params):
        response = self.session.get(url, params={**params, "crumb": self.crumb}, timeout=30)
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response.json()


def main():
    directory_path = os.environ.get("ATLAS_DIRECTORY_PATH") or "public/symbols/directory.json"
    out_dir = os.environ.get("ATLAS_VALUATION_OUT_DIR") or "public/valuation"
    budget = float(os.environ.get("YAHOO_ANNUAL_BUDGET_SECONDS") or 900)
    out_path = os.path.join(out_dir, "us.json")

    symbols = us_symbols_from_directory(read_json(directory_path))
    if len(symbols) < MIN_US_RECORDS:
        raise RuntimeError(f"directory has only {len(symbols)} US symbols")

    previous_doc = read_json(out_path) or {}
    previous_items = {}
    if previous_doc.get("source", "").startswith(SOURCE):
        previous_items = previous_doc.get("items") or {}

    now = datetime.now(timezone.utc)
    today = now.date()
    today_iso = today.isoformat()
    yahoo = Yahoo()

    quotes = {}
    failures = 0
    for start in range(0, len(symbols), QUOTE_BATCH):
        batch = symbols[start:start + QUOTE_BATCH]
        try:
            payload = yahoo.get_json(
                QUOTE_URL,
                {
                    "symbols": ",".join(batch),
                    "fields": "symbol,epsTrailingTwelveMonths,financialCurrency,quoteType,"
                              "marketCap,regularMarketPrice,regularMarketTime",
                },
            )
            quotes.update(parse_quotes(payload))
            failures = 0
        except Exception as error:  # noqa: BLE001 - keep going; the count check decides
            failures += 1
            print(f"quote batch {start}: {error}", file=sys.stderr)
            if failures >= 3:
                raise RuntimeError(f"quote requests keep failing: {error}") from error
        time.sleep(QUOTE_DELAY)

    # The report is restored by the existing job. Only use matched class shares to validate domestic filed EPS.
    public_universe = read_json(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../docs/report/universe.json"))
    cap_basis.valuation_counts(public_universe or {}, quotes, (public_universe or {}).get("markets", {}).get("US", {}).get("asOf"))
    eps_ttm = {symbol: q["eps"] for symbol, q in quotes.items() if q["currency"] == "USD"}
    if len(eps_ttm) < MIN_US_RECORDS:
        raise RuntimeError(f"only {len(eps_ttm)} US quotes with EPS")
    period2 = int(now.timestamp())
    period1 = int((now - timedelta(days=5 * 365)).timestamp())

    # ADRs and other companies reporting in a foreign currency
    foreign = {symbol: q for symbol, q in quotes.items() if q["currency"] != "USD"}
    adr = {}
    adr_skipped = 0
    rates = {"USD": 1.0}
    if foreign:
        currencies = sorted({q["currency"] for q in foreign.values()})
        try:
            rates = parse_fx(yahoo.get_json(
                QUOTE_URL,
                {"symbols": ",".join(f"{c}=X" for c in currencies), "fields": "symbol,regularMarketPrice"},
            ))
        except Exception as error:  # noqa: BLE001 - ADRs are optional
            print(f"::warning::FX quotes failed, ADRs skipped: {error}")
            foreign = {}
    adr_deadline = time.monotonic() + ADR_BUDGET_SECONDS
    failures = 0
    for symbol, quote in sorted(foreign.items()):
        if time.monotonic() > adr_deadline or failures >= MAX_CONSECUTIVE_FAILURES:
            break
        try:
            payload = yahoo.get_json(
                TIMESERIES_URL.format(symbol=symbol),
                {
                    "symbol": symbol,
                    "type": "trailingNetIncomeCommonStockholders,annualNetIncomeCommonStockholders",
                    "period1": period1,
                    "period2": period2,
                },
            )
            failures = 0
        except Exception:  # noqa: BLE001
            failures += 1
            continue
        finally:
            time.sleep(ANNUAL_DELAY)
        result = adr_valuation(quote, parse_net_income(payload), rates)
        if result is None:
            adr_skipped += 1
        else:
            adr[symbol] = result

    annual = {}
    checked = set()
    pending = [symbol for symbol in eps_ttm if needs_annual(previous_items.get(symbol), today)]
    deadline = time.monotonic() + budget
    failures = 0
    stop_reason = None
    for symbol in pending:
        if time.monotonic() > deadline:
            stop_reason = "time budget"
            break
        try:
            payload = yahoo.get_json(
                TIMESERIES_URL.format(symbol=symbol),
                {
                    "symbol": symbol,
                    "type": "annualDilutedEPS,annualBasicEPS",
                    "period1": period1,
                    "period2": period2,
                },
            )
            checked.add(symbol)
            result = parse_annual(payload)
            if result is not None:
                annual[symbol] = result
            failures = 0
        except Exception as error:  # noqa: BLE001
            failures += 1
            if failures >= MAX_CONSECUTIVE_FAILURES:
                stop_reason = f"{failures} consecutive failures ({error})"
                break
        time.sleep(ANNUAL_DELAY)

    items = {
        symbol: build_record(
            eps,
            annual.get(symbol),
            previous_items.get(symbol),
            today_iso,
            symbol in checked,
        )
        for symbol, eps in sorted(eps_ttm.items())
    }
    for symbol, (eps, adr_annual) in adr.items():
        items[symbol] = build_record(eps, adr_annual, None, today_iso, True, adr=True)
    items = dict(sorted(items.items()))
    financials_dir = os.environ.get("ATLAS_FINANCIALS_DIR") or "../docs/report/financials"
    newer = apply_newer_annuals(items, quotes, financials_dir, rates)
    sign_conflicts = reconcile_ttm_signs(items, financials_dir, today_iso)
    hold_extreme_ttm(items, quotes)
    unsupported = drop_unsupported_ttm(items, quotes, financials_dir)

    check_shrink(items, previous_items)

    document = {
        "version": 1,
        "market": "US",
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "source": f"{SOURCE} (v7 quote epsTrailingTwelveMonths; fundamentals-timeseries annualDilutedEPS)",
        "notes": (
            "epsTtm refreshed every run; epsAnnual = latest fiscal year, re-checked after the period "
            "is over ~13 months old; a newer complete year from the site's SEC financials replaces it "
            "(annualSource), and so does the same year when reported diluted EPS differs by over 5% "
            "and its share basis is verified. annualAssessment retains the input and decision; latest SEC losses "
            "need no guessed EPS, and estimates are for valuation only. Implausible annual and TTM multiples "
            "are withheld pending share-basis verification. Foreign-currency reporters (ADRs, method field): the filed EPS per ADR at today's rate where its share basis is proven (foreignFiledAnnual), else EPS per ADR = "
            "net income in USD at today's rate / (market cap / price); epsTtm kept only when Yahoo's "
            "quote agrees within 35%. An epsTtm above the price that no reported EPS supports is null. "
            "ttmSign records a sign disagreement, using validated filed EPS or no figure. asOf = data date."
        ),
        "items": items,
    }
    size = write_atomic(out_path, document)
    print(json.dumps({
        "market": "US",
        "records": len(items),
        "withAnnual": sum(1 for item in items.values() if item.get("epsAnnual") is not None),
        "annualFromFinancials": newer,
        "ttmUnsupported": unsupported,
        "ttmSignConflicts": sign_conflicts,
        "adr": len(adr),
        "adrSkipped": adr_skipped,
        "adrNotChecked": len(foreign) - len(adr) - adr_skipped,
        "annualRequested": len(checked),
        "annualPending": len(pending) - len(checked),
        "annualStopped": stop_reason,
        "bytes": size,
    }))
    if stop_reason and stop_reason != "time budget":
        print(f"::warning::US annual EPS refresh stopped early: {stop_reason}")


if __name__ == "__main__":
    retained_only = sys.argv[1:] == ["--reconcile-retained-ttm"]
    try:
        reconcile_retained_ttm() if retained_only else main()
    except Exception as error:  # noqa: BLE001
        print(f"::warning::US valuation not rebuilt (previous quotes kept): {error}")
        if not retained_only:
            try:
                reconcile_retained_ttm()
            except Exception as retained_error:  # noqa: BLE001 - preserve the last published snapshot
                print(f"Retained US TTM sign check failed: {retained_error}")
        sys.exit(1)
