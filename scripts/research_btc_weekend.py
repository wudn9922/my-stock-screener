"""Produce a verified append-only BTC artifact; never write repository data."""
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from research_crypto import SYMBOL, build_btc_usdt
from research_io import Http, ROOT, SourceError, read, write
from research_publish import btc_overlay_plan, validate


def collect(dest, research_root, records_root, http, now=None):
    # Fail closed on absent or malformed world inputs; this is not a bootstrap job.
    index = read(research_root / "world-assets.json")
    if not isinstance(index, dict) or index.get("version") != 1 or not isinstance(index.get("series"), dict):
        raise ValueError("Missing current world manifest")
    old = index["series"].get("btcusdt")
    with TemporaryDirectory() as temp:
        artifact = Path(temp)
        record_dir = artifact / "_records"
        record_dir.mkdir()
        name = SYMBOL + ".csv"
        shutil.copyfile(records_root / name, record_dir / name)
        manifest = artifact / "world-assets.json"
        pair = build_btc_usdt(manifest, record_dir, http, old=old, now=now, append_only=True)
        if pair["status"] != "ok":
            raise SourceError("Could not collect verified completed BTC/USDT sessions; retained prior data")
        write(manifest, {"version": 1, "series": {"btcusdt": pair}})
        validate(artifact, "btc")
        btc_overlay_plan(artifact, research_root, records_root)
        shutil.copytree(artifact, dest / "btc")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, type=Path)
    args = parser.parse_args()
    collect(args.dest, ROOT / "docs/report/research", ROOT / "data/world", Http(delay=1.0, timeout=20))
