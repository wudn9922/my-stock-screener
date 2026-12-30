"""Backtest for the earnings-trend carry in scripts/conservative_pe_quantitative.py (offline, no network).

For every stock in docs/report/financials and every quarter t with eight consecutive quarters around it,
predict trailing-four-quarter net income one quarter ahead:
  no change:  TTM(t+1) = TTM(t)
  carry c:    TTM(t+1) = TTM(t) + c * g(t) * NI(t-3), where g(t) is the latest year-over-year change
Errors are |prediction - actual| / TTM(t), reported as median and 75th percentile, TW and US apart.
Rows are company-quarters (one company contributes many), so treat n as overlapping, not independent.

  python -m scripts.backtest_earnings_trend [docs/report/financials]
"""
import collections
import glob
import json
import statistics as st
import sys
from datetime import date
from scripts.conservative_pe_quantitative import comparable_statement
root = sys.argv[1] if len(sys.argv) > 1 else "docs/report/financials"
def num(x): return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None
def clip(g): return max(-1.0, min(2.0, g))
recs = collections.defaultdict(list)
counts = collections.Counter()
for f in glob.glob(root + "/*.json"):
    try:
        d = comparable_statement(json.load(open(f)))
        q = d["quarterly"]
        ends, vals = q["end"], q["values"]
    except Exception:
        continue
    market = d.get("market") or ("TW" if f.endswith((".TW.json", ".TWO.json")) else "US")
    ni = [num(x) for x in vals.get("netIncome", [])]
    oi = [num(x) for x in vals.get("operatingIncome", [])]
    if len(ni) != len(ends):
        continue
    # require consecutive quarters ~91 days apart
    def gap_ok(i, j, ends=ends):
        try:
            a, b = date.fromisoformat(ends[i]), date.fromisoformat(ends[j])
            return 80 * (j - i) <= (b - a).days <= 100 * (j - i)
        except Exception:
            return False
    counts[market] += 1
    for sig_name, sig in (("ni", ni), ("oi", oi if len(oi) == len(ends) else [None] * len(ends))):
        for i in range(7, len(ends) - 1):
            if not gap_ok(i - 7, i + 1):
                continue
            w = ni[i - 3:i + 1]
            if None in w or ni[i + 1] is None or ni[i - 3] is None:
                continue
            T = sum(w)
            s = sig
            if None in (s[i], s[i - 4], s[i - 1], s[i - 5], s[i - 3]) or s[i - 4] <= 0 or s[i - 5] <= 0:
                continue
            g, gp = clip(s[i] / s[i - 4] - 1), clip(s[i - 1] / s[i - 5] - 1)
            if T <= 0 or ni[i - 3] <= 0:
                continue
            nxt = T - ni[i - 3] + ni[i + 1]
            recs[(market, sig_name)].append(dict(g=g, gp=gp, base=ni[i - 3], T=T, nxt=nxt, end=ends[i + 1]))
print("files", dict(counts))
def evaluate(name, rows):
    if len(rows) < 30:
        print(name, "n=", len(rows))
        return
    out = [f"{name}: n={len(rows)}"]
    for c in (0, 0.5, 0.75, 1.0):
        errs = sorted(abs(r['T'] + r['base'] * r['g'] * c - r['nxt']) / r['T'] for r in rows)
        out.append(f"c={c}: med {errs[len(errs)//2]:.3f} p75 {errs[int(.75*len(errs))]:.3f}")
    act = [(r['nxt'] - r['T']) / r['T'] for r in rows]
    out.append(f"TTM fell {sum(a < 0 for a in act)/len(rows):.0%}, median change {st.median(act):+.3f}")
    out.append(f"haircut c=.75 median {st.median(-r['base']*r['g']*.75/r['T'] for r in rows):.3f}")
    print(" | ".join(out))
for key in sorted(recs):
    rows = recs[key]
    m, s = key
    print(f"--- {m} signal={s} (TTM net income one quarter ahead)")
    evaluate("2 declines <=-10%", [r for r in rows if r['g'] <= -.1 and r['gp'] <= -.1])
    evaluate("2 declines, latest <=-30%", [r for r in rows if r['g'] <= -.3 and r['gp'] <= -.1])
    evaluate("2 declines, latest -30..-10%", [r for r in rows if -.3 < r['g'] <= -.1 and r['gp'] <= -.1])
    evaluate("1 decline only <=-10%", [r for r in rows if r['g'] <= -.1 and r['gp'] > -.1])
    evaluate("no decline (latest > -10%)", [r for r in rows if r['g'] > -.1])
    yrs = sorted({r['end'][:4] for r in rows})
    print("  quarters ending", yrs[0], "to", yrs[-1])
