#!/usr/bin/env python3
"""Install the same-run recommendation artifact, never code or other owners' files."""

import argparse
import json
from pathlib import Path
import re
import shutil

# `^` and `=`: indices (^TWII) and commodities (GC=F), which index.json does not list.
SYMBOL_FILE = re.compile(r"[A-Z0-9^][A-Z0-9.\-=]{0,31}\.json")
INDEX = "index.json"
DESTINATION = Path("docs/report/ma-selector")


def stage(source: Path, target: Path = DESTINATION) -> None:
    if not source.is_dir() or source.is_symlink():
        raise ValueError("Recommendation artifact must be a real directory")
    files = {}
    for path in source.iterdir():
        if path.is_symlink() or not path.is_file() or (path.name != INDEX and not SYMBOL_FILE.fullmatch(path.name)):
            raise ValueError("Unexpected recommendation artifact member")
        files[path.name] = path
    if INDEX not in files:
        raise ValueError("Missing recommendation index")
    index = json.loads(files[INDEX].read_text(encoding="utf-8"))
    symbols = index.get("symbols") if isinstance(index, dict) else None
    if not isinstance(symbols, list) or not symbols:
        raise ValueError("Recommendation index contains no usable symbols")
    names = set()
    for row in symbols:
        key = row.get("ticker") if isinstance(row, dict) else None
        if not isinstance(key, str) or key + ".json" not in files or not SYMBOL_FILE.fullmatch(key + ".json"):
            raise ValueError("Recommendation index references a missing or invalid symbol")
        if key in names:
            raise ValueError("Duplicate recommendation symbol")
        names.add(key)
    for filename, path in files.items():
        if filename != INDEX and not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
            raise ValueError("Invalid recommendation JSON")
    # Pruning is already decided by the build; copy its validated complete owner
    # tree rather than allowing an executable artifact or arbitrary paths.
    if any(folder.is_symlink() for folder in (target, *target.parents)):
        raise ValueError("Unexpected recommendation output path")
    target.mkdir(parents=True, exist_ok=True)
    for current in target.iterdir():
        if current.is_symlink() or not current.is_file():
            raise ValueError("Unexpected existing recommendation path")
    for filename, path in files.items():
        shutil.copyfile(path, target / filename)
    for path in target.glob("*.json"):
        if SYMBOL_FILE.fullmatch(path.name) and path.name not in files:
            path.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    stage(parser.parse_args().artifact)
