"""Read-only runner for the t163sb04 historical Q4 acceptance job."""

from pathlib import Path
import json
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas" / "scripts"))

import backfill_financials_tw_mops as backfill
import build_fundamentals_tw as tw

args = tw.parse_args()
seasons = set(args.seasons)
targets, fetch = tw.target_seasons, tw.fetch_mops


def target_seasons(today):
    return sorted(seasons.union(targets(today)), reverse=True)


def mops_plan(store, today, force):
    return [(season, market) for season in sorted(force) for market in tw.LISTED_TYPEKS]


def fetch_with_diagnostics(http, key, market, store, **options):
    def parse(html, minimum):
        _, codes = tw.mops_company_tables(html, minimum)
        try:
            official = tw.parse_mops(html, minimum)
            rich = backfill.parse_income_page(html, minimum)
        except tw.MopsFormatError:
            print(json.dumps({"page": f"{key}:{market}", "companies": len(codes), "format_error": True, "stop": True}))
            raise
        total = sum(item["rows"] for item in rich["format_rows"].values())
        official_missed = len(codes - official["entries"].keys())
        failure_pct = 100 * rich["unparsed"] / total if total else 0
        official_pct = 100 * official_missed / len(codes) if codes else 0
        print(json.dumps({"page": f"{key}:{market}", "companies": len(codes),
                          "formats": rich["format_rows"], "official_failed": official_missed,
                          "failure_pct": failure_pct, "official_failure_pct": official_pct,
                          "stop": max(failure_pct, official_pct) > 5}, ensure_ascii=False))
        return official
    return fetch(http, key, market, store, parse=parse, **options)


with patch.multiple(tw, target_seasons=target_seasons, mops_plan=mops_plan, fetch_mops=fetch_with_diagnostics):
    sys.exit(tw.run(args))
