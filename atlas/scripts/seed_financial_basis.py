"""Offline bootstrap of reproducible, bounded evidence. No network, no stock-history writes.

Inputs: an Atlas financials/ snapshot, existing SEC company_tickers map and {SYMBOL}.json
companyfacts responses. Persist only co-filed facts that explain a specific archived raw triple.
Later financials jobs reuse their own existing SEC responses: no new requests or schedules.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from financial_basis_evidence import day, groups
from financial_basis_review import checks, at
from financial_basis_publication import INPUT, build_review
from sec_client import parse_ticker_map


def make(fin, directory, mapping, cutoff):
    counts = Counter(mapping.values())
    rows, records, files = [], [], {}
    for p in sorted(directory.glob('*.json')):
        symbol = p.stem
        cik = mapping.get(symbol)
        if not cik or counts[cik] != 1 or not (fin/p.name).is_file():
            continue
        payload = json.loads(p.read_text())
        if str(payload.get('cik') or '').zfill(10) != cik or payload.get('symbol',symbol) != symbol:
            continue
        doc = json.loads((fin/p.name).read_text())
        if doc.get('symbol') != symbol or doc.get('market') != 'US' or not doc.get('currency'):
            continue
        records.append((symbol,doc))
        files[symbol] = groups(payload,doc['currency'],cutoff)
        for kind in ('annual','quarterly'):
            for _i,e,code,f,v,b,h in checks(doc[kind],symbol=symbol):
                if code=='epsRatioReview':
                    rows.append([symbol,'US',kind,e,code,f,v,b,h])
    seed = []
    by_symbol=dict(records)
    for s,_m,k,e,*_ in rows:
        doc=by_symbol[s];sec=doc[k];i=sec['end'].index(e)
        raw=[at(sec['values'],f,i) for f in INPUT]; fiscal_end=at(sec,'secEnd',i) or e
        facts=[f for f in files[s] if f['end']==fiscal_end]
        if facts:
            seed.append([s,k,e,raw,facts])
    finding={'review':rows,'counts':{k:{'epsRatioReview':sum(r[2]==k for r in rows)} for k in ('annual','quarterly')}}
    audit,_=build_review(records,finding,cutoff,seed={'receipts':seed})
    kept=[]
    for row in audit['rows']:
        if row['resolution']:
            receipt=row['resolution']['evidence']
            kept.append([row['symbol'],row['period'],row['end'],[row[k] for k in INPUT],
                         [receipt[k] for k in ('filing','priorFiling') if k in receipt]])
    return {'version':1,'checkedOn':cutoff,'source':'SEC EDGAR companyfacts',
            'sourceUrl':'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json',
            'fields':['symbol','period','end','raw:[epsDiluted,netIncome,dilutedShares]','filingFacts'],
            'receipts':sorted(kept,key=lambda r:r[:3])}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('financials','companyfacts','ticker-map','out'):
        p.add_argument('--'+key,required=True,type=Path)
    p.add_argument('--as-of',required=True)
    args=p.parse_args()
    if not day(args.as_of): p.error('as-of must be an ISO date')
    mapping=json.loads(args.ticker_map.read_text())
    if not all(isinstance(x,str) and x.isdigit() for x in mapping.values()):
        mapping=parse_ticker_map(mapping)
    result=make(args.financials,args.companyfacts,mapping,args.as_of)
    # One evidence item per line for issuer/period review in a PR.
    text=json.dumps({k:v for k,v in result.items() if k!='receipts'},ensure_ascii=False)[:-1]+',"receipts":[\n'
    text+=',\n'.join(json.dumps(r,separators=(',',':'),allow_nan=False) for r in result['receipts'])+'\n]}\n'
    args.out.write_text(text)
    print(f"{len(result['receipts'])} independently matched period receipts at {args.as_of}")
