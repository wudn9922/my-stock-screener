"""Measure conservative-P/E eligibility before and after the official Taiwan EPS edits."""
import argparse
import sys
import tempfile
from pathlib import Path

from build_conservative_pe import FINANCIALS, ROOT, now, select_public

sys.path.insert(0, str(ROOT / "atlas/scripts"))
from build_financials_tw_finmind import official_eps_updates  # noqa: E402
from build_fundamentals_tw_finmind import official_annual_eps  # noqa: E402
from build_valuation_us import read_json, write_atomic  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selector", required=True, type=Path)
    parser.add_argument("--official", type=Path, default=FINANCIALS.parent / "fundamentals/tw.json")
    args = parser.parse_args()
    selector = args.selector.resolve()
    current = now()
    official = official_annual_eps(read_json(args.official))
    if not official:
        parser.error("no official annual EPS in the input")
    updates = official_eps_updates(FINANCIALS, official, current)
    before = select_public(selector, current)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "atlas").symlink_to(ROOT / "atlas", target_is_directory=True)
        financials = root / "docs/report/financials"
        financials.mkdir(parents=True)
        (root / "docs/atlas").symlink_to(ROOT / "docs/atlas", target_is_directory=True)
        for path in FINANCIALS.glob("*.json"):
            target = financials / path.name
            if path in updates:
                write_atomic(str(target), updates[path])
            else:
                target.symlink_to(path)
        after = select_public(selector, current, root=root)
    tw_before = {symbol for symbol, row in before.items() if row["market"] == "TW"}
    tw_after = {symbol for symbol, row in after.items() if row["market"] == "TW"}
    print(f"Conservative P/E eligible Taiwan files: {len(tw_before)} -> {len(tw_after)} "
          f"({len(tw_after - tw_before)} added, {len(tw_before - tw_after)} removed)")
    print(f"Conservative P/E eligible files, all markets: {len(before)} -> {len(after)}")


if __name__ == "__main__":
    main()
