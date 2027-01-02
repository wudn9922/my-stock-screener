"""Allowlisted artifact hand-off. Collectors have no repository write credentials."""

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import shutil
from research_io import ROOT, write

FILES = {
    "institutional": (
        "institutions.json",
        "institutions/TW.json",
        "institutions/TWO.json",
        "turnover/TW.json",
        "turnover/TWO.json",
    ),
    "volume": ("volume.json", "volume/TW.json", "volume/US.json"),
    "sec": ("sec-radar.json", "sec/US.json"),
    "alerts": ("alerts.json",),
    "world": ("world-assets.json",),
    "btc": ("world-assets.json", "candles/btcusdt.json"),
}


def world_files(root):
    from research_candles import ASSETS

    symbols = {key: value[2] for key, value in ASSETS.items()}
    symbols["btcusdt"] = "CRYPTO-BTCUSDT"
    index = json.loads((root / "world-assets.json").read_text())
    out = {}
    for key, asset in index.get("series", {}).items():
        if not asset.get("candlePath"):
            continue
        if (
            key not in symbols
            or asset["candlePath"] != f"candles/{key}.json"
            or asset.get("symbol") != symbols[key]
        ):
            raise ValueError("Unapproved world candle path/symbol")
        if key == "btcusdt" and any(asset.get(field) != expected for field, expected in {
            "providerSymbol": "BTCUSDT", "baseCurrency": "BTC", "quoteCurrency": "USDT",
            "instrumentType": "crypto-spot", "timezone": "UTC", "unit": "USDT/BTC", "volumeUnit": "BTC",
        }.items()):
            raise ValueError("BTC/USDT published pair metadata does not match the source")
        out[key] = asset
    return out


def files_for(root, module):
    return FILES[module] + (
        tuple(a["candlePath"] for a in world_files(root).values())
        if module == "world"
        else ()
    )


def validate(root, module):
    expected = set(files_for(root, module))
    assets = world_files(root) if module in {"world", "btc"} else {}
    if module == "btc" and set(assets) != {"btcusdt"}:
        raise ValueError("BTC artifact must contain exactly the validated spot pair")
    expected.update(f"_records/{a['symbol']}.csv" for a in assets.values())
    if module == 'world' and (root / '_kline-corrections.json').exists():
        expected.add('_kline-corrections.json')
        from kline_integrity import read_log
        read_log(root / '_kline-corrections.json')
    fx = root / "_usd-monthly.json"
    if module == "world" and fx.exists():
        if fx.is_symlink() or fx.stat().st_size > 2_000_000:
            raise ValueError("Invalid monthly FX artifact")
        from research_monthly_fx import validate as validate_fx
        validate_fx(json.loads(fx.read_bytes()))
        expected.add(fx.name)
    found = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if found != expected:
        raise ValueError(f"Invalid {module} artifact file set: {found ^ expected}")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Artifact symlinks are forbidden")
    index = json.loads((root / FILES[module][0]).read_text())
    if index.get("version") != 1:
        raise ValueError("Unsupported research index")
    for asset in assets.values():
        for relative, digest in [
            (asset["candlePath"], asset["candleSha256"]),
            (f"_records/{asset['symbol']}.csv", asset["csvSha256"]),
        ]:
            if hashlib.sha256((root / relative).read_bytes()).hexdigest() != digest:
                raise ValueError("World candle/CSV checksum mismatch")
        from research_candles import read_csv
        from kline_integrity import violation, quarantined_dates
        quarantine = root / '_kline-corrections.json'
        excluded = quarantined_dates(asset['symbol'], quarantine if quarantine.exists() else None)
        for row in read_csv(root / '_records' / (asset['symbol'] + '.csv')):
            if row[0] not in excluded and violation(dict(zip(['Open','High','Low','Close','Volume'], row[1:], strict=False))):
                raise ValueError('Invalid unquarantined world OHLC in artifact')
    if module == "btc":
        from research_candles import FIELDS
        asset = assets["btcusdt"]
        bars = json.loads((root / asset["candlePath"]).read_text())
        rows = read_csv(root / "_records" / (asset["symbol"] + ".csv"))
        candle_rows = bars.get("bars")
        if (set(index) != {"version", "series"} or set(index["series"]) != {"btcusdt"}
                or asset["status"] != "ok" or bars.get("version") != 1
                or bars.get("symbol") != asset["symbol"] or bars.get("interval") != "1D"
                or bars.get("fields") != FIELDS or not candle_rows or not rows
                or not all(len(r) == len(FIELDS) for r in candle_rows)
                or rows[-1][0] != asset["asOf"] or candle_rows[-1] != rows[-1]
                or candle_rows[-1][4] != asset["latest"]
                or candle_rows[0][0] != asset["coverageFrom"]
                or len(candle_rows) != asset["observations"]):
            raise ValueError("BTC artifact pair, CSV and latest completed candle disagree")
        row_by_day = {r[0]: r for r in rows}
        days = [date.fromisoformat(r[0]) for r in rows]
        candle_days = [r[0] for r in candle_rows]
        if (days != sorted(set(days)) or days[-1] >= datetime.now(timezone.utc).date()
                or candle_days != sorted(set(candle_days))
                or any(row_by_day.get(r[0]) != r for r in candle_rows)):
            raise ValueError("BTC artifact contains future or inconsistent candles")
    for storage in (index.get("storage"), index.get("turnoverStorage")):
        if storage is None:
            continue
        if storage.get("format") != "research-market-v1":
            raise ValueError("Unsupported research storage")
        for spec in storage["markets"].values():
            if spec["path"] not in expected:
                raise ValueError("Unapproved market snapshot path")
            body = (root / spec["path"]).read_bytes()
            if (
                len(body) != spec["bytes"]
                or hashlib.sha256(body).hexdigest() != spec["sha256"]
            ):
                raise ValueError("Market snapshot checksum mismatch")


def stage(root, dest, module, records_root=None):
    target = dest / module
    for relative in files_for(root, module):
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, path)
    if module == "world":
        corrections = root.parent / 'kline-corrections.json'
        if corrections.exists():
            # A collector artifact stays self-contained across runners; the final publisher
            # expands and independently verifies the HEAD/projection/monthly family.
            from kline_integrity import read_log
            from scripts.kline_journal import dump_journal
            (target / '_kline-corrections.json').write_text(dump_journal(read_log(corrections)), encoding='utf-8')
        for asset in world_files(root).values():
            name = asset["symbol"] + ".csv"
            path = target / "_records" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(records_root or ROOT / "data" / "world") / name, path)
    validate(target, module)


def btc_overlay_plan(folder, dest, records_root):
    """Merge the pair into the actual publisher's snapshot, not a copied world index."""
    from research_candles import read_csv
    manifest = dest / "world-assets.json"
    index = json.loads(manifest.read_text())
    if index.get("version") != 1 or not isinstance(index.get("series"), dict):
        raise ValueError("BTC weekend refresh cannot create or replace the world manifest")
    pair = world_files(folder)["btcusdt"]
    record = records_root / (pair["symbol"] + ".csv")
    next_record = folder / "_records" / record.name
    retained = read_csv(record)
    incoming = read_csv(next_record)
    if not retained or incoming[:len(retained)] != retained:
        raise ValueError("Refusing to rewrite retained BTC CSV rows")
    tail = [date.fromisoformat(row[0]) for row in incoming[len(retained) - 1:]]
    # A last date has no next date; compare only adjacent pairs.
    if any((b - a) != timedelta(days=1) for a, b in zip(tail, tail[1:], strict=False)):
        raise ValueError("Refusing gaps in the appended BTC sessions")

    candle = dest / pair["candlePath"]
    if "btcusdt" in index["series"]:
        previous = world_files(dest).get("btcusdt")
        if not previous or hashlib.sha256(candle.read_bytes()).hexdigest() != previous["candleSha256"]:
            raise ValueError("Cannot verify the published BTC manifest/candle pair")
        old_bars = json.loads(candle.read_text())["bars"]
        new_bars = json.loads((folder / pair["candlePath"]).read_text())["bars"]
        if not old_bars or new_bars[:len(old_bars)] != old_bars:
            raise ValueError("Refusing to rewrite published BTC candles")
        published_tail = [date.fromisoformat(row[0]) for row in new_bars[len(old_bars) - 1:]]
        # A last date has no next date; compare only adjacent pairs.
        if any((b - a) != timedelta(days=1) for a, b in zip(published_tail, published_tail[1:], strict=False)):
            raise ValueError("Refusing gaps in the published BTC tail")
    elif candle.exists():
        raise ValueError("No manifest row for the existing BTC candle file")
    index["series"]["btcusdt"] = pair
    return index, record, next_record, candle


def overlay(artifacts, dest, records_root=None):
    # Validate every artifact before changing any working-tree file.
    modules = []
    btc_plan = None
    fx_plan = None
    records_root = Path(records_root or ROOT / "data" / "world")
    for folder in sorted(artifacts.iterdir()):
        if folder.name not in FILES or not folder.is_dir() or folder.is_symlink():
            raise ValueError("Unexpected research artifact: " + folder.name)
        validate(folder, folder.name)
        if folder.name == "btc":
            btc_plan = btc_overlay_plan(folder, dest, records_root)
        if folder.name == "world":
            from research_candles import read_csv

            staged_fx = folder / "_usd-monthly.json"
            if staged_fx.exists():
                from research_monthly_fx import validate as validate_fx
                target = dest.parents[1] / "atlas/fx/usd-monthly.json"
                candidate = json.loads(staged_fx.read_bytes())
                previous = json.loads(target.read_bytes()) if target.exists() else None
                if previous is None or candidate["generatedAt"] >= previous["generatedAt"]:
                    validate_fx(candidate, previous)
                    fx_plan = (target, candidate)
            for asset in world_files(folder).values():
                name = asset["symbol"] + ".csv"
                existing = Path(records_root or ROOT / "data" / "world") / name
                candidate = folder / "_records" / name
                if (name == "FX-USDCNY.csv" and existing.exists()
                        and not candidate.read_bytes().startswith(existing.read_bytes())):
                    raise ValueError("Refusing to rewrite retained USD/CNY CSV rows")
                if existing.exists() and not {r[0] for r in read_csv(existing)} <= {
                    r[0] for r in read_csv(candidate)
                }:
                    raise ValueError("Refusing to remove retained world K-line dates")
        modules.append(folder.name)
    if not modules:
        raise ValueError("No successful research artifacts to publish")
    if btc_plan and modules != ["btc"]:
        raise ValueError("BTC weekend artifact cannot be mixed with other modules")
    if fx_plan:
        write(*fx_plan)
    for module in modules:
        if module == "btc":
            index, record, next_record, candle = btc_plan
            candle.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(artifacts / module / "candles/btcusdt.json", candle)
            shutil.copyfile(next_record, record)
            write(dest / "world-assets.json", index)
            continue
        correction_artifact = artifacts / module / '_kline-corrections.json'
        if module == 'world' and correction_artifact.exists():
            from kline_integrity import read_log, merge_logs, write_log
            target = dest.parent / 'kline-corrections.json'
            write_log(target, merge_logs(read_log(target), read_log(correction_artifact)))
        for relative in files_for(artifacts / module, module):
            path = dest / relative
            source = artifacts / module / relative
            if not path.exists() or path.read_bytes() != source.read_bytes():
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, path)
        if module == "world":
            for asset in world_files(artifacts / module).values():
                name = asset["symbol"] + ".csv"
                target = Path(records_root or ROOT / "data" / "world") / name
                source = artifacts / module / "_records" / name
                if not target.exists() or target.read_bytes() != source.read_bytes():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["stage", "overlay"])
    p.add_argument("module", nargs="?", choices=[module for module in FILES if module != "btc"])
    p.add_argument("--root", type=Path, default=ROOT / "docs/report/research")
    p.add_argument("--dest", type=Path, required=True)
    p.add_argument("--artifacts", type=Path)
    args = p.parse_args()
    if args.action == "stage":
        stage(args.root, args.dest, args.module)
    else:
        overlay(args.artifacts, args.dest)
