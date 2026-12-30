"""Reconcile the *comparison*, never an issuer's stored EPS, using co-filed, unit-tagged facts.

No network here. A deposited receipt can be replayed only for the identical fiscal period, raw
triple and currency. An ADS listing, split event, or near integer ratio on its own proves nothing.
"""
from collections import defaultdict
from datetime import date
from math import isclose, isfinite
import re

EPS = 'EarningsPerShareDiluted'
BOTH = 'EarningsPerShareBasicAndDiluted'
BASIC = 'EarningsPerShareBasic'
SH = 'WeightedAverageNumberOfDilutedSharesOutstanding'
NET = ('NetIncomeLoss', 'ProfitLoss')
COMMON = ('NetIncomeLossAvailableToCommonStockholdersDiluted', 'NetIncomeLossAvailableToCommonStockholdersBasic')
ADS = 'EntityListingDepositoryReceiptRatio'  # DEI: ordinary shares represented by one ADR
TAGS = {**dict.fromkeys((EPS, BOTH, BASIC), '/shares'), SH: 'shares',
        **dict.fromkeys((*NET, *COMMON), 'money')}
ACC = re.compile(r'\d{10}-\d{2}-\d{6}')
SYMBOL = re.compile(r'[A-Z0-9][A-Z0-9.-]{0,15}')


def finite(v):
    return type(v) in (int, float) and isfinite(v)


def day(v):
    if not isinstance(v, str) or len(v) != 10:
        return None
    try:
        parsed = date.fromisoformat(v)
        return parsed if parsed.isoformat() == v else None
    except ValueError:
        return None


def gap(a, b):
    return max(abs(a), abs(b)) / min(abs(a), abs(b)) if a and b else None


def same(a, b):
    return finite(a) and finite(b) and isclose(a, b, rel_tol=1e-9, abs_tol=1e-10)


def explains(eps, value):
    # Require same sign, the original 2x check to clear AND filed EPS-level agreement.
    return eps * value > 0 and gap(eps, value) <= 2 and abs(eps-value) <= max(.0051, abs(eps) * .01)


def groups(payload, currency, cutoff, ends=None):
    """Group by exact XBRL start, end and accession; conflicting duplicate contexts omit that tag."""
    entries = defaultdict(dict)
    cik = str(payload.get('cik') or '')
    if not (cik.isascii() and cik.isdigit() and 0 < int(cik) < 10**10):
        return []
    ratio_by_filing = defaultdict(set)
    dei = ((payload.get('facts') or {}).get('dei') or {}).get(ADS) or {}
    for p in (dei.get('units') or {}).get('pure', []):
        if (isinstance(p, dict) and finite(p.get('val')) and p['val'] > 0 and day(p.get('end'))
                and day(p.get('filed')) and p['end'] <= p['filed'] <= cutoff):
            ratio_by_filing[p.get('accn'), p['end']].add(p['val'])
    for tag, unit in TAGS.items():
        unit = (currency + unit if unit.startswith('/') else currency if unit == 'money' else unit)
        facts = ((payload.get('facts') or {}).get('us-gaap') or {}).get(tag) or {}
        for p in (facts.get('units') or {}).get(unit, []):
            if not isinstance(p, dict) or not finite(p.get('val')) or (ends is not None and p.get('end') not in ends):
                continue
            start, end, filed, acc, form = (p.get(k) for k in ('start', 'end', 'filed', 'accn', 'form'))
            if (not day(start) or not day(end) or not day(filed) or not start < end <= filed <= cutoff
                    or not isinstance(acc, str) or not ACC.fullmatch(acc) or form not in ('10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A')):
                continue
            fields = entries[(start, end, filed, acc, form)]
            val = p['val']
            fields[tag] = val if tag not in fields or fields[tag] == val else None
    return [dict(cik=cik.zfill(10), start=k[0], end=k[1], filed=k[2], accession=k[3], form=k[4],
                 currency=currency, depositaryRatios=sorted(ratio_by_filing[k[3], k[1]]), values={t:v for t,v in vals.items() if v is not None})
            for k,vals in sorted(entries.items()) if any(finite(vals.get(t)) for t in (EPS,BOTH))
            and finite(vals.get(SH)) and any(finite(vals.get(t)) for t in (*NET,*COMMON))]


def candidates(raw, group, peers, splits, ads_ratio):
    """(reason, calculation EPS, source numerator/denominator, lineage)."""
    eps, income, shares = raw
    v = group['values']
    filed_eps, filed_shares = v.get(EPS, v.get(BOTH)), v.get(SH)
    if not finite(filed_eps) or not finite(filed_shares) or filed_shares <= 0:
        return
    nets = [(tag,v[tag]) for tag in (*COMMON,*NET) if finite(v.get(tag))]
    for tag, n in nets:
        if not n:
            continue
        # Basic common numerator is not a diluted numerator when the two EPS differ.
        if tag == COMMON[1] and not same(v.get(BASIC, v.get(BOTH)), filed_eps):
            continue
        filing_url = f"https://www.sec.gov/Archives/edgar/data/{int(group['cik'])}/{group['accession'].replace('-', '')}/"
        evidence = {'filing': group, 'filingUrl': group.get('sourceUrl') or filing_url,
                    'numeratorTag': group.get('incomeLabel', tag), 'shareTag': group.get('shareLabel', SH)}
        if same(eps, filed_eps) and same(shares, filed_shares) and tag in COMMON and not same(n, income):
            # Bind the archived consolidated/parent income to this very filing, not merely a similar EPS.
            if any(same(v.get(t), income) for t in NET):
                yield 'common-numerator', n/filed_shares, n, filed_shares, evidence
        if same(eps, filed_eps):
            # Two fields must match the independent filing. The third must match its EXPLICIT XBRL
            # unit scaled by 10³/10⁶ (allow terminal rounding in a displayed share count only).
            for scale in (.000001,.001,1000,1_000_000):
                if (same(n, income) and not same(shares, filed_shares)
                        and isclose(shares*scale, filed_shares, rel_tol=.0002)):
                    yield 'share-unit', n/filed_shares, n, filed_shares, {**evidence, 'factor': scale, 'unit': 'shares'}
                if same(shares, filed_shares) and not same(n, income) and same(income*scale, n):
                    yield 'income-unit', n/filed_shares, n, filed_shares, {**evidence, 'factor': scale, 'unit': group['currency']}
            if same(n, income) and not same(shares, filed_shares):
                for event, factor in splits:
                    if not (group['end'] < event <= group['filed'] and same(shares*factor, filed_shares)):
                        continue
                    # Require a second filing for the very SAME period on the old basis: both
                    # reported split fields and absolute income must track the dated event.
                    for old in peers:
                        ov = old['values']
                        if (old['start'] == group['start'] and old['cik'] == group['cik'] and old['filed'] < event
                                and old['accession'] != group['accession']
                                and same(ov.get(SH), shares) and same(ov.get(tag), n)
                                and same(ov.get(EPS, ov.get(BOTH)), filed_eps*factor)):
                            yield 'split', n/filed_shares, n, filed_shares, {**evidence, 'priorFiling': old,
                                                                           'eventDate': event, 'factor': factor}
        if (finite(ads_ratio) and ads_ratio > 0 and ads_ratio != 1
                and group.get('depositaryRatios') == [ads_ratio] and same(filed_eps * ads_ratio, eps)
                and same(filed_shares, shares) and same(n, income)):
            # The issuer reports the ratio for this period/accession, and the archive explicitly
            # labels its SEC EPS as ADS-basis. A registry
            # multiplier alone would double-convert archives that already store ADS shares.
            yield 'adr', n / (filed_shares/ads_ratio), n, filed_shares/ads_ratio, {**evidence, 'factor': ads_ratio,
                                                                               'ratioTag': 'dei:'+ADS, 'storedEpsBasis': 'ADR'}


def reconcile(raw, kind, end, currency, refs, cutoff, splits=(), ads_ratio=None):
    length = (315,390) if kind == 'annual' else (75,110)
    valid = []
    for g in refs:
        if not isinstance(g, dict) or g.get('currency') != currency or g.get('end') != end:
            continue
        start_d, end_d = day(g.get('start')), day(end)
        if (not start_d or not end_d or not length[0] <= (end_d-start_d).days+1 <= length[1]
                or not day(g.get('filed')) or not end <= g['filed'] <= cutoff
                or not isinstance(g.get('cik'), str) or not re.fullmatch(r'\d{10}',g['cik'])
                or not ACC.fullmatch(str(g.get('accession',''))) or not isinstance(g.get('values'),dict)):
            continue
        annual = ('10-K','10-K/A','20-F','20-F/A','40-F','40-F/A')
        if g.get('form') == '8-K' and g.get('sourceKind') == 'issuer-exhibit' and kind == 'quarterly':
            prefix = f"https://www.sec.gov/Archives/edgar/data/{int(g['cik'])}/{g['accession'].replace('-', '')}/"
            if (not str(g.get('sourceUrl') or '').startswith(prefix) or not g.get('document')
                    or not finite(g.get('displayedShares')) or not finite(g.get('shareScale'))
                    or not same(g['displayedShares']*g['shareScale'],g['values'].get(SH))):
                continue
        elif g.get('form') not in (annual if kind == 'annual' else (*annual,'10-Q','10-Q/A')):
            continue
        valid.append(g)
    if len({g['cik'] for g in valid}) != 1 or len({g['start'] for g in valid}) != 1:
        return None
    solutions = []
    for g in sorted(valid, key=lambda r:(r['filed'],r['accession']), reverse=True):
        for reason, value, n, sh, receipt in candidates(raw, g, valid, splits, ads_ratio):
            if finite(value) and explains(raw[0], value):
                solutions.append(dict(reason=reason, comparisonEps=value, numerator=n, denominator=sh, evidence=receipt))
    if not solutions:
        return None
    preferred = solutions[0]
    if any(not same(s['comparisonEps'],preferred['comparisonEps']) or s['reason'] != preferred['reason']
           for s in solutions):
        return None
    return preferred
