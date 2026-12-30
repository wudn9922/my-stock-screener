"""Publish explainable EPS comparison results, outside the durable raw financials directory."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path

from financial_basis_evidence import SYMBOL, day, finite, gap, groups, reconcile

DETAIL = 'audits/financials/basis-review.json'
SYMBOLS = 'audits/financials/basis-review-symbols.json'
SEED = Path(__file__).resolve().parents[2] / 'config/financial-basis-receipts.json'
EXHIBITS = SEED.with_name('financial-basis-exhibits.json')
INPUT = ('epsDiluted','netIncome','dilutedShares')


def load(path, fallback):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return fallback


def capture(path, symbol, expected_cik, payload, fin):
    """An already-fetched SEC response, no request, scratch only; retain only relevant form facts."""
    if not SYMBOL.fullmatch(symbol) or not isinstance(payload, dict) or str(payload.get('cik','')).zfill(10) != expected_cik:
        return
    doc = load(Path(fin) / (symbol+'.json'), {})
    if doc.get('market') != 'US' or doc.get('symbol') != symbol or not isinstance(doc.get('currency'), str):
        return
    from financial_basis_review import at, checks
    wanted = {end for kind in ('annual','quarterly') for i,e,code,*_ in checks(doc.get(kind) or {},symbol=symbol)
              if code == 'epsRatioReview' for end in [at(doc[kind],'secEnd',i) or e]}
    if not wanted:
        return
    facts = [g for g in groups(payload,doc['currency'],'9999-12-31') if g['end'] in wanted]
    from build_valuation_us import write_atomic
    write_atomic(str(Path(path)/(symbol+'.json')), {'symbol':symbol, 'cik':expected_cik, 'groups':facts})


def saved_receipts(previous):
    old = {}
    for row in previous.get('rows', []):
        proof = (row.get('resolution') or {}).get('evidence') or {}
        if proof.get('filing') or row.get('evidenceCheckedOn'):
            old[row['symbol'],row['period'],row['end'],tuple(row[k] for k in INPUT)] = (row.get('evidenceCheckedOn'), [
                proof[k] for k in ('filing','priorFiling') if k in proof])
    return old


def build_review(records, finding, cutoff, *, old=None, seed=None, staged=None, exhibits=None):
    """Every flagged period appears exactly once. Same issuer and raw triple bind persisted witnesses."""
    from financial_basis_review import at
    docs = dict(records)
    prior = saved_receipts(old or {})
    receipts = {(s,k,e,tuple(raw)): gs for s,k,e,raw,gs in (seed or {}).get('receipts', [])}
    exhibit = {(s,k,e,tuple(raw)): gs for s,k,e,raw,gs in (exhibits or {}).get('receipts', [])}
    counts = {k:Counter(flagged=0, reconciled=0, pending=0) for k in ('annual','quarterly')}
    notes = defaultdict(list)
    rows = []
    fresh = {}
    for symbol, market, kind, end, code, _, _, original, _ in finding['review']:
        if code != 'epsRatioReview':
            continue
        doc = docs[symbol]
        sec = doc[kind]
        i = sec['end'].index(end)
        raw = tuple(at(sec['values'], f, i) for f in INPUT)
        reported_end = at(sec, 'secEnd', i) or end
        src = at(sec, 'src', i) or 'yahoo'
        key = symbol,kind,end,raw
        checked, cached_groups = prior.get(key, (None, []))
        refs = (cached_groups if checked and checked >= ((seed or {}).get('checkedOn') or '') else receipts.get(key, []) + cached_groups)
        if staged and market == 'US' and symbol not in fresh:
            packet = load(Path(staged)/(symbol+'.json'), {})
            if (packet.get('symbol') == symbol and isinstance(packet.get('groups'),list)
                    and isinstance(packet.get('cik'),str)
                    and all(isinstance(g,dict) and g.get('cik') == packet['cik'] for g in packet['groups'])):
                fresh[symbol] = packet['groups']
            else:
                fresh[symbol] = None
        # A fresh issuer response supersedes old proofs rather than resurrecting removed facts.
        if fresh.get(symbol) is not None:
            refs = fresh[symbol]
            checked = cutoff
        refs = refs + exhibit.get(key, [])
        adr = doc.get('adrRatio') or {}
        field_src = at(sec,'fieldSrc',i) or {}
        explicit_ads = adr.get('epsFactor') if (adr.get('basis') == 'ADR' and field_src.get('epsDiluted',src)=='sec') else None
        events = [(e[0], e[1]) for e in ((doc.get('split') or {}).get('events') or [])
                  if isinstance(e,list) and len(e)==2 and day(e[0]) and finite(e[1]) and e[1]>0 and e[1]!=1]
        resolution = reconcile(raw,kind,reported_end,doc.get('currency'),refs,cutoff,events,explicit_ads)
        row = {'symbol':symbol, 'market':market, 'period':kind, 'end':end, 'reportedEnd':reported_end,
               'currency':doc.get('currency'), **dict(zip(INPUT,raw,strict=True)), 'fieldSources':{k:field_src.get(k,src) for k in INPUT},
               'comparisonEps':original, 'originalFactor':gap(raw[0],original), 'signsDiffer':raw[0]*original<0,
               'status':'reconciled' if resolution else 'pending', 'resolution':resolution,
               'afterFactor':gap(raw[0],resolution['comparisonEps']) if resolution else None}
        if checked:
            row['evidenceCheckedOn'] = checked
        rows.append(row)
        counts[kind]['flagged'] += 1
        counts[kind][row['status']] += 1
        if not resolution:
            notes[symbol].append((end,kind))
    for k,c in counts.items():
        if c['flagged'] != finding['counts'][k].get('epsRatioReview',0):
            raise ValueError('Financial basis review count does not reconcile to source index: '+k)
    header = {'version':1,'checkedOn':cutoff}
    brief = {s:{'count':len(p),'latest':max(e for e,k in p)} for s,p in sorted(notes.items())}
    return {**header,'counts':counts,'rows':rows}, {**header,'symbols':brief}


def publish(report_dir, records, finding, cutoff):
    from build_valuation_us import write_atomic
    detail_path = Path(report_dir)/DETAIL
    audit, brief = build_review(records,finding,cutoff,old=load(detail_path,{}),seed=load(SEED,{}),
                                staged=os.environ.get('ATLAS_BASIS_FACTS_DIR'),exhibits=load(EXHIBITS,{}))
    write_atomic(str(detail_path),audit)
    write_atomic(str(Path(report_dir)/SYMBOLS),brief)
    return audit['counts']
