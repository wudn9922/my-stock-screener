"""Review the EPS used for US valuation. Filing data is read-only; a missing EPS is not zero."""
from __future__ import annotations

from datetime import date
from math import isclose, isfinite, prod


def number(v):
    return v if type(v) in (int, float) and isfinite(v) else None


def day(v):
    try:
        return date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
    except ValueError:
        return None


def out_of_range(eps, price):
    eps, price = number(eps), number(price)
    return eps is not None and price is not None and price > 0 and (
        abs(eps) > 100 * price or (eps > 0 and price / eps < .5))


def differs(a, b):
    # Matches the public statement cross-check (five cents or 5%, whichever is larger).
    return abs(a - b) > max(.05, .05 * max(abs(a), abs(b))) + 1e-10


class AnnualRow:
    def __init__(self, doc, i):
        self.section = doc['annual']
        self.i = i
        self.key = self.section['end'][i]
        self.end = self.at('secEnd') or self.key
        self.year = self.at('fy')

    def at(self, key, values=False):
        column = (self.section.get('values', {}) if values else self.section).get(key)
        return column[self.i] if isinstance(column, list) and self.i < len(column) else None

    def full_period(self):
        # The annual statement table is already duration-checked by the SEC importer.
        # If a local receipt gives a more precise window, a transition/stub is not a year.
        for name in ('secFilingBasis', 'epsFiling'):
            receipt = self.at(name) or {}
            if not isinstance(receipt, dict):
                return False
            if receipt.get('form') in ('10-KT', '10-KT/A', '10-QT', '10-QT/A'):
                return False
            if receipt.get('start'):
                start, end = day(receipt['start']), day(receipt.get('end') or self.end)
                if end != day(self.end) or not start or not end or not 350 <= (end - start).days + 1 <= 380:
                    return False
        return True

    def filed(self, field):
        value = number(self.at(field, values=True))
        src = (self.at('fieldSrc') or {}).get(field, self.at('src'))
        if src != 'sec' or (self.at('yearBasis') or {}).get(field) in ('quarter-sum', 'estimated'):
            return None
        if (self.at('epsQuality') or {}).get(field) in ('Y', 'D', 'C', 'B'):
            return None
        return value


def latest(doc, through):
    if not isinstance(doc, dict):
        return None
    block = doc.get('annual') or {}
    for i in reversed(range(len(block.get('end') or []))):
        row = AnnualRow(doc, i)
        if not day(row.end) or (through and row.end > through) or type(row.year) is not int or not row.full_period():
            continue
        if any(row.filed(f) is not None for f in ('netIncome', 'revenue', 'epsDiluted')):
            return row
    return None


def valid_split_entries(split):
    if not isinstance(split, dict):
        return False
    for key in ('events', 'proven'):
        entries = split.get(key) or []
        if not isinstance(entries, (list, tuple)):
            return False
        for e in entries:
            if (not isinstance(e, (list, tuple)) or len(e) != 2 or not day(e[0])
                    or not number(e[1]) or e[1] <= 0):
                return False
    return True


def adjusted_eps(doc, row, filed, through, quote):
    """Return EPS on the present basis, or None if the split's coverage/direction cannot be verified."""
    split = doc.get('split') or {}
    if not valid_split_entries(split):
        return None
    # A proven discrepancy by itself does not establish the effective date of a share action.
    if any(d > row.end and (not through or d <= through) for d, _ in split.get('proven') or ()):
        return None
    events = [(d, r) for d, r in split.get('events') or () if d > row.end and (not through or d <= through)]
    if not events:
        return filed
    last = max(e[0] for e in events)
    if split.get('adjusted'):
        # 'adjusted' without proof through the last action can describe an older split.
        return filed if (split.get('carried') or '') >= last else None
    # Do not re-scale an already restated comparative or an ADR/class-specific quantity.
    filing = row.at('secFilingBasis') or row.at('epsFiling') or {}
    if doc.get('foreignReporter') or doc.get('adrRatio') or row.at('epsClass') or row.at('shareBasisUnproven'):
        return None
    if filing.get('restated') or (filing.get('filed') or '') >= min(e[0] for e in events):
        return None
    shares, income = row.filed('dilutedShares'), row.filed('netIncome')
    cap, price = number(quote.get('marketCap')), number(quote.get('price'))
    now = number(quote.get('filedClassShares')) or (cap / price if price and price > 0 and cap else None)
    factor = prod(e[1] for e in events)  # new shares per old share
    if not now or not shares or shares <= 0 or not factor or not isfinite(factor) or not income or not filed:
        return None
    if (not isclose(now, shares * factor, rel_tol=.1) or isclose(now, shares, rel_tol=.1)
            or not isclose(income / shares, filed, rel_tol=.05, abs_tol=.01)):
        return None
    return filed / factor


def estimate(row, doc, quote, through):
    shares, income = row.filed('dilutedShares'), row.filed('netIncome')
    if not shares or shares <= 0 or not income or income <= 0:
        return None
    # Only for the valuation denominator, never an entry in epsBasic/epsDiluted. Reject
    # consolidated profit with minorities, class allocations and mixed-edition retained fields.
    basis = row.at('secFilingBasis') or {}
    reported = set(basis.get('reportedFields', ()))
    class_specific = any(any((doc.get(block) or {}).get('epsClass') or ()) for block in ('quarterly', 'annual'))
    if class_specific or row.at('shareBasisUnproven') or (basis and (
            not {'netIncome', 'dilutedShares'} <= reported or
            {'netIncome', 'dilutedShares'} & set(basis.get('retainedFields', ())))):
        return None
    tags = set((doc.get('secConcepts') or {}).get('netIncome', ()))
    if tags and not tags <= {'NetIncomeLoss', 'NetIncomeLossAvailableToCommonStockholdersBasic',
                              'NetIncomeLossAvailableToCommonStockholdersDiluted'}:
        return None
    # Shares already adjusted by the builder must not be corrected a second time.
    return adjusted_eps(doc, row, income / shares, through, quote)


def review(record, quote, doc, strong=None, ads=None):
    """An optional decision plus its vendor input; repeatable across refreshes and late SEC data."""
    marker = record.get('annualAssessment') or {}
    seed = marker.get('input') or {k: record.get(k) for k in ('epsAnnual', 'fiscalYear', 'annualPeriodEnd', 'annualSource')}
    old_eps, old_end, old_year = number(seed.get('epsAnnual')), seed.get('annualPeriodEnd'), seed.get('fiscalYear')
    through = quote.get('priceDate') or record.get('asOf')
    row = latest(doc, through)
    end, fiscal = old_end, old_year

    def decision(status, why, eps=None):
        return {'epsAnnual': None if eps is None else round(eps, 4), 'annualPeriodEnd': end, 'fiscalYear': fiscal,
                'annualSource': 'SEC（財報）' if row and end == row.end else seed.get('annualSource') or record.get('source'),
                'annualAssessment': {'status': status, 'reason': why, 'input': seed}}

    same = bool(row and (old_end in (row.key, row.end) or (day(old_end) and old_year == row.year and
                 abs((day(row.end) - day(old_end)).days) <= 7)))
    # 52/53-week and vendor calendar month-ends can name the same year. A month-end
    # difference alone is never a new year. A newer complete filed fiscal year is authoritative.
    newer = bool(row and ((type(old_year) is int and row.year > old_year and
                         (not day(old_end) or day(row.end) > day(old_end))) or
                         (type(old_year) is not int and day(old_end) and (day(row.end) - day(old_end)).days >= 300)))
    if not same and not newer:
        if out_of_range(old_eps, quote.get('price')):
            return decision('review', 'range')
        return None
    end, fiscal = row.end, row.year
    income, diluted = row.filed('netIncome'), row.filed('epsDiluted')
    basic = row.filed('epsBasic')
    if (newer and income is not None and income < 0 and (basic is None or basic <= 0)
            and (diluted is None or (diluted <= 0 and (strong is None or out_of_range(diluted, quote.get('price')))))):
        # A loss needs no assumption about exchange rate, ADR ratio or number of shares.
        return decision('loss', 'filed-loss')
    if strong is not None and out_of_range(strong[0], quote.get('price')):
        return decision('review', 'range')
    issues = set((doc.get('quality') or {}).get('issues', ()))
    adr = doc.get('adrRatio') or {}
    foreign = doc.get('foreignReporter') or record.get('method') or adr
    normalized = (doc.get('currency') == 'USD' and quote.get('currency', 'USD') == 'USD'
                  and not issues & {'currency-changed', 'eps-annual-summed'} and
                  (not foreign or (adr.get('basis') == 'ADR' and (number(adr.get('pairs')) or 0) >= 3)))
    if not normalized or row.at('shareBasisUnproven'):
        if newer:
            return decision('review', 'share-basis') if diluted is not None else decision('missing', 'missing-eps')
        if out_of_range(old_eps, quote.get('price')):
            return decision('review', 'range')
        return None
    # Domestic ADS filings may still be per ordinary share (e.g. GPCR).
    per_ads = ads.get('shares', 1) if ads and not foreign else 1
    if ads and ads.get('perAdsBelow'):
        shares = row.filed('dilutedShares')
        if shares is None:
            return decision('review', 'share-basis') if newer or diluted is not None else None
        if shares < ads['perAdsBelow']:
            per_ads = 1
    known = None if diluted is None else adjusted_eps(doc, row, diluted, through, quote)
    if known is not None:
        known *= per_ads
    if strong is not None and (diluted is None or per_ads == 1 and known == diluted):
        # Existing corroboration is stronger than resemblance between two EPS values.
        return None
    if known is not None and not row.at('epsClass'):
        split = doc.get('split') or {}
        later = [(d, r) for d, r in (split.get('events') or ()) if d > row.end and (not through or d <= through)]
        # The financials loader already carried the reported EPS through these dated splits.
        # Convert ONLY the pre-action vendor observation for comparison, never the filed value again.
        if (same and old_eps and later and split.get('adjusted') and
                (split.get('carried') or '') >= max(d for d, _ in later)):
            product = prod(r for _, r in later)
            if product > 0 and isclose(old_eps / product, known, rel_tol=.03, abs_tol=.005):
                return decision('review', 'range') if out_of_range(known, quote.get('price')) else decision('filed', 'split-adjusted', known)
        # Do not bypass stricter existing checks for domestic class/basis or unsupported raw EPS.
        if newer and not (foreign or ads or strong or known != diluted):
            return decision('review', 'share-basis')
        if newer or (same and old_eps is not None and differs(old_eps, diluted) and not differs(old_eps, known)):
            if out_of_range(known, quote.get('price')):
                return decision('review', 'range')
            return decision('filed', 'split-adjusted' if known != diluted else 'reported', known)
        if same and known != diluted and old_eps is not None and not differs(old_eps, diluted):
            if out_of_range(known, quote.get('price')):
                return decision('review', 'range')
            return decision('filed', 'split-adjusted', known)
    if newer:
        if diluted is None and basic is None and income is not None and income > 0 and not (foreign or ads):
            eps = estimate(row, doc, quote, through)
            if eps is not None:
                return decision('review', 'range') if out_of_range(eps, quote.get('price')) else decision('estimated', 'income-shares', eps)
        return decision('missing', 'missing-eps') if diluted is None else decision('review', 'share-basis')
    if out_of_range(old_eps, quote.get('price')):
        return decision('review', 'range')
    if diluted is None and basic is not None and old_eps is not None:
        # The market series may report diluted or basic EPS. A conflicting unadjusted
        # basic EPS is grounds for review, not a replacement for a filed diluted amount.
        per_basic = adjusted_eps(doc, row, basic, through, quote)
        if per_basic is None or differs(per_basic * per_ads, old_eps):
            return decision('review', 'share-basis')
    if marker and known is not None and old_eps is not None and not differs(known, old_eps):
        return decision('filed', 'reported', known)
    if diluted is not None and (known is None or old_eps is not None and differs(known, old_eps)):
        return decision('review', 'share-basis')
    return None
