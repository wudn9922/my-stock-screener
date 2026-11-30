"""Read-only sample of FinMind cash-flow interest expense and the saved Yahoo values."""

from collections import Counter, defaultdict
import gzip
import json
import os
import random
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas/scripts"), str(ROOT / "scripts")]

from build_financials_tw_finmind import DATASETS, START_DATE, tw_listing, views
from build_fundamentals_tw import normalise, number, parse_season
from build_fundamentals_tw_finmind import season_of
from finmind_client import Http, fetch_rows, request_interval
from rebuild_tw_financial_sector import cohort

SAMPLE = """
2330.TW 2317.TW 2303.TW 2454.TW 1301.TW 2412.TW 2308.TW 2382.TW 2324.TW 2603.TW
2002.TW 2027.TW 1101.TW 1216.TW 1303.TW 1402.TW 1590.TW 2207.TW 2327.TW 3034.TW
3045.TW 1476.TW 6488.TWO 5347.TWO 8069.TWO 8299.TWO 6121.TWO 4966.TWO 2801.TW 2881.TW
""".split()
EXCLUDED = ("利息收入", "支付", "付息", "收取", "收到", "資本化", "收息", "應付", "應收")


def interest_values(rows):
    winners, paid = {}, {}
    names = Counter()
    for row in rows:
        name, type_name = normalise(row.get("origin_name")), row.get("type")
        key, value = season_of(row.get("date")), number(row.get("value"))
        if key is None or value is None:
            continue
        if "利息" in name:
            names[f"{type_name}|{name}"] += 1
            if "支付" in name or "付息" in name:
                paid[key] = value
        if name == "利息費用":
            rank = 0
        elif type_name == "InterestExpense" and not any(term in name for term in EXCLUDED):
            rank = 1
        else:
            continue
        if key not in winners or rank < winners[key][0]:
            winners[key] = rank, value
    annual, quarterly = {}, {}
    years = defaultdict(dict)
    for key, (_, value) in winners.items():
        year, quarter = parse_season(key)
        years[year][quarter] = value
    for year, raw in years.items():
        singles, cumulative = views(raw, "ytd")
        if 4 in cumulative:
            annual[year] = cumulative[4]
        quarterly.update({(year, q): value for q, value in singles.items()})
    return annual, quarterly, paid, names


def bucket(old, new):
    difference = abs(old - new)
    return "≤5%" if difference <= abs(old) * .05 else "5–10%" if difference <= abs(old) * .10 else ">10%"


def score(report, raw):
    exclusions = set(cohort(report))
    receipt = json.loads((report / "tw-financial-sector-corrections.json").read_text())
    exclusions.update(row["symbol"] for run in (receipt, *receipt.get("previousRuns", []))
                      for group in ("entries", "changes") for row in run.get(group, []))
    latest, years, quarters, annual_before, annual_after = Counter(), Counter(), Counter(), 0, 0
    comparable = set()
    gross = Counter()
    for symbol in SAMPLE:
        data = json.loads((report / "financials" / (symbol + ".json")).read_text())
        annual, quarterly, paid, names = interest_values(raw[symbol])
        gross.update(names)
        excluded = symbol in exclusions
        print(json.dumps({"symbol": symbol, "excluded": excluded, "cf_rows": len(raw[symbol]),
                          "annual": len(annual), "quarters": len(quarterly)}, ensure_ascii=False))
        matches = []
        for kind, values, dest in (("annual", annual, years), ("quarterly", quarterly, quarters)):
            block = data[kind]
            old_values = block["values"].get("interestExpense", [None] * len(block["end"]))
            for i, end in enumerate(block["end"]):
                key = block["fy"][i] if kind == "annual" else (block["fy"][i], block["fq"][i])
                year = key if kind == "annual" else key[0]
                old = old_values[i]
                new = values.get(key)
                row = block.get("src", ["yahoo"] * len(block["end"]))[i]
                source = (block.get("fieldSrc", [None] * len(block["end"]))[i] or {}).get("interestExpense")
                if old is not None and new is not None and not excluded and row not in ("sec", "mops") and source in (None, "yahoo"):
                    group = bucket(old, new)
                    dest[group] += 1
                    matches.append((kind == "annual", end, group, old, new, paid.get(f"{year}Q4") if kind == "annual" else None))
        if matches:
            yearly, end, group, old, new, paid_q4 = max(matches)
            latest[group] += 1
            comparable.add(symbol)
            print(json.dumps({"comparison": symbol, "period": "annual" if yearly else "quarterly",
                              "end": end, "yahoo": old, "finmind": new, "bucket": group,
                              "paid_interest_ytd": paid_q4}, ensure_ascii=False))
        block = data["annual"]
        any_before, any_after = False, False
        for i, year in enumerate(block["fy"]):
            view = block["values"]
            old = view.get("interestExpense", [None] * len(block["fy"]))[i]
            row = block.get("src", ["yahoo"] * len(block["fy"]))[i]
            source = (block.get("fieldSrc", [None] * len(block["fy"]))[i] or {}).get("interestExpense")
            oi = any(view.get(field, [None] * len(block["fy"]))[i] is not None
                     for field in ("operatingIncomeReported", "operatingIncome"))
            new = annual.get(year, old) if not excluded and row not in ("mops", "sec") and source in (None, "yahoo", "finmind") else old
            any_before |= oi and old is not None and old > 0
            any_after |= oi and new is not None and new > 0
        annual_before += any_before
        annual_after += any_after
    print(json.dumps({"latest_company_matches": latest, "comparable_companies": len(comparable),
                      "all_annual_matches": years, "all_quarterly_matches": quarters,
                      "coverage_annual_any_before": annual_before, "coverage_annual_any_projected": annual_after,
                      "raw_interest_names": gross,
                      "stop": latest[">10%"] * 100 > 30 * len(comparable)}, ensure_ascii=False))


def coverage_sample(report):
    exclude = set(cohort(report))
    receipt = json.loads((report / "tw-financial-sector-corrections.json").read_text())
    exclude.update(row["symbol"] for run in (receipt, *receipt.get("previousRuns", []))
                   for group in ("entries", "changes") for row in run.get(group, []))
    listing = tw_listing(json.loads((report / "universe.json").read_text()))
    state = json.loads((report / "fundamentals" / "tw-financials-finmind.json").read_text())
    candidates = {}
    for code, symbol in listing.items():
        path = report / "financials" / (symbol + ".json")
        if code not in state["fetch"] or symbol in exclude or not path.exists():
            continue
        annual = json.loads(path.read_text())["annual"]
        values = annual["values"]
        size = len(annual["end"])
        interest = values.get("interestExpense", [None] * size)
        operating = [a is not None or b is not None for a, b in
                     zip(values.get("operatingIncome", [None] * size), values.get("operatingIncomeReported", [None] * size))]
        sources = annual.get("src") or ["yahoo"] * size
        fields = annual.get("fieldSrc") or [None] * size
        if any(oi and x is not None and x > 0 for oi, x in zip(operating, interest)):
            continue
        eligible = [fy for fy, oi, source, origins in zip(annual["fy"], operating, sources, fields)
                    if oi and source not in ("sec", "mops")
                    and (origins or {}).get("interestExpense") not in ("sec", "mops")]
        if eligible:
            candidates[symbol] = eligible
    rng = random.Random(411)
    return rng.sample(sorted(candidates), 24), candidates


def main():
    token = os.environ["FINMIND_TOKEN"]
    if not token.strip():
        raise SystemExit("FINMIND_TOKEN is unavailable")
    report = ROOT / "docs/report"
    sample, candidates = coverage_sample(report) if os.environ.get("PR4_COVERAGE_SAMPLE") else (SAMPLE, None)
    raw, counter = {}, {"requests": 0, "limit": 45}
    client = Http()
    for symbol in sample:
        if counter["requests"]:
            time.sleep(request_interval(token))
        raw[symbol] = fetch_rows(client, DATASETS["cf"], symbol.split(".")[0], START_DATE, token,
                                 time.sleep, print, counter)
    print(f"FinMind cash-flow requests: {counter['requests']}")
    if candidates is None:
        score(report, raw)
    else:
        covered = []
        for symbol, rows in raw.items():
            annual, _, _, _ = interest_values(rows)
            can_compute = any(annual.get(fy, 0) > 0 for fy in candidates[symbol])
            if can_compute:
                covered.append(symbol)
            print(json.dumps({"symbol": symbol, "eligible_years": candidates[symbol], "coverage_added": can_compute}))
        print(json.dumps({"full_candidates": len(candidates), "sample": len(sample), "coverage_added_count": len(covered)}))
    name = "coverage" if candidates is not None else "probe"
    path = Path(os.environ["RUNNER_TEMP"]) / f"finmind-interest-{name}.json.gz"
    path.write_bytes(gzip.compress(json.dumps(raw, ensure_ascii=False).encode()))


if __name__ == "__main__":
    main()
